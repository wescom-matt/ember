"""Things Ember does itself in a command turn, before the model or instead of it.

Small models lose their way here: asked "can you reach the Mint machine?", one wrote about coins and another typed the
same command for seven minutes without running it.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from ember import agent, lookback, machines, typed
from ember.chat import _event
from ember.classifier import SAFE, Risk
from ember.db import connect
from ember.gate import Cancelled, check_cancel
from ember.vault import VaultError

LOG = logging.getLogger("ember.errands")
PROBE = "hostname"  # the same on Linux and Windows, and changes nothing


def _check_one(ctx: agent.AgentCtx, target_id: int) -> Iterator[bytes]:
    """Log in to one computer, show that as an ordinary command, and add a line about it to the reply."""
    spec, secret, err = agent.load_target(ctx, target_id, "command")
    del secret  # loaded again when the command runs
    if spec is None:
        line = f"I can't check that computer: {err}."
    elif spec.kind == "local":
        line = machines.result_line("P1", "", True, True, "", 0)
    else:
        yield _event("status", text=f"Trying {spec.name}…", busy=True)
        act = {"kind": "command", "command": PROBE, "reason": f"To see whether {spec.name} answers."}
        action_id = agent.record(ctx, spec, act, Risk(SAFE, []), "pending")
        done, _for_model = agent.execute_action(ctx, action_id, "auto")
        yield _event("action", action={"target": spec.name, "command": PROBE, "reason": act["reason"], "risk": SAFE,
                                       "risk_reasons": [], "kind": "command", "diff": "", **done, "mode": "auto"})
        error = str(done["output"]).strip().removeprefix("[ember] ")
        line = machines.result_line(spec.name, spec.host, False, done["exit_code"] is not None, error,
                                    int(done.get("duration_ms") or 0))
    piece = f"{chr(10) * 2 if ctx.text else ''}{line}"
    ctx.text += piece
    yield _event("token", t=piece)


def check_machines(ctx: agent.AgentCtx, host: dict[str, Any], ids: list[int]) -> Iterator[bytes]:
    """The whole answer to "can you reach X?". No model and no library."""
    try:
        yield _event("host", **host)
        for target_id in ids[:machines.MAX_CHECKED]:
            check_cancel()
            yield from _check_one(ctx, target_id)
        yield _event("done")
    except Cancelled:
        yield _event("notice", text="Stopped.")
        yield _event("done")
    except (RuntimeError, ValueError, VaultError) as exc:
        LOG.warning("a computer could not be checked: %s", exc)
        yield _event("error", message=f"Stopped: {str(exc)[:200]}")
    finally:
        agent.save_final(ctx)


def look_back(ctx: agent.AgentCtx, ask: lookback.Ask) -> tuple[bytes, str]:
    """(the box showing what was read, the same for the model)."""
    with connect(ctx.db_path) as conn:
        looked, text = lookback.report(conn, ctx.user_id, ctx.conversation_id, ask)
    text = agent.hide_secrets(ctx, text)
    act = {"kind": "lookup", "command": f"read {looked}", "reason": "You asked what happened."}
    spec = agent.LocalSpec(name="Ember (own records)")
    action_id = agent.record(ctx, spec, act, Risk(SAFE, []), "pending")
    agent.finish(ctx, action_id, "ran", "auto", 0, text)
    card = {"id": action_id, "target": spec.name, "command": act["command"], "reason": act["reason"], "risk": SAFE,
            "risk_reasons": [], "kind": "lookup", "diff": "", "status": "ran", "exit_code": 0, "output": text,
            "mode": "auto"}
    return _event("action", action=card), f"{lookback.HEAD}\n{text}"


def run_that(ctx: agent.AgentCtx) -> None:
    """The user said "run it": take the command from the last answer, so that the model cannot lose it."""
    with connect(ctx.db_path) as conn:
        row = conn.execute(
            "SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
            (ctx.conversation_id,),
        ).fetchone()
    command, on = typed.asked_to_run(ctx.question, str(row["content"]) if row else "")
    if command:
        ctx.first_call = typed.call(command, "You asked me to run it.", on)
