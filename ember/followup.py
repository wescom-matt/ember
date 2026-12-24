"""Short replies, greetings, tool-turn gating, and KB query rewrite.

Llama 3.1's Ollama tool template wraps the last user message in a forced JSON
function-call prompt. Plain chat and short confirmations must not attach tools
on those models. Short follow-ups are also a poor knowledge-base query.
"""

from __future__ import annotations

import re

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
_NUM = re.compile(r"^\d{1,2}$")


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


def offer_tools(commands_on: bool, question: str, llama_forced: bool) -> bool:
    """Commands toggle keeps full tools. Otherwise skip greetings and Llama chat."""
    if commands_on:
        return True
    if is_short_followup(question) or is_greeting(question):
        return False
    return not llama_forced or looks_tool_related(question)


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
