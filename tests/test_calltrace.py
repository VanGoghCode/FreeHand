"""The call trace: every request rebuilt byte for byte, every attempt's outcome, and what each context edit cut."""
from __future__ import annotations

import json
import random
import sys
from http.server import BaseHTTPRequestHandler

from fakes import load_runtime, make_session, say, send_json, send_sse, shell_word, stream_events
from freehand.runtime import calltrace
from test_runtime import serve


def reply(k, output):
    return {"id": f"resp{k}", "status": "completed", "model": "fake",
            "output": [{"type": "reasoning", "id": f"rs{k}", "summary": [], "encrypted_content": f"enc{k}"}] + output,
            "usage": {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 10,
                      "output_tokens_details": {"reasoning_tokens": 5}}}


def test_requests_are_rebuilt_exactly_failures_kept_and_edits_name_what_they_cut(tmp_path):
    sent: list[bytes] = []
    edit = (f"{shell_word(sys.executable)} -c \"import json,sys; p=sys.argv[1]; d=json.load(open(p)); "
            "d['items']=d['items'][:1]; json.dump(d, open(p, 'w'))\" ")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            sent.append(self.rfile.read(int(self.headers["Content-Length"])))
            k = len(sent)
            if k == 1:
                return send_json(self, 503, {"error": {"message": "overloaded, try again"}})
            if k in (2, 3):                                    # look around, then cut the transcript to its first item
                cmd = "echo hello" if k == 2 else edit + shell_word(h / "transcript.json")
                out = [{"type": "function_call", "id": f"fc{k}", "call_id": f"c{k}", "name": "bash",
                        "arguments": json.dumps({"command": cmd})}]
            else:
                out = [say("done " + "很长" * 3000)]
            send_sse(self, stream_events(reply(k, out)))

    server, url = serve(Handler)
    try:
        h = make_session(tmp_path, url)
        mod = load_runtime(h)
        mod.RETRY_DELAY_S = 0.01
        assert mod.Agent(h).run() == 0
    finally:
        server.shutdown()
        server.server_close()

    assert not [p for p in h.rglob("*.jsonl") if p.name in ("blobs.jsonl", "requests.jsonl")]   # not where the model looks
    r = calltrace.Reader(calltrace.trace_dir(h))
    assert sorted(r.requests) == [1, 2, 3, 4] and len(sent) == 4
    for n in r.requests:                                       # exactly the bytes that went over the wire
        assert r.check(n) and json.dumps(r.body(n)).encode() == sent[n - 1]
    first = r.responses[1][0]
    assert not first["ok"] and first["status"] == 503 and "overloaded" in first["error"]
    assert r.requests[2]["keep"] == r.requests[2]["items"] and r.requests[2]["add"] == []   # the retry: same list
    assert r.output(4)[1]["content"][0]["text"] == "done " + "很长" * 3000      # nothing cut
    journal = [json.loads(line) for line in (h / "log" / "journal.jsonl").read_text().splitlines()]
    (ed,) = r.edits
    assert ed["after"] == r.requests[4]["list"][:1] and len(ed["removed"]) > 3 and not ed["added"]
    assert all(x in r.blobs for x in ed["removed"])                                         # what was cut is kept
    assert next(e for e in journal if e["kind"] == "model_call")["request"] == 2


def test_the_trace_command_lists_rebuilds_and_verifies(tmp_path, monkeypatch, capsys):
    from freehand import cli, session
    from freehand.runtime.agent import Agent
    from fakes import FakeResponses, call
    srv = FakeResponses([[call("bash", 1, command="echo hi")], [say("ok")]])
    try:
        session.save_setting("api_base", srv.url)
        d = session.create(tmp_path, interactive=True)
        a = Agent(d)
        a.start()
        a.submit("say hi")
    finally:
        srv.close()
    assert cli.main(["trace", d.name]) == 0
    out = capsys.readouterr().out
    assert "2 requests (0 failed)" in out and "ok · 1,000 in" in out
    assert calltrace.trace_dir(d) == session.sessions_dir().parent / "trace" / d.name and not (d / "log" / "trace").exists()
    assert cli.main(["trace", d.name, "--verify"]) == 0 and "2 of 2 requests rebuild exactly" in capsys.readouterr().out
    assert cli.main(["trace", d.name, "--request", "2"]) == 0
    assert json.loads(capsys.readouterr().out) == srv.requests[1]


def test_an_item_sent_again_is_not_written_and_hashed_again_and_a_changed_one_is(tmp_path, monkeypatch):
    """Each request hashed every item of the context again (122 ms a call for a 16 MB transcript); an item of the last
    request is now known by its content. Changed in place, even to a value equal in Python, it is a new item."""
    written = []
    real = calltrace._json
    monkeypatch.setattr(calltrace, "_json", lambda v: written.append(v) or real(v))
    trace = calltrace.Trace(tmp_path / "trace")
    note = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "x" * 5000}]}
    call = {"type": "function_call", "call_id": "c1", "name": "bash", "arguments": "{}", "n": 1}
    items = [note, call, {"type": "function_call_output", "call_id": "c1", "output": "out " * 1000}]

    def send(*more):
        items.extend(more)
        body = {"model": "m", "input": items}
        raw = json.dumps(body).encode()
        written.clear()
        n = trace.request(body, "input", 1, raw=raw)
        return n, raw, [v for v in written if "input" not in v and "kind" not in v]   # items: not the frame or record

    send()
    n, raw, again = send({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]})
    assert again == [items[-1]]                                        # only the new item
    call["n"] = True                                                   # == 1 in Python, not in JSON
    note["content"][0]["text"] = note["content"][0]["text"][:-1] + "y"  # same length, changed in place
    m, raw2, changed = send()
    assert changed == [note, call]
    r = calltrace.Reader(tmp_path / "trace")
    assert r.check(n) and r.check(m) and json.dumps(r.body(m)).encode() == raw2 and r.requests[m]["keep"] == 0
    assert len(trace.hashed) == len(items)                             # the last request's items, no more


def test_item_keys_differ_wherever_the_json_does():
    def key(v):
        try:
            return calltrace._key(v)
        except calltrace._Unkeyed:
            return "unkeyed"
    same = [({"a": 1, "b": [None, "x"]}, {"a": 1, "b": [None, "x"]}), ("x" * 99, "".join(["x"] * 99))]
    for a, b in same:
        assert key(a) == key(b) and calltrace._json(a) == calltrace._json(b)
    values = [1, 1.0, True, 0, 0.0, -0.0, False, None, "1", "", [], {}, [1], [1.0], {"a": 1}, {"a": True},
              {"a": 1, "b": 2}, {"b": 2, "a": 1}, [[]], [{}], float("inf"), 10**20, 1e20]
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            if calltrace._json(a) != calltrace._json(b):
                assert key(a) != key(b), (a, b)

    class Text(str):
        pass
    assert key(Text("x")) == key({1: "x"}) == key(("t",)) == "unkeyed"   # not keyed: written out every time


def test_removing_a_session_removes_its_trace(tmp_path):
    from freehand import cli, session
    d = session.create(tmp_path, interactive=True)
    calltrace.Trace(calltrace.trace_dir(d)).put({"x": 1})
    assert cli.main(["sessions", "rm", d.name, "-y"]) == 0
    assert not d.exists() and not calltrace.trace_dir(d).exists()


def test_a_request_body_made_in_blocks_is_json_dumps_of_it(monkeypatch):
    from freehand.runtime import agent as agent_mod
    from test_transcript_io import value
    rng = random.Random(3)
    bodies = [({}, "input"), ({"model": "m"}, "input"), ({"input": "text"}, "input"), ({"input": []}, "input"),
              ({"input": [{"a": 1}], "model": "m"}, "input"),
              ({"model": "m", "messages": [{"role": "user"}]}, "messages")]
    for _ in range(200):
        items = [{"type": "message", "k": value(rng)} for _ in range(rng.randrange(0, 150))]
        fields = [("model", "m"), ("stream", True), ("tools", value(rng)), ("n", rng.choice([1, 2.5, None]))]
        rng.shuffle(fields)
        fields.insert(rng.randrange(len(fields) + 1), ("input", items))
        bodies.append((dict(fields), "input"))
    for size in (1, 7, 300, agent_mod.REQUEST_BLOCK):
        monkeypatch.setattr(agent_mod, "REQUEST_BLOCK", size)
        for body, key in bodies:
            blocks = agent_mod.request_body(body, key)
            assert b"".join(blocks) == json.dumps(body).encode()
            assert all(blocks) and (size > 1 or not isinstance(body.get(key), list) or len(blocks) > 2)
    for batch in (1, 2, 3):
        for body, key in bodies:
            assert "".join(agent_mod.request_parts(body, key, batch)) == json.dumps(body)


def test_a_request_goes_out_in_blocks_with_its_length_and_as_traced(tmp_path):
    sent: list[tuple[bytes, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            sent.append((self.rfile.read(int(self.headers["Content-Length"])), dict(self.headers)))
            k = len(sent)
            out = ([{"type": "function_call", "id": "fc1", "call_id": "c1", "name": "bash",
                     "arguments": json.dumps({"command": "echo " + "é" * 3000})}] if k == 1 else [say("done")])
            send_sse(self, stream_events(reply(k, out)))

    server, url = serve(Handler)
    try:
        h = make_session(tmp_path, url)
        mod = load_runtime(h)
        mod.REQUEST_BLOCK = 500
        assert mod.Agent(h).run() == 0
    finally:
        server.shutdown()
        server.server_close()
    r = calltrace.Reader(calltrace.trace_dir(h))
    assert sorted(r.requests) == [1, 2] and len(sent) == 2
    for n, (raw, headers) in zip(r.requests, sent):
        assert r.check(n) and json.dumps(r.body(n)).encode() == raw and len(raw) > 3 * mod.REQUEST_BLOCK
        assert "Transfer-Encoding" not in headers and r.requests[n]["bytes"] == len(raw)


def test_a_request_body_is_not_held_twice_while_it_is_made(tmp_path):
    import gc
    import tracemalloc
    h = make_session(tmp_path, "http://127.0.0.1:9/v1")
    agent = load_runtime(h).Agent(h)
    agent.start()
    agent.items.extend({"type": "function_call_output", "call_id": f"c{i}", "output": "line of output\n" * 2000}
                       for i in range(400))
    body = {"model": "fake", "input": agent.items, "stream": True}
    agent.sending(body, "input")                               # the trace's first request hashes every item
    size = len(json.dumps(body))
    gc.collect()
    tracemalloc.start()
    try:
        blocks = agent.sending(body, "input")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert b"".join(blocks) == json.dumps(body).encode() and size > 10_000_000
    assert peak < size * 1.5                                   # the text and its bytes at once: twice its size


def test_a_call_over_the_websocket_does_not_keep_the_http_body(tmp_path, monkeypatch):
    import gc
    import weakref
    from fake_ws import FakeResponsesWS

    class Blocks(list):
        pass
    refs, alive = [], []
    srv = FakeResponsesWS([[say("Over the socket.")]])
    try:
        h = make_session(tmp_path, srv.url, mid_turn_steering=True)
        mod = load_runtime(h)
        agent = mod.Agent(h)
        agent.start()
        agent.steerable = True
        real_sending, real_ws = agent.sending, mod._providers.Responses.send_ws

        def sending(*args, **kwargs):
            blocks = Blocks(real_sending(*args, **kwargs))
            refs.append(weakref.ref(blocks))
            return blocks

        def send_ws(self, *args, **kwargs):
            gc.collect()
            alive.append(refs[-1]() is not None)
            return real_ws(self, *args, **kwargs)
        agent.sending = sending
        monkeypatch.setattr(mod._providers.Responses, "send_ws", send_ws)
        assert agent.submit("hi") == ("replied", "Over the socket.")
    finally:
        srv.close()
    assert alive == [False] and len(srv.creates) == 1
