"""Cut the offer of more help off the end of a reply.

Matt: "it does not need to offer all that help. stop doing that", and "just answer questions". The models still
end with "Would you like me to...?", which in a chat is a dead end: the user asks when they want more. A real
question, one that asks the user for something Ember needs to know, is left alone.
"""

from __future__ import annotations

import re

MIN_KEPT = 40  # what is left must still be an answer: a reply that is only an offer is left alone
MAX_TAIL_PARTS = 3
# "Would you like me to ...?", "I can also help with ...", "Just let me know."
_OFFERS = re.compile(
    r"\b(?:would you like|do you want|want me to|shall i|would you prefer|"
    r"let me know if|just let me know|say the word|happy to (?:help|assist)|"
    r"i can (?:also |further )?(?:help|assist)\b[^.?!\n]{0,40}\bwith\b|"
    r"if you (?:would like|want|need) (?:me to|more|further|help)|"
    r"(?:i am|i'm) (?:here|available) to (?:help|assist))", re.IGNORECASE)
# What Ember genuinely needs from the user is a question, not an offer.
_NEEDS_TO_KNOW = re.compile(
    r"^\W*(?:which|what|where|who|when|how many|how much|do you have|is (?:the|it|that)|are (?:the|they|you)|"
    r"did you|does (?:the|it)|can you tell me|tell me)\b", re.IGNORECASE)
_SPLIT = re.compile(r"\n{2,}")


def _is_offer(part: str) -> bool:
    text = part.strip().lstrip("*_- ").strip()
    if not text or _NEEDS_TO_KNOW.match(text):
        return False
    return bool(_OFFERS.search(text))


def trim(reply: str) -> str:
    """The reply with a closing offer of help removed, or unchanged when there is none."""
    body = (reply or "").rstrip()
    parts = _SPLIT.split(body)
    for _ in range(MAX_TAIL_PARTS):
        if len(parts) > 1 and _is_offer(parts[-1]):
            parts.pop()
            continue
        break
    kept = "\n\n".join(parts).rstrip()
    last = _last_sentence(kept)
    if last and _is_offer(last) and len(kept) - len(last) >= MIN_KEPT:
        kept = kept[: len(kept) - len(last)].rstrip()
    return kept if len(kept) >= MIN_KEPT else reply


def _last_sentence(text: str) -> str:
    """The final sentence of the last paragraph, when it ends one."""
    tail = _SPLIT.split(text)[-1]
    if not tail.endswith(("?", ".", "!")):
        return ""
    cut = max(tail.rfind(". "), tail.rfind("? "), tail.rfind("! "), tail.rfind("\n"))
    return tail[cut + 1:].strip() if cut > 0 else tail.strip()
