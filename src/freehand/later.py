"""A module imported when it is first used."""
from __future__ import annotations

import importlib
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
