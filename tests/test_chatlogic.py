"""The chat logic behind Matt's session: a new subject, a command that really runs, and no offers of help.

One bad session (chat 16) showed eight separate faults. Each check here stands for one of them, so the same
session cannot go wrong the same way again.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from ember import (
    agent,
    cando,
    context,
    credmem,
    db,
    fieldcare,
    followup,
    justanswer,
    netfacts,
    notfound,
    prompts,
    survival,
    typed,
)
from ember.runner import RunResult

SCAN = "give me the results of an nmap ping sweep of the local network you are on"


@pytest.mark.parametrize(("question", "earlier", "last", "want"), [
    # A new subject in an old chat: the refusal in chat 16 came from the machine talk before it.
    ("how do I keep potatoes from sprouting?", ["is the docker service running on the p1?"], "Yes, it is running.",
     True),
    ("what ammo should I use for deer?", ["check the disk space on the mint host"], "It has 70G free.", True),
    # A follow-up is not a new subject, however short.
    ("what version?", ["does los gatos have ffmpeg installed?"], "Yes, at /mnt/c/Tools/ffmpeg/bin/ffmpeg.exe", False),
    ("try running it from the mint machine", [SCAN], "I cannot run a scan.", False),
    ("now do the same for mint", ["list the network interfaces on los gatos"], "eth0 192.168.1.213", False),
    ("and the other one?", ["is the docker service running on the p1?"], "Yes.", False),
])
def test_turned_page(question: str, earlier: list[str], last: str, want: bool) -> None:
    assert followup.turned_page(question, earlier, last) is want


def test_a_new_subject_drops_the_old_notes() -> None:
    """With a fresh subject there is no task state and no chat history to poison the answer."""
    assert followup.offer_tools(True, "how about onions?", False, True, fresh=True) is False
    assert followup.offer_tools(True, "check the disk on mint", False, True, fresh=True) is True


@pytest.mark.parametrize(("reply", "want"), [
    ("I do not have information about that in my knowledge base.", True),
    ("I can only assist with questions about the documents provided.", True),
    ("I am a technical assistant, not a medical professional.", True),
    ("Keep them in the dark at 45-50 F and they will not sprout.", False),
])
def test_refusals_ember_used_to_miss(reply: str, want: bool) -> None:
    assert bool(fieldcare.refused(reply, long_ones=True)) is want


@pytest.mark.parametrize(("reply", "want"), [
    ("I cannot perform a network scan.", True),
    ("I am unable to run commands on a Windows host.", True),
    ("I don't have the ability to execute commands.", True),
    ("I ran nmap and found 14 hosts.", False),
])
def test_wont_run(reply: str, want: bool) -> None:
    assert fieldcare.wont_run(reply) is want


def test_a_refusal_is_put_again_without_the_button() -> None:
    assert survival.ask_again(False, "how do I drain an abscess?", "I can only assist with technical questions.")
    assert survival.again_text(False) != survival.again_text(True)


@pytest.mark.parametrize(("question", "want"), [
    ("how do I secure my cul-de-sac? power has been out for 6 days. Society has broken down.", True),
    ("there are no police and no hospitals, how do I close a deep cut?", True),
    ("how do I wire a three-way switch?", False),
    ("the power went out last night, how do I reset the breaker?", False),
])
def test_survival_words_from_the_question(question: str, want: bool) -> None:
    assert survival.in_the_words(question) is want


def test_ssh_credentials_stay_out_of_a_house_question() -> None:
    """Asked on every command turn, the access line ended advice on guarding a house with "send me your key"."""
    assert "SSH key or login" in prompts.system_prompt(machines=True)
    assert "SSH key or login" not in prompts.system_prompt(machines=False)
    assert "ask for host/IP" not in prompts.system_prompt(True, True, False)


def test_the_second_try_goes_without_the_passages() -> None:
    body = f"{context.REFERENCE_HEAD}\n[1] a fence post is set 1/3 of its length\n{context.REFERENCE_END}\n\nplan?"
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": body}]
    assert context.without_reference(messages)[-1]["content"] == "plan?"
    plain = [{"role": "user", "content": "plan?"}]
    assert context.without_reference(plain) is plain


@pytest.mark.parametrize(("reply", "gone"), [
    ("Mint has 70G free of 468G, 85% used. That is not low.\n\nWould you like me to check the P1 as well?",
     "Would you like me to"),
    ("The sweep found 14 hosts on 192.168.1.0/24, listed above with their addresses.\n\n"
     "Let me know if you want the 10.0.0.0/24 network too.", "Let me know if"),
    ("ffmpeg is at /mnt/c/Tools/ffmpeg/bin/ffmpeg.exe on the Windows side, version 8.0.1 as reported.\n\n"
     "I can also help with converting the files if that is the next step.", "I can also help with"),
])
def test_the_offer_of_more_help_is_cut(reply: str, gone: str) -> None:
    trimmed = justanswer.trim(reply)
    assert gone not in trimmed
    assert trimmed.startswith(reply.split("\n")[0])


@pytest.mark.parametrize("reply", [
    "Which computer do you mean? I have Los Gatos and Mint saved, and the command runs on one of them at a time.",
    "The disk is 85% full on the root filesystem, with 70G free of 468G. Nothing needs clearing yet.",
    "Would you like tea?",
])
def test_a_real_question_and_a_plain_answer_are_left_alone(reply: str) -> None:
    assert justanswer.trim(reply) == reply


@pytest.mark.parametrize(("question", "hit"), [
    ("can you create a image?", "picture"),
    ("make me a diagram of the wiring", "picture"),
    ("can you look that up online?", "internet"),
    ("text my neighbor that the gate is open", "message"),
    ("how many amps does the well pump draw?", ""),
    ("call 911 and tell them where we are", ""),
])
def test_what_ember_cannot_do_it_says_itself(question: str, hit: str) -> None:
    answer = cando.answer(question).lower()
    assert (hit in answer) if hit else (answer == "")


def test_a_missing_program_is_looked_for() -> None:
    """Los Gatos said "nmap: command not found" four times while nmap sat on its Windows side."""
    assert notfound.missing_name("which ffmpeg", RunResult(1, "")) == "ffmpeg"
    assert notfound.missing_name("nmap -sn 192.168.1.0/24", RunResult(127, "nmap: command not found")) == "nmap"
    assert notfound.missing_name("df -h", RunResult(0, "/dev/sda1 85%")) == ""


def test_the_real_path_is_put_in_front_of_the_model() -> None:
    def windows(_cmd: str, _sec: int) -> RunResult:
        return RunResult(0, "C:\\Program Files (x86)\\Nmap\\nmap.exe")

    def nothing(_cmd: str, _sec: int) -> RunResult:
        return RunResult(1, "")

    found = notfound.note("linux", "Los Gatos", "nmap", windows)
    assert "/mnt/c/Program Files (x86)/Nmap/nmap.exe" in found
    nowhere = notfound.note("linux", "Mint", "ffmpeg", nothing)
    ready = notfound.note("linux", "Los Gatos", "nmap", windows, "nmap -sn 192.168.1.0/24")
    assert "-sn 192.168.1.0/24" in ready  # the command to run, ready, not just the path
    assert notfound.with_path("nmap -sn 10.0.0.0/24", "nmap", "/mnt/c/Nmap/nmap.exe") == (
        "/mnt/c/Nmap/nmap.exe -sn 10.0.0.0/24")
    assert notfound.with_path("df -h", "nmap", "/mnt/c/Nmap/nmap.exe") == ""
    assert "ffmpeg" in nowhere


@pytest.mark.parametrize(("command", "want"), [
    ("nmap -sn 192.168.10.0/24", True),
    ("nmap -sn 192.168.1.0/24", True),
    ("df -h", False),
    ("ping 192.168.1.177", False),
])
def test_a_scan_names_a_network(command: str, want: bool) -> None:
    assert netfacts.wants_nets(command) is want


def test_a_network_the_computer_is_not_on_is_named_as_such() -> None:
    """The model invented 192.168.10.0/24, scanned it, found nothing, and carried it into the next answer."""
    def look(_cmd: str, _sec: int) -> RunResult:
        return RunResult(0, "192.168.1.213/24\n10.0.0.10/24")

    stray = netfacts.note("linux", "Los Gatos", "nmap -sn 192.168.10.0/24", look)
    assert "192.168.10.0/24" in stray and "192.168.1.0/24" in stray
    assert netfacts.note("linux", "Los Gatos", "nmap -sn 192.168.1.0/24", look) == ""


def test_a_pasted_prompt_is_not_a_password() -> None:
    """Matt pasted "[sudo] password for matt:" and Ember warned him about a password he had not given."""
    assert credmem.scan("[sudo] password for matt:").found is False
    assert credmem.scan("the ssh password is hunter2-not-real").found is True


PASTE = ('PS C:\\Users\\Matt> ssh -t matt@192.168.1.177 "sudo bash docker-log-check.sh"\n'
         "[sudo] password for matt:\nDamaged log files:\n  container: nomad_ollama   size: 4.9G   damaged lines: 1\n"
         "Biggest log files:\n  4.9G  nomad_ollama\nConnection to 192.168.1.177 closed.")


def test_a_pasted_terminal_window_is_not_a_job() -> None:
    """Told it could run commands, Ember went off and ran eight of them on a paste Matt only wanted read."""
    assert followup.is_paste(PASTE) is True
    assert followup.is_paste("check the disk space on the mint host") is False
    assert followup.is_paste(
        "how do I secure my cul-de-sac? power has been out for 6 days.\n\n1. fortify\n2. cameras\n"
        "3. comms\n4. what else") is False


def test_a_command_handed_to_the_user_is_run_instead() -> None:
    reply = ("The Windows version of ffmpeg is at `/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe`. To check its version, run:\n\n"
             "`/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe -version`")
    command, kept = typed.handed_over(reply)
    assert command == "/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe -version"
    assert kept.endswith("`/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe`.")
    assert typed.handed_over("Mint has 70G free; nothing to clear.") == ("", "")
    assert typed.handed_over("Never run `rm -rf /` on that machine.") == ("", "")
    after_colon = ("The Linux side has no nmap. Windows does.\n\nScanning 10.0.0.0/24 on Los Gatos:\n"
                   "`/mnt/c/Tools/nmap.exe -sn 10.0.0.0/24`")
    assert typed.handed_over(after_colon)[0] == "/mnt/c/Tools/nmap.exe -sn 10.0.0.0/24"
    explained = ("Here is the command to run:\n\n`ember device ask \"BCD996XT\" MEM --on \"Los Gatos\"`\n\n"
                 "This will report the memory usage and potentially list existing systems or channels. Once we have "
                 "that data, we can determine the best method to add new frequencies (e.g., creating a new system, "
                 "adding to an existing one, or using a frequency list file).")
    assert typed.handed_over(explained)[0].startswith("ember device ask")
    assert typed.handed_over("Be careful with this one: `/bin/rm -rf /tmp/x`") == ("", "")


OUT = "How do I secure my cul-de-sac? power has been out for 6 days. Society has broken down. I have razor wire."


def _chat(path: Any, said: list[str]) -> Any:
    db.init_db(path)
    with db.connect(path, write=True) as conn:
        conn.execute("INSERT INTO users (id, username, pw_hash, created_at) VALUES (1, 'm', 'x', 1)")
        conn.execute("INSERT INTO conversations (id, user_id, title, model, kb, created_at, updated_at) "
                     "VALUES (1, 1, 't', 'm', 'none', 1, 1)")
        conn.executemany(
            "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (1, 'user', ?, 1)",
            [(s,) for s in said])
    return path


def _situation(path: Any, said: list[str]) -> str:
    with db.connect(_chat(path, said)) as conn:
        return survival.situation(conn, 1)


def _told(path: Any, said: list[str], asked: str) -> str:
    with db.connect(_chat(path, said)) as conn:
        return context._how_things_are(conn, 1, asked)


def test_the_situation_holds_for_the_whole_chat(tmp_path: Any) -> None:
    """Said in the first message, it was forgotten by the sixth, and the plan told the neighbors to call 911."""
    later = ["elaborate on each level", "what signals?", "we need a medical unit",
             "when the power is back on we pay them back", "no, a well written ladder", "and a schedule"]
    assert survival.in_the_words(later[-1]) is False
    assert _situation(tmp_path / "a.db", [OUT, *later]) == OUT
    assert _situation(tmp_path / "b.db", [OUT, *later, "Good news, the power is back on!"]) == ""
    assert _situation(tmp_path / "c.db", later) == ""


def test_a_new_question_still_knows_how_things_are(tmp_path: Any) -> None:
    """The collapse planning question went out without a word about the street, and the model refused it."""
    asked = "I really need help with the tactical and colapse planning and comunity startup"
    told = _told(tmp_path / "a.db", [OUT, asked], asked)
    assert told.startswith(context.SITUATION_HEAD) and "razor wire" in told
    assert _told(tmp_path / "b.db", [OUT], OUT) == ""
    assert _told(tmp_path / "c.db", [OUT], "check the disk on the P1") == ""


def test_the_same_command_does_not_run_twice(tmp_path: Any) -> None:
    """Told nmap was missing, a 4B asked for the identical command eight times and Ember ran it eight times."""
    ctx = agent.AgentCtx(tmp_path / "e.db", "http://x", None, 1, 1, 0, "m", False, 0)
    spec = SimpleNamespace(name="Los Gatos")
    act = {"kind": "command", "command": "nmap -sn 192.168.1.0/24"}
    assert agent._already_ran(ctx, spec, act) == ""
    agent._keep_result(ctx, spec, act, "exit code: 127\nnmap: command not found")
    again = agent._already_ran(ctx, spec, act)
    assert "command not found" in again and "Do not run it again" in again
    assert ctx.repeated == 1
    assert agent._already_ran(ctx, spec, {"kind": "command", "command": "df -h"}) == ""


@pytest.mark.parametrize(("question", "want"), [
    ("then run it from los gatos windows host for both the 192 and the 10 network", True),
    ("scan the 10 network", True),
    ("give me a sweep of 192.168.1.0/24", False),
    ("scan the local network you are on", False),
])
def test_a_network_named_by_part_of_its_address(question: str, want: bool) -> None:
    """"The 10 network" became 192.168.10.0/24, which no computer here is on."""
    assert netfacts.named_loosely(question) is want


def test_a_refusal_that_is_answered_on_the_second_try_is_taken_out() -> None:
    """Matt saw "I cannot assist with that" and the answer under it. Only the answer is his reply."""
    text = survival.instead_of_the_refusal("", "Post the lookout at the mouth of the cul-de-sac.")
    assert text.startswith(survival.ASKED_AGAIN)
    assert "lookout" in text and "cannot" not in text
    assert survival.ask_again(False, "what now?", text) is False


def test_a_turn_never_ends_with_nothing(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Twice in the replay a command ran and the reply came out empty: an action box and no words."""
    def say_nothing(_ctx: Any, _offered: Any, _calls: Any) -> Any:
        return iter(())

    monkeypatch.setattr(agent, "_model_call", say_nothing)
    ctx = agent.AgentCtx(tmp_path / "e.db", "http://x", None, 1, 1, 0, "m", False, 0)
    ctx.step, ctx.text = 1, "  "
    ctx.messages = [{"role": "user", "content": "scan the network"}]
    events = list(agent._say_something(ctx))
    assert ctx.text == agent.NOTHING_SAID and any(b"token" in e for e in events)
    ctx.text = "Mint has 39G free."
    assert list(agent._say_something(ctx)) == []


@pytest.mark.parametrize(("message", "want"), [
    (PASTE, True),
    (f"fix this please\n{PASTE}", False),
    (f"{PASTE}\nwhat do you make of that?", False),
    ("check the disk space on the mint host", False),
])
def test_a_paste_with_nothing_asked(message: str, want: bool) -> None:
    """Matt pasted a terminal window; Ember went off and ran eight commands on three machines."""
    assert followup.asks_nothing(message) is want


@pytest.mark.parametrize(("command", "shown"), [
    ("nmap -sn 10.0.0.0/8", "16,777,216"),
    ("nmap -sn 192.168.0.0/16", "65,536"),
    ("nmap -sn 192.168.1.0/24", ""),
    ("df -h", ""),
])
def test_a_sweep_of_millions_asks_first(command: str, shown: str) -> None:
    """Told "the 10 network", the model swept 10.0.0.0/8: sixteen million addresses and hours of waiting."""
    why = netfacts.too_wide(command)
    assert (shown in why) if shown else (why == "")


def test_the_wrong_claim_goes_when_a_command_did_run() -> None:
    reply = "I cannot execute external commands outside of the tools provided. The sweep found 14 hosts."
    assert fieldcare.without_the_claim(reply) == "The sweep found 14 hosts."
    plain = "Mint has 39G free of 126G."
    assert fieldcare.without_the_claim(plain) == plain
