"""`ember device`: the manual says what may be asked, the device says what it is, and nothing else is sent."""

from __future__ import annotations

import base64
import json
import os
import pty
import re
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from ember import devchat, device, devmanual, devtalk, netfacts, ports, skills, typed
from ember.classifier import classify
from ember.db import init_db
from ember.runner import RunResult, TargetSpec

UNIDEN = """
7.                     STS      Get Current Status
8.                     GLG      Get Reception Status
12. System Information   MDL      Get Model Info
                       VER      Get Firmware Version
                       CLR      Clear All Memory
                       VOL      Get/Set Volume Level Settings
                       KEY      Push KEY
                       PWR      Get RSSI Level
  9. [FRQ], [BASEx] and [LIMIT_x] are frequency format.
     It is showed by 8 digit number without decimal point.
             ex. 08510125 means 851.0125MHz
  1) Command format error / Value error     : ERR[\\r]
  2) The command is invalid at the time     : NG[\\r]
  Baud rate: 4800, 9600, 19200, 38400, 57600, 115200 bps
<COMMAND GLG>
  Get Reception Status
  Controller -> Radio
    1      GLG[\\r]
  Radio -> Controller
    1      GLG,[FRQ/TGID],[MOD],[SQL],[SYS_
           TAG][\\r]
            [FRQ/TGID]            : Frequency or TGID
            [MOD]                 : Modulation         (AM/FM/NFM)
            [SQL]                 : Squelch Status     (0:CLOSE / 1:OPEN)
            [SYS_TAG]             : Current system number tag        (0-999/NONE)
            The Scanner returns GLG,,,,[\\r] until it detects a frequency or a TGID.
<COMMAND PWR>
  Get RSSI Level
  Controller -> Radio
    1      PWR[\\r]
  Radio -> Controller
    1      PWR,[RSSI],[FRQ][\\r]
            [RSSI]                : RSSI A/D Value (0-1023)
            [FRQ]                 : Current Frequency
<COMMAND MDL>
  Get Model Info
<COMMAND VOL>
  Get/Set Volume Level Settings
  Controller -> Radio
    1      VOL[\\r]
    2      VOL,[LEVEL][\\r]
  Radio -> Controller
    1      VOL,[LEVEL][\\r]
    2      VOL,OK[\\r]
          [LEVEL]                : Volume Level                ( 0 - 29 )
"""
GEIGER = """
1. Get hardware model and version
Command:  <GETVER>>
Return: a total of 14 bytes ASCII chars from GQ GMC unit.
2. Get current CPM value
Command:  <GETCPM>>
12. Erase all configuration data
Command:  <ECFG>>
   baud rate 115200
"""
WIN = ("Silicon Labs CP210x USB to UART Bridge (COM11)  USB\\VID_10C4&PID_EA60\\IC-7300_02047149\n"
       "USB Serial Port (COM17)  FTDIBUS\\VID_0403+PID_6001+BG04WXIHA\\0000\n")
LOS = TargetSpec(1, "Los Gatos", "ssh", "192.168.1.213", 22, "me", "linux", "")


class Bench:
    """A computer with ports, and a device that answers on one of them."""

    def __init__(self, listed: str = WIN, rate: int = 9600, says: dict[str, str] | None = None) -> None:
        self.listed, self.rate = listed, rate
        self.says = says if says is not None else {
            "\r": "ERR\r", "MDL\r": "MDL,BCD996XT\r", "GLG\r": "GLG,0446.1000,FM,1,NONE\r", "VER\r": "VER,1.07\r"}
        self.sent: list[tuple[str, int, str]] = []

    def run(self, command: str, _timeout: int) -> RunResult:
        packed = re.search(r"-EncodedCommand (\S+?);?(?:\s|$)", command)
        script = base64.b64decode(packed.group(1)).decode("utf-16-le") if packed else command
        job = re.search(r"(?:FromBase64String|b64decode)\('([A-Za-z0-9+/=]+)'\)", script)
        return RunResult(0, self._talk(json.loads(base64.b64decode(job.group(1)))) if job else self.listed)

    def _talk(self, job: dict[str, object]) -> str:
        out = []
        for rate in job["rates"]:  # type: ignore[attr-defined]
            for at, packed in enumerate(job["texts"]):  # type: ignore[arg-type]
                text = base64.b64decode(packed).decode()
                self.sent.append((str(job["port"]), rate, text))
                answer = self.says.get(text, "") if rate == self.rate else "\xff\x00\xf8"
                out.append(f"EMBER-TALK {rate} {at} {base64.b64encode(answer.encode('latin-1')).decode()}")
                if at == job["who"] and str(job["want"]) not in devtalk.plain(answer):
                    break
            else:
                return "\n".join(out)
        return "\n".join(out)


@pytest.fixture()
def shelf_of(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    def make(bench: Bench) -> SimpleNamespace:
        for name in ("Uniden_BCD996XT_Remote_Protocol.pdf", "GQ_GMC_Geiger_Counter_Protocol.pdf",
                     "Acme_X100_Manual.pdf"):
            (tmp_path / name).write_bytes(b"%PDF")
        texts = {"Uniden": UNIDEN, "GQ": GEIGER, "Acme": "A nice radio.\n"}
        monkeypatch.setattr(devmanual, "_text", lambda path: texts[path.name.split("_")[0]])
        monkeypatch.setattr(device, "box", lambda _s, _on: device.Box(LOS, bench.run))
        return SimpleNamespace(shelf_dir=tmp_path, data_dir=tmp_path)
    return make


def test_only_what_the_manual_calls_reading_may_be_asked() -> None:
    found = devmanual.commands_in(UNIDEN)
    assert {c.text for c in found.values() if c.reads} == {"STS", "GLG", "MDL", "VER", "PWR"}
    found = devmanual.commands_in(GEIGER)
    assert {c.text for c in found.values() if c.reads} == {"<GETVER>>", "<GETCPM>>"}


def test_it_finds_the_device_and_leaves_the_named_one_alone(shelf_of) -> None:
    bench = Bench(rate=38400)
    said = "\n".join(device.find(shelf_of(bench), "Bearcat BCD996XT", "Los Gatos"))
    assert "port COM17, 38400 baud" in said and "MDL,BCD996XT" in said
    assert {port for port, _r, _t in bench.sent} == {"COM17"}
    assert {text for _p, _r, text in bench.sent} == {"\r", "MDL\r", "STS\r", "GLG\r", "PWR\r"}
    assert "What it shows now (GLG" in said and "Frequency: 0446.1000" in said


def test_a_scanning_scanner_is_read_right(shelf_of) -> None:
    """Between two signals it sent 04445250, and a 4B told the user 44.4525 MHz."""
    bench = Bench(says={"MDL\r": "MDL,BCD996XT\r", "GLG\r": "GLG,,,,\r", "PWR\r": "PWR,248,04445250\r"})
    said = "\n".join(device.find(shelf_of(bench), "Bearcat BCD996XT", "Los Gatos"))
    assert "Current Frequency: 444.5250 MHz" in said and "04445250" not in said
    assert "GLG (Get Reception Status) came back empty: nothing to report at this moment." in said
    assert "it stays empty until it detects a frequency or a TGID." in said
    asked = "\n".join(device.ask(shelf_of(bench), "BCD996XT", ["GLG"], "Los Gatos"))
    assert "came back empty" in asked and "What the manual says" not in asked


@pytest.mark.parametrize(("sent", "label"), [("46969", "TGID"), ("0453.9750", "Frequency"), ("08510125", "Frequency")])
def test_a_talk_group_is_not_called_a_frequency(shelf_of, sent: str, label: str) -> None:
    bench = Bench(says={"MDL\r": "MDL,BCD996XT\r", "GLG\r": f"GLG,{sent},NFM,1,NONE\r"})
    said = "\n".join(device.ask(shelf_of(bench), "BCD996XT", ["GLG"], "Los Gatos"))
    assert f"  {label}: " in said and "Frequency or TGID" not in said


def test_the_nearest_command_is_named_when_none_has_all_the_words(shelf_of) -> None:
    said = "\n".join(device.commands(shelf_of(Bench()), "BCD996XT", "increase volume"))
    assert "The nearest in Uniden_BCD996XT_Remote_Protocol.pdf" in said
    assert "VOL = Get/Set Volume Level Settings [send, needs Approve]" in said
    assert "No command of the BCD996XT is about" in "\n".join(device.commands(shelf_of(Bench()), "BCD996XT", "paint"))


@pytest.mark.parametrize(
    ("name", "sent", "read"),
    [("FRQ", "08510125", "851.0125 MHz"), ("FRQ", "00001000", "0.1000 MHz"), ("FRQ", "1234", ""),
     ("RSSI", "08510125", ""), ("FRQ", "0446.100", "")],
)
def test_digits_are_read_the_way_the_manual_shows(name: str, sent: str, read: str) -> None:
    how = devmanual.Manual(text=UNIDEN).digits()
    assert len(how) == 1 and how[0].read(name, sent) == read


def test_a_refusal_is_not_a_value(shelf_of) -> None:
    bench = Bench(says={"MDL\r": "MDL,BCD996XT\r", "VER\r": "VER,NG\r", "GLG\r": "ERR\r"})
    said = "\n".join(device.ask(shelf_of(bench), "BCD996XT", ["VER", "GLG"], "Los Gatos"))
    assert "VER,NG. In its manual that means: The command is invalid at the time. This is not a value" in said
    assert "Value error. This is not a value" in said
    found = "\n".join(device.find(shelf_of(bench), "BCD996XT", "Los Gatos"))
    assert "its values are not known" in found


def test_a_value_from_nowhere_is_named(shelf_of, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = shelf_of(Bench())
    monkeypatch.setattr(devchat, "load_settings", lambda: settings)
    given = "port COM17, 9600 baud. GLG,0446.1000,FM Frequency: 0446.1000 VER,Version 1.07.03 VOL,[LEVEL] ( 0 - 29 )"
    for fine in ("It is on 446.1 MHz FM, COM17 at 9600 baud.", "Firmware 1.07.03 on the BCD-996XT.",
                 "`VOL,5` sets it."):
        assert devchat.made_up(fine, given, [ASKED]) == "", fine
    assert "1680 did not come from" in devchat.made_up("It is tuned to talk group 1680.", given, [ASKED])
    assert "SYS, ADD is not a command" in devchat.made_up("Use `SYS,US` and then `ADD`.", given, [ASKED])
    assert devchat.made_up("It is tuned to talk group 1680.", given, ["df -h"]) == ""

def test_the_answer_comes_with_the_manual_s_names(shelf_of) -> None:
    bench = Bench()
    said = device.ask(shelf_of(bench), "BCD996XT", ["glg"], "Los Gatos")
    assert "  Frequency: 0446.1000" in said
    assert "  Squelch Status: 1 (OPEN)" in said
    assert "  Current system number tag: NONE" in said
    assert device.ask(shelf_of(bench), "BCD996XT", ["reception status"], "Los Gatos")[1:] == said[1:]


@pytest.mark.parametrize("command", ["CLR", "VOL", "VOL,9", "KEY", "XYZ", "GLG,1", "MDL\rCLR", "clear all memory"])
def test_ask_sends_nothing_that_is_not_proven_to_read(shelf_of, command: str) -> None:
    bench = Bench()
    with pytest.raises(ValueError, match="Nothing was"):
        device.ask(shelf_of(bench), "BCD996XT", ["GLG", command], "Los Gatos")
    assert bench.sent == []


def test_the_next_time_it_goes_straight_to_the_old_place(shelf_of) -> None:
    bench = Bench(rate=4800)
    settings = shelf_of(bench)
    device.find(settings, "BCD996XT", "Los Gatos")
    bench.sent.clear()
    device.ask(settings, "BCD996XT", ["VER"], "Los Gatos")
    assert bench.sent == [("COM17", 4800, "\r"), ("COM17", 4800, "MDL\r"), ("COM17", 4800, "VER\r")]


def test_another_model_gets_no_second_question(shelf_of) -> None:
    bench = Bench(says={"MDL\r": "MDL,BCD436HP\r", "GLG\r": "GLG\r"})
    with pytest.raises(ValueError, match="BCD436HP.*not a BCD996XT"):
        device.ask(shelf_of(bench), "BCD996XT", ["GLG"], "Los Gatos")
    assert not any(text == "GLG\r" for _p, _r, text in bench.sent)


def test_several_cables_wait_for_the_user(shelf_of) -> None:
    two = WIN + "USB Serial Port (COM9)  FTDIBUS\\VID_0403+PID_6001+A5XK3RJT\\0000\n"
    bench = Bench(listed=two)
    with pytest.raises(ValueError, match="--any-port"):
        device.find(shelf_of(bench), "BCD996XT", "Los Gatos")
    assert bench.sent == []
    with pytest.raises(ValueError, match="COM11 is another device"):
        device.find(shelf_of(bench), "BCD996XT", "Los Gatos", "COM11")
    assert bench.sent == []


def test_silence_is_reported_as_silence(shelf_of) -> None:
    with pytest.raises(ValueError, match=r"did not answer. Tried: COM17 \(.*switched on"):
        device.find(shelf_of(Bench(says={}, rate=1)), "GMC-800", "Los Gatos")
    with pytest.raises(ValueError, match="no command list for X100.*ember library find X100"):
        device.find(shelf_of(Bench()), "Acme X100", "Los Gatos")


def test_a_related_manual_is_named_as_such(shelf_of) -> None:
    bench = Bench(rate=115200, says={"<GETVER>>": "GMC-800Re1.10", "<GETCPM>>": "\x00\x00\x00\x12"})
    said = "\n".join(device.ask(shelf_of(bench), "GMC-800", ["GETCPM"], "Los Gatos"))
    assert "no command manual for GMC-800 itself" in said and "GMC-800Re1.10" in said and "<12>" in said


def _chat(tmp_path: Path, runs: list[tuple[str, int]], later: int = 1):
    """A chat that ran these commands after its first message, and then had some more messages."""
    init_db(tmp_path / "chat.db")
    conn = sqlite3.connect(tmp_path / "chat.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = OFF")
    for at in range(1, later + 2):
        conn.execute("INSERT INTO messages (id, conversation_id, role, content, created_at) "
                     "VALUES (?, 1, 'user', 'x', 0)", (at,))
    for command, code in runs:
        conn.execute("INSERT INTO actions (conversation_id, after_message_id, user_id, target_name, command, risk, "
                     "status, exit_code, created_at) VALUES (1, 1, 1, 'P1', ?, 'safe', 'ran', ?, 0)", (command, code))
    return conn


ASKED = 'ember device ask "Bearcat BCD-996XT" GLG --on "Los Gatos"'


@pytest.mark.parametrize(("question", "again"), [
    ("can you see what its doing right now?", ASKED), ("is anyone talking on it now", ASKED),
    ("what firmware version does it have?", 'ember device ask "Bearcat BCD-996XT" "VER" --on "Los Gatos"'),
    ("ok what channel is it on", ASKED), ("which group is it on now?", ASKED), ("turn the volume up to 5", ""),
])
def test_the_chat_keeps_hold_of_the_device(shelf_of, tmp_path: Path, question: str, again: str) -> None:
    conn = _chat(tmp_path, [('ember device find "Bearcat BCD-996XT" --on "Los Gatos"', 0), (ASKED, 0), ("df -h", 0),
                            ('ember device ask "Bearcat BCD-996XT" VER --on "Los Gatos"', 0)])
    carry = devchat.carry(conn, shelf_of(Bench()), 1, question)
    assert carry and "Bearcat BCD-996XT on Los Gatos" in carry.note and carry.again == again
    if "volume" in question:
        assert "VOL,[LEVEL]" in carry.note and "( 0 - 29 )" in carry.note and "ember device send" in carry.note


def test_it_is_looked_for_where_it_answered(tmp_path: Path) -> None:
    conn = _chat(tmp_path, [(ASKED, 0)])
    wrong = 'ember device send "Bearcat BCD996XT" "VOL,5" --on "P1"'
    right = wrong.replace("P1", "Los Gatos")
    assert devchat.at_its_computer(conn, 1, wrong, "turn the volume up to 5") == right
    assert devchat.at_its_computer(conn, 1, wrong, "I moved it to the P1. turn it up") == wrong
    other = 'ember device find "GMC-800" --on "P1"'
    assert devchat.at_its_computer(conn, 1, other, "find my geiger counter") == other


def test_a_promised_code_becomes_the_card(shelf_of, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = shelf_of(Bench())
    monkeypatch.setattr(devchat, "load_settings", lambda: settings)
    conn = _chat(tmp_path, [(ASKED, 0)])
    told = "To turn the volume up to 5, I will send the command `VOL,5` to the scanner. It needs your Approve."
    command = devchat.promised(conn, 1, told)
    assert command == 'ember device send "Bearcat BCD-996XT" "VOL,5" --on "Los Gatos"'
    assert classify(command, "linux", "/home/me").level == "risky"
    assert " ask " in devchat.promised(conn, 1, "Let me use `GLG` to read it.")
    for other in ("I will send the command `SYS,US`.", "You can send `VOL,5` yourself.", "I will run `df -h`."):
        assert devchat.promised(conn, 1, other) == "", other


def test_what_it_does_now_is_read_again(shelf_of, tmp_path: Path) -> None:
    conn = _chat(tmp_path, [('ember device ask BCD996XT VER --on "Los Gatos"', 0)])
    carry = devchat.carry(conn, shelf_of(Bench()), 1, "what is it doing right now?")
    assert carry and carry.again == 'ember device find "BCD996XT" --on "Los Gatos"'


def test_the_device_lets_go_of_the_chat(shelf_of, tmp_path: Path) -> None:
    settings = shelf_of(Bench())
    conn = _chat(tmp_path, [(ASKED, 0)])
    for question in ("how do I keep potatoes from sprouting?", "check the disk space on mint now"):
        assert devchat.carry(conn, settings, 1, question) is None, question
    for runs, later, where in (([(ASKED, 0)], 5, "old"), ([(ASKED, 1)], 1, "failed"), ([("df -h", 0)], 1, "other")):
        (tmp_path / where).mkdir()
        assert devchat.carry(_chat(tmp_path / where, runs, later), settings, 1, "what is it doing now?") is None


def test_no_model_gets_a_question_and_the_ports(shelf_of) -> None:
    bench = Bench()
    with pytest.raises(ValueError, match=r"maker and the model.*can be on: COM17\. These are other devices: COM11"):
        device.find(shelf_of(bench), "SCANNER", "Los Gatos")
    assert bench.sent == []


def test_its_own_command_is_not_handed_back() -> None:
    reply = f"Connected.\n\nPlease run this command to see what is loaded:\n\n`{ASKED}`\n\nThis will tell us more."
    assert typed.handed_over(reply)[0] == ASKED


def test_sending_goes_past_the_user() -> None:
    def level(command: str) -> str:
        return classify(command, "linux", "/home/me").level

    for line in ("ports --on 'Los Gatos'", "commands BCD996XT volume", "find BCD996XT --on x",
                 "ask BCD996XT GLG --on x"):
        assert level(f"ember device {line}") == "safe", line
    for line in ("send BCD996XT VOL,5 --on x", "find BCD996XT --any-port --on x", "--x find", ""):
        assert level(f"ember device {line}") == "risky", line
    assert level("ember device ask BCD996XT GLG; rm -rf ~") != "safe"


def test_the_computer_is_filled_in() -> None:
    known = [{"id": 0, "name": "P1 (local)"}, {"id": 1, "name": "Los Gatos"}]
    assert device.with_computer("ember device ask X GLG", 1, known) == 'ember device ask X GLG --on "Los Gatos"'
    told = 'ember device find X --on "los gatos"'
    assert device.with_computer(told, 0, known) == told
    unfilled = 'ember device find X --on "COMPUTER"'
    assert device.with_computer(unfilled, 1, known) == 'ember device find X --on "Los Gatos"'
    assert device.with_computer("ember device ask X GLG; ls", 1, known) == "ember device ask X GLG; ls"


def test_a_talk_over_a_real_line_on_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Linux script, run for real against a pretend radio on a pseudo terminal."""
    ours, theirs = pty.openpty()
    name = os.ttyname(theirs)
    says = {b"\r": b"ERR\r", b"MDL\r": b"MDL,BCD996XT\r", b"VER\r": b"VER,1.07\r"}

    def radio() -> None:
        held = b""
        for _ in range(3):
            while not held.endswith(b"\r"):
                held += os.read(ours, 100)
            os.write(ours, says[held])
            held = b""

    monkeypatch.setattr(devtalk, "_PORT", re.compile(r"/dev/\S+"))
    threading.Thread(target=radio, daemon=True).start()

    def run(command: str, timeout: int) -> RunResult:
        done = subprocess.run(["/bin/bash", "-c", command.replace("python3", sys.executable, 1)],  # noqa: S603
                              capture_output=True, text=True, timeout=timeout, check=False)
        return RunResult(done.returncode, done.stdout, done.stderr)

    answers = devtalk.hold(LOS, run, devtalk.Talk(name, [9600, 4800], ["\r", "MDL\r", "VER\r"], 1, "BCD996XT"))
    assert [(a.rate, a.text) for a in answers] == [(9600, "ERR\r"), (9600, "MDL,BCD996XT\r"), (9600, "VER,1.07\r")]
    os.close(ours)
    os.close(theirs)


def test_a_bad_port_never_reaches_a_script() -> None:
    for port in ("COM17'; rm", "/dev/sda", "/dev/ttyUSB0 ", ""):
        with pytest.raises(ValueError, match="not a serial port"):
            devtalk.hold(LOS, lambda _c, _t: pytest.fail("ran"), devtalk.Talk(port, [9600], ["MDL\r"], 0, "X100"))


def test_a_cable_on_linux_has_no_name_of_its_own() -> None:
    cable = "lrwxrwxrwx 1 root root 13 Jan 1 usb-FTDI_FT232R_USB_UART_A50285BI-if00-port0 -> ../../ttyUSB0\n"
    radio = "lrwxrwxrwx 1 root root 13 Jan 1 usb-Silicon_Labs_CP2102_IC-7300_02047149-if00-port0 -> ../../ttyUSB1\n"
    found = ports.every(cable + radio + "/dev/ttyUSB0\n/dev/ttyUSB1\n/dev/ttyACM0\n")
    assert found["ttyUSB0"] == "" and "IC-7300" in found["ttyUSB1"] and found["ttyACM0"] == ""


def test_the_sheet_is_found_for_a_scanner_and_not_for_a_network(tmp_path: Path) -> None:
    for asked in ("I have a bearcat bcd996xt scanner attached to a usb to serial adapter", "read my geiger counter",
                  "what is the scanner tuned to right now?"):
        skill = skills.wanted(asked, tmp_path)
        assert skill and "Talk to" in skill.title, asked
    for asked in ("which scanner should I buy?", "scan the network", "set up my printer/scanner over usb"):
        skill = skills.wanted(asked, tmp_path)
        assert not skill or "Talk to" not in skill.title, asked


# ---------- a network that nobody scanned ----------

RAN = ["nmap -sn 192.168.1.0/24"]
HOSTS = "\n\n192.168.1.1\n192.168.1.2"


@pytest.mark.parametrize(("said", "left"), [
    ("I will run the nmap ping sweep from the Los Gatos host for both the 192.168.1.0/24 and 192.168.10.0/24 networks.",
     "I will run the nmap ping sweep from the Los Gatos host for the 192.168.1.0/24 network."),
    ("I scanned 192.168.1.0/24 and 192.168.10.0/24.", "I scanned the 192.168.1.0/24 network."),
    ("Here is 192.168.1.0/24. The 192.168.10.x network had nothing.", "Here is 192.168.1.0/24."),
    ("**Network 1 (192.168.1.x):** done\n**Network 2 (192.168.10.x):** nmap -sn 192.168.10.0/24",
     "**Network 1 (192.168.1.x):** done"),
])
def test_a_network_that_nobody_scanned_is_cut(said: str, left: str) -> None:
    assert netfacts.only_what_was_scanned(said + HOSTS, RAN).replace("\n\n\n", "\n\n").split("\n\n")[0] == left


def test_a_network_that_a_computer_is_on_stays() -> None:
    said = "Only 192.168.1.0/24 was scanned. Mint is also on 192.168.10.0/24."
    assert netfacts.only_what_was_scanned(said, RAN, "inet 192.168.10.5/24 scope global") == said
    assert "192.168.10.0" not in netfacts.only_what_was_scanned(said, RAN, "inet 10.0.0.5/24")


def test_with_no_scan_only_the_guess_goes() -> None:
    said = "To scan them: 10.0.0.0/24 is usual. Or try 192.168.10.0/24. 172.16.0.0/24 is rare."
    assert netfacts.only_what_was_scanned(said, [], "", ["192", "10"]) == (
        "To scan them: 10.0.0.0/24 is usual. 172.16.0.0/24 is rare.")
    assert netfacts.only_what_was_scanned(said, []) == said
