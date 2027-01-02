"""Short replies, greetings, tool-turn gating, and KB query rewrite.

Llama 3.1's Ollama tool template wraps the last user message in a forced JSON
function-call prompt. Plain chat and short confirmations must not attach tools
on those models. Short follow-ups are also a poor knowledge-base query.
"""

from __future__ import annotations

import re
import sqlite3

SHORT_WORDS = frozenset({
    "yes", "no", "y", "n", "ok", "okay", "sure", "proceed", "go ahead", "do it",
    "continue", "please", "thanks", "thank you", "hello", "hi", "hey", "yo",
})
GREETINGS = frozenset({"hello", "hi", "hey", "yo", "hello there", "hi there"})
TOOL_HINTS = (
    "run", "command", "commands", "shell", "bash", "install", "restart", "sudo", "script",
    "file", "files", "edit", "compile", "flash", "build", "disk", "logs", "ssh", "check",
    "status", "journalctl", "systemctl", "pio", "chirp", "printer", "mkdir",
    "ls", "df", "cat", "uname", "hostname", "folder", "directory", "clean up",
)
_HINT = re.compile(r"\b(?:" + "|".join(TOOL_HINTS) + r")\b"
                   r"|(?:^|\s)[~.]?/\w|\b\w+\.(?:txt|md|py|sh|json|ya?ml|conf|log|csv|cpp|h)\b")
# "How to write a constitution" wants words. Given file tools, a small model starts writing a file.
_ADVICE = re.compile(r"^(?:(?:yes|ok|okay|sure|thanks|thank you)[,.!]? )?(?:please |can you |could you )?"
                     r"(?:tell me |explain |show me )?(?:how (?:to|do|does|can|could|should|would)|what should)\b")
# "Write a Python script that ..." is answered with the code in the chat, unless it says where to put it.
_CODE = re.compile(r"\b(?:write|give|show|make|create|draft)\b.*\b(?:script|program|function|code|sketch|class)\b")
_PLACE = re.compile(r"\b(?:save|run|install|put it|edit|folder|directory)\b"
                    r"|(?:^|\s)[~.]?/\w|\b\w+\.(?:py|sh|ino|cpp|h)\b")
PLAIN_RETRY = "Do not use a tool. Answer my last message in plain text."
OPTIONAL_TOOLS_NOTE = (
    "Tools are optional. Prefer a plain-text reply for discussion, questions, "
    "greetings, and short confirmations. Call a tool only to run a command or change a file."
)
DEGENERATE_RETRY = (
    "That was a short reply or greeting, not a request to write a file. "
    "Answer in plain text and continue the current task."
)
FILE_MARK = "\n\n[File: "  # what the page puts between the typed question and an attached file
_EDIT = re.compile(r"\b(?:edit|change|fix|update|add|replace|append|insert|"
                   r"remove|delete|rename|modify|patch|correct)\b", re.I)
_WRITES = re.compile(r"(?:(?:please|can you|could you)\s+)?(?:write|create|make|draft|save|put)\b", re.I)
_FILE_NAME = re.compile(r"(?<!\S)((?:~/|/)?(?:[\w.-]+/)*[\w-][\w.-]*\.[A-Za-z]{1,5})(?=[\s.,!?]|$)")
FILE_TEXT = ("Reply with the complete text to put in the file {path}, and nothing else: "
             "no introduction, no closing remark, no tool call.")
MAX_JOINED = 400
MAX_BACK = 4
MANY_WORDS = 8  # a message with more than this tells its own story
MIN_SHARED = 2  # words a long message shares with what came before to count as a follow-up
_NUM = re.compile(r"^\d{1,2}$")
# "carry on", "next steps", "that plan": a message that asks for more of the same subject, whatever words it uses.
_CONTINUES = re.compile(r"\b(?:continue|proceed|go ahead|carry on|keep going|go on|next steps?|steps? \d+|"
                        r"(?:the|this|that|your|our) plan)\b", re.I)
# "give me the complete list of hosts and ip addresses": the output itself is what was asked for, not a verdict
# about it. Asked for a ping sweep's results, a 4B wrote "14 hosts, including starlink.internal and several others".
_WANTS_OUTPUT = re.compile(
    r"\b(?:give|show|list|print|tell|paste|send)\b[^.?\n]{0,40}\b(?:results?|output|list|every|all|each|"
    r"hosts?|addresses|ips?|files?|lines?|names?)\b|\bwhat (?:hosts|addresses|ips|files|is on)\b|"
    r"\b(?:complete|full|whole|entire) (?:list|output|results?)\b", re.IGNORECASE)


# "Please run the commands", "proceed. you don't need to keep asking": the user said go. "Which commands do you want
# me to run?" is no answer to that.
_SAYS_GO = re.compile(
    r"\b(?:(?:run|execute|do|try) (?:it|that|this|them|the commands?|those commands?)|go ahead|proceed|just do it|"
    r"i (?:need|want) you to (?:scan|find|read|check|look|run|get|connect|open|test|see|search|install|fix)|"
    r"investigate|do(?:n'?t| not) (?:need to )?(?:keep )?ask(?:ing)?|you are authori[sz]ed|you're authori[sz]ed)\b",
    re.I)
MAX_ASKS_BACK = 600
# "Please tell me what you need me to do": the job itself is asked back, however much was run before it.
_ASKS_THE_JOB = re.compile(r"\b(?:which commands?|what (?:exactly )?(?:do |would )?you (?:want|need|would like|like)"
                           r"(?: me)? to (?:do|run))\b", re.I)


_WAITS_FOR_YOU = re.compile(
    r"\bi(?:'ll| will)? need to know\b|\bonce you (?:provide|confirm|tell|give|share)\b", re.IGNORECASE)


def asked_back(question: str, reply: str) -> bool:
    """Whether the user said to go ahead and only got a short question in return."""
    said = (reply or "").strip()
    if len(said) > MAX_ASKS_BACK or not _SAYS_GO.search((question or "").replace("\u2019", "'")):
        return False
    return "?" in said.rsplit("\n\n", 1)[-1] or asks_the_job(said) or bool(_WAITS_FOR_YOU.search(said))


def asks_the_job(reply: str) -> bool:
    """Whether a short reply asks the user what the job is."""
    return len(reply) <= MAX_ASKS_BACK and bool(_ASKS_THE_JOB.search(reply))


def wants_output(question: str) -> bool:
    """Whether the user asked for the command's output itself, not for a verdict about it."""
    return bool(_WANTS_OUTPUT.search(question or ""))


def normalize(text: str) -> str:
    cleaned = " ".join((text or "").strip().lower().split())
    return cleaned.rstrip("?.!,").strip()


def is_greeting(text: str) -> bool:
    return normalize(text) in GREETINGS


def is_short_followup(text: str) -> bool:
    word = normalize(text)
    if not word:
        return False
    if word in SHORT_WORDS or word in GREETINGS:
        return True
    return bool(_NUM.match(word))


def wants_edit(text: str) -> bool:
    return bool(_EDIT.search(text or ""))


def new_file_path(text: str) -> str:
    """The one file a message asks to have written, or ''. A bare name goes in the home folder."""
    typed = (text or "").partition(FILE_MARK)[0]
    names = _FILE_NAME.findall(typed)
    if len(names) != 1 or wants_edit(typed) or not _WRITES.match(typed.strip()):
        return ""
    return names[0] if names[0][0] in "~/" else f"~/{names[0]}"


def looks_tool_related(text: str) -> bool:
    typed = (text or "").partition(FILE_MARK)[0]  # an attached file's name is not a request to touch files
    low = " ".join(typed.lower().split())
    if _ADVICE.match(low) or (_CODE.search(low) and not _PLACE.search(low)):
        return False
    return bool(_HINT.search(low))


_COMPUTER = re.compile(
    r"\b(?:computers?|laptop|pc|servers?|p1|t480s?|zorin|los[- ]gatos|"
    r"mint (?:box|laptop|machine|host)|on (?:the )?mint|"
    r"raspberry pi|jetson|ember|ollama|nomad|docker|k3s|kubernetes|jenkins|linux|ubuntu|powershell|windows 1[01]|"
    r"disk|ssd|cpu|gpu|uptime|(?:free|much|of) (?:ram|memory)|network|wi-?fi|ip addresses?|ping|usb|"
    r"serial (?:port|monitor|console)|firmware|flash (?:the|my|it|this|a)|compile|sketch|esp32|arduino|git|repo|python|"
    r"npm|pip|(?:the|my|source|this) code|scripts?|programs?|apps?|software|config\w*|database|sqlite|"
    r"(?:the|a|an|this|that|my|new|text|log) files?|files|folders?|director(?:y|ies)|logs|"
    r"shell|bash|sudo|ssh|commands?|reboot|systemctl|journalctl|hostnames?|hosts|printer|chirp|codeplug|"
    r"(?:the|my) radio(?:'s)? (?:channels|memory)|df|ls|uname|mkdir|pio)\b"
    r"|(?:^|\s)[~.]?/\w|\b\w+\.(?:txt|md|py|sh|json|ya?ml|conf|log|csv|cpp|ino|h)\b")


PASTE_CHARS = 150
PASTE_LINES = 4
# "PS C:\\Users\\Matt> ssh ..." and the output under it: Matt pasted a terminal window with no question in it.
_PROMPT_LINE = re.compile(
    r"^[ \t]*(?:PS [A-Za-z]:\\|C:\\[\w\\]*>|\$ |# |>>> |\[sudo\]|[\w.-]+@[\w.-]+[:~][^\n]{0,40}[$#] )",
    re.MULTILINE)


def is_paste(text: str) -> bool:
    """A message that is mostly a terminal window someone copied in: output to read, not a job to do."""
    body = text or ""
    lines = [row for row in body.splitlines() if row.strip()]
    return len(body) >= PASTE_CHARS and len(lines) >= PASTE_LINES and bool(_PROMPT_LINE.search(body))


# Words of the user's own in a pasted window: "fix this", "why?", "what now". Without them nothing was asked.
_A_REQUEST = re.compile(r"\?|\b(?:fix|check|run|do|try|make|look|see|explain|tell|show|give|why|what|how|"
                        r"can you|please|help|sort|clean|stop|start|restart)\b", re.IGNORECASE)


def asks_nothing(text: str) -> bool:
    """A pasted terminal window with no words of the user's own: Ember reads it, and runs nothing."""
    if not is_paste(text):
        return False
    own = [row for row in (text or "").splitlines() if row.strip() and not _PROMPT_LINE.match(row)]
    return not any(_A_REQUEST.search(row) for row in own)


def about_computers(text: str) -> bool:
    """Whether a message is about something a command or a file could help with. Tomatoes are not."""
    typed = (text or "").partition(FILE_MARK)[0]
    return bool(_COMPUTER.search(" ".join(typed.lower().split())))


_BENCH = (r"lora|meshtastic|plcs?|ladder logic|pinout|microcontroller|firmware|3d print\w*|filament|circuit|coding|api|"
          r"(?:circuit|control|dev\w*|main|mother|bread|power|relay|driver) ?boards?")
_BOARD = re.compile(rf"\b(?:{_BENCH}|relays?|sensors?|boards?|code)\b", re.IGNORECASE)
# In a plan for a street, a board is a group of neighbors, a code is a word on the radio and a sensor is on a lamp.
# "Maybe some sort of a local security board?" was answered with "Do you have a microcontroller in mind?"
_BOARD_IN_A_PLAN = re.compile(rf"\b(?:{_BENCH})\b", re.IGNORECASE)
_RADIO = re.compile(r"\b(?:radios?|antennas?|frequenc(?:y|ies)|repeater|gmrs|ham)\b", re.IGNORECASE)


def _at_the_bench(text: str, planning: bool) -> bool:
    return about_computers(text) or bool((_BOARD_IN_A_PLAN if planning else _BOARD).search(text or ""))


def may_need_bench(question: str, opening: bool = False, planning: bool = False) -> bool:
    """False only for a question that stands on its own and is clearly not about code, boards or radios.

    opening: the first message of a chat, so an "it" in it cannot point back to earlier code or wiring.
    planning: the chat is about living without outside help. Radios are a part of that plan, not a bench job: with the
    bench rules in, a plan for a community told people to flash an ESP32 and ping google.com.
    """
    if _at_the_bench(question, planning):
        return True
    if planning:
        return False
    if _RADIO.search(question or ""):
        return True
    return not opening and leans_back(question, "")


def offer_tools(
    commands_on: bool, question: str, llama_forced: bool, working: bool = False, fresh: bool = False,
) -> bool:
    """Whether to offer commands.

    working: this chat has a project, or ran something in its last few turns, so "try it again" can mean a command.
    fresh: the message starts a subject of its own. With the Commands switch on, a chat that had been running
    commands answered a question about guarding a house as a machine job; a new subject that is not about
    computers is answered in plain words, and the switch still works for the next one that is.
    """
    if commands_on:
        return not fresh or about_computers(question)
    if is_short_followup(question) or is_greeting(question):
        return False
    if llama_forced and not looks_tool_related(question):
        return False
    if working:
        return True
    low = " ".join((question or "").partition(FILE_MARK)[0].lower().split())
    if _CODE.search(low) and not _PLACE.search(low):
        return False
    return about_computers(question)


# Written from scratch: library pages only cost time and pull the text off its subject.
_FROM_SCRATCH = re.compile(
    r"^(?:(?:please|can you|could you|help me|now)[ ,]+)*(?:write|draft|compose|create|make|give)\b(?: me| us)?"
    r".{0,60}\b(?:contract|agreement|letter|e-?mail|constitution|by-?laws|charter|resume|poem|song|story|speech|"
    r"(?:python|bash|shell|powershell|javascript|sql)\b.{0,20}(?:script|program|function|code))\b", re.IGNORECASE)
_POINTS_BACK = re.compile(
    r"\b(?:it|its|that|this|they|them|their|those|these|she|he|her|him|one)\b"
    r"|\b(?:the same|do the same|same (?:for|on|thing|again)|likewise|both|again|the rest|the others?|"
    r"each of (?:them|those)|as well)\b"
    r"|^(?:and|but|so|or|also|then|now|next|what if|what about|how about|why|instead)\b", re.IGNORECASE)
_PLAIN = frozenset({
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "for", "from", "with", "by", "is", "are",
    "was", "were", "be", "been", "do", "does", "did", "can", "could", "should", "would", "will", "have", "has", "had",
    "how", "what", "when", "where", "which", "who", "why", "much", "many", "often", "long", "my", "me", "we", "our",
    "you", "your", "need", "use", "get", "make", "if", "so", "not", "no", "any", "some", "there", "here", "just",
    "also", "then", "than", "about", "into", "out", "up", "down", "go", "take", "give", "keep", "put", "work", "way",
    "best", "good",
})


# "Yes, seems faster now" says something and asks nothing. The library answered it with a page about the future.
_REMARK = frozenset({
    "seem", "seems", "seemed", "look", "looks", "looked",
    "faster", "fast", "slower", "slow", "quick", "quicker", "better",
    "great", "nice", "fine", "cool", "awesome", "perfect", "wow", "love", "like", "liked", "works", "worked", "working",
    "now", "thanks", "thank", "yes", "yeah", "yep", "no", "nope", "ok", "okay", "sure", "right", "correct", "wrong",
    "funny", "interesting", "neat", "sweet", "impressive", "agree", "agreed", "true", "exactly", "done", "ready",
})
_REMARK_TOO = frozenset({
    "very", "really", "pretty", "more", "lot", "bit", "little", "still", "again", "already", "way", "that's",
    "it's", "i",
    "im", "i'm", "think", "guess", "me", "too", "even", "yet", "answer", "response", "reply", "job", "one", "ember",
    "that", "this", "it", "getting", "got", "see", "know", "oh", "ah", "man", "please",
})
MAX_REMARK_WORDS = 12


_MADE_UP = re.compile(
    r"^(?:(?:please|now|ok|can you|could you) )*(?:write|make up|tell|compose|invent|create|give)(?: (?:me|us|my \w+))?"
    r" (?:a|an|another|some|one)(?: [\w'-]+){0,3}? (?:play|poem|story|stories|song|joke|jokes|haiku|limerick|skit|tale"
    r"|rhyme|riddle|riddles|ballad|fable|sonnet|lullaby)\b", re.IGNORECASE)


def is_made_up(text: str) -> bool:
    """A play about two cats needs no book: the library handed over somebody else's cat story, and it was copied."""
    return bool(_MADE_UP.match(" ".join((text or "").split())))


def is_remark(text: str) -> bool:
    """A short comment with no question and no subject in it, so there is nothing to look up."""
    said = re.findall(r"[a-z0-9']+", (text or "").lower().replace("\u2019", "'"))
    if not said or len(said) > MAX_REMARK_WORDS or "?" in text:
        return False
    return any(w in _REMARK for w in said) and all(w in _REMARK or w in _REMARK_TOO or w in _PLAIN for w in said)


def _subject(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9-]+", (text or "").partition(FILE_MARK)[0].lower())
    return {w.rstrip("s") for w in words if w not in _PLAIN}


def earlier(conn: sqlite3.Connection, conv_id: int) -> list[str]:
    """The user's messages before the newest one, newest first."""
    rows = conn.execute(
        "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT ? OFFSET 1",
        (conv_id, MAX_BACK),
    ).fetchall()
    return [str(row[0]) for row in rows]


def ran_commands(conn: sqlite3.Connection, conv_id: int) -> bool:
    """Whether this chat has run a command. Then a message still about computers carries the same job on."""
    row = conn.execute(
        "SELECT 1 FROM actions WHERE conversation_id = ? AND status = 'ran' LIMIT 1", (conv_id,),
    ).fetchone()
    return row is not None


def leans_back(question: str, earlier: str) -> bool:
    """Whether a message only makes sense together with the one before it."""
    own = _subject(question)
    return len(own) <= 1 or bool(_POINTS_BACK.search((question or "").strip())) or bool(own & _subject(earlier))


# "Please run the commands", "you are authorized to run read only commands": leave to do what was asked before. With
# no command run yet, it counted as a new subject, and the model asked "what task are you referring to?".
_GO_WORDS = frozenset({
    "please", "run", "execute", "start", "try", "command", "commands", "script", "ahead", "proceed", "continue",
    "investigate", "authorized", "authorised", "allowed", "permission", "approved", "only", "read", "readonly",
    "read-only", "sudo", "tell", "let", "know", "ask", "asking", "don", "stop", "now", "necessary", "needed",
    "required", "first", "all", "whatever", "want", "yourself",
})


def _only_says_go(question: str) -> bool:
    """Whether a message gives leave to go on and names nothing of its own."""
    return not _subject(question) - {w.rstrip("s") for w in _GO_WORDS}


def turned_page(question: str, earlier: list[str], last_reply: str = "", working: bool = False) -> bool:
    """Whether this message starts a subject of its own, so the turns before it would only mislead.

    A chat about scanning the network was still in front of a question about guarding a house, and the model
    answered as the network assistant it had been: "I cannot provide a fortification plan." A message belongs to
    what came before when it points back, or shares what it is about with the last reply or the last questions.
    earlier: the user's earlier messages, newest first.
    working: this chat has run commands, so a message still about computers, or asking for output, is the same
    job carried on. "Give me the complete list of hosts and ip addresses" shares no word with the sweep that
    found them, and the list was thrown away with the rest of the chat.
    """
    if not earlier or is_short_followup(question) or is_greeting(question) or is_remark(question):
        return False
    if _CONTINUES.search(question or "") or _points_back(question) or _only_says_go(question):
        return False
    if working and (about_computers(question) or wants_output(question)):
        return False
    if len(_subject(question)) <= 1:  # "what version?" is the rest of the question before it
        return False
    return not any(_shares(question, text) for text in (last_reply, *earlier[:2]))


MAX_WALK = 6


def off_machines(
    question: str, earlier: list[str], last_reply: str = "", working: bool = False, planning: bool = False,
) -> bool:
    """Whether the chat has left the computers for a subject of its own, and this message is still about that.

    Walks back from this message to the one that turned the page. A computer on the way means it has not.
    planning: this chat is about living without outside help, where a board can be a group of people. With no computer
    anywhere in it, it never was about them: a plan for guarding a street came with LoRa boards in it, because the
    first question of a chat with Commands on was sent with every tool and project.
    """
    said = [question, *earlier[:MAX_WALK]]
    for at, text in enumerate(said):
        if _at_the_bench(text, planning):
            return False
        if turned_page(text, said[at + 1:], last_reply if at == 0 else "", working):
            return True
    return planning


# "Elaborate on each level", "what you wrote looks more like a framework": the subject is Ember's own last answer.
# Looked up in the library, these brought pages on chip design and school levels, and minutes of reading.
_OWN_TEXT = re.compile(
    r"^(?:\d{1,2}[.)]\s*)?(?:(?:please|can you|could you|no|yes|ok|okay|now|i (?:need|want) you to)[ ,]+){0,4}"
    r"(?:elaborate|expand on|re-?write|reword|rephrase|redo|revise|reformat|shorten|highlight)\b"
    r"|\bwhat you (?:wrote|said|gave me|made)\b|\b(?:well|better)[ -]written\b", re.IGNORECASE)


def about_own_text(question: str, earlier: list[str]) -> bool:
    """Whether a message asks for Ember's last answer to be worked on, so there is nothing to look up."""
    return bool(earlier) and bool(_OWN_TEXT.search((question or "").partition(FILE_MARK)[0].strip()))


def _points_back(question: str) -> bool:
    """A word like "it" or "the same" carries a message back to the one before it, in a short message.

    In a long one it is part of its own story: "my wife cut her hand" is not about the last question.
    """
    return bool(_POINTS_BACK.search((question or "").strip())) and len(_subject(question)) <= MANY_WORDS


def _shares(question: str, text: str) -> bool:
    """Whether the two are about the same thing. A long message must share more than one word to count."""
    own, theirs = _subject(question), _subject(text)
    if not own or not theirs:
        return False
    need = 1 if len(own) <= MANY_WORDS else MIN_SHARED
    return len(own & theirs) >= need


def search_text(question: str, earlier: list[str]) -> str:
    """What to look up: a follow-up is searched together with the question it follows. earlier: newest first."""
    return "" if _FROM_SCRATCH.search((question or "").strip()) else in_full(question, earlier)


def in_full(question: str, earlier: list[str]) -> str:
    """A follow-up with the question it follows, so that "it is 240 volts" keeps its 30 amps. earlier: newest first."""
    if not earlier or not leans_back(question, earlier[0]) or len(question) > MAX_JOINED:
        return question
    start = earlier[0]
    for older in earlier[1:MAX_BACK]:
        if not leans_back(start, older):
            break
        start = older
    start = start.partition(FILE_MARK)[0].strip()
    return f"{start[:MAX_JOINED]} {question}".strip()


def kb_search_query(question: str, goal: str, prior: str) -> str | None:
    """Return the query to search, or None to skip KB on a short reply."""
    if not is_short_followup(question) and not is_greeting(question):
        return question
    if (goal or "").strip():
        return goal.strip()[:500]
    if (prior or "").strip() and not is_short_followup(prior) and not is_greeting(prior):
        return prior.strip()[:500]
    return None


def anchor_line(question: str, open_question: str, goal: str) -> str:
    if not is_short_followup(question) or is_greeting(question):
        return ""
    asked = (open_question or "the previous question").strip()[:200]
    task = (goal or "the current conversation").strip()[:200]
    return f'The user is answering your previous question: "{asked}". Continue the active task: "{task}".'


def echo_word(question: str) -> str:
    return normalize(question)


def is_degenerate_write(question: str, path: str, content: str) -> bool:
    """True when a short reply produced a write_file that only echoes that reply."""
    if not is_short_followup(question) and not is_greeting(question):
        return False
    word = echo_word(question)
    if not word:
        return False
    body = " ".join((content or "").strip().lower().split())
    name = (path or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if body in {word, (question or "").strip().lower()}:
        return True
    return name in {f"{word}.txt", f"{normalize(question)}.txt"}
