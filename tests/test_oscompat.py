"""The platform layer: bash, process trees, locks and paths behave alike on POSIX and native Windows."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from freehand.runtime import oscompat

needs_bash = pytest.mark.skipif(oscompat.find_bash() is None, reason="no bash")


def run(command: str, **kwargs) -> subprocess.CompletedProcess:
    with oscompat.shell_argv(command, **kwargs) as argv:
        return subprocess.run(argv, capture_output=True, timeout=60)


@needs_bash
@pytest.mark.parametrize("text", [
    r"\\server\share", r"a\\b\\\\c", "printf '\\n'", '"quoted" and \'single\'', "trailing\\", "* $HOME `x`",
    "héllo 日本 ✓", "x" * 40000,
], ids=["unc", "backslashes", "printf-escape", "quotes", "trailing-backslash", "shell-syntax", "unicode", "40k"])
def test_command_reaches_bash_exactly(text):
    # Git Bash folds a doubled backslash on its command line, and a command line stops at 32,767 characters.
    quoted = "'" + text.replace("'", "'\\''") + "'"
    r = run(f"printf '%s' {quoted}")
    assert r.returncode == 0, r.stderr
    assert r.stdout.decode("utf-8") == text


@needs_bash
def test_command_sees_no_positional_parameters_and_keeps_exit_status():
    r = run('echo "[$#][$*]"; exit 7')
    assert r.stdout.decode().strip() == "[0][]"
    assert r.returncode == 7


@needs_bash
def test_multiline_command_runs_line_by_line():
    r = run("echo one\nfalse\necho two")
    assert r.stdout.decode().split() == ["one", "two"]


@needs_bash
def test_command_file_is_removed():
    with oscompat.shell_argv("true") as argv:
        pass
    if oscompat.WINDOWS:
        assert not Path(argv[-1]).exists()


def test_find_bash_never_picks_the_wsl_launcher():
    found = oscompat.find_bash()
    if oscompat.WINDOWS and found:
        assert "system32" not in found.lower() and "windowsapps" not in found.lower()


@needs_bash
def test_kill_tree_kills_what_the_command_started(tmp_path):
    marker = tmp_path / "survived"
    command = f"(sleep 3; echo late > '{marker.as_posix()}') & sleep 30"
    with oscompat.shell_argv(command) as argv:
        proc = oscompat.popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        start = time.monotonic()
        oscompat.kill_tree(proc)
        proc.wait(timeout=10)
    assert time.monotonic() - start < 5
    time.sleep(3)
    assert not marker.exists()


@needs_bash
def test_a_background_job_outlives_its_command(tmp_path):
    marker = tmp_path / "done"
    with oscompat.shell_argv(f"(sleep 1; echo ok > '{marker.as_posix()}') >/dev/null 2>&1 &") as argv:
        proc = oscompat.popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert proc.wait(timeout=30) == 0
    deadline = time.monotonic() + 15
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert marker.exists()


def test_exclusive_lock_excludes_another_process(tmp_path):
    path = tmp_path / "x.lock"
    code = ("import sys; sys.path.insert(0, sys.argv[2]); import oscompat\n"
            "f = open(sys.argv[1], 'a+')\n"
            "try:\n    oscompat.lock(f, blocking=False)\nexcept BlockingIOError:\n    sys.exit(3)\n")
    runtime = str(Path(oscompat.__file__).parent)
    with open(path, "a+") as f:
        oscompat.lock(f, blocking=False)
        assert subprocess.run([sys.executable, "-c", code, str(path), runtime]).returncode == 3
        f.write("still writable while locked\n")
        f.flush()
        assert "still writable" in path.read_text()       # an advisory lock: the file itself stays usable
        oscompat.unlock(f)
    assert subprocess.run([sys.executable, "-c", code, str(path), runtime]).returncode == 0


def test_shared_locks_coexist_but_exclude_an_exclusive_one(tmp_path):
    path = tmp_path / "s.lock"
    path.touch()
    with open(path) as a, open(path) as b, open(path, "a+") as c:
        oscompat.lock(a, exclusive=False, blocking=False)
        oscompat.lock(b, exclusive=False, blocking=False)
        with pytest.raises(BlockingIOError):
            oscompat.lock(c, blocking=False)
        oscompat.unlock(a)
        oscompat.unlock(b)
        oscompat.lock(c, blocking=False)
        oscompat.unlock(c)


def test_session_lock_does_not_keep_the_session_from_moving(tmp_path):
    session = tmp_path / "sessions" / "s1"
    (session / ".state").mkdir(parents=True)
    lock = oscompat.session_lock_path(session, tmp_path / "home")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a+") as f:
        oscompat.lock(f, blocking=False)
        session.rename(tmp_path / "moved")            # Windows refuses to move a folder with a file open in it
    if not oscompat.WINDOWS:
        assert lock == session / ".state" / "session.lock"


def test_replace_over_a_file_another_reader_has_open(tmp_path):
    target, tmp = tmp_path / "t.json", tmp_path / "t.json.tmp"
    target.write_text("old")
    tmp.write_text("new")
    reader = open(target)
    try:
        import threading
        threading.Timer(0.1, reader.close).start()
        oscompat.replace(tmp, target)
    finally:
        reader.close()
    assert target.read_text() == "new"


@pytest.mark.skipif(not oscompat.WINDOWS, reason="bash names Windows paths this way only on Windows")
def test_native_path_reads_bash_paths_on_windows():
    import tempfile
    assert oscompat.native_path("/c/Users/me/a.png") == "C:/Users/me/a.png"
    assert oscompat.native_path("/d") == "D:/"
    assert oscompat.native_path("/tmp/x.txt") == tempfile.gettempdir().replace("\\", "/") + "/x.txt"
    assert oscompat.native_path("/usr/bin") == "/usr/bin"
    assert oscompat.native_path("C:/x") == "C:/x"


def test_native_path_changes_nothing_on_posix():
    if not oscompat.WINDOWS:
        assert oscompat.native_path("/c/Users") == "/c/Users"


@pytest.mark.skipif(os.name != "nt", reason="Windows command lines")
def test_a_windows_editor_command_keeps_its_backslashes(tmp_path):
    spaced = tmp_path / "Program Files" / "Vim" / "vim.exe"
    spaced.parent.mkdir(parents=True)
    spaced.write_bytes(b"")
    assert oscompat.split_command(r"C:\Tools\vim.exe -f") == [r"C:\Tools\vim.exe", "-f"]
    assert oscompat.split_command(f'"{spaced}" -f --nofork') == [str(spaced), "-f", "--nofork"]
    assert oscompat.split_command(str(spaced)) == [str(spaced)]                 # spaces, no quotes, a real file
    assert oscompat.split_command("code --wait") == ["code", "--wait"]
    found = oscompat.program(["cmd", "/c"])                                     # found with its extension
    assert found[0].lower().endswith("cmd.exe") and found[1:] == ["/c"]
    assert oscompat.program(["no-such-program-anywhere"]) == ["no-such-program-anywhere"]


@pytest.mark.skipif(os.name != "nt", reason="Job Objects")
def test_a_command_does_not_run_before_it_is_in_its_job(tmp_path, monkeypatch):
    # Git's bin\bash.exe is a launcher: the bash it starts at once must already be in the job kill_tree ends
    marker, seen = tmp_path / "ran", []
    real = oscompat._hold_in_job

    def hold(proc):
        time.sleep(1)
        seen.append(marker.exists())
        real(proc)

    monkeypatch.setattr(oscompat, "_hold_in_job", hold)
    p = oscompat.popen([sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"])
    assert p.wait(30) == 0 and marker.exists()
    assert seen == [False]

    def broken(proc):
        raise RuntimeError("no job")

    monkeypatch.setattr(oscompat, "_hold_in_job", broken)            # whatever happens, it is not left suspended
    marker.unlink()
    with pytest.raises(RuntimeError):
        oscompat.popen([sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"])
    deadline = time.monotonic() + 30
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert marker.exists()


MSYS2_BASH = r"C:\msys64\usr\bin\bash.exe"


SKIP = {"WINELOADERNOEXEC": "freehand"}                                   # what leaves Git's prompt out


def test_the_login_shell_is_told_to_stay_in_the_folder_it_starts_in(monkeypatch):
    monkeypatch.setattr(oscompat, "_lang", {oscompat.bash(): ""})
    env = oscompat.shell_env({"PATH": "/bin"})
    assert env == ({"PATH": "/bin", "CHERE_INVOKING": "1", **SKIP} if os.name == "nt" else {"PATH": "/bin"})
    assert oscompat.shell_env() is None if os.name != "nt" else oscompat.shell_env()["CHERE_INVOKING"] == "1"


def test_lang_is_set_ahead_only_where_the_login_profile_would_set_it(monkeypatch):
    monkeypatch.setattr(oscompat, "WINDOWS", True)
    monkeypatch.setattr(oscompat, "_bash", ["bash"])                      # no Windows discovery on another system
    monkeypatch.setattr(oscompat, "_lang", {"bash": "en_US.UTF-8"})
    assert oscompat.shell_env({"PATH": "/bin"}) == {"PATH": "/bin", "CHERE_INVOKING": "1", "LANG": "en_US.UTF-8",
                                                    **SKIP}
    assert oscompat.shell_env({"LANG": ""})["LANG"] == "en_US.UTF-8"      # lang.sh takes an empty one for none
    for name in ("LANG", "LC_ALL", "LC_CTYPE", "Lc_All"):
        assert oscompat.shell_env({name: "C"}) == {name: "C", "CHERE_INVOKING": "1", **SKIP}
    monkeypatch.setattr(oscompat, "_lang", {"bash": ""})                   # a bash whose profile sets none
    assert oscompat.shell_env({"PATH": "/bin"}) == {"PATH": "/bin", "CHERE_INVOKING": "1", **SKIP}


def test_a_wineloadernoexec_of_the_person_s_own_is_kept(monkeypatch):
    monkeypatch.setattr(oscompat, "WINDOWS", True)
    monkeypatch.setattr(oscompat, "_bash", ["bash"])
    monkeypatch.setattr(oscompat, "_lang", {"bash": ""})
    for name in ("WINELOADERNOEXEC", "WineLoaderNoExec"):
        assert oscompat.shell_env({name: "1"}) == {name: "1", "CHERE_INVOKING": "1"}


@pytest.mark.parametrize("result", [OSError("no bash"), subprocess.TimeoutExpired("bash", 10), b"", b"C\n\x1b]0;x",
                                    b"\xff\xfe", b"en_US.UTF-8\n"])
def test_the_profile_s_lang_is_asked_once_and_anything_odd_leaves_it_to_the_profile(monkeypatch, result):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(argv, 0, result, b"")
    monkeypatch.setattr(oscompat, "_lang", {})
    monkeypatch.setattr(oscompat.subprocess, "run", run)
    expected = "en_US.UTF-8" if result == b"en_US.UTF-8\n" else ""
    assert oscompat._profile_lang() == expected and oscompat._profile_lang() == expected
    assert len(calls) == 1 and calls[0][1:] == ["-c", oscompat._LANG]


# What a command can see of its shell: variables (not those that change by themselves), functions, options, aliases
SHELL_STATE = ("declare -p | grep -Ev '^declare [-a-zA-Z]+ (BASH_[A-Z_]+|BASHPID|EPOCH[A-Z]+|RANDOM|SRANDOM|SECONDS|"
               "LINENO|_|PPID|PIPESTATUS|FUNCNAME|BASH_COMMAND)='; declare -F; shopt -p; set +o; alias; umask")
windows_login = pytest.mark.skipif(os.name != "nt", reason="MSYS2's login profile")


def shell_state(env, cwd, command=SHELL_STATE):
    with oscompat.shell_argv(command) as argv:
        done = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    return done.stdout


@windows_login
@needs_bash
def test_a_command_sees_the_same_shell_with_lang_set_ahead(tmp_path):
    if not oscompat._profile_lang():
        pytest.skip("this bash's login profile sets no LANG")
    clean = {k: v for k, v in os.environ.items() if k.upper() not in ("LANG", "LC_ALL", "LC_CTYPE")}
    ahead = oscompat.shell_env(clean)
    assert ahead["LANG"] == oscompat._profile_lang()
    profile_sets_it = {k: v for k, v in ahead.items() if k != "LANG"}
    seen = shell_state(ahead, tmp_path)
    assert b"declare -x LANG=" in seen and b"login_shell" in seen
    assert seen == shell_state(profile_sets_it, tmp_path)


@windows_login
@needs_bash
def test_a_command_misses_only_git_s_interactive_prompt_and_never_sees_what_left_it_out(tmp_path):
    env = {k: v for k, v in oscompat.shell_env().items() if k.upper() != "WINELOADERNOEXEC"}
    left_out = oscompat.shell_env(env)
    assert left_out["WINELOADERNOEXEC"] == "freehand"
    assert shell_state(left_out, tmp_path, 'printf %s "${WINELOADERNOEXEC-unset}"') == b"unset"
    assert shell_state({**env, "WINELOADERNOEXEC": "1"}, tmp_path, 'printf %s "$WINELOADERNOEXEC"') == b"1"

    def names(lines):
        return {line.split()[2].split(b"=")[0] if line.startswith(b"declare ") else line for line in lines}
    ours, full = (set(shell_state(e, tmp_path).splitlines()) for e in (left_out, env))
    if ours == full:
        pytest.skip("this bash's login profile loads no prompt")
    # c: what the loop over ~/bash_completion.d leaves set
    prompt = {b"PS1", b"MSYS2_PS1", b"COMP_WORDBREAKS", b"COMPLETION_PATH", b"GIT_EXEC_PATH", b"c"}
    assert names(ours - full) <= prompt
    gone = names(full - ours) - prompt
    assert gone and all(n.startswith(b"_") for n in gone), sorted(gone)   # git's completion: _git, __git_ps1, ...
    assert b"__git_ps1" in gone


@pytest.mark.skipif(not os.path.isfile(MSYS2_BASH), reason="MSYS2's bash")
def test_msys2_runs_a_command_in_its_folder_not_the_home_folder(tmp_path, monkeypatch):
    # MSYS2's /etc/profile changes to $HOME in a shell started from Windows unless CHERE_INVOKING is set
    from freehand import inputs
    monkeypatch.setenv("FREEHAND_BASH", MSYS2_BASH)
    monkeypatch.delenv("SHLVL", raising=False)
    monkeypatch.setattr(oscompat, "_bash", [])
    code, out = inputs.run_shell("pwd -W", tmp_path)
    assert code == 0 and Path(out.strip().splitlines()[-1]) == tmp_path
    # the model's commands too, under a policy that passes on only what it names
    from fakes import make_session
    from freehand.runtime import agent as runtime
    h = make_session(tmp_path, "http://127.0.0.1:1", shell_environment_policy={"inherit": "core"})
    agent = runtime.Agent(h)
    agent.start()
    shown = agent.tool_bash({"command": "pwd -W"}, 1)
    assert Path(shown.splitlines()[0]) == tmp_path / "work", shown


@pytest.mark.parametrize("name", ["a&mkdir pwned&b.md", "x|y^z<w>.md", "with space & more.md", "(paren)!.md",
                                  "trailing\\", "C:\\"])
def test_a_batch_file_gets_each_word_as_it_was_and_cmd_runs_nothing_else(name, batch_editor, tmp_path):
    # code.cmd runs in cmd.exe, which would take & and | in a file's name as commands of its own
    command = oscompat.program(["code", "--goto", name])
    assert isinstance(command, str)
    subprocess.run(command, cwd=tmp_path, timeout=60, check=True)
    assert json.loads(batch_editor.read_text()) == ["--goto", name]
    assert not (tmp_path / "pwned").exists()


@pytest.mark.parametrize("name", ["100%PATH%.md", "50%.md", 'a"b', "two\nlines"])
def test_a_batch_file_is_not_given_a_word_cmd_would_expand_or_end_early(name, batch_editor):
    with pytest.raises(ValueError, match="batch file"):
        oscompat.program(["code", name])
    assert oscompat.program(["cmd", "100%PATH%.md"])[1:] == ["100%PATH%.md"]     # an .exe parses its own words


@pytest.mark.skipif(os.name == "nt", reason="POSIX command lines")
def test_a_posix_editor_command_is_split_as_the_shell_would():
    assert oscompat.split_command("vim '+normal! G$' -f") == ["vim", "+normal! G$", "-f"]
    assert oscompat.program(["vim", "-f"]) == ["vim", "-f"]


@pytest.mark.skipif(os.name != "nt", reason="Git for Windows' layout")
@pytest.mark.parametrize("bash_in", ["bin", "usr/bin"])
def test_without_an_editor_set_windows_uses_the_nano_git_ships(tmp_path, monkeypatch, bash_in):
    git = tmp_path / "Program Files" / "Git"
    for rel in ("bin/bash.exe", "usr/bin/bash.exe", "usr/bin/nano.exe"):
        (git / rel).parent.mkdir(parents=True, exist_ok=True)
        (git / rel).write_bytes(b"")
    monkeypatch.setattr(oscompat, "find_bash", lambda: str(git / bash_in / "bash.exe"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))                  # no nano of its own on PATH
    nano = str((git / "usr" / "bin" / "nano.exe").resolve())
    assert oscompat.git_tool("nano") == nano and oscompat.default_editor() == nano
    assert oscompat.split_command(nano) == [nano]                       # "Program Files": one word
    (git / "usr" / "bin" / "nano.exe").unlink()
    assert oscompat.default_editor() == "notepad"
