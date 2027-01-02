"""The chat is not thrown away while the same job is going on, and Ember remembers what it found out.

From the 26B replay of Matt's own session: "give me the complete list of hosts and ip addresses" was read as a
new subject, so the sweep that had just found fourteen hosts was dropped; the real path of a missing program was
forgotten by the next turn; and a false "I only have access to the Linux environments" line stood above the
output of the Windows scan the model had just run.
"""

from __future__ import annotations

from ipaddress import ip_network
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import actnotes, agent, fieldcare, followup, netfacts, notfound, typed
from ember.db import connect, init_db, now
from ember.runner import RunResult
from tests.test_exec import Script, _events, _send, exec_client  # noqa: F401  # exec_client is a fixture

SWEEP = "give me the results of a nmap ping sweep of the local network you are on."
MINT = "try running it from the mint machine"
LIST = "give me the complete list of hosts and ip addresses"
HOUSE = (
    "can you tell me how to secure my cul-de-sac?  power has been out for 6 days.  Society has broken down. "
    "I have 1600' of barbed wire and 300' of concertina razor wire.  Give me a solid plan.\n"
    "1. how to fortify.  We can only afford one posted lookout.\n"
    "2. how to establish surveillance (we have 4x poe cameras running on battery).\n"
    "3. how to setup comms with trusted parties.  we have grms, fmrs and ham radio."
)
FOUND = (
    "\n[ember: nmap is not on the Linux side of Los Gatos, but Windows has it. Ember looked: "
    "/mnt/c/Program Files (x86)/Nmap/nmap.exe. To use it from here, run it by that whole path, quoted. "
    "Run exactly this now: '/mnt/c/Program Files (x86)/Nmap/nmap.exe' -sn 192.168.1.0/24 . "
    "Anything it prints about drives is Windows' own, not Linux's.]"
)


def test_hosts_and_addresses_are_computer_talk() -> None:
    """The question that lost the list did not even count as being about computers."""
    assert followup.about_computers(LIST)
    assert followup.about_computers("what are the ip addresses on the house network?")
    assert not followup.about_computers("how many onions should I store for the winter?")


def test_the_list_question_asks_for_output() -> None:
    assert followup.wants_output(LIST)
    assert followup.wants_output("give me the nmap output, then format it in a network inventory report")
    assert not followup.wants_output("how do I keep potatoes from sprouting?")
    assert agent.wants_output is followup.wants_output  # one rule, used by the turn and by routes_exec


@pytest.mark.parametrize(
    ("question", "working", "want"),
    [
        (LIST, True, False),  # the sweep ran: this is the same job, and its hosts must stay in front
        (LIST, False, True),  # nothing has run, so it shares nothing with the chat and stands on its own
        (MINT, True, False),
        (HOUSE, True, True),  # still a new subject: the network chat would answer it as a machine job
        ("I really need help with the tactical and colapse planning", True, True),
    ],
)
def test_turned_page_while_working(question: str, working: bool, want: bool) -> None:
    assert followup.turned_page(question, [MINT, SWEEP], "", working) is want


def _chat(db: Path) -> None:
    init_db(db)
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO users(id, username, pw_hash, created_at) VALUES (1, 'u', 'x', ?)", (now(),))
        conn.execute(
            "INSERT INTO conversations(id, user_id, title, model, created_at, updated_at) "
            "VALUES (1, 1, 't', 'qwen3.5:4b', ?, ?)", (now(), now()))


def _action(db: Path, command: str, output: str, found: str = "", status: str = "ran") -> None:
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO actions(conversation_id, after_message_id, user_id, target_name, command, risk, status, "
            "exit_code, output, found, created_at) VALUES (1, 1, 1, 'Los Gatos', ?, 'safe', ?, 0, ?, ?, ?)",
            (command, status, output, found, now()),
        )


def _ran(db: Path) -> bool:
    with connect(db) as conn:
        return followup.ran_commands(conn, 1)


def test_ran_commands_sees_the_work(tmp_path: Path) -> None:
    db = tmp_path / "ember.db"
    _chat(db)
    assert not _ran(db)
    _action(db, "nmap -sn 192.168.1.0/24", "14 hosts up", status="pending")
    assert not _ran(db)  # asked for, not answered yet
    _action(db, "df -h", "/dev/nvme0n1p2 126G")
    assert _ran(db)


def test_what_ember_found_is_still_there_next_turn(tmp_path: Path) -> None:
    """The path Ember looked up goes in the note, so the turn after this one still has it."""
    db = tmp_path / "ember.db"
    _chat(db)
    _action(db, "nmap -sn 192.168.1.0/24", "nmap: command not found", FOUND)
    with connect(db) as conn:
        notes = actnotes.notes_by_message(conn, 1, 0, 1, 32768)
    note = "\n".join(notes.values())
    assert "/mnt/c/Program Files (x86)/Nmap/nmap.exe" in note
    assert "Run exactly this now:" in note


def test_the_ready_command_is_read_back_out() -> None:
    assert notfound.found_name(FOUND) == "nmap"
    assert notfound.ready_command(FOUND) == "'/mnt/c/Program Files (x86)/Nmap/nmap.exe' -sn 192.168.1.0/24"
    assert notfound.ready_command("[ember: nmap is not installed anywhere]") == ""
    assert notfound.found_name("no finding here") == ""


def test_a_command_handed_over_after_a_full_stop_is_run() -> None:
    reply = ("Since `nmap` is installed on Los Gatos but not in the current shell's PATH, I will try to locate "
             "the binary to run it directly.\n\n`which nmap`")
    command, kept = typed.handed_over(reply)
    assert command == "which nmap"
    assert "which nmap" not in kept
    assert typed.handed_over("Be careful with this one.\n\n`dd if=/dev/zero of=/dev/sda`") == ("", "")
    assert typed.handed_over("I can try to symlink it or add its directory to your `$PATH`.") == ("", "")


def test_the_false_access_claim_goes_and_the_list_stays() -> None:
    """The model glued the host list straight onto the claim, with no space. Cutting by sentence took the list."""
    glued = ("I only have access to the Linux environments on P1, Los Gatos, and Mint.starlink.internal "
             "(192.168.1.1)\npi.hole (192.168.1.2)\n192.168.1.29")
    kept = fieldcare.without_the_claim(glued)
    assert kept.startswith("starlink.internal (192.168.1.1)")
    assert "pi.hole (192.168.1.2)" in kept
    assert "only have access" not in kept


def test_the_claim_is_recognised_in_its_plain_form() -> None:
    assert fieldcare.wont_run("I only have access to the Linux environments on P1 and Mint.")
    assert fieldcare.wont_run("I can only reach the Linux side of these computers.")
    assert fieldcare.wont_run("My access is limited to the three hosts above.")
    assert not fieldcare.wont_run("The disk on Mint is 68 percent full, with 39G free.")


def test_one_sentence_goes_not_the_answer() -> None:
    reply = "I cannot run commands on a Windows host. The disk is 39G free. Mint is at 68 percent."
    kept = fieldcare.without_the_claim(reply)
    assert kept == "The disk is 39G free. Mint is at 68 percent."
    plain = "The disk is 39G free."
    assert fieldcare.without_the_claim(plain) == plain


def test_the_network_the_user_meant_is_read_off_the_computer() -> None:
    """Asked for "the 10 network" a model wrote 192.168.10.0/24. The computer's own addresses say which."""
    asked = "then run it from los gatos windows host for both the 192 and the 10 network."
    numbers = netfacts.loose_numbers(asked)
    assert numbers == ["192", "10"]
    mine = [ip_network("192.168.1.0/24"), ip_network("10.0.0.0/24")]
    assert netfacts.meant_nets(mine, numbers) == mine
    fixed = netfacts.instead_of_the_guess("nmap -sn 192.168.1.0/24 192.168.10.0/24", mine, numbers)
    assert fixed == "nmap -sn 192.168.1.0/24 10.0.0.0/24"


def test_a_network_the_computer_is_on_is_left_alone() -> None:
    mine = [ip_network("192.168.1.0/24"), ip_network("10.0.0.0/24")]
    assert netfacts.instead_of_the_guess("nmap -sn 192.168.1.0/24", mine, ["192"]) == ""
    assert netfacts.instead_of_the_guess("nmap -sn 172.16.5.0/24", mine, []) == ""  # nothing was named loosely
    assert netfacts.loose_numbers("how do I keep potatoes from sprouting?") == []


BOTH = "scan the computers on both the 192 and the 10 network."
MINE = [ip_network("10.0.0.0/24"), ip_network("192.168.1.0/24")]
NMAP = "/mnt/c/Program Files (x86)/Nmap/nmap.exe"


@pytest.mark.parametrize(
    ("command", "want"),
    [
        ("nmap -sn 192.168.1.0/24", "nmap -sn 192.168.1.0/24 10.0.0.0/24"),  # half of it was left out
        ("nmap -sn 192.168.1.0/24 10.0.0.0/8", "nmap -sn 192.168.1.0/24 10.0.0.0/24"),  # 16 million addresses
        ("nmap -sn 192.168.10.0/24", "nmap -sn 192.168.1.0/24 10.0.0.0/24"),
        ("nmap -sn 192.168.1.0/24 10.0.0.0/24", ""),
    ],
)
def test_both_networks_are_scanned(command: str, want: str) -> None:
    assert netfacts.instead_of_the_guess(command, MINE, ["192", "10"]) == want


@pytest.mark.parametrize(
    ("command", "want"),
    [
        ("nmap -sn 192.168.1.1-254,10.0.0.1-254", "nmap -sn 192.168.1.0/24 10.0.0.0/24"),  # nmap scans nothing
        (f"'{NMAP}' -sn 192.168.1.1/24", f"'{NMAP}' -sn 192.168.1.0/24"),
        ("nmap -sn 192.168.1.0/24,10.0.0.5", "nmap -sn 192.168.1.0/24 10.0.0.5"),
        ("nmap -sn 192.168.1.*", "nmap -sn 192.168.1.0/24"),
        ("nmap -p 22,80 192.168.1.1,5,9", "nmap -p 22,80 192.168.1.1,5,9"),  # a list nmap does take
        ("nmap -sn 192.168.1.10-20", "nmap -sn 192.168.1.10-20"),
        ("nmap 10.0.0.0/24 --exclude 10.0.0.1,10.0.0.2", "nmap 10.0.0.0/24 --exclude 10.0.0.1,10.0.0.2"),
        ("nmap 10.0.0.0/24 --exclude=10.0.0.1,10.0.0.2", "nmap 10.0.0.0/24 --exclude=10.0.0.1,10.0.0.2"),
        ("ip addr add 192.168.1.5/24 dev eth0; nmap -sn 10.0.0.1/24",
         "ip addr add 192.168.1.5/24 dev eth0; nmap -sn 10.0.0.0/24"),
        ("df -h", "df -h"),
    ],
)
def test_scan_targets_are_written_so_nmap_takes_them(command: str, want: str) -> None:
    assert netfacts.tidy_targets(command) == want


def test_an_oddly_written_network_still_gets_its_missing_partner() -> None:
    command = netfacts.tidy_targets(f"'{NMAP}' -sn 192.168.1.1/24")
    assert netfacts.instead_of_the_guess(command, MINE, ["192", "10"]) == f"'{NMAP}' -sn 192.168.1.0/24 10.0.0.0/24"


def test_the_reply_names_only_what_was_scanned() -> None:
    said = "I will scan both the 192.168.1.0/24 and 192.168.10.0/24 networks.\n\n192.168.1.1\n10.0.0.24"
    ran = [f"'{NMAP}' -sn 192.168.1.0/24 10.0.0.0/24"]
    assert netfacts.only_what_was_scanned(said, ran) == said.replace("192.168.10.0/24", "10.0.0.0/24")
    half = netfacts.only_what_was_scanned(said, ["nmap -sn 192.168.1.0/24"])
    assert half == "I will scan the 192.168.1.0/24 network.\n\n192.168.1.1\n10.0.0.24"  # what was scanned stays said
    assert netfacts.only_what_was_scanned("All 14 are on 192.168.1.0/24.", ran) == "All 14 are on 192.168.1.0/24."


def test_the_path_goes_in_wherever_the_program_is_called() -> None:
    fixed = notfound.with_path("nmap -sn 10.0.0.0/24 && nmap -sn 192.168.1.0/24", "nmap", "/c/nmap.exe")
    assert fixed == "/c/nmap.exe -sn 10.0.0.0/24 && /c/nmap.exe -sn 192.168.1.0/24"
    assert notfound.with_path("grep nmap log.txt", "nmap", "/c/nmap.exe") == ""
    assert notfound.ready_command(f"{notfound.READY}/c/x.exe ./a .{notfound.READY_END} about") == "/c/x.exe ./a ."
    assert notfound.ready_command(f"{notfound.READY}/c/x.exe --all --but-cut-o") == ""


def _house(monkeypatch: pytest.MonkeyPatch, windows_has_it: bool) -> list[str]:
    """A computer whose Linux side has no nmap. Returns the commands it was asked to run."""
    asked: list[str] = []

    def run(*args: Any, **_kw: Any) -> RunResult:
        command = str(args[2])
        asked.append(command)
        if NMAP in command:
            return RunResult(0, "Nmap scan report for 192.168.1.1\nNmap scan report for 10.0.0.24", "", None)
        return RunResult(127, "bash: nmap: command not found", "", None)

    def look(*args: Any, **_kw: Any) -> RunResult:
        if "ip -o" in str(args[2]):
            return RunResult(0, "192.168.1.213/24\n10.0.0.10/24", "", None)
        return RunResult(0, "C:\\Program Files (x86)\\Nmap\\nmap.exe" if windows_has_it else "", "", None)

    monkeypatch.setattr(agent, "run_on_target", run)
    monkeypatch.setattr(agent, "run_plain", look)
    return asked


def _ask(c: TestClient) -> list[dict[str, Any]]:
    """Send the question, and press Approve for every command Ember shows first. nmap always waits for that."""
    events = _send(c, BOTH, c.target_id)  # type: ignore[attr-defined]
    for _ in range(3):
        if events[-1]["type"] != "paused":
            break
        card = [e for e in events if e["type"] == "confirm"][-1]["action"]["id"]
        events += _events(c.post(f"/api/actions/{card}/decide", json={"decision": "approve"}).text)
    return events


def _reply(events: list[dict[str, Any]]) -> str:
    text = ""
    for event in events:
        if event["type"] == "token":
            text += event["t"]
        elif event["type"] == "rewrite":
            text = event["text"]
    return text


def test_a_program_on_the_windows_side_is_run_from_there(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """The model asks once, for half the job, with the bare name. Ember scans both networks with the real program."""
    asked = _house(monkeypatch, windows_has_it=True)
    script = Script([{"command": "nmap -sn 192.168.1.0/24"}, "192.168.1.1\n10.0.0.24"])
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _ask(exec_client)
    assert asked == ["nmap -sn 192.168.1.0/24 10.0.0.0/24", f"'{NMAP}' -sn 192.168.1.0/24 10.0.0.0/24"]
    assert len(script.seen) == 2  # the second command did not wait for the model to think of it
    assert "did not run" not in _reply(events)


def test_an_old_list_is_not_passed_off_as_a_new_one(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """nmap was nowhere on the computer, and the reply still listed the hosts another one had found."""
    _house(monkeypatch, windows_has_it=False)
    script = Script([{"command": "nmap -sn 192.168.1.0/24"}, "192.168.1.1\n192.168.1.2"])
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _ask(exec_client)
    told = str(script.seen[1][-1]["content"])
    assert agent.DID_NOT_RUN in told and agent.WANTED_OUTPUT not in told
    assert "the command did not run on" in _reply(events)
