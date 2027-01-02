"""Which networks a computer is actually on.

Asked to scan "the 10 network", a model wrote 192.168.10.0/24, scanned it, found nothing, and the summary
carried the made-up network into the next turn. A computer knows its own addresses, so Ember asks it.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Callable

from ember.runner import RunResult

Look = Callable[[str, int], RunResult]

LOG = logging.getLogger("ember.netfacts")
LOOK_SEC = 20
MAX_NETS = 4
MAX_SHOWN = 6
LOOK = ("ip -o -4 addr show scope global 2>/dev/null | awk '{print $4}'; "
        "test -x /mnt/c/Windows/System32/ipconfig.exe && /mnt/c/Windows/System32/ipconfig.exe 2>/dev/null "
        "| grep -i 'IPv4' | awk -F: '{print $2}'")
WIN_LOOK = "ipconfig | Select-String IPv4"
_CIDR = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})(?![\w.])")
_ADDR = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,2}))?(?![\w.])")
_SCANS = re.compile(r"\b(?:nmap|arp-scan|fping|masscan|ping)\b", re.IGNORECASE)


def _network(text: str) -> ipaddress.IPv4Network | None:
    try:
        return ipaddress.ip_network(text, strict=False)  # type: ignore[return-value]
    except ValueError:
        return None


def asked_nets(command: str) -> list[ipaddress.IPv4Network]:
    """The whole networks a command names, such as 192.168.1.0/24. A single address is not one."""
    out: list[ipaddress.IPv4Network] = []
    for text in _CIDR.findall(command or "")[:MAX_NETS]:
        net = _network(text)
        if net is not None and net.num_addresses > 1 and net not in out:
            out.append(net)
    return out


_NMAP_PART = re.compile(r"\bnmap\b[^;|&\n]*", re.IGNORECASE)
_WHOLE_RANGE = re.compile(r"(?<![\w.,/-])(\d{1,3}(?:\.\d{1,3}){2})\.(?:[01]-25[45]|\*)(?![\w.,/*-])")
_JOINED = re.compile(r"(?<=[\d*]),(?=\d{1,3}(?:\.[\d*-]+){3}(?![\w.]))")
_LIST_OPTION = re.compile(r"(?:--[\w-]+|-[DSbe])[ =]$")  # "--exclude 192.168.1.1,192.168.1.2" takes commas


def _tidy_part(part: str) -> str:
    words = re.split(r"(\s+)", part)
    for at, word in enumerate(words):
        before = "".join(words[max(0, at - 2):at])
        if not word.startswith("-") and not _LIST_OPTION.search(before):
            words[at] = _JOINED.sub(" ", word)
    text = _WHOLE_RANGE.sub(r"\1.0/24", "".join(words))
    return _CIDR.sub(lambda found: str(_network(found.group(1)) or found.group(1)), text)


def tidy_targets(command: str) -> str:
    """The same nmap scan with its networks written the ordinary way.

    "192.168.1.1-254,10.0.0.1-254" is no target to nmap: it scans nothing and reports "0 hosts up", which a model
    read as an empty network. 192.168.1.1/24 does work, but hid the network from the checks below.
    """
    return _NMAP_PART.sub(lambda found: _tidy_part(found.group(0)), command or "")


def wants_nets(command: str) -> bool:
    """Whether this command is worth checking: it sweeps a whole network it named."""
    return bool(_SCANS.search(command or "")) and bool(asked_nets(command))


# "both the 192 and the 10 network": a network named by part of its address. The model guessed 192.168.10.0/24.
_LOOSE = re.compile(r"\b(?:the\s+)?(\d{1,3})(?:\.x{1,3}|\.\*)?\s*(?:network|net|subnet|range|side)\b",
                    re.IGNORECASE)
_LOOSE_PAIR = re.compile(r"\bboth\s+(?:the\s+)?(\d{1,3})\s+and\s+(?:the\s+)?(\d{1,3})\b", re.IGNORECASE)
ASK_FIRST = (
    "\n[Ember: the user named a network by part of its address. Do not guess the rest of it. Run "
    "`ip -o -4 addr show scope global` on that computer first (and ipconfig.exe if it has a Windows side), and "
    "use the networks it really has.]"
)


def named_loosely(text: str) -> bool:
    """Whether a message names a network by part of its address, such as "the 10 network"."""
    body = text or ""
    if asked_nets(body):
        return False
    return bool(_LOOSE.search(body) or _LOOSE_PAIR.search(body))


def loose_numbers(text: str) -> list[str]:
    """The numbers a message names a network by: "both the 192 and the 10 network" gives ["192", "10"]."""
    out: list[str] = []
    pair = _LOOSE_PAIR.search(text or "")
    for number in ([*pair.groups()] if pair else []) + _LOOSE.findall(text or ""):
        if number not in out:
            out.append(str(number))
    return out[:MAX_NETS]


def meant_nets(mine: list[ipaddress.IPv4Network], numbers: list[str]) -> list[ipaddress.IPv4Network]:
    """For each number, the first ordinary-sized network of the computer's own that starts with it."""
    out: list[ipaddress.IPv4Network] = []
    for number in numbers:
        own = [net for net in mine if str(net).split(".", 1)[0] == number and net.num_addresses <= MAX_SWEEP]
        out += own[:1]
    return out


def _put(text: str, old: ipaddress.IPv4Network, new: str) -> str:
    """The text with one network written differently, and no other address touched."""
    return re.sub(rf"(?<![\w.]){re.escape(str(old))}(?!\d)", new, text)


def instead_of_the_guess(command: str, mine: list[ipaddress.IPv4Network], numbers: list[str]) -> str:
    """The same scan over the networks the user meant, or "" when it already covers them.

    Asked for "both the 192 and the 10 network", a model wrote 192.168.10.0/24 for the second one, or all sixteen
    million addresses of 10.0.0.0/8, or left it out. The computer is on 10.0.0.0/24, and says so.
    """
    meant = meant_nets(mine, numbers)
    fixed = command or ""
    for net in asked_nets(fixed):
        real = any(net.overlaps(own) for own in mine)
        if not meant or (real and net.num_addresses <= MAX_SWEEP):
            continue
        inside = [own for own in meant if own.subnet_of(net)]
        missing = [own for own in meant if not any(own.overlaps(done) for done in asked_nets(fixed))]
        fixed = _put(fixed, net, str((inside or missing or meant)[0]))
    left_out = [own for own in meant if not any(own.overlaps(done) for done in asked_nets(fixed))]
    if left_out and len(numbers) > 1 and asked_nets(fixed) and re.search(r"\bnmap\b", fixed, re.IGNORECASE):
        last = asked_nets(fixed)[-1]  # nmap takes several networks in one command
        fixed = _put(fixed, last, " ".join(str(net) for net in [last, *left_out]))
    return fixed if fixed != (command or "") else ""


_SENTENCE_END = re.compile(r"[.!?](?=\s|$)|\n")  # not the full stops inside an address
MAX_CUT = 400


_ANY_NET = re.compile(r"(?<![\w.])(\d{1,3}\.\d{1,3}\.\d{1,3})\.(?:\d{1,3}/\d{1,2}|x{1,3}|X|\*)(?![\w.]*\d)")
_BOTH = r"(?:both\s+)?(?:the\s+)?{a}(?:\s+networks?)?\s*(?:,|and|&)\s*(?:the\s+)?{b}(?:\s+(?:networks|subnets|ranges))?"
_EMPTY_FENCE = re.compile(r"```\w*\s*```\n?")
MAX_SEEN = 400


def _said_nets(text: str) -> list[tuple[str, ipaddress.IPv4Network]]:
    """Every network a text names, as written: "192.168.10.0/24" and also "192.168.10.x"."""
    out: list[tuple[str, ipaddress.IPv4Network]] = []
    for found in _ANY_NET.finditer(text or ""):
        written = found.group(0)
        net = _network(written if "/" in written else f"{found.group(1)}.0/24")
        if net is not None and net.num_addresses > 1 and all(written != old for old, _net in out):
            out.append((written, net))
    return out[:MAX_SHOWN]


def _without(text: str, written: str, kept: list[str]) -> str:
    """The text without one network: "both A and B networks" becomes "the A network", else its sentence goes."""
    for other in kept:
        for a, b in ((other, written), (written, other)):
            pair = re.compile(_BOTH.format(a=re.escape(a), b=re.escape(b)), re.IGNORECASE)
            if pair.search(text):
                return pair.sub(f"the {other} network", text, count=1)
    at = text.find(written)
    ends = [found.end() for found in _SENTENCE_END.finditer(text, 0, at)]
    after = _SENTENCE_END.search(text, at)
    begin, stop = ends[-1] if ends else 0, after.end() if after else len(text)
    return text[:begin] + text[stop:] if at >= 0 and stop - begin <= MAX_CUT else text


def only_what_was_scanned(reply: str, commands: list[str], known: str = "", guesses: list[str] | None = None) -> str:
    """The reply without a network that no command scanned.

    The name usually stands in the sentence the model wrote before Ember corrected its scan, so it becomes the
    network that was scanned in its place. When there is none to put there, it is taken out.
    known: what the user wrote and the computers answered. A network with an address in there is real.
    guesses: "10" of "the 10 network". Given when nothing was scanned: then only 192.168.10.x, made from it, goes.
    """
    done = [net for command in commands if wants_nets(command) for net in asked_nets(command)]
    real = [ipaddress.ip_address(a) for a, _ in _ADDR.findall(known)[-MAX_SEEN:] if _network(a) is not None]
    text = reply or ""
    for written, net in _said_nets(text):
        if any(net.overlaps(own) for own in done) or any(address in net for address in real):
            continue
        parts = written.split(".")
        if not done and (parts[2] not in (guesses or []) or parts[0] == parts[2]):
            continue
        unsaid = [own for own in done if str(own) not in text]
        if len(unsaid) == 1 and "/" in written:
            text = _put(text, net, str(unsaid[0]))
            continue
        text = _without(text, written, [w for w, other in _said_nets(text) if any(other.overlaps(o) for o in done)])
    return _EMPTY_FENCE.sub("", text).strip() or (reply or "")


MAX_SWEEP = 1024  # addresses a sweep may cover before Ember asks first: a /22
TOO_WIDE = "sweeps {count:,} addresses ({nets}); a house network is 256"


def too_wide(command: str) -> str:
    """Why a sweep needs asking first: it covers far more than any network here, or "" when it is ordinary."""
    if not _SCANS.search(command or ""):
        return ""
    big = [net for net in asked_nets(command) if net.num_addresses > MAX_SWEEP]
    if not big:
        return ""
    return TOO_WIDE.format(count=sum(net.num_addresses for net in big),
                           nets=", ".join(str(net) for net in big[:2]))


def own_nets(output: str) -> list[ipaddress.IPv4Network]:
    """The networks a computer's own addresses sit on, from `ip -o -4 addr` or ipconfig."""
    out: list[ipaddress.IPv4Network] = []
    for addr, bits in _ADDR.findall(output or "")[:2 * MAX_SHOWN]:
        if addr.startswith("127."):
            continue
        net = _network(f"{addr}/{bits or 24}")
        if net is not None and net not in out:
            out.append(net)
    return out[:MAX_SHOWN]


def note(spec_os: str, spec_name: str, command: str, look: Look) -> str:
    """A line for the model when a command sweeps a network the computer is not on, else ""."""
    asked = asked_nets(command)
    if not asked:
        return ""
    try:
        result = look(WIN_LOOK if spec_os == "windows" else LOOK, LOOK_SEC)
    except (OSError, RuntimeError) as exc:  # a lookup must never cost the user their answer
        LOG.warning("could not read the networks of %s: %s", spec_name, exc)
        return ""
    mine = own_nets(result.output or "")
    if not mine:
        return ""
    stray = [net for net in asked if not any(net.overlaps(own) for own in mine)]
    if not stray:
        return ""
    names = ", ".join(str(net) for net in mine)
    missed = ", ".join(str(net) for net in stray)
    return (f"\n[ember: {spec_name} is on {names}, and on nothing else. {missed} is not one of its networks, so "
            "nothing there can answer. Use one of the networks above, or ask the user which one they mean. "
            "Do not repeat the made-up one.]")
