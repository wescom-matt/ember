"""Command turns that went wrong for Matt on 2026-12-30: Mint taken for coins, commands typed and never run, loops."""

from __future__ import annotations

import dataclasses
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import agent, chat, followup, lookback, machines, ollama, prompts, repeats, smalltalk, typed
from ember import kb as library
from ember.db import connect, init_db, now
from ember.runner import RunResult
from tests.conftest import ADMIN_PW, FakeKB, login
from tests.test_stuck import _run, make_ctx

LOOP = ("**Command:** `ls /dev/tty*` on `chat`.\n*Reason:* To see the physical \"fingers\" of the machine.\n"
        "*Result:* I'll read the output.\n\n"
        "*Wait,* I need to check the process list too. I'll do a combined check.\n\n")
START = "The user is asking about Los Gatos. I'll run a command to see what is running.\n\n"
REACH = "can you reach the mint machine?"


def _machines(db: Path) -> None:
    with connect(db) as conn:
        for name, kind, host in (("Los Gatos", "ssh", "192.168.1.213"), ("Mint", "ssh", "192.168.1.64"),
                                 ("CC2", "printer", "192.168.1.9")):
            conn.execute("INSERT INTO targets(name, kind, host, port, username, os, roles, created_at) "
                         "VALUES (?, ?, ?, 22, 'matt', 'linux', 'general', 1)", (name, kind, host))


# ---------- going round in circles ----------
def test_a_loop_is_noticed_early_and_cut_back() -> None:
    watch, text, keep = repeats.Watch(), START + LOOP * 40, -1
    for at in range(0, len(text), 7):
        keep = watch.add(text[at:at + 7])
        if keep >= 0:
            break
    assert START.strip() in text[:keep] and text[:keep].count("*Wait,*") <= 2
    assert at < len(START) + 7 * len(LOOP)  # not after seven minutes
    assert repeats.loops_at("Let's run it. " * 40) >= 0


@pytest.mark.parametrize("text", [
    "\n".join(f"{n}. Drill hole number {n} in the plank and sand its edges." for n in range(1, 60)),
    "| part | count | note |\n|------|------|------|\n" + "\n".join(f"| bolt M{n} | 4 | |" for n in range(3, 60)),
    "```cpp\n" + "  digitalWrite(LED_BUILTIN, HIGH);\n  delay(1000);\n" * 8,
    "=" * 900, "Boil the water for one minute. Let it cool. " * 3, "",
])
def test_good_answers_are_not_loops(text: str) -> None:
    assert repeats.loops_at(text) == -1


def test_a_looping_chat_answer_is_stopped(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[int] = []

    def forever(*_a: Any, **_k: Any) -> Iterator[tuple[str, Any]]:
        for n in range(4000):
            sent.append(n)
            yield ("content", LOOP)

    monkeypatch.setattr(chat, "stream_chat", forever)
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"model": "qwen3.5-9b-4k", "kb": "none"}).json()["id"]
    reply = client.post(f"/api/conversations/{conv}/messages",
                        json={"content": "why is the sky blue", "model": "qwen3.5-9b-4k", "kb": "none"})
    kinds = [json.loads(line)["type"] for line in reply.text.splitlines() if line]
    saved = client.get(f"/api/conversations/{conv}").json()["messages"][-1]["content"]
    assert len(sent) < 10 and "rewrite" in kinds and kinds[-1] == "done"
    assert saved.endswith(repeats.STOPPED) and saved.count("combined check") <= 2


# ---------- commands that were only typed ----------
def test_a_promised_command_is_found() -> None:
    assert typed.promised(START + LOOP) == "ls /dev/tty*"
    assert typed.promised("Let me check the disk first: `df -h`") == "df -h"
    assert typed.promised("I'll look at the load.\n\n```bash\nuptime\n```\n\nLet's run it.") == "uptime"
    for advice in ("You can run `df -h` to see the disk.", "I'll explain. You could use `rm -rf ~/x`, but don't.",
                   "The `chat` host is up. I'll check `chat`.", "Never run `dd`. I'll list safer tools.",
                   "Command: `df -h` shows the disk."):
        assert typed.promised(advice) == "", advice


def test_run_it_means_the_command_in_the_last_answer() -> None:
    last = "To see the load, use:\n\n```bash\nuptime\n```\n\nDo you want me to run it?"
    for said in ("run it", "Yes, run it please", "let's run it", "yes", "go ahead", "ok do it now"):
        assert typed.asked_to_run(said, last) == ("uptime", ""), said
    assert typed.asked_to_run("run it on los gatos", last) == ("uptime", "los gatos")
    assert typed.asked_to_run("yes", "The answer is `uptime`.") == ("", "")
    assert typed.asked_to_run("run it", "Use `df -h` or `free -m`.") == ("", "")
    assert typed.asked_to_run("how do I run it", last) == ("", "")


def _scripted(replies: list[str]) -> Any:
    left = list(replies)

    def stream(*_a: Any, **_k: Any) -> Iterator[tuple[str, Any]]:
        yield ("content", left.pop(0) if left else "Done.")
    return stream


def _hands(ctx: agent.AgentCtx, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    ran: list[tuple[str, str]] = []

    def run(spec: Any, secret: Any, command: str, *_a: Any) -> RunResult:
        ran.append((spec.name, command))
        return RunResult(0, "all good")

    monkeypatch.setattr(agent, "run_on_target", run)
    monkeypatch.setattr(agent.tools, "exec_allowed", lambda conn, uid: True)
    monkeypatch.setattr(ollama, "wait_status", lambda *_a: "Working…")
    monkeypatch.setattr(ollama, "hidden_limit", lambda *_a: 0)
    monkeypatch.setattr(ollama, "forced_json_template", lambda *_a: False)
    ctx.commands_on = True
    return ran


def test_a_typed_command_runs_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = make_ctx(tmp_path, "what is using the serial ports?")
    ran = _hands(ctx, monkeypatch)
    monkeypatch.setattr(agent, "stream_chat", _scripted([START + LOOP, START + LOOP]))
    events, _text = _run(ctx)
    assert [c for _n, c in ran] == ["ls /dev/tty*"] and events[-1]["type"] == "done"


def test_a_typed_change_still_asks_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = make_ctx(tmp_path, "restart ember")
    ran = _hands(ctx, monkeypatch)
    monkeypatch.setattr(agent, "stream_chat", _scripted(["I'll run `sudo systemctl restart ember` now."]))
    events, _text = _run(ctx)
    assert ran == [] and [e["type"] for e in events][-2:] == ["confirm", "paused"]


def test_run_it_does_not_need_the_model_to_repeat_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = make_ctx(tmp_path, "run it")
    ran = _hands(ctx, monkeypatch)
    ctx.first_call = typed.call("uptime", "asked")
    monkeypatch.setattr(agent, "stream_chat", _scripted(["Up six days."]))
    _events, text = _run(ctx)
    assert [c for _n, c in ran] == ["uptime"] and text.strip().endswith("Up six days.")


# ---------- can you reach it? ----------
def test_which_questions_ember_checks_itself(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, "x")
    _machines(ctx.db_path)
    with connect(ctx.db_path) as conn:
        gatos, mint = (int(conn.execute("SELECT id FROM targets WHERE name = ?", (n,)).fetchone()[0])
                       for n in ("Los Gatos", "Mint"))
        for said in (REACH, "Can you connect to Mint?", "ping mint", "is mint up?", "is the mint box online right now",
                     "ok, can you still log in to my mint laptop"):
            assert machines.to_check(conn, said, []) == [mint], said
        for said in ("How about los gatos?", "and los-gatos?", "Los Gatos?"):
            assert machines.to_check(conn, said, [REACH]) == [gatos], said
            assert machines.to_check(conn, said, ["how do I dry herbs"]) == [], said
        assert machines.to_check(conn, "can you reach mint and los gatos?", []) == [mint, gatos]
        assert machines.to_check(conn, "which computers can you reach?", []) == [0, gatos, mint]
        for said in ("how do I grow mint", "can you reach the peppermint oil", "is mint good for the stomach",
                     "check the disk space on mint", "can you see mint in the garden", "how about mint tea"):
            assert machines.to_check(conn, said, [REACH]) == [], said
        assert machines.is_about_one(conn, "check the disk space on mint")
        assert not machines.is_about_one(conn, "how do I dry mint")
        sheet = machines.sheet(conn, mint)
    assert "Mint (picked for this chat): 192.168.1.64" in sheet and "Los Gatos: 192.168.1.213" in sheet
    assert "CC2" not in sheet and "on=chat" not in agent.tool_prompt(None, {}, sheet)


@pytest.mark.parametrize(("result", "says"), [
    (RunResult(0, "mint\n"), "Yes, I can reach **Mint** (192.168.1.64)."),
    (RunResult(None, "", "SSH error: TimeoutError: timed out"), "No, I can't reach **Mint** (192.168.1.64)."),
    (RunResult(None, "", "SSH login failed (check the user)"), "is there, but I can't log in"),
    (RunResult(None, "", "no credential set for this target"), "I have no login saved for **Mint**"),
])
def test_reach_is_answered_without_library_or_model(
    client: TestClient, kb: FakeKB, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
    result: RunResult, says: str,
) -> None:
    login(client, "matt", ADMIN_PW)
    db = client.app.state.settings.db_path  # type: ignore[attr-defined]
    _machines(db)
    monkeypatch.setattr(agent.tools, "exec_allowed", lambda conn, uid: True)
    monkeypatch.setattr(agent, "run_on_target", lambda *_a: result)
    conv = client.post("/api/conversations", json={"model": "qwen3.5-9b-4k", "kb": "nomad"}).json()["id"]
    reply = client.post(f"/api/conversations/{conv}/messages",
                        json={"content": REACH, "model": "qwen3.5-9b-4k", "kb": "nomad", "exec": True})
    events = [json.loads(line) for line in reply.text.splitlines() if line]
    assert says in "".join(e.get("t", "") for e in events) and events[-1]["type"] == "done"
    assert [e["action"]["command"] for e in events if e["type"] == "action"] == ["hostname"]
    assert kb.queries == [] and fake_ollama["messages"] is None
    assert says in client.get(f"/api/conversations/{conv}").json()["messages"][-1]["content"]


# ---------- Ember's own records ----------
def test_when_ember_looks_at_its_own_records() -> None:
    said = lookback.wanted("now, go check the logs for the gemma4 conversation and let me know what you find")
    assert said is not None and said.log and said.chats and "gemma4" in said.words
    assert lookback.wanted("check your logs") == lookback.Ask(True, False, False, ())
    slow = lookback.wanted("why did your last answer take so long?")
    assert slow is not None and slow.this_chat
    for other in ("how do I split logs for firewood", "check the logs on the stove", "why did that take so long to dry",
                  "what makes a good conversation", "make the chat box bigger", "check the syslog"):
        assert lookback.wanted(other) is None, other


def test_only_your_own_chats_are_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = make_ctx(tmp_path, "x")
    lines = ["2026-12-30T23:20:00 WARNING ember.library: search failed",
             "2026-12-30T23:21:00 INFO conversation 999 ended"]
    monkeypatch.setattr(lookback, "read_log", lambda since, until: lines)
    with connect(ctx.db_path) as conn:
        other = conn.execute("INSERT INTO users(username, pw_hash, is_admin, is_active, created_at) "
                             "VALUES ('kin', 'x', 0, 1, 1)").lastrowid
        for owner, title, word in ((ctx.user_id, "Pond water", "sand"), (other, "Pond secrets", "private")):
            conv = conn.execute("INSERT INTO conversations(user_id, title, model, kb, created_at, updated_at) "
                                "VALUES (?, ?, 'gemma4:26b', '', ?, ?)", (owner, title, now(), now())).lastrowid
            for role, text, at in (("user", f"filter {word}", 1000), ("assistant", f"use {word}", 1217)):
                conn.execute("INSERT INTO messages(conversation_id, role, content, model, created_at) "
                             "VALUES (?, ?, ?, 'gemma4:26b', ?)", (conv, role, text, at))
        ask = lookback.wanted("check the logs for the gemma4 pond conversation")
        assert ask is not None
        looked, text = lookback.report(conn, ctx.user_id, ctx.conversation_id, ask)
    assert "Pond water" in looked and "answered after 217 seconds, SLOW: use sand" in text
    assert "search failed" in text and "conversation 999" not in text
    assert "private" not in text and "secrets" not in text


# ---------- just answer ----------
def test_every_model_is_told_to_just_answer() -> None:
    for survival in (False, True):
        for bench in (False, True):
            assert prompts.JUST_ANSWER in prompts.system_prompt(survival, bench)


@pytest.mark.parametrize("said", [
    "yes seem faster now", "WOW that was great", "ok works now", "looks good to me", "no, still slow",
])
def test_a_remark_is_not_looked_up(said: str) -> None:
    assert followup.is_remark(said)


@pytest.mark.parametrize("said", [
    "yes, it is 240 volts", "chest pain now", "is it better now?", "bread recipe", "he looks blue", "still bleeding",
    "my well is slow", "it hurts more now", "getting worse", "",
])
def test_a_message_with_a_subject_is_not_a_remark(said: str) -> None:
    assert not followup.is_remark(said)


# ---------- sources ----------
def test_a_source_carries_the_address_of_its_page() -> None:
    page = {"path": "questions/18195/why-white", "file": "electronics.stackexchange.com_en_all_2026-10.zim"}
    assert library._page(page) == "/content/electronics.stackexchange.com_en_all_2026-10/questions/18195/why-white"
    assert library._page({"path": "Guide/Mac+Pro 14", "file": "ifixit.zim"}) == "/content/ifixit/Guide/Mac%2BPro%2014"
    assert library._page({"path": "/content/wiki/Saw", "file": ""}) == "/content/wiki/Saw"
    assert library._page({"path": "", "file": "no doctor.pdf"}) == "/api/library/file/no%20doctor.pdf"
    assert library._page({"path": "", "file": "notes.txt"}) == ""


def test_only_a_page_about_the_question_is_shown_ahead() -> None:
    def shown(question: str, *titles: str) -> list[str]:
        hits = [{"title": t, "path": "/content/b/x"} for t in titles]
        library._mark_near(question, hits)
        return [str(h["title"]) for h in hits if h.get("near")]

    assert shown("build a water filter for the pond", "Solar batteries", "Home made water filters.") == [
        "Home made water filters."]
    assert shown("how about a good kung pao chicken recipe", "Cookbook:Kung Pao Chicken", "Chicken balls") == [
        "Cookbook:Kung Pao Chicken"]
    assert shown("what makes sound travel through air faster", "New Public Thinking") == []
    upload = [{"title": "Kung Pao Chicken", "path": ""}]
    library._mark_near("kung pao chicken", upload)
    assert "near" not in upload[0]  # nothing to open


def test_the_page_can_open_a_source(client: TestClient, tmp_path: Path) -> None:
    shelf = tmp_path / "shelf"
    shelf.mkdir()
    (shelf / "no doctor.pdf").write_bytes(b"%PDF-1.4 book")
    (shelf / "keys.txt").write_text("private")
    (tmp_path / "out.pdf").write_bytes(b"outside")
    (shelf / "link.pdf").symlink_to(tmp_path / "out.pdf")
    app: Any = client.app
    app.state.settings = dataclasses.replace(app.state.settings, uploads_dir=shelf)
    assert client.get("/api/library/file/no%20doctor.pdf").status_code == 401
    login(client, "matt", ADMIN_PW)
    book = client.get("/api/library/file/no%20doctor.pdf")
    assert book.content == b"%PDF-1.4 book" and book.headers["content-type"] == "application/pdf"
    for other in ("keys.txt", "link.pdf", "..%2Fout.pdf", "missing.pdf"):
        assert client.get(f"/api/library/file/{other}").status_code == 404, other
    assert "library_port" in client.get("/api/kbs").json()
    assert "noopener" in client.get("/static/work.js").text


def test_a_greeting_and_a_name_is_not_looked_up(client: TestClient, kb: FakeKB) -> None:
    assert smalltalk.opens_only("howdy Zeke") and not smalltalk.opens_only("hey bread recipe please")
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"model": "qwen3.5-9b-4k", "kb": "nomad"}).json()["id"]
    client.post(f"/api/conversations/{conv}/messages",
                json={"content": "howdy Zeke", "model": "qwen3.5-9b-4k", "kb": "nomad"})
    assert kb.queries == [] and not followup.is_greeting("howdy Zeke")


def test_endless_zeros_are_a_loop_and_a_ruler_is_not() -> None:
    """`LOAD FREQ 146.52 8000 0 0 0 0 ...` went on for four minutes, and the next chat ended in an error."""
    start = 'Here is the command:\n\n`ember device ask "BCD996XT" "LOAD FREQ 146.52 8000'
    keep = repeats.loops_at(start + " 0" * 400)
    assert len(start) <= keep <= len(start) + 250
    assert repeats.loops_at("x = 1" + "0" * 700) >= 0
    for fine in (start + " 0" * 60, "-" * 900, "| | | " * 200, "_ " * 500, "=" * 2000, "0x" + "0" * 64):
        assert repeats.loops_at(fine) == -1, fine[:20]


def test_a_new_chat_waits_for_a_reply_that_is_being_saved(tmp_path: Path) -> None:
    path = tmp_path / "e.db"
    init_db(path)
    began, let_go = threading.Event(), threading.Event()

    def saving() -> None:
        with connect(path, write=True) as conn:
            conn.execute("INSERT INTO meta(key, value) VALUES ('reply', '1')")
            began.set()
            let_go.wait(5)

    other = threading.Thread(target=saving)
    other.start()
    assert began.wait(5)
    threading.Timer(0.3, let_go.set).start()
    with connect(path, write=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM meta WHERE key = 'reply'").fetchone()[0] == 1
        conn.execute("INSERT INTO meta(key, value) VALUES ('chat', '1')")
    other.join(5)
