"""Notices when a model goes round in circles. Nothing else ends such a reply but the length limit, minutes later."""

from __future__ import annotations

import re

STOPPED = "_(Ember stopped the answer here, because the model began repeating itself.)_"
IN_CIRCLES = "_(Ember stopped here: the model kept asking for a command that had already run.)_"
LOOK_EVERY = 200  # characters
LOOK_BACK = 6_000
MIN_UNIT = 25  # shorter sentences and lines come back in good answers too
TIMES, TIMES_IN_CODE = 5, 14  # code repeats itself for good reasons
MIN_CYCLE, MAX_CYCLE = 8, 800
CYCLES, CYCLES_IN_CODE = 4, 14
MIN_CYCLED = 300
_UNITS = re.compile(r"(?<=[.!?:])\s+|\n+")
_WRITTEN = re.compile(r"[^\W_]")
MIN_PLAIN_RUN = 600  # the same one or two characters for this long is no table, mask or number
_FENCE = re.compile(r"^\s*```", re.MULTILINE)
_NOT_WORDS = re.compile(r"[\W_]+")


def _in_code(text: str) -> bool:
    return len(_FENCE.findall(text)) % 2 == 1


def _same_line(text: str, start: int, times: int) -> int:
    """Where the second copy of an often repeated sentence begins, or -1."""
    seen: dict[str, list[int]] = {}
    at = start
    while at < len(text):
        gap = _UNITS.search(text, at)
        end = gap.start() if gap else len(text)
        unit = _NOT_WORDS.sub(" ", text[at:end].lower()).strip()
        if gap and len(unit) >= MIN_UNIT:  # the last one is still being written
            places = seen.setdefault(unit, [])
            places.append(at)
            if len(places) >= times:
                return places[1]
        if not gap:
            break
        at = max(gap.end(), at + 1)
    return -1


def _same_run(text: str, start: int, cycles: int) -> int:
    """Where the second round begins when the text ends in the same run of characters again and again, or -1."""
    size = len(text) - start
    for length in range(MIN_CYCLE, min(MAX_CYCLE, size // cycles) + 1):
        need = max(cycles, -(-MIN_CYCLED // length))
        if need * length > size or text[-length:] != text[-2 * length:-length]:
            continue
        run = text[-length:]
        if len(set(run)) > 3 and text.endswith(run * need):  # a ruler or an empty table row is not a loop
            return len(text) - (need - 1) * length
        if _WRITTEN.search(run) and text.endswith(run * max(need, -(-MIN_PLAIN_RUN // length))):
            return len(text) - max(need, -(-MIN_PLAIN_RUN // length)) * length + MIN_CYCLE  # "0 0 0 0 0"
    return -1


def loops_at(text: str) -> int:
    """How much of a text to keep when it has begun to repeat itself; -1 when it has not."""
    start = max(0, len(text) - LOOK_BACK)
    code = _in_code(text)
    found = _same_run(text, start, CYCLES_IN_CODE if code else CYCLES)
    return found if found >= 0 else _same_line(text, start, TIMES_IN_CODE if code else TIMES)


class Watch:
    """Feed it a reply as it is written. add() is the number of characters worth keeping once it loops, else -1."""

    def __init__(self) -> None:
        self._text = ""
        self._looked = 0

    def add(self, piece: str) -> int:
        self._text += piece
        if len(self._text) - self._looked < LOOK_EVERY:
            return -1
        self._looked = len(self._text)
        return loops_at(self._text)


# A form's empty line, "\\_\\_\\_...", went on until Ollama broke the reply off.
_RULER = re.compile(r"(?P<mark>\\?[_.])(?P=mark){39,}")
RULER = 12


def short_rulers(text: str) -> str:
    """The text with every endless line of underscores or dots cut to a normal length."""
    return _RULER.sub(lambda m: m.group("mark") * RULER, text)


MIN_REPEATED_PART = 60


def without_last_reply(text: str, last: str) -> str:
    """The reply without the paragraphs at its top that are the previous reply word for word.

    A 4B put its whole last answer in front of the new one. Only for a turn that ran something: a document that is
    being reworked is meant to come back with most of its words the same.
    """
    old = {" ".join(part.split()) for part in (last or "").split("\n\n") if len(part.strip()) >= MIN_REPEATED_PART}
    parts = text.split("\n\n")
    drop = 0
    while drop < len(parts) and " ".join(parts[drop].split()) in old:
        drop += 1
    left = "\n\n".join(parts[drop:]).strip()
    return left if drop and left else text
