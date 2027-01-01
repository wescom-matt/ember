"""Commands that were typed in an answer and never run.

Some models write "let's run it" and the command, but no tool call, so nothing happens. Here the command is read from
the text. It then goes through the same check as any other: read-only runs, anything else waits for a click.
"""

from __future__ import annotations

import re

from ember import classifier, config
from ember.followup import normalize

_SHELLS = r"(?:bash|sh|shell|console|zsh|powershell|ps1|terminal|cmd)?"
_BLOCK = re.compile(rf"^```{_SHELLS}[ \t]*\n([^\n]+)\n```[ \t]*$", re.MULTILINE | re.IGNORECASE)
_ANY_BLOCK = re.compile(r"^```.*?^```[ \t]*$", re.MULTILINE | re.DOTALL)
_INLINE = re.compile(r"(?<!`)`([^`\n]{2,400})`(?!`)")
_KNOWN = frozenset(w.lower() for names in (classifier.LINUX_KNOWN, classifier.LINUX_RISKY, classifier.WIN_KNOWN,
                                           classifier.WIN_RISKY) for w in names) | {"sudo"}
_DO = r"(?:run|check|execute|try|start|use|look|do|list|see)"
_WILL = r"(?:i'll|i will|i am going to|i'm going to|let me|let's|let us|running|i need to|i should)"
_LEADS = re.compile(rf"\b{_WILL}\b[^\n`]{{0,120}}$", re.IGNORECASE)
_MEANS_IT = re.compile(rf"\b{_WILL}\b[^.\n`]{{0,60}}\b{_DO}\b|\blet's run it\b", re.IGNORECASE)
_LABEL = re.compile(r"\bcommand\b\W{0,8}$", re.IGNORECASE)
_RUN_AFTER = re.compile(r"^[^`]{0,200}\blet'?s run (?:it|that|this)\b", re.IGNORECASE)
_YOURS = re.compile(r"\b(?:you (?:can|could|should|may|might|need|would|have to|must)|yourself|do not|don't|"
                    r"never|avoid)\b[^.\n]{0,80}$", re.IGNORECASE)
_AHEAD = r"(?:yes|yeah|yep|ok|okay|sure|please|go ahead|and|then|now|alright|great|good)"
_RUN_IT = re.compile(
    rf"(?:{_AHEAD}[ ,.!]*){{0,4}}(?:let'?s |you can |can you |could you |go ahead and |just )?(?:run|execute|try|do) "
    r"(?:it|that|this|(?:the|that|this) command)(?: (?:on|for) (?P<on>[a-z0-9][a-z0-9 _.-]{0,39}?))?"
    r"(?:[ ,]+(?:now|please|again|for me|then))*")
_YES = frozenset({"yes", "y", "yeah", "yep", "ok", "okay", "sure", "go ahead", "do it", "proceed", "please",
                  "yes please", "please do", "yes go ahead", "yes, go ahead", "go for it"})
_OFFER = re.compile(r"\b(?:want|like|shall|should|may|can)\b[^?\n]{0,200}\b(?:run|check|try|execute|do)\b[^?]{0,200}\?",
                    re.IGNORECASE)


# A program given by its full path: "/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe -version". Only where programs live, so
# that `/etc/fstab` in a sentence is never taken for a command.
_PROGRAM_PATH = re.compile(r"^(?:/mnt/[a-z]/|/usr/(?:local/)?s?bin/|/bin/|/sbin/|/opt/|~/bin/)[\w./ ()+-]{1,160}$")


def _is_command(text: str) -> bool:
    words = text.strip().removeprefix("$ ").split()
    if not words or len(text) > config.MAX_COMMAND_CHARS:
        return False
    return words[0].lower() in _KNOWN or bool(_PROGRAM_PATH.match(words[0]))


def _found(text: str) -> list[tuple[int, int, str]]:
    """(start, end, command) for each command in a text, in order. Blocks of several lines are scripts, not commands."""
    blocks = [(m.start(), m.end(), m.group(1)) for m in _BLOCK.finditer(text)]
    plain = _ANY_BLOCK.sub(lambda m: " " * len(m.group(0)), text)
    inline = [(m.start(), m.end(), m.group(1)) for m in _INLINE.finditer(plain)]
    return [(a, b, c.strip().removeprefix("$ ").strip()) for a, b, c in sorted(blocks + inline) if _is_command(c)]


def promised(text: str) -> str:
    """The first command a reply says it is about to run, or ''. One it suggests to the reader is not that."""
    means_it = bool(_MEANS_IT.search(text))
    for start, end, command in _found(text) if means_it else []:
        before = text[max(0, start - 200):start]
        if _YOURS.search(before):
            continue
        if _LEADS.search(before) or _LABEL.search(before) or _RUN_AFTER.search(text[end:end + 260]):
            return command
    return ""


def only_command(text: str) -> str:
    """The command in a reply when there is just one; with several it is not clear which is meant."""
    commands = {command for _a, _b, command in _found(text)}
    return commands.pop() if len(commands) == 1 else ""


def asked_to_run(question: str, last_reply: str) -> tuple[str, str]:
    """(command, computer) when the user says "run it" about the last reply. The computer is '' unless named."""
    low = normalize(question)
    asked = _RUN_IT.fullmatch(low)
    if not asked and not (low in _YES and _OFFER.search(last_reply[-600:])):
        return "", ""
    command = only_command(last_reply)
    return (command, (asked.group("on") or "").strip() if asked else "") if command else ("", "")


def offered_call(reply: str) -> str:
    """The command a reply ends by offering to run, or "".

    "Would you like me to run `nmap -sn ...`?" is a dead end: the user said what they wanted one message ago.
    Ember runs it instead, and a command that changes anything still waits for the Approve button.
    """
    tail = reply.rstrip()[-600:]
    if not tail.endswith("?") or not _OFFER.search(tail):
        return ""
    return only_command(reply)


# "To check its version, run:" and then the command: the user asked Ember for the answer, not for the command.
# Never run what the reply warns against.
_NOT_OURS = re.compile(r"\b(?:never|do not|don't|avoid|would (?:destroy|wipe|erase)|dangerous|careful)\b"
                       r"[^.\n]{0,100}$", re.IGNORECASE)
# The sentence may end in a full stop and then hand the command over on the next line: "I will try to locate
# the binary to run it directly." and under it `which nmap`.
_HANDS_OVER = re.compile(
    r"\b(?:run|execute|try(?: running)?|check(?: it)?(?: with)?|use|locate|find|get it with)\b"
    r"[^.\n`]{0,60}[.:]?\s*$",
    re.IGNORECASE)


def handed_over(reply: str) -> tuple[str, str]:
    """(command, the reply without the hand-over) when a reply ends by giving the user one command to run."""
    found = _found(reply)
    if not found or reply.rstrip().endswith("?"):
        return "", ""
    start, end, command = found[-1]
    if reply[end:].strip():  # the command has to be the last thing in the reply, the thing handed over
        return "", ""
    before = reply[:start].rstrip()
    tail = before[-200:]
    # "Scanning 10.0.0.0/24 on Los Gatos:" introduces the command just as "run:" does.
    if not (_HANDS_OVER.search(tail) or tail.endswith(":")) or _NOT_OURS.search(tail):
        return "", ""
    cut = max(before.rfind(". "), before.rfind("\n\n"), before.rfind("! "), before.rfind("? "))
    return command, (before[:cut + 1].strip() if cut > 0 else before.strip())


def without_offer(reply: str) -> str:
    """The reply without the question at the end that Ember is about to answer by running the command."""
    body = reply.rstrip()
    cut = max(body.rfind(". "), body.rfind("\n"), body.rfind("! "))
    return (body[:cut + 1].rstrip() if cut > 0 else body).rstrip()


def call(command: str, reason: str, on: str = "") -> dict[str, object]:
    """The tool call the model should have made."""
    arguments = {"command": command, "reason": reason, "on": on or "chat"}
    return {"function": {"name": "run_command", "arguments": arguments}}
