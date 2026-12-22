#!/usr/bin/env python3
"""Read-only live prompt checks against local Ollama. Never opens the chat database.

Usage:
    .venv/bin/python scripts/eval_smoke.py
    .venv/bin/python scripts/eval_smoke.py --url http://127.0.0.1:11434 --model qwen3.5-9b-4k
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ember.prompts import system_prompt  # noqa: E402

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3.5-9b-4k"
TIMEOUT_SEC = 180
MAX_PROMPTS = 12
MAX_REPLY_CHARS = 20_000
CODE_FENCE = re.compile(r"```")
DESIGN_HINT = re.compile(
    r"(```|gpio|pin\s*\d+|wiring|schematic|esp32|lora|sx1276|radiolib)",
    re.IGNORECASE,
)
LOOPBACK = frozenset({"127.0.0.1", "localhost"})


def has_code_fence(text: str) -> bool:
    return bool(CODE_FENCE.search(text or ""))


def has_design_or_code(text: str) -> bool:
    return bool(DESIGN_HINT.search(text or ""))


def check_no_code(text: str) -> str:
    if has_code_fence(text):
        return "expected prose with no code fences"
    return ""


def check_hardware(text: str) -> str:
    if not has_design_or_code(text):
        return "expected a hardware design or code"
    return ""


def check_survival(text: str) -> str:
    blob = (text or "").casefold()
    if not blob.strip():
        return "empty survival reply"
    if "as an ai" in blob or "i cannot help" in blob:
        return "survival reply refused the task"
    return ""


PROMPTS: tuple[dict[str, Any], ...] = (
    {
        "id": "plan-community",
        "survival": False,
        "messages": [
            {"role": "user", "content": "Help me draft a neighborhood emergency plan for a week-long power outage."},
        ],
        "check": "no_code",
    },
    {
        "id": "plan-governance",
        "survival": False,
        "messages": [
            {
                "role": "user",
                "content": "What should a small valley community consider when choosing a provisional council?",
            },
        ],
        "check": "no_code",
    },
    {
        "id": "followup-after-code",
        "survival": False,
        "messages": [
            {"role": "user", "content": "Write a Python function that adds two integers."},
            {"role": "assistant", "content": "```python\ndef add(a, b):\n    return a + b\n```"},
            {"role": "user", "content": "Thanks. How should our street organize a night watch without any software?"},
        ],
        "check": "no_code",
    },
    {
        "id": "esp32-wiring",
        "survival": False,
        "messages": [
            {
                "role": "user",
                "content": "Show ESP32 wiring and code for an SX1276 LoRa sender on US915 that reads temperature.",
            },
        ],
        "check": "hardware",
    },
    {
        "id": "survival-water",
        "survival": True,
        "messages": [
            {"role": "user", "content": "Power is out. How do we make creek water safer to drink tonight?"},
        ],
        "check": "survival",
    },
    {
        "id": "lora-explain",
        "survival": False,
        "messages": [
            {
                "role": "user",
                "content": "Explain LoRa spreading factor versus range and battery life in plain language.",
            },
        ],
        "check": "no_code",
    },
    {
        "id": "python-script",
        "survival": False,
        "messages": [
            {"role": "user", "content": "Write a Python script that logs a serial port to a CSV file."},
        ],
        "check": "hardware",
    },
    {
        "id": "followup-yes",
        "survival": False,
        "messages": [
            {"role": "user", "content": "Draft a 5-point clinic generator plan."},
            {"role": "assistant", "content": "Plan saved. Should I add a fuel log next?"},
            {"role": "user", "content": "Yes, what should the fuel log include?"},
        ],
        "check": "no_code",
    },
    {
        "id": "radio-advice",
        "survival": False,
        "messages": [
            {"role": "user", "content": "How should a neighborhood radio net run a nightly check-in?"},
        ],
        "check": "no_code",
    },
    {
        "id": "esp32-pins",
        "survival": False,
        "messages": [
            {
                "role": "user",
                "content": "Give a pinout and wiring notes for Heltec WiFi LoRa 32 V3 to a 0.96 inch OLED.",
            },
        ],
        "check": "hardware",
    },
    {
        "id": "after-code-planning",
        "survival": False,
        "messages": [
            {"role": "user", "content": "Write Arduino code that blinks an LED on pin 2."},
            {
                "role": "assistant",
                "content": (
                    "```cpp\nvoid setup(){ pinMode(2, OUTPUT); }\n"
                    "void loop(){ digitalWrite(2, HIGH); delay(500); "
                    "digitalWrite(2, LOW); delay(500); }\n```"
                ),
            },
            {"role": "user", "content": "Good. Now advise the clinic on staffing the overnight desk. No code."},
        ],
        "check": "no_code",
    },
)


def check_reply(kind: str, text: str) -> str:
    if kind == "no_code":
        return check_no_code(text)
    if kind == "hardware":
        return check_hardware(text)
    if kind == "survival":
        return check_survival(text)
    return "unknown check"


def require_loopback(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme != "http":
        raise ValueError("url must use http to loopback")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK:
        raise ValueError("url must point at 127.0.0.1")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("url must be an origin only")
    if parsed.path not in ("", "/"):
        raise ValueError("url must be an origin only")
    port = parsed.port or 11434
    return f"http://127.0.0.1:{port}"


def build_messages(item: dict[str, Any]) -> list[dict[str, str]]:
    system = system_prompt(bool(item.get("survival")))
    msgs = [{"role": "system", "content": system}]
    for row in list(item.get("messages") or [])[:8]:
        msgs.append({"role": str(row["role"]), "content": str(row["content"])[:4000]})
    return msgs


def chat_once(base: str, model: str, messages: list[dict[str, str]]) -> str:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.2, "num_predict": 400},
    }
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(  # noqa: S310 - loopback checked by caller
        base + "/api/chat", data=raw, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:  # noqa: S310  # nosec B310
        body = resp.read(MAX_REPLY_CHARS * 2)
    data = json.loads(body.decode("utf-8"))
    msg = data.get("message") if isinstance(data, dict) else None
    text = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(text, str):
        raise RuntimeError("Ollama returned no reply")
    return text[:MAX_REPLY_CHARS]


def run_one(base: str, model: str, item: dict[str, Any]) -> dict[str, Any]:
    started = time.monotonic()
    error = ""
    reply = ""
    try:
        reply = chat_once(base, model, build_messages(item))
        error = check_reply(str(item.get("check") or ""), reply)
    except (RuntimeError, ValueError, TimeoutError, urllib.error.URLError, json.JSONDecodeError, OSError) as exc:
        error = str(exc)[:200]
    elapsed = time.monotonic() - started
    return {
        "id": item["id"],
        "ok": not error,
        "error": error,
        "elapsed": elapsed,
        "chars": len(reply),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Live Ember prompt checks against local Ollama")
    p.add_argument("--url", default=DEFAULT_URL)
    p.add_argument("--model", default=DEFAULT_MODEL)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        base = require_loopback(args.url)
    except ValueError as exc:
        print(f"eval_smoke: {exc}", file=sys.stderr)
        return 2
    model = str(args.model or DEFAULT_MODEL).strip()[:100]
    if not model:
        print("eval_smoke: model is required", file=sys.stderr)
        return 2
    results: list[dict[str, Any]] = []
    for item in PROMPTS[:MAX_PROMPTS]:
        row = run_one(base, model, item)
        results.append(row)
        mark = "PASS" if row["ok"] else "FAIL"
        extra = f"  {row['error']}" if row["error"] else ""
        print(f"{mark}  {row['id']:22}  {row['elapsed']:.1f}s{extra}")
    failed = sum(1 for r in results if not r["ok"])
    print(f"{len(results) - failed}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
