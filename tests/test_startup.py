"""The browser interface and `freehand acp` start without the terminal interface."""
from __future__ import annotations

import subprocess
import sys


def test_the_browser_interface_and_acp_import_without_rich_or_prompt_toolkit():
    """They load ui and inputs (rich, prompt_toolkit) only when one of their helpers is first used: that import was
    most of their start-up time and memory (ACP answered initialize in 354 ms, now 145)."""
    code = ("import sys, freehand.acp, freehand.server, freehand.control; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('rich', 'prompt_toolkit') "
            "or m in ('freehand.ui', 'freehand.inputs')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_a_module_used_later_is_read_where_it_is(monkeypatch):
    from freehand import control, inputs, server, ui
    monkeypatch.setattr(ui, "said_item", lambda provider, text: {"said": text})
    assert control.said_item("openai-responses", "x") == {"said": "x"}
    assert control.ui.efforts_text is ui.efforts_text and server.ui.models_reply is ui.models_reply
    assert control.inputs.run_shell is inputs.run_shell


def test_a_name_replaced_through_the_stand_in_is_replaced_in_the_module():
    import pytest
    from freehand import control, ui
    real = ui.said_item
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(control.ui, "said_item", lambda provider, text: {"said": text})
        assert ui.said_item("p", "x") == control.said_item("p", "x") == {"said": "x"}
    assert ui.said_item is real and "said_item" not in vars(control.ui)
