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
