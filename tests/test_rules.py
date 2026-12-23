"""The project's own coding rules (.cursor/rules), checked on every run."""

from __future__ import annotations

import ast
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import calc, config, credmem, facts, followup, offers, records, safety, toolparse, wiring
from ember.config import Settings
from ember.db import connect
from tests.conftest import ADMIN_PW, login

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted(p for d in ("ember", "scripts", "coldboot") for p in (ROOT / d).rglob("*.py") if "stack" not in p.parts)
BOUNDED_RECURSION = {"calc.py:_walk"}  # its depth limit is tested below
ENDLESS = {"mmwave_cue.py"}  # reads a live port until it closes


def _functions() -> Iterator[tuple[str, Any]]:
    for path in FILES:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield f"{path.name}:{node.name}", node


def test_functions_are_at_most_60_lines() -> None:
    assert [name for name, f in _functions() if f.end_lineno - f.lineno + 1 > 60] == []


def test_no_unlisted_recursion() -> None:
    found = {
        name for name, f in _functions() for call in ast.walk(f)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == f.name
    }
    assert found - {"parts.py:search"} == BOUNDED_RECURSION  # PartsKB.search calls the module's search()
    with pytest.raises(ValueError, match="nested"):
        calc._walk(ast.parse("-" * 80 + "1", mode="eval").body)


def test_no_endless_loops_globals_eval_or_swallowed_errors() -> None:
    bad = []
    for path in FILES:
        for node in ast.walk(ast.parse(path.read_text())):
            where = f"{path.name}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.While) and isinstance(node.test, ast.Constant) and path.name not in ENDLESS:
                bad.append(f"{where} endless loop")
            if isinstance(node, ast.Global):
                bad.append(f"{where} global")
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("eval", "exec"):
                bad.append(f"{where} eval")
            if isinstance(node, ast.ExceptHandler) and (node.type is None or isinstance(node.body[0], ast.Pass)):
                bad.append(f"{where} swallowed error")
    assert bad == []


CHECKS: dict[str, Callable[[str], Any]] = {
    "facts": lambda t: facts.read(t, []),
    "offers": lambda t: offers._CLAIM.search(t),
    "safety": lambda t: safety.check(t, t),
    "wiring": wiring.advise,
    "calc": lambda t: calc.work(t, t, []),
    "secrets": credmem.scan,
    "short replies": followup.normalize,
    "saved reply": toolparse.saved_reply,
}
UNITS = ("1", "1 ", "1,", " ", "{", "[", '{"a":', "?", "please ", "in the ", "charge ", "12 awg ", "how long ",
         "1234567890", " " * 30 + "\t")


@pytest.mark.parametrize("name", CHECKS)
def test_the_longest_odd_message_is_read_quickly(name: str) -> None:
    for unit in UNITS:
        for text in ((unit * config.MAX_MESSAGE_CHARS)[: config.MAX_MESSAGE_CHARS], "add " + unit * 1_400 + "x"):
            started = time.monotonic()
            try:
                CHECKS[name](text[: config.MAX_MESSAGE_CHARS])
            except facts.SecretError:
                continue
            assert time.monotonic() - started < 3, (name, unit)


def test_stored_history_and_chats_have_a_limit(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    login(client, "matt", ADMIN_PW)
    monkeypatch.setattr(records, "MAX_CHANGES_PER_RECORD", 5)
    monkeypatch.setattr(offers, "MAX_KEPT", 3)
    monkeypatch.setattr(config, "MAX_CONVERSATIONS_PER_USER", 2)
    made = [client.post("/api/conversations", json={"kb": "none"}) for _ in range(3)]
    assert [r.status_code for r in made] == [200, 200, 400]
    with connect(settings.db_path) as conn:
        item = {"kind": "equipment", "name": "Generator"}
        rid = records.add(conn, 1, item)
        for n in range(9):
            records.update(conn, 1, rid, {**item, "qty": str(n)})
        assert len(records.history(conn, 1, rid)) == 5
        for n in range(6):
            conn.execute(
                "INSERT INTO messages(conversation_id, role, content, created_at) VALUES (1, 'user', ?, 1)", (str(n),)
            )
            offers.make(conn, 1, 1, n + 1, f"I moved the generator to the barn {n}")
        assert conn.execute("SELECT COUNT(*) FROM record_offers").fetchone()[0] == 3
