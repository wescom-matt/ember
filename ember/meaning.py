"""What a message means, as the numbers the library search already uses, for the emergency check in alarm.py and for
finding its lane in lanes.py.

The rules and the word weights know only the words they were given. This also catches the same thing said differently.
It is an extra: without it, or when it is slow, the check works from the words alone.
"""

from __future__ import annotations

import logging
import math

from ember import alarm, card, lanes
from ember.httpjson import call_json

LOG = logging.getLogger("ember.meaning")
MODEL = "nomic-embed-text:v1.5"
PREFIX = "search_query: "
SIZE = 768
WAIT_SEC = 3  # someone may be waiting for help
MAX_CHARS = 600  # people in trouble write little; a long text is a document
KEEP = "5m"


def vectors(ollama_url: str, lines: list[str], wait: int = WAIT_SEC) -> list[list[float]]:
    """One list of numbers for each line, all of length 1. RuntimeError or OSError when that does not work."""
    asked = {"model": MODEL, "input": [PREFIX + line for line in lines], "keep_alive": KEEP,
             "options": card.SEARCH}
    found = call_json(f"{ollama_url}/api/embed", asked, wait).get("embeddings")
    if not isinstance(found, list) or len(found) != len(lines):
        raise RuntimeError("the embedder did not answer for every line")
    return [_unit(row) for row in found]


def _unit(row: object) -> list[float]:
    if not isinstance(row, list) or len(row) != SIZE or not all(isinstance(v, (int, float)) for v in row):
        raise RuntimeError("the embedder answered with something else")
    size = math.sqrt(sum(float(v) * float(v) for v in row))
    if not math.isfinite(size) or size <= 0:
        raise RuntimeError("the embedder answered with zeros")
    return [float(v) / size for v in row]


def listen(ollama_url: str, text: str) -> None:
    """Work out what a message means, for alarm.heard() and lanes.guess(). Never raises, and never takes long."""
    if not text.strip() or len(text) > MAX_CHARS:
        return
    try:
        vector = vectors(ollama_url, [text])[0]
        lanes.note_meaning(text, vector)
        if alarm.wants_meaning(text):
            alarm.note_meaning(text, vector)
    except (RuntimeError, OSError, ValueError) as exc:
        LOG.warning("checking a message by its words alone: %s", type(exc).__name__)
