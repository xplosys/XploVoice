# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Splits a streamed LLM reply into speakable chunks, so text-to-speech starts on the first clause instead of
waiting for the whole reply (pipeline stage 10).

Only the first chunk is cut early, at the first clause, to keep the time to first audio low. After that, whole
sentences are grouped into chunks of at least `NEXT_MIN` characters: every chunk is a separate synthesis with
its own intonation, so many tiny chunks sound halting and robotic, and a short chunk can finish playing before
the next one is ready, which leaves an audible gap."""

import re

_END = re.compile(r"[.!?।](?=\s)|[;:](?=\s)")
_SENTENCE = re.compile(r"[.!?।](?=\s)")
_SOFT = re.compile(r",(?=\s)")
SOFT_MIN = 40
NEXT_MIN = 80
HARD_MAX = 220


class ClauseSplitter:
    def __init__(self) -> None:
        self.buf = ""
        self.first = True

    def _cut(self) -> int | None:
        if self.first:
            m = _END.search(self.buf)
            if not m and len(self.buf) >= SOFT_MIN:
                m = _SOFT.search(self.buf, SOFT_MIN // 2)
            if m:
                return m.end()
        else:
            for m in _SENTENCE.finditer(self.buf):
                if m.end() >= NEXT_MIN:
                    return m.end()
        if len(self.buf) >= HARD_MAX:  # a run-on sentence: break at the last comma, else the last space
            head = self.buf[:HARD_MAX]
            soft = [m.end() for m in _SOFT.finditer(head)]
            cut = soft[-1] if soft else head.rfind(" ")
            if cut > 0:
                return cut
        return None

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        while (cut := self._cut()) is not None:
            clause = self.buf[:cut].strip()
            self.buf = self.buf[cut:]
            if clause:
                out.append(clause)
                self.first = False
        return out

    def flush(self) -> list[str]:
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []
