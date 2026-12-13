"""A module imported when it is first used."""
from __future__ import annotations

import contextlib
import importlib
import threading
from typing import Any


class Later:
    """Stands for the module *name*, imported when one of its names is first read. The browser interface and
    `freehand acp` use a few helpers of the terminal interface (ui, inputs), whose import brings rich and
    prompt_toolkit: most of their start-up time and memory. Each read, write or removal of a name goes to the module
    itself, so a name replaced through the stand-in (a test's monkeypatch) is replaced in the module."""

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_name", name)

    def __getattr__(self, attr: str) -> Any:
        return getattr(importlib.import_module(self._name), attr)

    def __setattr__(self, attr: str, value: Any) -> None:
        setattr(importlib.import_module(self._name), attr, value)

    def __delattr__(self, attr: str) -> None:
        delattr(importlib.import_module(self._name), attr)


def warm(*names: str) -> None:
    """Import *names* in a background thread, so that their first use does not wait for them. Deferred to first use,
    the import only moved: to the first prompt over ACP, to the page's model list in the browser. Begun at once, it
    runs while the handshake is answered and a person opens the panel or the page and types."""
    def load() -> None:
        for name in names:
            with contextlib.suppress(Exception):
                importlib.import_module(name)
    threading.Thread(target=load, name="freehand-warm", daemon=True).start()
