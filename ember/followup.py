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
    "run ", "command", "shell", "bash", "install", "restart", "sudo", "write ",
    "file", "edit ", "compile", "flash", "build", "disk", "log", "ssh", "check ",
    "status", "journalctl", "systemctl", "pio ", "chirp", "printer", "mkdir",
    " ls", "df ", "cat ", "uname", "hostname", "list files", "clean up",
)
OPTIONAL_TOOLS_NOTE = (
    "Tools are optional. Prefer a plain-text reply for discussion, questions, "
    "greetings, and short confirmations. Call a tool only to run a command or change a file."
)
DEGENERATE_RETRY = (
    "That was a short reply or greeting, not a request to write a file. "
    "Answer in plain text and continue the current task."
)
_NUM = re.compile(r"^\d{1,2}$")
_PUNCT = re.compile(r"[?.!,]+$")


def normalize(text: str) -> str:
    cleaned = " ".join((text or "").strip().lower().split())
    return _PUNCT.sub("", cleaned).strip()


def is_greeting(text: str) -> bool:
    return normalize(text) in GREETINGS


def is_short_followup(text: str) -> bool:
    word = normalize(text)
    if not word:
        return False
    if word in SHORT_WORDS or word in GREETINGS:
        return True
    return bool(_NUM.match(word))


def looks_tool_related(text: str) -> bool:
    low = f" {(text or '').lower()} "
    return any(hint in low for hint in TOOL_HINTS)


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
