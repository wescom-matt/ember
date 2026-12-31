"""Before a script or command takes files away: a practice run, the exact files, and a second look."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import agent, practice, practice_helper, runner
from ember.runner import RunResult
from tests.test_exec import Script, _events, _send, exec_client  # noqa: F401 - a fixture

DAY = 86_400


def _can() -> bool:
    if os.getuid() == 0 or not practice_helper._way():
        return False
    done = subprocess.run(["unshare", "-rmn", "true"], capture_output=True)  # noqa: S607
    return done.returncode == 0 or bool(shutil.which("bwrap"))


REAL = pytest.mark.skipif(not _can(), reason="no private file layers here (a container, or root)")


@pytest.mark.parametrize("command", [
    "rm a.txt", "rm *.txt", "mv a b", "cp a b", "echo x > notes.txt", "sed -i s/a/b/ f", "tee f", "tar xf a.tar",
    "unzip a.zip", "bash clean.sh", "./clean.sh", "~/bin/tidy --all", "python3 tidy.py", "find . -name '*.tmp' -delete",
    "cd x && rm b", "rm $(ls -t | tail -3)", "git clean -fd", "git checkout .", "truncate -s0 log", "ls | xargs rm",
    "timeout 20 rm a", "FOO=1 rm a", "perl -i -pe s/a/b/ f", "rsync -a --delete a/ b/", "sudo rm /var/log/x",
    "sudo bash clean.sh", "docker system prune -f", "psql -c 'drop table x'", "ssh mint rm x", "scp a mint:b",
    "dd if=a of=/dev/sdb", "make clean", "mystery --go", "rm 'unclosed",
])
def test_what_is_practised(command: str) -> None:
    assert practice.look(command, "linux").needed


@pytest.mark.parametrize("command", [
    "ls -la", "df -h", "cat a.txt | grep x", "grep x f 2>/dev/null", "find . -name '*.txt'", "sed s/a/b/ f",
    "git status", "git log", "mkdir -p a/b", "touch a", "sudo apt install jq", "sudo systemctl restart ember",
    "pio run", "make", "ssh mint df -h", "docker ps", "python3 --version", "bash --version",
    "pip install x", "kill 12", "ping -c 4 a",
])
def test_what_is_not(command: str) -> None:
    ask = practice.look(command, "linux")
    assert not ask.needed and not ask.outside


@pytest.mark.parametrize(("command", "why"), [
    ("sudo rm /srv/x", "sudo"), ("sudo -u x bash a.sh", "sudo"), ("docker rm x", "containers"),
    ("psql -c 'delete from x'", "database"), ("ssh mint 'rm x'", "another computer"), ("dd if=a of=/dev/sdb", "disk"),
])
def test_what_cannot_be_practised(command: str, why: str) -> None:
    assert why in practice.look(command, "linux").outside


def test_windows_commands_are_never_practised_and_cancel_comes_first() -> None:
    assert not practice.look("Get-ChildItem", "windows").needed
    ask = practice.look("Remove-Item C:\\Users\\matt\\x.txt", "windows")
    card = practice.run("x", ask, False, lambda line, seconds: pytest.fail("ran something"))
    assert card["state"] == practice.CANNOT and card["why"] == "It runs on Windows"


def test_the_script_is_found() -> None:
    def paths(command: str) -> list[str]:
        return practice.look(command, "linux").scripts

    assert paths("bash clean.sh docs") == ["clean.sh"]
    assert paths("cd ~/work && bash -x sub/clean.sh") == ["~/work/sub/clean.sh"]
    assert paths("sudo /opt/x.sh") == ["/opt/x.sh"] and paths("python3 -c 'print(1)'") == []


# ---------- the practice run itself, on real files made for the test ----------
@pytest.fixture()
def box(tmp_path: Path) -> Path:
    """Ten old backups, one a day, and a folder to back up."""
    (tmp_path / "backups").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a b.txt").write_text("text")
    now = 1_798_700_000
    for day in range(10):
        f = tmp_path / "backups" / f"backup_202612{20 + day}.tar.gz"
        f.write_text(f"old {day}")
        os.utime(f, (now - (10 - day) * DAY,) * 2)
    return tmp_path


def _sums(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): f"{hashlib.sha256(p.read_bytes()).hexdigest()} {p.stat().st_mtime_ns}"
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _practise(command: str, box: Path, question: str = "") -> dict[str, Any]:
    before = _sums(box)
    line = f"cd '{box}' && {command}"
    card = practice.run(line, practice.look(line, "linux"), True, runner.run_local, question)
    assert _sums(box) == before, "a real file changed"
    return card


def _script(box: Path, text: str) -> str:
    (box / "backup.sh").write_text('set -e\nnew="$2/backup_$(date +%Y%m%d_%H%M%S).tar.gz"\n' + text)
    return "bash backup.sh docs backups"


def _names(part: dict[str, Any]) -> list[str]:
    return [Path(i["path"]).name for i in part["items"]]


MAKE = 'tar -czf "$new" -C "$(dirname "$1")" "$(basename "$1")"\n'


@REAL
def test_a_right_backup_script(box: Path) -> None:
    card = _practise(_script(box, MAKE + 'ls -1t "$2"/*.gz | tail -n +8 | while read -r f; do rm -- "$f"; done'), box,
                     "back up my docs and keep the newest 7")
    assert card["state"] == practice.LIST and card["warnings"] == []
    assert _names(card["deleted"]) == [f"backup_202612{d}.tar.gz" for d in (20, 21, 22, 23)]
    assert card["new"]["total"] == 1 and card["changed"]["total"] == 0
    assert card["head"] == "This would delete 4 files and make 1 file. Nothing has been touched yet."
    assert card["ok"] == "OK, delete 4 files" and "tail -n +8" in card["scripts"][0]["text"]


@REAL
@pytest.mark.parametrize(("text", "warning"), [
    (MAKE + 'ls -1t "$2"/backup_2026122*.gz | head -n 3 | xargs rm --', "the 3 newest files"),
    (MAKE + 'rm -- "$2"/backup_2026122*.gz', "deletes all 10 of these files"),
    ('ls -1 "$2"/*.gz | sort -r | head -n 3 | xargs rm --', "leaves no new file behind"),
    ('ls -1t "$2"/*.gz | tail -n +8 | xargs rm --\ntar -czf "$new" /nowhere/at/all', "stopped with an error"),
])
def test_the_bad_backup_scripts(box: Path, text: str, warning: str) -> None:
    card = _practise(_script(box, text), box, "back up my docs and keep the newest 7")
    assert card["state"] == practice.LIST and card["deleted"]["total"] >= 3
    assert any(warning in w for w in card["warnings"]), card["warnings"]


@REAL
def test_every_kind_of_change_is_listed(box: Path) -> None:
    for name in ("one two.txt", "log", "gone", "swap"):
        (box / name).write_text(name)
    card = _practise("mv 'one two.txt' \"new name.txt\"; echo x >> log; rm gone; : > swap; echo n > made; "
                     "echo x > /dev/null; rm -r docs", box)
    assert sorted(_names(card["deleted"])) == ["a b.txt", "gone"] and _names(card["new"]) == ["made"]
    moved = [(Path(i["path"]).name, Path(i["to"]).name) for i in card["moved"]["items"]]
    assert moved == [("one two.txt", "new name.txt")]
    changed = {Path(i["path"]).name: i for i in card["changed"]["items"]}
    assert changed["log"]["grew"] and not changed["swap"]["grew"] and changed["swap"]["now"] == 0
    assert card["warnings"] == ["It leaves 1 file empty."]


@REAL
@pytest.mark.parametrize("command", ["echo more >> docs/log", "cp 'docs/a b.txt' docs/c.txt", "bash -c 'echo hi'"])
def test_nothing_taken_away_is_clear(box: Path, command: str) -> None:
    (box / "docs" / "log").write_text("x")
    assert _practise(command, box)["state"] == practice.CLEAR


@REAL
@pytest.mark.parametrize(("text", "why"), [
    ("sudo rm x", "sudo"), ("systemctl --user stop ember-none", "services"), ("curl -s http://192.0.2.1/", "internet"),
    ("touch /etc/ember-test", "copied for practice"),
])
def test_a_script_that_reaches_outside(box: Path, text: str, why: str) -> None:
    (box / "x.sh").write_text(text)
    card = _practise("bash x.sh", box)
    assert card["state"] == practice.CANNOT and why in card["why"] and card["ok"] == "Run without a practice run"


@REAL
@pytest.mark.parametrize("split", [False, True])
def test_a_script_that_uses_the_temp_folder(box: Path, monkeypatch: pytest.MonkeyPatch, split: bool) -> None:
    """Also where /tmp has another disk in it, so that it cannot get a layer: Mint and Los Gatos."""
    text = Path(practice_helper.__file__).read_text()
    if split:
        old = "any(m != path and _under(m, path) for m, _k in table) and path != home"
        assert old in text
        monkeypatch.setattr(practice, "_packed", lambda: _pack(text.replace(old, f"{old} or path == TMP")))
    with tempfile.NamedTemporaryFile(prefix="ember-test-") as mine:
        line = f"f=$(mktemp) && echo x > $f && mv $f {box}/made && rm {mine.name}"
        card = practice.run(line, practice.look(line, "linux"), True, runner.run_local)
        assert Path(mine.name).exists() and not (box / "made").exists()
    assert card["state"] == practice.LIST and card["warnings"] == [], card
    assert _names(card["new"]) == ["made"] and _names(card["deleted"]) == [Path(mine.name).name]


def _pack(text: str) -> str:
    return base64.b64encode(zlib.compress(text.encode())).decode()


@REAL
def test_a_sudo_script_shows_its_delete_lines(box: Path) -> None:
    (box / "x.sh").write_text(f"# rm nothing\nif true; then rm -f {box}/backups/*.gz; fi\nrm \"$X\"\n")
    line = f"sudo bash {box}/x.sh"
    card = practice.run(line, practice.look(line, "linux"), True, runner.run_local)
    assert card["state"] == practice.CANNOT and card["why"] == "It uses sudo"
    assert [d["count"] for d in card["deletes"]] == [10, -1] and card["deletes"][0]["newest"] > 0
    assert len(_sums(box / "backups")) == 10


@REAL
def test_a_running_program_is_not_reached(box: Path) -> None:
    """Some programs, such as tmux, take orders through a socket file in /tmp or the home folder."""
    with socket.socket(socket.AF_UNIX) as real:
        real.bind(str(box / "s"))
        real.listen(1)
        (box / "x.py").write_text("import socket\nsocket.socket(socket.AF_UNIX).connect('s')\nprint('reached')\n")
        assert _practise("python3 x.py", box)["state"] == practice.CANNOT
        real.settimeout(0.2)
        with pytest.raises(TimeoutError):
            real.accept()


@REAL
def test_a_very_large_folder(tmp_path: Path) -> None:
    big = tmp_path / "big"
    for part in range(20):
        (big / str(part)).mkdir(parents=True)
        for n in range(500):
            (big / str(part) / f"{n}.txt").touch()
    card = _practise("rm -r big", tmp_path)
    assert card["deleted"]["total"] == 10_000 and 1 <= len(card["deleted"]["items"]) <= 60
    assert len(json.dumps(card)) < 40_000


@REAL
def test_it_ends_in_time_and_leaves_nothing(box: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(practice, "LIMIT_SEC", 1)
    card = _practise("rm backups/*20.tar.gz; sleep 30", box)
    assert card["state"] == practice.CANNOT and "longer than 1 seconds" in card["why"]
    left = Path(practice_helper.BASE).glob(practice_helper.PREFIX + "*")
    assert [p for p in left if p.stat().st_uid == os.getuid()] == []


@REAL
def test_the_list_is_compared_right_before_the_real_run(box: Path) -> None:
    first = _practise("rm backups/*.gz", box)
    assert practice.same(first, _practise("rm backups/*.gz", box))
    (box / "backups" / "newer.gz").write_text("made since")
    assert not practice.same(first, _practise("rm backups/*.gz", box))


# ---------- facts, without running anything ----------
def _group(**kw: int) -> dict[str, Any]:
    return {"folder": "~/b", "deleted": 3, "kept": 7, "oldest_deleted": 1, "newest_deleted": 3, "oldest_kept": 4,
            "newest_kept": 10, **kw}


def test_which_end_it_deletes() -> None:
    assert practice._wrong_end(_group()) == []
    wrong = practice._wrong_end(_group(oldest_deleted=11, newest_deleted=13))
    assert wrong == ["It deletes the 3 newest files in ~/b and keeps 7 older ones."]
    assert "newer than ones it keeps" in practice._wrong_end(_group(newest_deleted=6))[0]
    assert "keeps none" in practice._wrong_end(_group(kept=0))[0]


def test_files_named_by_the_user_give_no_warning() -> None:
    assert not practice.look("rm backup2.gz", "linux").chosen and practice.look("rm backup*.gz", "linux").chosen


def test_an_answer_that_makes_no_sense_is_not_trusted() -> None:
    for out in ("", "bash: python3: command not found", "[]", '{"x": 1}'):
        card = practice.run("rm a", practice.look("rm a", "linux"), True, lambda line, s, o=out: RunResult(127, o, ""))
        assert card["state"] == practice.CANNOT and card["head"].startswith("Ember can't")


# ---------- in a chat ----------
def _fake(cards: list[dict[str, Any]], ran: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Practice runs give these answers; real commands are only noted."""
    base = {"ok": True, "code": 0, "ended": "", "used": [], "tail": "", "read_only": False, "groups": [], "cut": False,
            "mark": "m", "scripts": [], "deletes": [], "grew_total": 0, "emptied_total": 0,
            **{k + e: v for k in practice.KINDS for e, v in (("", []), ("_total", 0))}}

    def run(command: str, seconds: int) -> RunResult:
        if command.startswith("python3 -I"):
            return RunResult(0, "\n" + json.dumps({**base, **cards.pop(0)}) + "\n")
        ran.append(command)
        return RunResult(0, "done")

    monkeypatch.setattr("ember.exec_cmd.run_local", run)
    monkeypatch.setattr("ember.invest_run.run_local", run)


ONE = {"deleted_total": 1, "deleted": [{"path": "/home/matt/a.txt", "size": 3, "mtime": 1_798_000_000}]}


def _ask(c: TestClient, script: Script, monkeypatch: pytest.MonkeyPatch) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _send(c, "tidy my text files", c.target_id)  # type: ignore[attr-defined]
    return events, next((e["action"] for e in events if e["type"] == "confirm"), {})


def _decide(c: TestClient, action: dict[str, Any], **body: str) -> list[dict[str, Any]]:
    r = c.post(f"/api/actions/{action['id']}/decide", json=body)
    assert r.status_code == 200, r.text
    return _events(r.text)


def test_rm_in_the_home_folder_asks_now(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    _fake([ONE, ONE], ran, monkeypatch)
    events, asked = _ask(exec_client, Script([{"command": "rm ~/*.txt"}, "Done."]), monkeypatch)
    assert events[-1]["type"] == "paused" and ran == [] and asked["practice"]["ok"] == "OK, delete 1 file"
    assert any(e.get("text") == practice.STATUS for e in events)
    kept = exec_client.get(f"/api/conversations/{events[0]['_conv']}").json()["actions"][0]
    assert kept["practice"]["deleted"]["total"] == 1 and "payload" not in kept
    done = _decide(exec_client, asked, decision="approve")
    assert ran == ["rm ~/*.txt"] and done[-1]["type"] == "done"


def test_a_changed_list_is_shown_again(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    two = {**ONE, "deleted_total": 2, "mark": "other"}
    _fake([ONE, two, two], ran, monkeypatch)
    _events_, asked = _ask(exec_client, Script([{"command": "rm ~/*.txt"}, "Done."]), monkeypatch)
    again = _decide(exec_client, asked, decision="approve")
    new = next(e["action"] for e in again if e["type"] == "confirm")
    assert ran == [] and again[-1]["type"] == "paused" and new["id"] == asked["id"]
    assert new["practice"]["since"] == practice.SINCE and new["practice"]["deleted"]["total"] == 2
    _decide(exec_client, new, decision="approve")
    assert ran == ["rm ~/*.txt"]


def test_only_new_files_run_as_before(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    new = {"new_total": 1, "new": [{"path": "/home/matt/b", "size": 1, "mtime": 1}]}
    _fake([new, new], ran, monkeypatch)
    events, asked = _ask(exec_client, Script([{"command": "cp ~/a ~/b"}, "Done."]), monkeypatch)
    assert ran == ["cp ~/a ~/b"] and not asked
    _events2, asked = _ask(exec_client, Script([{"command": "bash ~/x.sh"}, "Done."]), monkeypatch)
    assert asked and len(ran) == 1, "a script still asks first"


def test_fix_goes_back_to_the_model(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    _fake([{**ONE, "code": 2, "tail": "oops"}], ran, monkeypatch)
    script = Script([{"command": "bash ~/x.sh"}, "I changed it."])
    _e, asked = _ask(exec_client, script, monkeypatch)
    assert asked["practice"]["warnings"] == ["It stopped with an error (code 2): oops."]
    done = _decide(exec_client, asked, decision="fix", wish="keep a.txt")
    told = script.seen[-1][-1]["content"]
    assert ran == [] and done[-1]["type"] == "done"
    assert script.seen[-1][-1]["role"] == "user" and "Now call run_command" in told
    assert "keep a.txt" in told and "/home/matt/a.txt" in told and "code 2" in told


def test_the_model_gets_the_script_and_one_next_step() -> None:
    scripts = [{"path": "~/b.sh", "text": "rm x", "sum": "s"}]
    card = practice._card(practice.LIST, "", {"scripts": scripts}, ["It is off."])
    told = practice.note(card)
    assert "rm x" in told and "- Wrong: It is off." in told and "write_file with the path ~/b.sh" in told
    assert "write_file" not in practice.note(card, tools=False)


def test_an_edited_command_is_practised_too(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    _fake([ONE, {**ONE, "mark": "b"}, {**ONE, "mark": "b"}], ran, monkeypatch)
    _e, asked = _ask(exec_client, Script([{"command": "rm ~/*.txt"}, "Done."]), monkeypatch)
    again = _decide(exec_client, asked, decision="edit", command="rm ~/b*.txt")
    new = next(e["action"] for e in again if e["type"] == "confirm")
    assert ran == [] and new["command"] == "rm ~/b*.txt" and "since" not in new["practice"]
    _decide(exec_client, new, decision="approve")
    assert ran == ["rm ~/b*.txt"]


def test_edited_to_something_harmless_runs(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    _fake([ONE], ran, monkeypatch)
    _e, asked = _ask(exec_client, Script([{"command": "rm ~/*.txt"}, "Done."]), monkeypatch)
    _decide(exec_client, asked, decision="edit", command="ls ~")
    assert ran == ["ls ~"]


# ---------- Investigate ----------
def _investigate(c: TestClient, monkeypatch: pytest.MonkeyPatch, auto: list[str], replies: list[dict[str, Any]],
                 ) -> list[dict[str, Any]]:
    left = [json.dumps(r) for r in replies]
    monkeypatch.setattr("ember.investigate.ollama.complete",
                        lambda *a, **k: left.pop(0) if left else '{"action":"report","report":"All looked at."}')
    conv = c.post("/api/conversations", json={"kb": "none"}).json()["id"]
    flags = {"enabled": True, "write_mode": True, "auto": auto}
    assert c.put(f"/api/conversations/{conv}/investigate", json=flags).status_code == 200
    body = {"content": "tidy up", "model": "qwen3.5-9b-4k", "kb": "none", "investigate": True}
    r = c.post(f"/api/conversations/{conv}/messages", json=body)
    assert r.status_code == 200, r.text
    return _events(r.text)


RM = {"action": "run", "command": "rm notes.txt", "target": "local", "reason": "old"}


def test_auto_approve_still_asks_before_files_go(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    _fake([ONE, {**ONE, "mark": "b"}, {**ONE, "mark": "b"}], ran, monkeypatch)
    events = _investigate(exec_client, monkeypatch, ["write"], [RM])
    asked = next(e["action"] for e in events if e["type"] == "confirm")
    assert ran == [] and events[-1]["type"] == "paused" and asked["practice"]["deleted"]["total"] == 1
    url = f"/api/investigate/actions/{asked['id']}"
    again = _events(exec_client.post(url, json={"decision": "approve"}).text)
    new = next(e["action"] for e in again if e["type"] == "confirm")
    assert ran == [] and new["practice"]["since"] == practice.SINCE
    done = _events(exec_client.post(url, json={"decision": "approve"}).text)
    assert ran == ["rm notes.txt"] and done[-1]["type"] == "done"


def test_auto_approve_goes_on_when_nothing_is_lost(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    _fake([{}], ran, monkeypatch)
    events = _investigate(exec_client, monkeypatch, ["write"], [{**RM, "command": "cp a b"}])
    assert ran == ["cp a b"] and events[-1]["type"] == "done"


def test_fix_in_investigate(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ran: list[str] = []
    _fake([ONE, {}], ran, monkeypatch)
    events = _investigate(exec_client, monkeypatch, [], [RM, {**RM, "command": "cp notes.txt b"}])
    asked = next(e["action"] for e in events if e["type"] == "confirm")
    r = exec_client.post(f"/api/investigate/actions/{asked['id']}", json={"decision": "fix", "wish": "copy it instead"})
    new = next(e["action"] for e in _events(r.text) if e["type"] == "confirm")
    assert ran == [] and new["command"] == "cp notes.txt b" and new["practice"]["state"] == practice.CLEAR
