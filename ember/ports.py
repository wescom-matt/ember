"""What a list of USB devices and serial ports says, read carefully.

Asked to find a scanner, a 4B looked for /dev/ttyUSB* on the Linux side of a Windows computer, found nothing and
stopped there. Then it was shown two ports, one with "IC-7300" in its own ID, and it called that one the scanner.
Ember reads such a list itself and hands the model the plain facts: what each port names itself, and what is not
known.
"""

from __future__ import annotations

import re
import sqlite3

from ember import notfound, winside
from ember.runner import RunResult

MAX_PORTS = 8
_LINUX_PORTS = re.compile(r"/dev/(?:tty(?:USB|ACM)|serial\b)")
# "ls /dev/ttyUSB*", "ls /dev/tty*", "ls /dev", "dmesg | grep -i usb": each of them looks for a plugged-in port.
_LISTS_PORTS = re.compile(
    r"(?:^|[;&|]\s*|sudo )(?:(?:ls|find)\b[^;&|]*/dev(?:/(?:tty|serial)\S*|/?(?=\s|$))|dmesg\b.*\b(?:usb|tty))",
    re.IGNORECASE)
_COM = re.compile(r"\((COM\d{1,3})\)")
_USB_ID = re.compile(r"VID_([0-9A-F]{4})[&+]PID_([0-9A-F]{4})(?:[&+\\]([^\s\"',]{1,80}))?", re.IGNORECASE)
_BY_ID = re.compile(r"\busb-(\S{3,120}?)-if\d\d\S* -> \S*/(tty(?:USB|ACM)\d{1,3})\b")
# "usb-FTDI_FT232R_USB_UART_A50285BI" is a cable and its number. "usb-Silicon_Labs_CP2102_IC-7300_02047149" is a radio.
_ONLY_CABLE = re.compile(r"FTDI|FT\d{3}|CP210|CH34\d|1a86|Prolific|PL2303|USB.?Serial|USB.?UART", re.IGNORECASE)
_MODEL = re.compile(r"(?:^|_)[A-Za-z]{1,5}-\d{2,5}[A-Za-z]{0,3}(?:_|$)")
_BARE = re.compile(r"^/dev/(tty(?:USB|ACM)\d{1,3})\s*$", re.MULTILINE)
# The chip in the cable or the radio, by the maker's number that every USB device carries.
_MAKERS = {"0403": "FTDI", "10C4": "Silicon Labs", "1A86": "WCH", "067B": "Prolific", "2341": "Arduino",
           "0483": "STMicroelectronics", "239A": "Adafruit", "303A": "Espressif", "04D8": "Microchip"}
# "IC-7300_02047149" is a name and a serial number. "BG04WXIHA" is only the cable's serial number, and
# "6&68A3B9D&0&0000" is a number that Windows made up.
_NAMED = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,15}[-_ ][A-Za-z0-9][\w -]{1,60}$")


def _named(serial: str) -> str:
    """The name a device gives itself in its ID, or ""."""
    text = serial.split("\\")[0].strip()
    return text if "&" not in text and _NAMED.match(text) and re.search(r"\d", text) else ""


def _windows_ports(output: str) -> list[tuple[str, str, str]]:
    """(port, maker, the device's own name) for each COM port in a list from Windows."""
    out = []
    for line in output.splitlines():
        port, usb = _COM.search(line), _USB_ID.search(line)
        if port and usb:
            out.append((port.group(1), _MAKERS.get(usb.group(1).upper(), ""), _named(usb.group(3) or "")))
    return out[:MAX_PORTS]


def _linux_ports(output: str) -> list[tuple[str, str, str]]:
    """The same for Linux's /dev/serial/by-id, where the whole ID is in the link's name."""
    return [(port, "", "" if _ONLY_CABLE.search(text) and not _MODEL.search(text) else text.replace("_", " "))
            for text, port in _BY_ID.findall(output)][:MAX_PORTS]


def every(output: str) -> dict[str, str]:
    """Each USB port in a list, from either side, with the name its device gives itself, or ""."""
    out = {port: name for port, _maker, name in _windows_ports(output) + _linux_ports(output)}
    for port in _BARE.findall(output):
        out.setdefault(port, "")
    return dict(list(out.items())[:MAX_PORTS])


def _line(port: str, maker: str, name: str) -> str:
    chip = f"a {maker} USB-to-serial chip" if maker else "a USB-to-serial chip"
    if name:
        return f"{port}: its own ID names it {name}."
    return (f"{port}: {chip}. The ID does not name what is connected to it; "
            "the letters in it are the cable's own number.")


def read(output: str) -> str:
    """The facts in a list of devices, as a note for the model, or ""."""
    found = _windows_ports(output or "") or _linux_ports(output or "")
    if not found:
        return ""
    facts = " ".join(_line(*port) for port in found)
    nameless = [port for port, _maker, name in found if not name]
    said = f"\n[ember: read from this list: {facts} A port belongs to the device its ID names and to no other. "
    if not nameless:
        return f"{said}So a device that is not named here is not connected.]"
    # Two runs of three said "the scanner is not connected, plug it in" with its cable in the list.
    return (f"{said}Something is connected through {' and '.join(nameless)}, and a cable never says what. So a device "
            f"the user has plugged in and that is not named here is most likely on {' or '.join(nameless)}. Say that, "
            "and that it is not confirmed yet. Do not say it is not connected, and do not list the devices again.]")


ASK_IT = (
    "\n[ember: to be sure, let the device say what it is. Run: ember device find \"MAKER MODEL\" --on \"{host}\" "
    "with the model the user named. It finds the port and the speed by itself and only reads.]")


def note(spec_os: str, spec_name: str, command: str, result: RunResult, has_windows: bool) -> str:
    """What Ember adds to a look at the USB devices or serial ports, or ""."""
    if spec_os != "windows" and has_windows and nothing_on_linux(command, result):
        return notfound.windows_way(spec_name, "lsusb", "usb serial ports do not show on the Linux side")
    said = read(result.output or "")
    return said + ASK_IT.format(host=spec_name) if "most likely on" in said else said


def nothing_on_linux(command: str, result: RunResult) -> bool:
    """Whether a look for serial ports under /dev came back empty."""
    if winside.POWERSHELL in (command or "") or not _LISTS_PORTS.search(command or ""):
        return False
    listed = [line for line in (result.output or "").splitlines() if "No such file" not in line]
    return not any(_LINUX_PORTS.search(line) for line in listed)


# ---------- which device a port belongs to, for the rest of the chat ----------

_A_PORT = re.compile(r"\bCOM\d{1,3}\b|\btty(?:USB|ACM)\d{1,3}\b")
MAX_LISTS = 20


def seen(conn: sqlite3.Connection, conv_id: int, host: str = "") -> dict[str, str]:
    """Every port that a list in this chat showed, with the name the device gives itself, or "". Newest list first."""
    rows = conn.execute(
        "SELECT output FROM actions WHERE conversation_id = ? AND status = 'ran' AND (? = '' OR target_name = ?) "
        "ORDER BY id DESC LIMIT ?", (conv_id, host, host, MAX_LISTS)).fetchall()
    out: dict[str, str] = {}
    for row in rows:
        text = str(row["output"] or "")
        for port, _maker, name in _windows_ports(text) or _linux_ports(text):
            out.setdefault(port, name)
    return out


def _model_in(name: str) -> str:
    """"7300" of "IC-7300_02047149": the part of a device's own name that a person would use."""
    found = re.search(r"\d{2,}", name.replace("_", " ").split(" ")[0])
    return found.group(0) if found else name.casefold()


def same_model(name: str, device: str) -> bool:
    """Whether the name a port gives itself has the model of a device in it."""
    words = [w for w in re.findall(r"[a-z0-9-]+", device.casefold()) if re.search(r"\d", w)]
    bare = re.sub(r"[^a-z0-9]", "", name.casefold())
    return any(re.sub(r"[^a-z0-9]", "", word) in bare for word in words)


def other_device(known: dict[str, str], command: str, asked: str) -> str:
    """Why a command is meant for the wrong device, or "".

    Asked to read a scanner, a 4B was going to flash firmware through the port that names itself IC-7300.
    asked: what the user wrote. Who names the port or the device means it.
    """
    for port in _A_PORT.findall(command or ""):
        name = known.get(port, "")
        if name and port.casefold() not in asked.casefold() and _model_in(name) not in asked.casefold():
            return f"{port} is another device: its own ID names it {name}."
    return ""


def made_up(known: dict[str, str], reply: str, said: str) -> str:
    """A correction when a reply names a port that no list in this chat has. said: everything the model was given."""
    strange = [port for port in dict.fromkeys(_A_PORT.findall(reply or "")) if port not in known and port not in said]
    if not known or not strange:
        return ""
    real = ", ".join(f"{port} ({name})" if name else port for port, name in list(known.items())[:MAX_PORTS])
    return f"\n\n_(Ember: {', '.join(strange)} is in no list in this chat. The ports that were found: {real}.)_"
