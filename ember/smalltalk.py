"""Hello, "how are you", "ready for work?": answered by Ember itself, at once and in one line.

These used to go to the library and the model like any other question. "Hi. How are you?" came back with a page about
health records and a speech, and "ready for work?" with advice on job interviews. Only a message that is nothing but
small talk counts: "hi, my son is burned" is a question, and so is a bare "help".
"""

from __future__ import annotations

import re

READY = "Ready. What can I help you with?"
ASK = "Yes. Go ahead and ask."
WELCOME = "You're welcome."
NO_OLLAMA = "I'm here, but Ollama, the program that runs the models, isn't answering. The checked cards still work."
CHEERS = "Glad that helped. What's next?"
MAX_CHARS = 80

_FRIEND = (r"(?:there|ember|again|friends?|buddy|everyone|everybody|all|y ?all|you all|folks|team|gang|partner|pardner|"
           r"pal|dude|bro|brother|sis|sister|man|boss|chief|captain|doc|sir|ma am|mate|neighbou?r|stranger|cowboy|"
           r"computer|robot|bot|machine|old friend|sunshine|beautiful|handsome|darling|dear|sweetie|honey|world)")
_AGAIN = rf"(?: (?:my |you |old |little )?{_FRIEND})*"
_HELLO = (rf"(?:hi|hello|helo|hey|heya|hey hey|yo|hiya|howdy(?: howdy)?|howdy do|greetings|hola|aloha|ahoy|g day|"
          rf"(?:good )?(?:morning|afternoon|evening)|top of the morning(?: to (?:you|ya))?|"
          rf"(?:nice|good|pleased) to (?:meet|see) (?:you|ya)|long time no see|it s me|i m back){_AGAIN}")
_NOW = r"(?: (?:doing|feeling|today|tonight|now|this (?:morning|evening)|ember))*"
_HOW = (rf"(?:how (?:are|r) (?:you|u|ya|things)|how you|how (?:is|s) it going|how s things|how goes it|"
        rf"how s (?:life|your day)|how have you been|how do you do|what s (?:up|new|happening|cooking)|"
        rf"whats (?:up|new|happening)|wassup|sup){_AGAIN}{_NOW}")
# "Ready to start" alone may answer something Ember asked, so it counts only with "you" or a question mark.
_FOR = r"(?: (?:for|to|work|go|help|start|now|yet|today|ember))*"
_UP = rf"(?:are )?(?:you|u) (?:ready|there|awake|up|on|online|working){_FOR}|ready{_FOR} \?"
_MAY_ASK = (r"(?:can|could|may) i (?:please )?ask (?:you )?(?:a|another|one more|some)(?: quick)? questions?"
            r"(?: please)?"
            r"|i have (?:a|another)(?: quick)? question(?: for you)?")
_WHO = (r"(?:who|what) are you"
        r"|(?:what|which) (?:model|llm|ai) (?:are you|is this|am i (?:talking|speaking) (?:to|with))"
        r"|what is your name|what s your name|whats your name")
_THANKS = (r"(?:ok |okay |great |good )?(?:thanks|thank you|thx|ty)"
           r"(?: (?:so much|very much|a lot|again|ember|for (?:your|the) help|for that))*")
_CHEER = (r"(?:wow|whoa|lol|ha ?ha(?: ?ha)*|you rock|you re (?:awesome|great|the best|fast)|"
          rf"that (?:was|s) (?:fast|quick)|"
          rf"(?:good|great|nice|awesome|excellent) (?:job|work|one|answer)|well done|love it){_AGAIN}")
_ENDS = r"(?: \?)?"
_PIECE = f"(?:{_HELLO}|{_HOW}|{_UP}|{_MAY_ASK}|{_WHO}|{_THANKS}|{_CHEER}){_ENDS}"
_ONLY = re.compile(rf"{_PIECE}(?: {_PIECE}){{0,3}}")
_HAS = {"who": re.compile(rf"\b(?:{_WHO})\b"), "ask": re.compile(rf"\b(?:{_MAY_ASK})\b"),
        "thanks": re.compile(rf"\b(?:{_THANKS})\b"), "cheer": re.compile(rf"\b(?:{_CHEER})\b")}
_OPENS = re.compile(rf"(?:hi|hello|hey|yo|hiya|howdy|hola)(?: {_FRIEND})?(?: (?!help|sos|down|hurt|emergency)\w+)?")


def _flat(text: str) -> str:
    """Lower case, words only, but with question marks kept as words of their own."""
    marked = re.sub(r"\?+", " ? ", (text or "").lower())
    return " ".join(re.sub(r"[.,!;:'\u2019\-()\u2026]+", " ", marked).split())


def kind(text: str) -> str:
    """"who", "ask", "thanks", "cheer" or "hello" for a message that is only small talk; "" for anything else."""
    if len(text or "") > MAX_CHARS:
        return ""
    flat = _flat(text)
    if not _ONLY.fullmatch(flat):
        return ""
    return next((name for name, pattern in _HAS.items() if pattern.search(flat)), "hello")


def opens_only(text: str) -> bool:
    """A greeting and one more word, such as "howdy Zeke". The library would only answer the wrong word."""
    return len(text or "") <= MAX_CHARS and bool(_OPENS.fullmatch(_flat(text)))


def answer(text: str, model: str) -> str:
    """The one-line reply, or "" when the message is not small talk."""
    found = kind(text)
    if found == "who":
        return f"I'm Ember, running {model.removesuffix(':latest')}. What can I help you with?"
    return {"ask": ASK, "thanks": WELCOME, "cheer": CHEERS, "hello": READY}.get(found, "")
