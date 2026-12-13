"""transcript.json is written and checked an item or a block at a time, never held whole, with the same bytes and
hash as before."""
from __future__ import annotations

import gc
import hashlib
import json
import random
import tracemalloc

from fakes import load_runtime, make_session
from freehand.runtime import agent as agent_mod


def as_before(items):
    return (json.dumps({"items": items}, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


def value(rng, depth=0):
    kind = rng.randrange(9 if depth < 4 else 5)
    if kind == 0:
        return rng.choice(["", "plain", "two\nlines", 'quote " and \\ back', "é ü 漢字 😀", "  ", "\t\r\x00"])
    if kind == 1:
        return rng.choice([0, -1, 7, 2**70, True, False, None])
    if kind == 2:
        return rng.choice([0.0, -0.0, 1.5, 1e300, -2.25e-7])
    if kind == 3:
        return "x" * rng.randrange(0, 3000) + "\n" * rng.randrange(3)
    if kind == 4:
        return rng.choice([[], {}])
    if kind in (5, 6):
        return [value(rng, depth + 1) for _ in range(rng.randrange(4))]
    return {rng.choice(["type", "text", "a b", "é", "", "\n"]) + str(i): value(rng, depth + 1)
            for i in range(rng.randrange(4))}


def test_the_transcript_is_written_byte_for_byte_as_before(tmp_path):
    rng = random.Random(7)
    cases = [[], [{}], [{"a": []}], [{"a": {}}], [{"type": "message", "content": [{"text": "hi\n"}]}]]
    cases += [[value(rng, 1) if rng.random() < 0.2 else {"k": value(rng)} for _ in range(rng.randrange(1, 40))]
              for _ in range(300)]
    path = tmp_path / "transcript.json"
    for items in cases:
        size, digest = agent_mod.write_transcript(path, items)
        raw = path.read_bytes()
        assert raw == as_before(items)
        for batch in (1, 2, 3):
            assert "".join(agent_mod.transcript_parts(items, batch)).encode("utf-8") == raw
        assert (size, digest) == (len(raw), hashlib.sha256(raw).hexdigest()) == (len(raw), agent_mod.file_sha(path))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["transcript.json"]


def test_a_transcript_that_cannot_be_written_leaves_the_last_one(tmp_path):
    path = tmp_path / "transcript.json"
    agent_mod.write_transcript(path, [{"a": 1}])
    try:
        agent_mod.write_transcript(path, [{"a": 2}, {"b": {1, 2}}])
    except TypeError:
        pass
    else:
        raise AssertionError("a set is not JSON")
    assert path.read_bytes() == as_before([{"a": 1}])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["transcript.json"]


def peak(fn):
    gc.collect()
    tracemalloc.start()
    try:
        fn()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_saving_and_checking_the_transcript_never_hold_all_of_it(tmp_path):
    h = make_session(tmp_path, "http://127.0.0.1:9/v1")
    agent = load_runtime(h).Agent(h)
    agent.start()
    text = "line of output, é\n" * 2000
    agent.items.extend({"type": "function_call_output", "call_id": f"c{i}", "output": text} for i in range(400))
    agent.save_transcript()
    raw = (h / "transcript.json").read_bytes()
    assert raw == as_before(agent.items) and len(raw) > 14_000_000
    assert (agent.saved_bytes, agent.transcript_sha) == (len(raw), hashlib.sha256(raw).hexdigest())
    assert (h / ".state" / "transcript.last_good.json").read_bytes() == raw
    size = len(raw)
    del raw
    # json.dumps(...).encode() held the text three times over at once; a step does this save and two checks
    assert peak(agent.save_transcript) < size // 4
    assert peak(agent.load_transcript_if_edited) < size // 4
    assert agent.notes == [] and agent.saved_len == len(agent.items)


def test_a_transcript_changed_back_before_it_is_read_again_is_no_edit(tmp_path, monkeypatch):
    h = make_session(tmp_path, "http://127.0.0.1:9/v1")
    mod = load_runtime(h)
    agent = mod.Agent(h)
    agent.start()
    agent.save_transcript()
    items = list(agent.items)
    monkeypatch.setattr(mod, "file_sha", lambda path: "something else")
    agent.load_transcript_if_edited()
    assert agent.items == items and agent.notes == [] and not agent.edited_pending
