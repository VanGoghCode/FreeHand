"""The integrated terminal on Windows: the person's shell in a pseudo console (ConPTY)."""
import os
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="ConPTY is Windows' pseudo console")


def wait_for(term, text, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = term.read()
        if text in state["output"]:
            return state
        time.sleep(0.1)
    raise AssertionError(f"{text!r} not in {term.read()['output'][-2000:]!r}")


@pytest.fixture
def shell(monkeypatch):
    # cmd.exe is on every Windows and starts fast; the default is PowerShell.
    monkeypatch.setenv("FREEHAND_TERMINAL_SHELL", os.environ.get("COMSPEC") or "cmd.exe")


def test_terminal_runs_input_and_reports_its_exit(tmp_path, shell):
    from freehand.terminals import Terminal
    term = Terminal(tmp_path, "owner")
    try:
        term.resize(40, 120)
        term.write("echo conpty-%OS%\r")
        wait_for(term, "conpty-Windows_NT")
        term.write("cd\r")
        wait_for(term, str(tmp_path))
        assert term.read()["exit"] is None
        term.write("exit 3\r")
        deadline = time.monotonic() + 20
        while term.read()["exit"] is None and time.monotonic() < deadline:
            time.sleep(0.1)
        assert term.read()["exit"] == 3
        with pytest.raises(ValueError):
            term.write("echo too late\r")
    finally:
        term.close()


def test_closing_a_terminal_ends_what_runs_in_it(tmp_path, shell):
    from freehand.terminals import Terminal
    term = Terminal(tmp_path, "owner")
    term.write("ping -n 60 127.0.0.1\r")
    wait_for(term, "127.0.0.1")
    term.close()
    assert term.read()["exit"] is not None


def test_default_shell_is_one_a_person_types_into(monkeypatch):
    from freehand import conpty
    monkeypatch.delenv("FREEHAND_TERMINAL_SHELL", raising=False)
    assert Path(conpty.default_shell()[0]).name.lower() in ("pwsh.exe", "powershell.exe", "cmd.exe")


def test_ctrl_c_reaches_the_shell_of_a_process_that_ignores_it(tmp_path, shell):
    # The daemon starts in a new process group, so it ignores Ctrl-C, and a child would inherit that.
    import ctypes
    from freehand.terminals import Terminal
    k32 = ctypes.WinDLL("kernel32")
    k32.SetConsoleCtrlHandler(None, True)
    try:
        term = Terminal(tmp_path, "owner")
    finally:
        k32.SetConsoleCtrlHandler(None, False)
    try:
        wait_for(term, str(tmp_path))                                   # cmd's prompt
        term.write("ping -n 60 127.0.0.1 && echo never-%OS%\r")
        wait_for(term, "Reply from")
        started = time.monotonic()
        term.write("\x03")
        prompts = term.read()["output"].count(str(tmp_path) + ">")
        deadline = time.monotonic() + 15
        while term.read()["output"].count(str(tmp_path) + ">") == prompts and time.monotonic() < deadline:
            time.sleep(0.1)
        assert time.monotonic() - started < 15                          # not the minute the ping takes
        term.write("echo after-%OS%\r")
        assert "never-Windows_NT" not in wait_for(term, "after-Windows_NT")["output"]
    finally:
        term.close()


def drained(console):
    """A reader for *console*'s output: ClosePseudoConsole waits until the last of it is taken."""
    import threading
    reader = threading.Thread(target=lambda: [None for _ in iter(console.read, b"")], daemon=True)
    reader.start()
    return reader


def test_an_environment_with_a_character_beyond_the_bmp_starts_a_terminal(tmp_path, shell, monkeypatch):
    from freehand.terminals import Terminal
    monkeypatch.setenv("FREEHAND_TEST_ICON", "\U0001F680 ok")             # two UTF-16 units: the block is longer
    term = Terminal(tmp_path, "owner")
    try:
        term.write("echo started-%FREEHAND_TEST_ICON:~-2%\r")
        wait_for(term, "started-ok")
    finally:
        term.close()


def test_the_terminal_shell_setting_may_carry_arguments(tmp_path, monkeypatch):
    from freehand import conpty
    from freehand.terminals import Terminal
    spaced = tmp_path / "Program Files" / "shell.exe"
    spaced.parent.mkdir()
    spaced.write_bytes(b"")
    monkeypatch.setenv("FREEHAND_TERMINAL_SHELL", str(spaced))                    # a path with spaces, unquoted
    assert conpty.default_shell() == [str(spaced)]
    comspec = os.environ.get("COMSPEC") or "cmd.exe"
    monkeypatch.setenv("FREEHAND_TERMINAL_SHELL", f'"{comspec}" /k echo shell-with-arguments')
    term = Terminal(tmp_path, "owner")
    try:
        wait_for(term, "shell-with-arguments")
    finally:
        term.close()


def test_a_shell_that_cannot_start_leaves_no_handle_open(tmp_path):
    import ctypes
    from ctypes import wintypes
    from freehand import conpty

    def handles():
        n = wintypes.DWORD()
        ctypes.windll.kernel32.GetProcessHandleCount(ctypes.c_void_p(-1), ctypes.byref(n))
        return n.value

    def fail(times):
        for _ in range(times):
            with pytest.raises(OSError):
                conpty.PseudoConsole([str(tmp_path / "no-such-shell.exe")], str(tmp_path), dict(os.environ), 24, 80)

    fail(3)                                                                         # what loading takes once
    before = handles()
    fail(30)
    assert handles() - before < 10


def test_the_shell_does_not_run_before_it_is_in_the_terminals_job(tmp_path, monkeypatch):
    import sys
    from freehand import conpty
    marker, seen = tmp_path / "ran", []
    real = conpty._AssignProcessToJobObject

    def assign(job, process):
        time.sleep(1)
        seen.append(marker.exists())
        return real(job, process)

    monkeypatch.setattr(conpty, "_AssignProcessToJobObject", assign)
    console = conpty.PseudoConsole([sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"], str(tmp_path),
                                   dict(os.environ), 24, 80)
    reader = drained(console)
    try:
        assert console.process.wait(30) == 0 and marker.exists()
        assert seen == [False]
    finally:
        console.close()
        reader.join(10)
        console.release()


def test_the_process_handle_stays_open_until_a_wait_on_it_returns(tmp_path, monkeypatch):
    import threading
    from freehand import conpty
    closed = []
    real = conpty._CloseHandle
    monkeypatch.setattr(conpty, "_CloseHandle", lambda h: closed.append(getattr(h, "value", h) or 0) or real(h))
    comspec = os.environ.get("COMSPEC") or "cmd.exe"
    console = conpty.PseudoConsole([comspec, "/c", "ping -n 30 127.0.0.1 >NUL"], str(tmp_path), dict(os.environ),
                                   24, 80)
    reader = drained(console)
    proc = console.process
    handle = int(proc._handle)
    waiter = threading.Thread(target=proc.wait, daemon=True)
    waiter.start()
    time.sleep(0.3)
    try:
        proc.close()                                  # what release() does while _close_when_done waits
        assert handle not in closed
        proc.kill()                                   # the job and the process are still there to end
        waiter.join(10)
        assert not waiter.is_alive() and handle in closed and proc.poll() == 1
    finally:
        console.close()
        reader.join(10)
