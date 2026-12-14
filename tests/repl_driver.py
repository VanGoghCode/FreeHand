"""Drive the interactive UI from a test: it runs in its own thread, keys are sent over a pipe, and the test waits
for the model to go idle between steps."""
from __future__ import annotations

import contextvars
import io
import threading
import time

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from freehand import ui


def wait_until(cond, timeout=20.0, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


class Driver:
    live: set[Driver] = set()         # started and not yet closed: conftest closes what a failed test left running
    _closed = False

    def __init__(self, session_dir, cwd, width=120):
        self._pipe = create_pipe_input()
        self.inp = self._pipe.__enter__()
        self.buf = io.StringIO()
        self.app = ui.Interactive(session_dir, cwd, console=Console(file=self.buf, force_terminal=False, width=width),
                                  pt_input=self.inp, pt_output=DummyOutput())
        self.rc = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        Driver.live.add(self)
        self.thread.start()
        wait_until(lambda: self.app.prompt is not None and self.app.prompt.app.is_running, what="the prompt")

    def _run(self):
        Driver.live.add(self)                 # (again) for a subclass whose own __init__ starts this thread
        # patch_stdout takes its output from the session, which is otherwise the process's own stdout: on Windows,
        # where pytest's stdout is no console, prompt_toolkit cannot open one.
        with create_app_session(input=self.inp, output=DummyOutput()):
            self.context = contextvars.copy_context()     # where get_app() is the running app, see in_app()
            self.rc = self.app.run()

    def in_app(self, fn):
        """Run *fn* on the screen's event loop as one of its own callbacks: from the test's thread get_app() would
        be prompt_toolkit's placeholder, with its own key timeouts."""
        app = self.app.prompt.app
        app.loop.call_soon_threadsafe(fn, context=self.context)

    @property
    def out(self):
        return self.buf.getvalue()

    def send(self, keys):
        self.inp.send_text(keys)

    def turn(self, text, timeout=20.0):
        """Send a message and wait for the model's turn (and any queued follow-ups) to finish."""
        started = self.app.turns_started
        self.send(text + "\r")
        wait_until(lambda: self.app.turns_started > started, timeout, "the turn to start")
        self.wait_idle(timeout)

    def wait_idle(self, timeout=20.0):
        wait_until(lambda: not self.app.busy and not (self.app.worker and self.app.worker.is_alive()), timeout, "idle")
        wait_until(lambda: self.app.prompt.app.is_running, timeout, "the prompt to return")

    def quit(self):
        self.send("\x04")
        self.thread.join(20)
        quit_by_ctrl_d = not self.thread.is_alive()
        self.close()
        assert quit_by_ctrl_d, "Ctrl-D did not end the REPL"
        assert self.rc == 0, f"exit code {self.rc}"

    def close(self):
        """Stop the REPL whatever it is doing. On Windows the input's wait runs in an executor thread that the
        interpreter joins at exit, so a REPL a failed test left running kept pytest from ever exiting."""
        if self._closed:
            return
        self._closed = True
        Driver.live.discard(self)
        if self.thread.is_alive():
            self.inp.close()                  # the prompt raises EOFError, as at the end of piped input
            self.thread.join(30)
        if self.thread.is_alive():            # its pipe stays open: the wait thread may still be using its handle
            raise AssertionError("the REPL did not stop when its input was closed")
        self._pipe.__exit__(None, None, None)
