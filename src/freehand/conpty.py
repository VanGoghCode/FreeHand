"""A Windows pseudo console (ConPTY, Windows 10 1809 and later) through ctypes: what os.openpty is to terminals.py
on POSIX. The person's own shell runs in it; nothing here is seen by the model."""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import threading
from ctypes import wintypes
from typing import Any, Callable

from freehand.runtime import oscompat

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

HPCON = wintypes.HANDLE
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_SUSPENDED = 0x00000004
PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
STARTF_USESTDHANDLES = 0x00000100
STILL_ACTIVE = 259
INFINITE = 0xFFFFFFFF
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102


class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", wintypes.LPBYTE),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD)]


def _sig(name: str, restype: Any, *argtypes: Any) -> Callable[..., Any]:
    fn = getattr(_k32, name)
    fn.restype, fn.argtypes = restype, argtypes
    return fn


_CreatePipe = _sig("CreatePipe", wintypes.BOOL, ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
                   wintypes.LPVOID, wintypes.DWORD)
_CreatePseudoConsole = _sig("CreatePseudoConsole", ctypes.c_long, COORD, wintypes.HANDLE, wintypes.HANDLE,
                            wintypes.DWORD, ctypes.POINTER(HPCON))
_ResizePseudoConsole = _sig("ResizePseudoConsole", ctypes.c_long, HPCON, COORD)
_ClosePseudoConsole = _sig("ClosePseudoConsole", None, HPCON)
_InitializeProcThreadAttributeList = _sig("InitializeProcThreadAttributeList", wintypes.BOOL, ctypes.c_void_p,
                                          wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t))
_UpdateProcThreadAttribute = _sig("UpdateProcThreadAttribute", wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                                  ctypes.c_void_p)
_DeleteProcThreadAttributeList = _sig("DeleteProcThreadAttributeList", None, ctypes.c_void_p)
_CreateProcessW = _sig("CreateProcessW", wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID,
                       wintypes.LPVOID, wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
                       ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION))
_ReadFile = _sig("ReadFile", wintypes.BOOL, wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                 ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
_WriteFile = _sig("WriteFile", wintypes.BOOL, wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                  ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
_CloseHandle = _sig("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
_WaitForSingleObject = _sig("WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
_GetExitCodeProcess = _sig("GetExitCodeProcess", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
_TerminateProcess = _sig("TerminateProcess", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
_CreateJobObjectW = _sig("CreateJobObjectW", wintypes.HANDLE, wintypes.LPVOID, wintypes.LPCWSTR)
_AssignProcessToJobObject = _sig("AssignProcessToJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE)
_TerminateJobObject = _sig("TerminateJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
_ResumeThread = _sig("ResumeThread", wintypes.DWORD, wintypes.HANDLE)


def _check(ok: Any) -> None:
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


def default_shell() -> list[str]:
    """$FREEHAND_TERMINAL_SHELL (a program's path, or a command line: "C:\\Program Files\\Git\\bin\\bash.exe" -l), else
    PowerShell 7, else Windows PowerShell, else cmd.exe: the shells a person on Windows types into, whatever the
    model's commands run in."""
    named = os.environ.get("FREEHAND_TERMINAL_SHELL")
    if named and named.strip():
        return oscompat.split_command(named)
    for name in ("pwsh.exe", "powershell.exe"):
        found = shutil.which(name)
        if found:
            return [found, "-NoLogo"]
    return [os.environ.get("COMSPEC") or "cmd.exe"]


def _environment_block(env: dict[str, str]) -> ctypes.Array:
    # Sorted, case-insensitively, as CreateProcess expects of a Unicode environment block.
    text = "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
    # Sized in UTF-16 units: a character beyond the BMP (an emoji in a prompt variable) takes two.
    return ctypes.create_unicode_buffer(text, len(text.encode("utf-16-le")) // 2)


class Process:
    """The shell in the pseudo console, with the parts of subprocess.Popen that terminals.py uses."""

    def __init__(self, handle: int, pid: int, job: int | None) -> None:
        self._handle, self.pid, self._job = handle, pid, job
        self.returncode: int | None = None
        self._lock = threading.Lock()
        # Threads in wait() on the handle: close() leaves it to the last of them, since a handle closed during a
        # wait, and then reused, would have that wait on something else.
        self._waiting = 0
        self._closing = False

    def poll(self) -> int | None:
        with self._lock:
            if self.returncode is None and self._handle:
                code = wintypes.DWORD()
                if _GetExitCodeProcess(self._handle, ctypes.byref(code)) and code.value != STILL_ACTIVE:
                    self.returncode = code.value
                elif _WaitForSingleObject(self._handle, 0) == WAIT_OBJECT_0:
                    _GetExitCodeProcess(self._handle, ctypes.byref(code))
                    self.returncode = code.value
            return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        ms = INFINITE if timeout is None else max(0, int(timeout * 1000))
        if self.poll() is None:
            with self._lock:
                handle = self._handle
                self._waiting += 1
            try:
                if handle and _WaitForSingleObject(handle, ms) == WAIT_TIMEOUT:
                    raise subprocess.TimeoutExpired("terminal", timeout or 0)
            finally:
                with self._lock:
                    self._waiting -= 1
                    last = self._closing and not self._waiting
                if last:
                    self._close_handles()
        code = self.poll()
        return 0 if code is None else code

    def kill(self) -> None:
        """Everything started in the terminal, as killpg would."""
        if self._job and _TerminateJobObject(self._job, 1):
            return
        _TerminateProcess(self._handle, 1)

    def close(self) -> None:
        with self._lock:
            self._closing = True
            if self._waiting:
                return
        self._close_handles()

    def _close_handles(self) -> None:
        with self._lock:
            if self.returncode is None and self._handle:      # poll() reads the code from the handle
                code = wintypes.DWORD()
                if _GetExitCodeProcess(self._handle, ctypes.byref(code)) and code.value != STILL_ACTIVE:
                    self.returncode = code.value
            for h in (self._handle, self._job):
                if h:
                    _CloseHandle(h)
            self._handle = self._job = 0


class PseudoConsole:
    """*argv* running in a pseudo console of *rows* x *cols*. read() and write() take bytes of VT text."""

    def __init__(self, argv: list[str], cwd: str, env: dict[str, str], rows: int, cols: int) -> None:
        in_read, in_write, out_read, out_write = (wintypes.HANDLE() for _ in range(4))
        _check(_CreatePipe(ctypes.byref(in_read), ctypes.byref(in_write), None, 0))
        _check(_CreatePipe(ctypes.byref(out_read), ctypes.byref(out_write), None, 0))
        self._in, self._out = in_write, out_read
        self._hpc = HPCON()
        hr = _CreatePseudoConsole(COORD(cols, rows), in_read, out_write, 0, ctypes.byref(self._hpc))
        # The pseudo console holds its own duplicates of these two ends.
        _CloseHandle(in_read)
        _CloseHandle(out_write)
        if hr != 0:
            _CloseHandle(in_write)
            _CloseHandle(out_read)
            raise OSError(f"CreatePseudoConsole failed (HRESULT {hr & 0xFFFFFFFF:#x}); Windows 10 1809 or later "
                          "is needed")
        self._closed = False
        self._close_lock = threading.Lock()
        try:
            self.process = self._spawn(argv, cwd, env)
        except BaseException:
            self.close()
            _CloseHandle(self._out)                   # release() would, but there is no process to release
            raise

    def _spawn(self, argv: list[str], cwd: str, env: dict[str, str]) -> Process:
        size = ctypes.c_size_t()
        _InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attrs = ctypes.create_string_buffer(size.value)
        _check(_InitializeProcThreadAttributeList(attrs, 1, 0, ctypes.byref(size)))
        try:
            _check(_UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE, self._hpc,
                                              ctypes.sizeof(HPCON), None, None))
            si = STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
            # No standard handles of this process's own (the web server's pipes or log): the shell gets the
            # pseudo console's.
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            si.lpAttributeList = ctypes.cast(attrs, ctypes.c_void_p)
            pi = PROCESS_INFORMATION()
            cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            block = _environment_block(env)
            # A child inherits "ignore Ctrl-C", which a process started in a new process group (the daemon) has;
            # the shell would then never see the Ctrl-C typed in it. This process has no console of its own to
            # take a Ctrl-C from, or it is a terminal's, where Ctrl-C is meant to stop it.
            _k32.SetConsoleCtrlHandler(None, False)
            # Suspended until it is in the job, so that nothing it starts at once is outside it.
            _check(_CreateProcessW(None, cmdline, None, None, False,
                                   EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED,
                                   block, cwd, ctypes.byref(si), ctypes.byref(pi)))
        finally:
            _DeleteProcThreadAttributeList(attrs)
        job = _CreateJobObjectW(None, None)
        if job and not _AssignProcessToJobObject(job, pi.hProcess):
            _CloseHandle(job)
            job = None
        resumed = _ResumeThread(pi.hThread) != 0xFFFFFFFF
        error = ctypes.get_last_error()
        _CloseHandle(pi.hThread)
        if not resumed:
            _TerminateProcess(pi.hProcess, 1)
            for h in (pi.hProcess, job):
                if h:
                    _CloseHandle(h)
            raise ctypes.WinError(error)
        return Process(pi.hProcess, pi.dwProcessId, job)

    def read(self, size: int = 16384) -> bytes:
        """What the console wrote, waiting for it; b"" once it has closed."""
        buf = ctypes.create_string_buffer(size)
        n = wintypes.DWORD()
        if not _ReadFile(self._out, buf, size, ctypes.byref(n), None):
            return b""                                        # ERROR_BROKEN_PIPE: the console has closed
        return buf.raw[:n.value]

    def write(self, data: bytes) -> int:
        n = wintypes.DWORD()
        if not _WriteFile(self._in, data, len(data), ctypes.byref(n), None):
            raise OSError("the terminal has closed")
        return n.value

    def resize(self, rows: int, cols: int) -> None:
        with self._close_lock:
            if not self._closed:
                _ResizePseudoConsole(self._hpc, COORD(cols, rows))

    def close(self) -> None:
        """Close the console, which ends what still runs in it and the pipe read() waits on. A reader has to keep
        reading meanwhile: ClosePseudoConsole waits until the last of the output is taken."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        _ClosePseudoConsole(self._hpc)
        _CloseHandle(self._in)

    def release(self) -> None:
        """Once read() has returned b"": the read end, which nothing uses after that."""
        _CloseHandle(self._out)
        self.process.close()


def spawn(cwd: str, rows: int = 30, cols: int = 100) -> PseudoConsole:
    env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
    return PseudoConsole(default_shell(), cwd, env, rows, cols)

