"""A module imported when it is first used."""
from __future__ import annotations

import importlib
from typing import Any


class Later:
    """Stands for the module *name*, imported when one of its names is first read. The browser interface and
    `freehand acp` use a few helpers of the terminal interface (ui, inputs), whose import brings rich and
    prompt_toolkit: most of their start-up time and memory. Each read goes to the module itself, so a name replaced
    there (a test's monkeypatch) is the one read."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str) -> Any:
        return getattr(importlib.import_module(self._name), attr)
