"""What Ember has no way to do, answered by Ember in one line.

Asked "can you create a image?", a 4B wrote three screens about Blender and HTML image maps, and Ember treated
"I cannot create an image" as a refusal and asked again, which doubled it. Ember knows its own tools, so it
answers these itself: one sentence, and what it can do instead when there is something.
"""

from __future__ import annotations

import re

_ASKS = r"(?:can|could|will|would|are you able to|do you|is it possible (?:for you )?to|please|i want you to|"
_ASKS += r"^)\s*(?:you\s+)?"
_PICTURE = re.compile(
    rf"{_ASKS}(?:create|make|draw|generate|render|produce|paint|design|give me|show me)\b[^?.\n]{{0,40}}"
    r"\b(?:an? )?(?:image|picture|photo|drawing|diagram|sketch|illustration|chart|graph|logo|map image)\b",
    re.IGNORECASE)
_INTERNET = re.compile(
    rf"{_ASKS}(?:search|google|look(?: \w+){{0,2}} ?up|browse|download|check)\b[^?.\n]{{0,30}}"
    r"\b(?:the )?(?:web|internet|online|google|a website|the news)\b", re.IGNORECASE)
_MESSAGE = re.compile(
    rf"{_ASKS}(?:e-?mail|text|call|phone|tweet)\s+(?:my|the|his|her|their|our|him|her|them|\w+@|\+?\d)"
    rf"|{_ASKS}(?:send|post)\b[^?.\n]{{0,20}}\b(?:an? )?(?:e-?mail|text|text message|sms|message|tweet)\b",
    re.IGNORECASE)
# "call 911", "call poison control": an emergency, answered by the emergency cards and the model, never by this.
_EMERGENCY = re.compile(r"\b(?:911|112|999|emergency services|poison control|ambulance|fire department|"
                        r"a doctor|the doctor|the hospital|paramedics?)\b", re.IGNORECASE)
# "draw me a diagram" is a picture; "draw 12 amps" is not.
_NOT_A_PICTURE = re.compile(r"\b(?:amp|amps|current|power|water|fuel|air|breath|blood|conclusion)\b", re.IGNORECASE)

PICTURE = ("No. Ember has no way to make pictures; it writes words, code and files. "
           "It can read a picture you send it, and write a file you can draw or print from.")
INTERNET = ("No. Ember is offline by design: no internet, no web search. "
            "It has the library on this computer, and it can run commands on your own machines.")
MESSAGE = ("No. Ember cannot send mail, messages or calls. "
           "It can write the text for you to send, or print it.")


def answer(question: str) -> str:
    """Ember's own answer when a message asks for something it has no tool for, else ""."""
    text = " ".join((question or "").split())[:400]
    if not text:
        return ""
    if _PICTURE.search(text) and not _NOT_A_PICTURE.search(text):
        return PICTURE
    if _INTERNET.search(text):
        return INTERNET
    if _MESSAGE.search(text) and not _EMERGENCY.search(text):
        return MESSAGE
    return ""
