"""User-operated PTYs. They do not send commands or output to the agent."""
from __future__ import annotations

import codecs
import contextlib
import os
import select
import signal
import struct
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

KEPT = 1_000_000                     # characters of a terminal's output kept for a page that opens it


class Scrollback:
    """A terminal's latest KEPT characters, and how many came before them. Kept as the pieces they came in: one
    string, added to and cut at the front, was copied whole for every piece, twice (1 ms per 16 KB once full)."""

    def __init__(self) -> None:
        self.pieces: deque[str] = deque()
        self.length = 0                  # characters in the pieces
        self.offset = 0                  # characters dropped before them

    def add(self, text: str) -> None:
        if not text:
            return
        self.pieces.append(text)
        self.length += len(text)
        while self.length > KEPT:
            extra, first = self.length - KEPT, self.pieces[0]
            if len(first) <= extra:
                self.pieces.popleft()
                cut = len(first)
            else:
                self.pieces[0], cut = first[extra:], extra
            self.length -= cut
            self.offset += cut

    @property
    def cursor(self) -> int:
        return self.offset + self.length

    def since(self, after: int) -> str:
        """What came after position *after* (all that is kept when it was dropped)."""
        want = self.cursor - max(after, self.offset)
        if want <= 0:
            return ""
        tail: list[str] = []
        for piece in reversed(self.pieces):
            tail.append(piece)
            want -= len(piece)
            if want <= 0:
                break
        text = "".join(reversed(tail))
        return text[-want:] if want < 0 else text


class Terminal:
    def __init__(self, cwd: Path, owner: str) -> None:
        self.console: Any = None
        if os.name == "nt":
            self._start_windows(cwd, owner)
            return
        if os.name != "posix":
            raise ValueError("Integrated terminals require macOS, Linux or Windows.")
        import fcntl
        import termios
        self.id, self.owner, self.cwd, self.name = uuid.uuid4().hex, owner, str(cwd), ""
        self.lock = threading.Lock()
        self.scrollback = Scrollback()
        self.started = time.time()
        self.fd, slave = os.openpty()
        try:
            os.set_blocking(self.fd, False)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
            shell = os.environ.get("SHELL") or "/bin/bash"
            env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
            command = ([sys.executable, "__terminal__", shell] if getattr(sys, "frozen", False)
                       else [sys.executable, "-m", "freehand.terminal_child", shell])
            self.process = subprocess.Popen(command, cwd=cwd, stdin=slave, stdout=slave, stderr=slave,
                                            start_new_session=True, env=env)
        except BaseException:
            os.close(self.fd)
            raise
        finally:
            os.close(slave)
        threading.Thread(target=self._read, daemon=True, name="freehand-terminal").start()

    def _start_windows(self, cwd: Path, owner: str) -> None:
        from freehand import conpty
        self.id, self.owner, self.cwd, self.name = uuid.uuid4().hex, owner, str(cwd), ""
        self.lock = threading.Lock()
        self.scrollback = Scrollback()
        self.started = time.time()
        try:
            self.console = conpty.spawn(str(cwd))
        except OSError as e:
            raise ValueError(f"Could not start a terminal: {e}") from None
        self.process = self.console.process
        threading.Thread(target=self._read_windows, daemon=True, name="freehand-terminal").start()
        # The console's output stays open after its shell exits, until the console is closed.
        threading.Thread(target=self._close_when_done, daemon=True, name="freehand-terminal-exit").start()

    def _append(self, decoder: Any, data: bytes) -> None:
        with self.lock:
            self.scrollback.add(decoder.decode(data))

    def _read_windows(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while data := self.console.read():
                self._append(decoder, data)
        finally:
            self.console.close()
            self.process.wait()
            self.console.release()

    def _close_when_done(self) -> None:
        self.process.wait()
        self.console.close()

    def _read(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                select.select([self.fd], [], [])
                try:
                    data = os.read(self.fd, 16384)
                except BlockingIOError:
                    continue
                if not data:
                    break
                self._append(decoder, data)
        except OSError:
            pass
        finally:
            self.process.wait()
            os.close(self.fd)

    def read(self, after: int = 0) -> dict[str, Any]:
        with self.lock:
            return {"id": self.id, "cwd": self.cwd, "owner": self.owner, "started": self.started, "name": self.name,
                    "output": self.scrollback.since(after), "reset": after < self.scrollback.offset,
                    "cursor": self.scrollback.cursor, "exit": self.process.poll()}

    def write(self, text: str) -> None:
        if self.process.poll() is not None:
            raise ValueError("This terminal has exited. Start a new terminal.")
        data = text.encode()
        if len(data) > 65536:
            raise ValueError("Terminal input is limited to 64 KB.")
        if self.console is not None:
            try:
                while data:
                    data = data[self.console.write(data):]
            except OSError:
                raise ValueError("This terminal has closed.") from None
            return
        deadline = time.monotonic() + 2
        while data:
            if time.monotonic() >= deadline:
                raise ValueError("Terminal input is blocked; only part of the paste may have been accepted.")
            try:
                data = data[os.write(self.fd, data):]
            except BlockingIOError:
                select.select([], [self.fd], [], 0.1)
            except OSError:
                raise ValueError("This terminal has closed.") from None

    def resize(self, rows: int, cols: int) -> None:
        if self.console is not None:
            if self.process.poll() is None:
                self.console.resize(max(2, min(rows, 200)), max(10, min(cols, 500)))
            return
        import fcntl
        import termios
        if self.process.poll() is None:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", max(2, min(rows, 200)), max(10, min(cols, 500)), 0, 0))
            os.killpg(self.process.pid, signal.SIGWINCH)

    def close(self) -> None:
        if self.process.poll() is not None:
            return
        if self.console is not None:
            self.process.kill()                        # what the shell started too: it is all in the console's job
            self.console.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.process.wait(timeout=2)
            return
        try:
            os.killpg(self.process.pid, signal.SIGHUP)
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(timeout=2)
        except ProcessLookupError:
            pass
