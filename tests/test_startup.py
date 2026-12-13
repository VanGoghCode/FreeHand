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


def test_warm_imports_in_the_background_and_passes_over_what_fails(monkeypatch):
    import threading
    from freehand import later
    monkeypatch.delitem(sys.modules, "colorsys", raising=False)
    later.warm("freehand_no_such_module", "colorsys")
    for t in threading.enumerate():
        if t.name == "freehand-warm":
            t.join(30)
    assert "colorsys" in sys.modules


def test_acp_and_web_warm_the_terminal_interface_once_they_answer(monkeypatch):
    import argparse
    import signal
    from types import SimpleNamespace
    from freehand import acp, cli, later, server
    warmed = []
    monkeypatch.setattr(later, "warm", lambda *names: warmed.append(names))
    monkeypatch.setattr(acp, "run", lambda overrides: 0)
    assert cli.cmd_acp(argparse.Namespace(session_model=None, session_effort=None, provider=None, api_base=None,
                                          api_key_env=None)) == 0

    class Server:
        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass
    monkeypatch.setattr(server, "make_server", lambda cwd, port: (Server(), SimpleNamespace(controllers={})))
    monkeypatch.setattr(server, "address", lambda httpd, hub: "http://127.0.0.1:1/?token=t")
    monkeypatch.setattr(signal, "signal", lambda *args: None)
    assert cli.cmd_web(argparse.Namespace(daemon=False, background=False, port=0, json=True, no_open=True)) == 0
    assert warmed == [("freehand.ui", "freehand.inputs")] * 2
