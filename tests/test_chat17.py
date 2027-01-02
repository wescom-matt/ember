"""What went wrong in Matt's own chat on 2027-01-01, one test for each.

He asked for a scanner on the USB bus and got commands typed out as text, a command that bash had broken, and "run
this yourself" under an Approve button. Then his escalation plan was shortened too early and lost Level 4.
"""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import (
    agent,
    budget,
    context,
    followup,
    notfound,
    ollama,
    ports,
    practice,
    repeats,
    toolparse,
    typed,
    winside,
)
from ember.classifier import RISKY, SAFE, classify
from ember.db import connect, init_db, now
from ember.runner import RunResult
from tests.test_exec import Script, _events, _send, exec_client  # noqa: F401  # exec_client is a fixture

PS = winside.POWERSHELL
WRITTEN = (
    'I will attempt a simpler version.\n\nrun_command(command="\\"' + PS + '\\" -Command \\"Get-PnpDevice -PresentOnly '
    '| Select-Object FriendlyName, InstanceId\\"", on="Los Gatos", reason="A simpler (shorter) command.")'
)
USB = (f'{PS} -Command "Get-PnpDevice -PresentOnly | Where-Object {{ $_.InstanceId -match \'USB\' }} | '
       'Select-Object FriendlyName, InstanceId, Status"')


def test_a_call_written_as_text_is_a_call() -> None:
    call, left = toolparse.written_call(WRITTEN)
    assert call is not None
    args = call["function"]["arguments"]
    assert args["command"] == f'"{PS}" -Command "Get-PnpDevice -PresentOnly | Select-Object FriendlyName, InstanceId"'
    assert args["on"] == "Los Gatos"
    assert left == "I will attempt a simpler version."


@pytest.mark.parametrize("text", [
    "Use run_command(command=\"ls\") to list files.",  # talk about the tool, in a sentence
    "run_command(command=open('x').read())",  # never evaluated
    "run_command(command=\"ls\"",  # cut off
    "run_command()",
])
def test_other_text_is_left_alone(text: str) -> None:
    assert toolparse.written_call(text) == (None, text)


def test_bash_hands_the_dollar_to_powershell() -> None:
    fixed = winside.keep_dollars(USB)
    line = ["/bin/bash", "-c", fixed.replace(PS, "printf '%s\\n'", 1)]
    said = subprocess.run(line, capture_output=True, text=True, check=True, timeout=10).stdout  # noqa: S603
    assert "Where-Object { $_.InstanceId -match 'USB' }" in said
    assert winside.keep_dollars(fixed) == fixed
    assert winside.keep_dollars('echo "$HOME"') == 'echo "$HOME"'
    assert winside.keep_dollars('powershell.exe -c "Get-Date" && echo "$HOME"').endswith('echo "$HOME"')


@pytest.mark.parametrize("command", [
    winside.keep_dollars(USB),
    f'"{PS}" -NoProfile -Command "Get-PnpDevice -PresentOnly -Class Ports | Format-Table -AutoSize"',
    "powershell.exe -Command 'Get-Service | Sort-Object Status'",
])
def test_powershell_that_only_reads_runs_without_a_click(command: str) -> None:
    assert classify(command, "linux", "/home/matt").level == SAFE
    assert not practice.look(command, "linux").needed


@pytest.mark.parametrize("body", [
    "Get-PnpDevice | Disable-PnpDevice",
    "Get-Process | Where-Object { Stop-Process 4 }",
    "Get-Process | ForEach-Object { $_.Kill() }",
    "Get-Service; Restart-Computer",
    "Get-Service & calc",
    "Get-Service > C:/x.txt",
    "Get-Process (Remove-Item x)",
    "Get-Process | Select-Object @{n='x';e={Remove-Item y}}",
    "Get-CimInstance Win32_Process -ComputerName other",
    "Get-Content C:/Users/Matt/secret.txt",
    "Remove-Item x",
    "Get-Date\nRemove-Item x",
    "",
])
def test_powershell_that_could_change_something_waits(body: str) -> None:
    for quote in ('"', "'"):
        if quote not in body:
            command = f"{PS} -Command {quote}{winside.keep_dollars(body)}{quote}"
            assert classify(command, "linux", "/home/matt").level == RISKY, command


@pytest.mark.parametrize("program", ["/home/matt/powershell.exe", "./powershell.exe", "~/bin/powershell"])
def test_another_program_of_that_name_waits(program: str) -> None:
    assert classify(f'{program} -Command "Get-Date"', "linux", "/home/matt").level == RISKY


@pytest.mark.parametrize("flags", ["-EncodedCommand AAAA", "-File x.ps1", "-ExecutionPolicy Bypass -Command Get-Date"])
def test_other_ways_into_powershell_wait(flags: str) -> None:
    assert classify(f"powershell.exe {flags}", "linux", "/home/matt").level == RISKY


def test_lsusb_on_a_windows_computer_becomes_the_windows_question() -> None:
    def look(_line: str, _sec: int) -> RunResult:
        return RunResult(0, PS + "\n", "")

    note = notfound.note("linux", "Los Gatos", "lsusb", look, "lsusb")
    ready = notfound.ready_command(note)
    assert "Get-PnpDevice" in ready and len(note) <= 600
    assert classify(winside.keep_dollars(ready), "linux", "/home/matt").level == SAFE
    other = notfound.note("linux", "Los Gatos", "wmic", look, "wmic deviceusb list")
    assert "Windows computer" in other and PS in other and not notfound.ready_command(other)


def test_a_linux_computer_is_not_called_windows() -> None:
    note = notfound.note("linux", "Mint", "lsusb", lambda _l, _s: RunResult(0, "", ""), "lsusb")
    assert "not installed on Mint" in note and "PowerShell" not in note


def test_sudo_covers_the_install_too() -> None:
    want = "sudo -S apt update && sudo apt install -y zeek"
    assert typed.sudo_throughout("sudo -S apt update && apt install -y zeek") == want
    assert typed.sudo_throughout(want) == want
    assert typed.sudo_throughout("apt update && apt install x") == "apt update && apt install x"
    assert typed.sudo_in_text("Run `sudo apt update && apt install -y zeek`.") == (
        "Run `sudo apt update && sudo apt install -y zeek`.")


def test_the_last_answer_is_not_said_again() -> None:
    old = "To find the scanner I need to check the USB bus, and lsusb is missing on this computer.\n\nShort."
    assert repeats.without_last_reply(f"{old.split(chr(10))[0]}\n\nIt is on COM17.", old) == "It is on COM17."
    assert repeats.without_last_reply(old, old) == old.split("\n\n")[1]
    assert repeats.without_last_reply("It is on COM17.", old) == "It is on COM17."


@pytest.mark.parametrize(("question", "own"), [
    ("elaborate on each level.  2-3 paragraphs for each", True),
    ("highlight additional sub items.  what you wrote looks more like framework", True),
    ("1. I need you to rewrite with more direct and specific responses", True),
    ("no, we need well written escalation plans", True),
    ("how do I expand my garden before spring?", False),
    ("how long does each item keep in the pantry?", False),
    ("no, we need a water filter for the creek", False),
])
def test_work_on_its_own_text_is_not_looked_up(question: str, own: bool) -> None:
    assert followup.about_own_text(question, ["an earlier message"]) is own
    assert not followup.about_own_text(question, [])


def test_the_chat_gets_the_room_nobody_uses() -> None:
    plan = budget.plan("m", 16_384)
    chat = 18_410  # what Matt's chat held when it was shortened, at 46% full
    assert budget.split_refs(plan, chat, True)[1] >= chat > plan.chars("history")
    refs, past = budget.split_refs(plan, 1_000_000, True)
    assert refs >= plan.chars("refs") // 4
    assert (refs + past) / budget.CHARS_PER_TOKEN + plan.tokens["system"] + plan.tokens["reply"] <= plan.ctx
    assert budget.split_refs(plan, 1_000) == (plan.chars("refs"), plan.chars("history"))


LEVELS = "\n\n".join(f"### Level {n}: Name {n}\n" + "What to do at this level. " * 30 for n in range(1, 5))


@pytest.mark.parametrize("answer", [LEVELS, "Level 1 is the phase where you wa"])
def test_a_summary_that_is_an_answer_is_not_kept(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(ollama, "complete", lambda _u, _m, messages, _t: sent.append(messages) or answer)
    rows = [{"role": "assistant", "content": LEVELS}, {"role": "user", "content": "elaborate on each level"}]
    text = context._summarize("u", "m", "They have 1800 feet of barbed wire.", rows, "", 16_384) or ""
    assert all(f"Level {n}" in text for n in range(1, 5))
    assert "barbed wire" in text and "elaborate on each level" in text
    assert sent[0][1]["content"].rstrip().endswith("words.")  # the order to summarize comes last


def test_a_good_summary_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "complete", lambda *_a: "They chose four levels and two lookouts.")
    assert context._summarize("u", "m", "", [], "", 16_384) == "They chose four levels and two lookouts."


def test_will_shorten_says_so_only_when_it_will(tmp_path: Path) -> None:
    db = tmp_path / "e.db"
    init_db(db)
    with connect(db) as conn:
        conn.execute("INSERT INTO users(id, username, pw_hash, created_at) VALUES (1, 'u', 'x', ?)", (now(),))
        conn.execute("INSERT INTO conversations(id, user_id, title, model, created_at, updated_at) "
                     "VALUES (1, 1, 't', 'm-16k', ?, ?)", (now(), now()))
        for i in range(10):
            conn.execute("INSERT INTO messages(conversation_id, role, content, model, created_at) VALUES "
                         "(1, ?, ?, 'm', 1)", ("assistant" if i % 2 else "user", "the plan " * 220))
    asked = ("http://127.0.0.1:1", "m-16k", 1, "", "carry on with the plan")
    assert not context.will_shorten(db, *asked)
    with connect(db) as conn:
        conn.execute("UPDATE messages SET content = content || content || content")
    assert context.will_shorten(db, *asked)


def _rig(monkeypatch: pytest.MonkeyPatch, replies: list[Any]) -> tuple[Script, list[str]]:
    script, ran = Script(replies), []
    monkeypatch.setattr("ember.agent.stream_chat", lambda *a, **_k: script(*a[:5]))

    def run(_spec: Any, _secret: Any, command: str, *_a: Any, **_k: Any) -> RunResult:
        ran.append(command)
        return RunResult(0, '"USB Serial Port (COM17)"\n', "")

    monkeypatch.setattr("ember.agent.run_on_target", run)
    monkeypatch.setattr("ember.agent.run_plain", lambda *_a, **_k: RunResult(None, "", "no practice here"))
    return script, ran


def _text(events: list[dict[str, Any]]) -> str:
    text = ""
    for event in events:
        text = text + event["t"] if event["type"] == "token" else event["text"] if event["type"] == "rewrite" else text
    return text


def test_a_written_call_runs_and_is_not_shown(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    _script, ran = _rig(monkeypatch, [WRITTEN.replace("Los Gatos", "chat"), "Your adapter is on COM17."])
    events = _send(exec_client, "find the scanner on the usb bus", exec_client.target_id)  # type: ignore[attr-defined]
    assert len(ran) == 1 and "Get-PnpDevice" in ran[0]  # it only reads, so there was nothing to click
    assert "run_command" not in _text(events) and "COM17" in _text(events)


def test_nothing_is_written_under_an_approve_button(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """Told that it can run commands, the model asks for one that needs a click. The turn stops there."""
    script, ran = _rig(monkeypatch, [
        "I cannot run commands on your computer.", {"command": "wmic deviceusb list", "reason": "list"},
        "Run this command yourself."])
    events = _send(exec_client, "please run the commands", exec_client.target_id)  # type: ignore[attr-defined]
    assert events[-1]["type"] == "paused"
    assert not ran and len(script.seen) == 2
    assert "yourself" not in _text(events)


WINDOWS_LIST = (
    '"Status","Class","FriendlyName","InstanceId"\n'
    '"OK","Ports","Silicon Labs CP210x USB to UART Bridge (COM11)","USB\\VID_10C4&PID_EA60\\IC-7300_02047149"\n'
    '"OK","Ports","USB Serial Port (COM17)","FTDIBUS\\VID_0403+PID_6001+BG04WXIHA\\0000"\n'
    '"OK","HIDClass","USB Input Device","USB\\VID_3554&PID_FC03&MI_00\\6&68A3B9D&0&0000"\n')
LINUX_LIST = "lrwxrwxrwx 1 root root 13 Jan 1 usb-Silicon_Labs_CP2102_IC-7300_02047149-if00-port0 -> ../../ttyUSB0\n"


def test_a_port_belongs_to_the_device_its_id_names() -> None:
    said = ports.read(WINDOWS_LIST)
    assert "COM11: its own ID names it IC-7300_02047149" in said
    assert "COM17: a FTDI USB-to-serial chip. The ID does not name what is connected" in said
    assert "6&68A3B9D" not in said
    assert "ttyUSB0: its own ID names it Silicon Labs CP2102 IC-7300 02047149" in ports.read(LINUX_LIST)
    assert ports.read("total 0\n") == ""


def test_no_serial_port_on_the_linux_side_means_ask_windows() -> None:
    command = "ls -la /dev/ttyUSB* /dev/ttyACM*"
    none = RunResult(exit_code=2, output="ls: cannot access '/dev/ttyUSB*': No such file or directory\n")
    some = RunResult(exit_code=0, output="crw-rw---- 1 root dialout 188, 0 /dev/ttyUSB0\n")
    assert ports.nothing_on_linux(command, none)
    assert not ports.nothing_on_linux(command, some)
    assert not ports.nothing_on_linux("ls /home", none)
    assert not ports.nothing_on_linux("esptool.py --port /dev/ttyUSB0 write_flash 0x0 fw.bin", RunResult(0, "Done."))
    said = ports.note("linux", "Los Gatos", command, none, True)
    assert "Get-PnpDevice" in notfound.ready_command(said)
    assert ports.note("linux", "Mint", command, none, False) == ""


@pytest.mark.parametrize("reply", [
    "To confirm it is connected, I need more detail.\n\nPlease run this command on Los Gatos and paste the output:\n\n"
    "`lsusb -v`\n\nThis will give us the exact IDs.",
    "To confirm it is connected, I need more detail.\n\nHere is what I need you to do:\n\n1.  **Plug in the cable.**\n"
    "2.  **Run a command:** Execute the following command:\n\n`lsusb -v`\n\nThen let me know the ID shown.",
])
def test_work_handed_back_is_done_by_ember(reply: str) -> None:
    assert typed.passed_back(reply) == ("lsusb -v", "To confirm it is connected, I need more detail.")


@pytest.mark.parametrize("reply", [
    "Mint has 70G free; nothing to clear.",
    "You can run `df -h` at any time to see this yourself.",  # a tip, with nothing wanted back
    "Please do not run `rm -rf /tmp/x` yet; tell me what is in it first.",
])
def test_a_tip_is_not_work_handed_back(reply: str) -> None:
    assert typed.passed_back(reply)[0] == ""


def test_who_asks_for_the_command_gets_the_command() -> None:
    assert typed.wants_to_be_told("what is the command to list usb devices?")
    assert typed.wants_to_be_told("how do I check free space?")
    assert not typed.wants_to_be_told("proceed.  you don't need to keep asking")
    assert not typed.wants_to_be_told("please run the commands")


@pytest.mark.parametrize(("question", "reply", "want"), [
    ("please run the commands", "Which commands do you want me to run?", True),
    ("proceed.  you don\u2019t need to keep asking", "Should I check the disk or the USB bus?", True),
    ("investigate and tell me what you need", "COM17 is the scanner.", False),
    ("what is a good first radio?", "What is your budget?", False),
])
def test_a_go_ahead_is_not_answered_with_a_question(question: str, reply: str, want: bool) -> None:
    assert followup.asked_back(question, reply) is want


def test_told_to_go_ahead_ember_goes_ahead(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    script = Script(["Which commands do you want me to run?", {"command": "echo usb-list"}, "Two ports are there."])
    monkeypatch.setattr(agent, "stream_chat", script)
    monkeypatch.setattr("ember.exec_cmd.run_local", lambda cmd, t: RunResult(0, "usb-list"))
    events = _send(exec_client, "please run the commands", exec_client.target_id)  # type: ignore[attr-defined]
    assert any(e["type"] == "action" for e in events) and events[-1]["type"] == "done"


# ---------- what the second replay showed (2027-01-02) ----------

def test_an_order_to_the_user_is_run_even_without_paste_the_output() -> None:
    reply = ("To confirm the Bearcat is connected, I need to see the full device names.\n\n"
             "Please run this command on Los Gatos to get the complete friendly names for the USB devices:\n\n"
             "`Get-PnpDevice -PresentOnly | Select-Object FriendlyName, InstanceId | Format-Table`\n\n"
             "Once I have the full names, I can confirm which port is the Bearcat.")
    command, text = typed.passed_back(reply)
    assert command.startswith("Get-PnpDevice -PresentOnly")
    assert text.endswith("full device names.")


def test_a_bare_powershell_command_goes_through_powershell_and_needs_no_click() -> None:
    line = winside.through_powershell(
        "Get-PnpDevice -PresentOnly | Where-Object { $_.Class -eq 'Ports' } | Format-Table")
    assert line.startswith(f"{winside.POWERSHELL} -NoProfile -Command \"Get-PnpDevice")
    ready = winside.keep_dollars(line)
    assert "\\$_.Class" in ready
    assert classify(ready, "linux", "/home/matt").level == SAFE
    assert winside.through_powershell("ls -la") == "ls -la"
    assert winside.through_powershell("get-iplayer --help") == "get-iplayer --help"
    assert '\\"two words\\"' in winside.through_powershell('Get-Process -Name "two words"')


@pytest.mark.parametrize("question, reply, back", [
    ("investigate and tell me what you need", "COM17 is the likely scanner.\n\nTo confirm it, can you tell me the COM "
     "port number assigned to COM17? If not, I can run a command to find out.", True),
    ("I need you to scan the usb bus on the los gatos machine.",
     "COM17 is the adapter.\n\nWhat is the COM port?", True),
    ("please run the commands", "Please tell me what you need me to do or which project you are working on.", True),
    ("how do I store onions?", "Which kind of onions do you have?", False),
    ("I need you to write a letter to the county", "Who is it for?", False),
    ("please run the commands", "The disk is 85% full.", False),
])
def test_a_job_is_not_asked_back(question: str, reply: str, back: bool) -> None:
    assert followup.asked_back(question, reply) is back


def test_a_windows_path_is_run_on_the_computer_it_was_found_on() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY, conversation_id INT, target_id INT, command TEXT, "
                 "output TEXT, found TEXT, status TEXT, exit_code INT)")
    path = "/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe"
    conn.execute("INSERT INTO actions VALUES (1, 7, 1, 'which ffmpeg', '', ?, 'ran', 1)", (f"Windows has it: {path}",))
    conn.execute("INSERT INTO actions VALUES (2, 7, 0, ?, 'No such file', '', 'ran', 127)", (f"{path} -version",))
    assert notfound.where_it_is(conn, 7, f"{path} -version", 0) == 1
    assert notfound.where_it_is(conn, 7, f"'{path}' -version", 2) == 1
    assert notfound.where_it_is(conn, 8, f"{path} -version", 0) == 0  # another chat knows nothing about it
    assert notfound.where_it_is(conn, 7, "df -h", 0) == 0


def test_a_model_s_marks_and_endless_lines_do_not_reach_the_user() -> None:
    told = "I'll check pyserial first.\n\nthought\n\nthought\n<channel|>Linux cannot see COM17."
    assert typed.without_marks(told) == "I'll check pyserial first.\n\nLinux cannot see COM17."
    assert typed.without_marks("The TV channel list is a thought away.") == "The TV channel list is a thought away."
    assert repeats.short_rulers("Date: " + "\\_" * 300 + " |") == "Date: " + "\\_" * 12 + " |"
    assert repeats.short_rulers("Name: __________") == "Name: __________"


def test_one_token_over_and_over_is_an_end_and_not_an_error() -> None:
    stream = iter([{"message": {"content": "Level 1."}}, {"error": "prediction aborted, token repeat limit reached"}])
    said = list(ollama._read_chat(stream))
    assert said[0] == ("content", "Level 1.")
    assert repeats.STOPPED in said[1][1]
    with pytest.raises(RuntimeError):
        list(ollama._read_chat(iter([{"error": "out of memory"}])))


@pytest.mark.parametrize("question, new", [
    ("please run the commands", False),
    ("investigate and tell me what you need.  you are authorized to run read only commands", False),
    ("you are authorized to use sudo", False),
    ("run the commands to check the weather station", True),
    ("investigate why the barn roof leaks", True),
])
def test_leave_to_go_on_is_not_a_new_subject(question: str, new: bool) -> None:
    first = "I need you to scan the usb bus on the los gatos machine to find the bearcat scanner. can you do that?"
    assert followup.turned_page(question, [first], "I can do that. Plug in the cable.") is new


def test_the_last_ways_a_job_was_handed_back() -> None:
    reply = ("To get the ffmpeg version, run this directly on the Windows machine itself:\n\n"
             "`/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe -version`\n\nThis will output the version number directly.")
    assert typed.handed_over(reply)[0] == "/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe -version"
    assert followup.asked_back("proceed.  you don't need to keep asking", "COM17 is the port.\n\nTo proceed, I need to "
                               "know which software you use. Once you provide the name, I can help you run it.")


def test_the_cable_s_own_number_is_not_the_scanner() -> None:
    said = ports.read('"OK","Ports","USB Serial Port (COM17)","FTDIBUS\\VID_0403+PID_6001+BG04WXIHA\\0000"')
    assert "the cable's own number" in said
    assert "do not list the devices again" in said


@pytest.mark.parametrize("command, output", [
    ("ls /dev/tty*", "/dev/tty\n"), ("ls -l /dev/ttyS*", "ls: cannot access '/dev/ttyS*': No such file or directory"),
    ("ls /dev", "null\ntty\n"), ("dmesg | grep -i usb", ""),
])
def test_every_way_of_looking_for_a_port_leads_to_windows(command: str, output: str) -> None:
    assert ports.nothing_on_linux(command, RunResult(0, output, ""))
    assert not ports.nothing_on_linux(command, RunResult(0, "crw-rw---- /dev/ttyUSB0", ""))
    assert not ports.nothing_on_linux("ls /dev/shm", RunResult(0, "", ""))


def test_a_made_up_powershell_command_is_answered_with_a_real_one() -> None:
    said = RunResult(1, "Get-USBDevice : The term 'Get-USBDevice' is not recognized as the name of a cmdlet", "")
    name = notfound.missing_name("x", said)
    told = notfound.note("linux", "Los Gatos", name, lambda line, seconds: RunResult(0, "", ""), "x")
    assert name == "Get-USBDevice"
    assert "Get-PnpDevice -PresentOnly" in notfound.ready_command(told)
    assert notfound.ready_command(notfound.note("windows", "W", name, lambda a, b: RunResult(0, "", ""))) != ""
    other = notfound.note("linux", "Los Gatos", "Get-Weather", lambda line, seconds: RunResult(0, "", ""))
    assert "sure exists" in other


def test_an_approved_command_is_remembered(tmp_path: Path) -> None:
    ctx = agent.AgentCtx(tmp_path / "x.db", "", None, 1, 1, 0, "m", False, 0)
    ctx.ran = {"Mint|ls": "old list"}
    agent._keep_approved(ctx, "Mint|bad", {"exit_code": 1}, "it failed")
    assert ctx.ran == {"Mint|ls": "old list", "Mint|bad": "it failed"}
    agent._keep_approved(ctx, "Mint|rm a", {"exit_code": 0}, "done")
    assert ctx.ran == {"Mint|rm a": "done"}  # the list from before the removal is not true any more


def test_a_lone_thought_mark_is_cut() -> None:
    assert typed.without_marks("I will look.\n\nthought\n\nCOM17 is the port.") == "I will look.\n\nCOM17 is the port."
    assert typed.without_marks("A thought\n\nmore") == "A thought\n\nmore"


LISTED = {"COM11": "IC-7300_02047149", "COM17": ""}


@pytest.mark.parametrize("command, asked, stopped", [
    ("pio run -t upload --upload-port COM11", "read the bearcat scanner", True),
    ("python3 read.py COM17", "read the bearcat scanner", False),
    ("python3 read.py COM11", "read the frequency of my icom 7300", False),
    ("python3 read.py COM11", "send ID to com11", False),
    ("df -h", "read the bearcat scanner", False),
])
def test_nothing_is_sent_to_another_device(command: str, asked: str, stopped: bool) -> None:
    assert bool(ports.other_device(LISTED, command, asked)) is stopped


def test_a_port_nobody_saw_is_put_right() -> None:
    said = ports.made_up(LISTED, "The scanner is now identified as COM18.", "find the scanner")
    assert "COM18 is in no list" in said and "COM11 (IC-7300_02047149), COM17" in said
    assert ports.made_up(LISTED, "The scanner is on COM17.", "") == ""
    assert ports.made_up(LISTED, "COM5 it is.", "the scanner is on COM5") == ""
    assert ports.made_up({}, "On Windows it is often COM3.", "") == ""


def test_the_chat_stops_a_command_for_the_wrong_radio(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    listing = '"OK","Ports","Silicon Labs CP210x (COM11)","USB\\VID_10C4&PID_EA60\\IC-7300_02047149"'
    flash = "esptool --port COM11 write_flash 0 x.bin"
    script, _ran = _rig(monkeypatch, [
        {"command": "ls /dev/serial", "reason": "look"}, {"command": flash, "reason": "flash"},
        "I do not know which port the scanner is on."])
    ran: list[str] = []

    def run(_spec: Any, _secret: Any, command: str, *_a: Any, **_k: Any) -> RunResult:
        ran.append(command)
        return RunResult(0, listing, "")

    monkeypatch.setattr("ember.agent.run_on_target", run)
    events = _send(exec_client, "find the bearcat scanner", exec_client.target_id)  # type: ignore[attr-defined]
    assert ran == ["ls /dev/serial"]
    assert "approve" not in {e["type"] for e in events} and "do not know which port" in _text(events)


def test_a_program_inside_powershell_gets_its_real_path() -> None:
    path = "/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe"
    line = f'{PS} -NoProfile -Command "ffmpeg -version"'
    said = RunResult(1, "ffmpeg : The term 'ffmpeg' is not recognized as the name of a cmdlet", "")
    assert notfound.missing_name(line, said) == "ffmpeg"
    told = notfound.note("linux", "Los Gatos", "ffmpeg", lambda a, b: RunResult(0, path, ""), line)
    assert notfound.ready_command(told) == f"{path} -version"


def test_a_cable_in_the_list_is_not_called_unplugged() -> None:
    both = ('"Silicon Labs CP210x (COM11)","USB\\VID_10C4&PID_EA60\\IC-7300_02047149"\n'
            '"USB Serial Port (COM17)","FTDIBUS\\VID_0403+PID_6001+BG04WXIHA\\0000"')
    assert "most likely on COM17" in ports.read(both) and "Do not say it is not connected" in ports.read(both)
    assert "is not connected.]" in ports.read(both.split("\n")[0])


def test_a_program_found_on_one_computer_is_not_missing_on_another() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE actions(id INTEGER PRIMARY KEY, conversation_id INT, target_name TEXT, found TEXT)")
    path = "/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe"
    found = notfound.note("linux", "Los Gatos", "ffmpeg", lambda a, b: RunResult(0, path, ""), "which ffmpeg")
    conn.execute("INSERT INTO actions VALUES (1, 7, 'Los Gatos', ?)", (found,))
    told = notfound.found_before(conn, 7, "P1", "ffmpeg", "ffmpeg -version 2>&1 | head -n 5")
    assert notfound.ready_command(told) == f"{path} -version 2>&1 | head -n 5"
    assert notfound.found_before(conn, 7, "P1", "nmap", "nmap -sn x") == ""
    assert notfound.found_before(conn, 7, "Los Gatos", "ffmpeg", "ffmpeg -version") == ""
