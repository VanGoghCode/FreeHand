"""An integrated terminal keeps its latest 1,000,000 characters for a page that opens it, in the pieces they came in;
what a page reads of it is what one string, cut at the front, gave."""
from __future__ import annotations

import random

from freehand import terminals


class OneString:
    """The scrollback as it was kept before: one string, added to and cut at the front."""

    def __init__(self):
        self.output, self.offset = "", 0

    def add(self, text):
        self.output += text
        cut = max(0, len(self.output) - terminals.KEPT)
        self.output = self.output[cut:]
        self.offset += cut

    def read(self, after):
        return self.output[max(0, after - self.offset):], after < self.offset, self.offset + len(self.output)


def test_the_scrollback_reads_as_one_string_cut_at_the_front_did(monkeypatch):
    monkeypatch.setattr(terminals, "KEPT", 1000)        # small, so a few pieces cross it many times
    rng = random.Random(7)
    kept, reference = terminals.Scrollback(), OneString()
    for step in range(3000):
        size = rng.choice([0, 1, 7, 64, 333, 999, 1000, 1001, 2500])
        text = "".join(rng.choice("ab\r\n─é😀") for _ in range(size))
        kept.add(text)
        reference.add(text)
        cursor = reference.offset + len(reference.output)
        for after in {0, 1, reference.offset - 1, reference.offset, reference.offset + 1, cursor - 5, cursor,
                      rng.randrange(cursor + 1)}:
            after = max(after, 0)
            assert (kept.since(after), after < kept.offset, kept.cursor) == reference.read(after), (step, after)
    assert kept.length == len(reference.output) <= 1000 and sum(map(len, kept.pieces)) == kept.length


def test_a_piece_longer_than_what_is_kept_keeps_its_end(monkeypatch):
    monkeypatch.setattr(terminals, "KEPT", 10)
    kept = terminals.Scrollback()
    kept.add("0123456789abcdef")
    assert (kept.since(0), kept.offset, kept.cursor) == ("6789abcdef", 6, 16)
    assert kept.since(14) == "ef" and kept.since(16) == "" and kept.since(99) == ""
