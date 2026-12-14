"""What differs between POSIX and native Windows: finding bash, process groups, killing a command's process tree, and
advisory file locks.

Standard library only, Python 3.9+, like the rest of the runtime. On POSIX every function does what the callers did
inline before (start_new_session, os.killpg, fcntl.flock), so behaviour there is unchanged.

On Windows the model's commands still run in bash: Git for Windows' bash (or MSYS2's), never the WSL launcher in
System32, which would run them in another operating system. A command's process tree is held in a Job Object, which
does what a POSIX process group does here: everything the command started can be killed at once, and a job it left
running in the background outlives the command unless it is killed.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import weakref
from pathlib import Path
from typing import IO, Any, Iterator, Union

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

WINDOWS = os.name == "nt"

CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_SUSPENDED = 0x00000004


# ---- bash ---------------------------------------------------------------------------------------------------------- #
def _not_wsl(path: str) -> bool:
    """System32\\bash.exe and the WindowsApps aliases start WSL: a Linux shell that sees this machine as /mnt/c."""
    low = os.path.normcase(os.path.abspath(path))
    windir = os.path.normcase(os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows")
    return not low.startswith(windir + os.sep) and "\\windowsapps\\" not in low


def _windows_bash_candidates() -> Iterator[str]:
    named = os.environ.get("FREEHAND_BASH")
    if named:
        yield named
    git = shutil.which("git")
    if git:
        # ...\Git\cmd\git.exe, ...\Git\bin\git.exe or ...\Git\<mingw64|clangarm64>\bin\git.exe
        p = Path(git).resolve().parent
        for root in (p.parent, p.parent.parent):
            yield str(root / "bin" / "bash.exe")
            yield str(root / "usr" / "bin" / "bash.exe")
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles(x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs")):
        if base:
            yield os.path.join(base, "Git", "bin", "bash.exe")
    for root in (r"C:\msys64", r"C:\msys2"):
        yield os.path.join(root, "usr", "bin", "bash.exe")
    for name in ("bash", "sh"):
        found = shutil.which(name)
        if found:
            yield found


_bash: list[str | None] = []


def find_bash() -> str | None:
    """The bash that runs commands, or None when there is none. On Windows: $FREEHAND_BASH, else Git for Windows'
    bash, else MSYS2's, else a bash on PATH that is not the WSL launcher."""
    if not WINDOWS:
        return shutil.which("bash") or shutil.which("sh")
    if not _bash:
        _bash.append(next((c for c in _windows_bash_candidates() if os.path.isfile(c) and _not_wsl(c)), None))
    return _bash[0]


def bash() -> str:
    """find_bash(), or a plain "bash" for the error the operating system gives when there is none."""
    return find_bash() or "bash"


# Read the command from a file rather than the command line: Git Bash's runtime parses a Windows command line itself
# and folds a doubled backslash into one (printf '\\n', a regex, a UNC path would change), and a command line is
# limited to 32,767 characters, which a heredoc that writes a file passes easily. `set --` first, so that the command
# sees no positional parameters, as it would under `bash -c COMMAND`. Before it, the variable shell_env sets for the
# login profile alone is taken away again (see _SKIP_PROMPT).
_EVAL = '[ "$WINELOADERNOEXEC" != freehand ] || unset WINELOADERNOEXEC; eval "set --; $(< "$1")"'


@contextlib.contextmanager
def shell_argv(command: str, login: bool = True) -> Iterator[list[str]]:
    """argv that runs *command* in bash, as `bash -lc COMMAND` (or `-c` with login False). On Windows the command
    goes through a temporary file, removed when the block ends."""
    flag = "-lc" if login else "-c"
    if not WINDOWS:
        yield [bash(), flag, command]
        return
    fd, path = tempfile.mkstemp(prefix="freehand-", suffix=".sh")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(command.encode("utf-8"))
        yield [bash(), flag, _EVAL, "bash", path.replace("\\", "/")]
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


def shell_env(env: Union[dict, None] = None) -> Union[dict, None]:
    """The environment for shell_argv's bash (*env*, else this process's). On Windows with CHERE_INVOKING set: without
    it MSYS2's login profile changes to the home folder (Git for Windows' does not), so a command would not run in
    the folder it was started in. The profile unsets it again. And with LANG set when no locale variable is, to the
    value the profile would give it (see _LANG), and with Git's interactive prompt left out (see _SKIP_PROMPT)."""
    if not WINDOWS:
        return env
    env = {**(os.environ if env is None else env), "CHERE_INVOKING": "1"}
    if not any(v for k, v in env.items() if k.upper() in ("LANG", "LC_ALL", "LC_CTYPE")):
        lang = _profile_lang()
        if lang:
            env["LANG"] = lang
    if not any(k.upper() == _SKIP_PROMPT[0] for k in env):
        env[_SKIP_PROMPT[0]] = _SKIP_PROMPT[1]
    return env


# Git for Windows' login profile (/etc/profile.d/git-prompt.sh) loads git's completion, its prompt and the scripts in
# ~/bash_completion.d into every login shell, for typing at a prompt that a command never shows: about 170 ms of every
# command here. It leaves them out when WINELOADERNOEXEC is set (meant for Wine; nothing else here reads it), so
# shell_env sets it, with a value of its own, and _EVAL takes it away before the command: the command runs in a login
# shell without git's completion functions and variables, and with a PS1 that has no git branch in it.
_SKIP_PROMPT = ("WINELOADERNOEXEC", "freehand")


# MSYS2's login profile (and Git for Windows', from it) runs /etc/profile.d/lang.sh, which sets LANG to what
# `locale -uU` prints when no locale variable is set: a program started for that alone, about 50 ms of every command
# here. `locale -uU` reads the Windows user's setting, not the environment, so it is asked once; set ahead to that
# value, LANG is left as it is by the profile, and a command sees the same shell either way.
_LANG = 'case "$(< /etc/profile.d/lang.sh)" in *"locale -uU"*) exec /usr/bin/locale -uU;; esac'
_lang: dict[str, str] = {}


def _profile_lang() -> str:
    """The LANG this bash's login profile sets when no locale variable is set, or "" when it sets none or that could
    not be told (then the profile is left to set it, as before)."""
    b = bash()
    if b not in _lang:
        try:
            out = subprocess.run([b, "-c", _LANG], capture_output=True, stdin=subprocess.DEVNULL, timeout=10,
                                 creationflags=CREATE_NO_WINDOW).stdout.decode("ascii").rstrip("\n")
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
            out = ""
        _lang[b] = out if out and all(c.isalnum() or c in "_.@-" for c in out) else ""
    return _lang[b]


# ---- process groups ------------------------------------------------------------------------------------------------ #
def group_kwargs(console: bool = False) -> dict[str, Any]:
    """Popen arguments that start a process in a group of its own, out of reach of the terminal's Ctrl-C. On Windows
    with no console window of its own unless *console*, so that the desktop app does not flash one per command."""
    if not WINDOWS:
        return {"start_new_session": True}
    return {"creationflags": CREATE_NEW_PROCESS_GROUP | (0 if console else CREATE_NO_WINDOW)}


def detached_kwargs() -> dict[str, Any]:
    """Popen arguments for a process that is to outlive this one (a daemon)."""
    if not WINDOWS:
        return {"start_new_session": True}
    return {"creationflags": CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB}


def popen(argv: Any, **kwargs: Any) -> subprocess.Popen:
    """subprocess.Popen in a process group of its own (group_kwargs, unless the caller set creationflags or
    start_new_session), whose whole tree kill_tree() can kill."""
    if WINDOWS:
        # Suspended until it is in its job: Git's bin\bash.exe is a launcher, and the bash it starts at once would
        # otherwise often be outside the job, out of kill_tree's reach.
        kwargs["creationflags"] = kwargs.get("creationflags", group_kwargs()["creationflags"]) | CREATE_SUSPENDED
        try:
            proc = subprocess.Popen(argv, **kwargs)
        except OSError as e:
            if kwargs["creationflags"] & CREATE_BREAKAWAY_FROM_JOB:
                # This process's own job does not allow breakaway: start the child in it instead.
                kwargs["creationflags"] &= ~CREATE_BREAKAWAY_FROM_JOB
                proc = subprocess.Popen(argv, **kwargs)
            else:
                raise e
        try:
            _hold_in_job(proc)
        finally:
            _resume(proc)
        return proc
    kwargs.setdefault("start_new_session", True)
    return subprocess.Popen(argv, **kwargs)


if WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.LockFileEx.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID)
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
    _ntdll.NtResumeProcess.restype = ctypes.c_long
    _k32.UnlockFileEx.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID)

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p), ("Offset", wintypes.DWORD),
                    ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


_jobs: dict[int, int] = {}
_POPEN = subprocess.Popen          # taken now: what kills a tree must not go through a Popen replaced later


def _hold_in_job(proc: subprocess.Popen) -> None:
    """Put *proc* in a Job Object of its own, so that what it starts can be killed with it. The job does not kill on
    close: a background job the command left running keeps running when this process exits, as it would on POSIX."""
    job = _k32.CreateJobObjectW(None, None)
    if not job:
        return
    if not _k32.AssignProcessToJobObject(job, int(proc._handle)):  # type: ignore[attr-defined]
        _k32.CloseHandle(job)
        return
    _jobs[proc.pid] = job
    weakref.finalize(proc, _release_job, proc.pid, job)


def _resume(proc: subprocess.Popen) -> None:
    """Let a process started suspended run (Popen keeps no handle to its thread, so the process is resumed). One
    that cannot be resumed would wait forever: it is killed, and the error raised."""
    status = _ntdll.NtResumeProcess(int(proc._handle))  # type: ignore[attr-defined]
    if status != 0:
        with contextlib.suppress(OSError):
            proc.kill()
        raise OSError(f"could not start {proc.args!r}: NtResumeProcess failed ({status & 0xFFFFFFFF:#x})")


def _release_job(pid: int, job: int) -> None:
    if _jobs.get(pid) == job:
        del _jobs[pid]
    _k32.CloseHandle(job)


def wait(proc: Any, timeout: Union[float, None] = None) -> int:
    """proc.wait(timeout), which Ctrl-C interrupts. Windows' wait for a process does not wake for a Ctrl-C, which
    would then wait for the command to end: wait a tenth of a second at a time, so it is seen between."""
    if not WINDOWS:
        return proc.wait(timeout)
    import time
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        step = 0.1 if deadline is None else min(0.1, deadline - time.monotonic())
        if step <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        try:
            return proc.wait(step)
        except subprocess.TimeoutExpired:
            pass


def kill_tree(proc: Any) -> None:
    """Kill *proc* and everything it started (SIGKILL to its process group on POSIX). Quiet when it has gone."""
    if not WINDOWS:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        return
    job = _jobs.get(proc.pid)
    if job and _k32.TerminateJobObject(job, 1):
        return
    if getattr(proc, "returncode", None) is None:
        # The tree as Windows records it: a venv's python.exe, for one, is a launcher with the real one under it.
        with contextlib.suppress(OSError):
            _POPEN(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW).wait(10)
        with contextlib.suppress(OSError):
            proc.kill()


def stop_tree(proc: Any, grace_s: float = 2.0) -> None:
    """Ask *proc*'s group to stop (SIGTERM), then kill it if it is still there after *grace_s*; wait for it. Windows
    has no signal a console program can be asked to stop with from outside its console, so there it is killed."""
    if WINDOWS:
        kill_tree(proc)
        proc.wait()
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(grace_s)
    except (OSError, subprocess.TimeoutExpired):
        kill_tree(proc)
    proc.wait()


def signal_group(proc: Any, sig: int) -> None:
    """os.killpg on POSIX; on Windows only the signals that mean "go away" exist, and they kill the tree."""
    if WINDOWS:
        kill_tree(proc)
    else:
        os.killpg(proc.pid, sig)


# ---- advisory file locks ------------------------------------------------------------------------------------------- #
# Windows locks are mandatory: a locked range cannot be read or written by anyone else. The range locked here starts
# far past the end of any real file, so that the lock excludes other lockers only, as flock does.
_LOCK_OFFSET_HIGH = 0x7FFFFFFF
LOCKFILE_FAIL_IMMEDIATELY = 0x1
LOCKFILE_EXCLUSIVE_LOCK = 0x2
ERROR_LOCK_VIOLATION = 33
ERROR_IO_PENDING = 997

FileLike = Union[int, IO[Any]]


def _fd(f: FileLike) -> int:
    return f if isinstance(f, int) else f.fileno()


def lock(f: FileLike, exclusive: bool = True, blocking: bool = True) -> None:
    """flock(LOCK_EX or LOCK_SH, with LOCK_NB unless *blocking*). Raises BlockingIOError when another holds it and
    *blocking* is False. Does nothing on a system with neither flock nor LockFileEx."""
    if fcntl is not None:
        fcntl.flock(f, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if blocking else fcntl.LOCK_NB))
        return
    if not WINDOWS:
        return
    import msvcrt
    handle = msvcrt.get_osfhandle(_fd(f))
    ov = _OVERLAPPED(OffsetHigh=_LOCK_OFFSET_HIGH)
    flags = (LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0) | (0 if blocking else LOCKFILE_FAIL_IMMEDIATELY)
    if not _k32.LockFileEx(handle, flags, 0, 1, 0, ctypes.byref(ov)):
        err = ctypes.get_last_error()
        if err in (ERROR_LOCK_VIOLATION, ERROR_IO_PENDING):
            raise BlockingIOError(err, "the file is locked by another process")
        raise ctypes.WinError(err)


def unlock(f: FileLike) -> None:
    if fcntl is not None:
        fcntl.flock(f, fcntl.LOCK_UN)
        return
    if not WINDOWS:
        return
    import msvcrt
    ov = _OVERLAPPED(OffsetHigh=_LOCK_OFFSET_HIGH)
    _k32.UnlockFileEx(msvcrt.get_osfhandle(_fd(f)), 0, 1, 0, ctypes.byref(ov))


def can_lock() -> bool:
    return fcntl is not None or WINDOWS


def session_lock_path(session_dir: Path, home: Path) -> Path:
    """The file whose lock says a turn is running in *session_dir*. In the session's .state on POSIX. On Windows a
    folder cannot be moved while a file in it is open, and trashing a session moves it while holding this lock, so
    there it lives under Freehand's home instead, named after the session's path."""
    if not WINDOWS:
        return session_dir / ".state" / "session.lock"
    key = os.path.normcase(os.path.realpath(str(session_dir)))
    return home / "locks" / f"session-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]}.lock"


def replace(src: Union[str, Path], dst: Union[str, Path]) -> None:
    """os.replace, retried for a moment on Windows, where it fails while another process has *dst* open (a reader
    of the transcript, the settings, ...), which on POSIX does not stand in the way."""
    if not WINDOWS:
        os.replace(src, dst)
        return
    import time
    delay = 0.005
    for _ in range(12):                           # about 1.5 s in all
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(delay)
            delay = min(delay * 2, 0.25)
    os.replace(src, dst)


def move_dir(src: Union[str, Path], dst: Union[str, Path]) -> None:
    """Move a folder to *dst*, which does not exist, on the same drive. shutil.move on POSIX. On Windows a folder
    with a file open in it cannot be renamed, and shutil.move would then copy it and delete what it could, leaving
    it in both places: there it is renamed or not moved at all (PermissionError), retried for a moment first."""
    if not WINDOWS:
        shutil.move(str(src), str(dst))
        return
    replace(src, dst)


def abort_socket(sock: Any) -> None:
    """Wake a thread blocked reading *sock*. shutdown() does it on POSIX. On Windows it does not wake a recv() in
    progress, and close() is put off while http.client's file object still refers to the socket, so there the
    handle is closed at once: the reader gets an error straight away."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    if WINDOWS:
        real_close = getattr(sock, "_real_close", None)
        with contextlib.suppress(OSError, TypeError):
            if real_close is not None:
                real_close()
            else:
                sock.close()


def split_command(raw: str) -> list:
    """A command line the person set, such as $EDITOR, as its words. On Windows a backslash separates folders and
    does not escape: C:\\Tools\\vim.exe -f, "C:\\Program Files\\Notepad++\\notepad++.exe" -multiInst."""
    import shlex
    if not WINDOWS:
        return shlex.split(raw)
    whole = raw.strip().strip('"')
    if os.path.isfile(whole):                                  # a program's path, spaces and all
        return [whole]
    return [w[1:-1] if len(w) > 1 and w[0] == w[-1] == '"' else w for w in shlex.split(raw, posix=False)]


def git_tool(name: str) -> Union[str, None]:
    """A program Git for Windows ships beside its bash, such as nano, in a usr\\bin it keeps off PATH."""
    found = find_bash()
    if not found:
        return None
    here = Path(found).resolve()
    for root in (here.parent.parent, here.parent.parent.parent):       # Git\bin\bash.exe, Git\usr\bin\bash.exe
        tool = root / "usr" / "bin" / f"{name}.exe"
        if tool.is_file():
            return str(tool)
    return None


def default_editor() -> str:
    """The editor when $VISUAL and $EDITOR are not set: nano, else vi. On Windows Git's nano, which works in the
    console the session runs in (Notepad's window may return before it is closed), else Notepad."""
    if shutil.which("nano"):
        return "nano"
    if WINDOWS:
        return git_tool("nano") or "notepad"
    return "vi"


def program(argv: list) -> Union[list, str]:
    """*argv* ready to start: on Windows a program on PATH found with its extension (code is code.cmd), which
    CreateProcess does not look for.

    A .cmd or .bat file is run by cmd.exe, which takes &, |, < and > outside double quotes in an argument (a file
    named notes&calc&.md) as commands of its own. So for one this returns the command line, every word quoted, and
    raises ValueError for a word that quoting does not keep from cmd.exe: % (it expands %NAME% before it reads
    quotes, so the value could end one), " and line breaks."""
    if not (WINDOWS and argv):
        return argv
    words = [shutil.which(argv[0]) or argv[0], *argv[1:]]
    if os.path.splitext(words[0])[1].lower() not in (".cmd", ".bat"):
        return words
    for word in words:
        bad = sorted(set(word) & set('%"\r\n\0'))
        if bad:
            raise ValueError(f"{os.path.basename(words[0])} is a batch file, which would misread the {bad[0]!r} "
                             f"in {word!r}")
    # A backslash before the closing quote would escape it for the program's own parsing of its command line.
    return " ".join('"' + w + "\\" * (len(w) - len(w.rstrip("\\"))) + '"' for w in words)


def native_path(path: str) -> str:
    """A path as bash on Windows writes it (/c/Users/..., /tmp/...) as Windows names it (C:/Users/..., the user's
    temp folder). Anything else, and everything on POSIX, is returned as it is."""
    if not WINDOWS or not path.startswith("/") or path.startswith("//"):
        return path
    import re
    m = re.match(r"^/([a-zA-Z])(/.*)?$", path)
    if m:
        return f"{m.group(1).upper()}:{m.group(2) or '/'}"
    if path == "/tmp" or path.startswith("/tmp/"):
        return tempfile.gettempdir().replace("\\", "/") + path[len("/tmp"):]
    return path


# ---- private files ------------------------------------------------------------------------------------------------- #
def owned_by_me(st: os.stat_result) -> bool:
    """Whether a file is this user's own, where that can be told from its mode bits (not on Windows, whose ACLs
    the mode does not describe)."""
    return hasattr(os, "getuid") and st.st_uid == os.getuid()


def utf8_stdio() -> None:
    """Print UTF-8 on Windows, whose console and pipes otherwise use a code page that cannot encode most of what a
    model writes (and print() would raise UnicodeEncodeError on it)."""
    if not WINDOWS:
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None and (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8":
            with contextlib.suppress(Exception):
                reconfigure(encoding="utf-8", errors="replace")
