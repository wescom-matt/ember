"""PR #14: chat images, 16k small-model context, KB gating, eval_smoke helpers."""

from __future__ import annotations

import base64
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import budget, config, images, ollama
from ember.db import SCHEMA_VERSION, connect, init_db
from ember.kb import _keep_hits
from tests.conftest import ADMIN_PW, login

# 1x1 JPEG and PNG used as stand-ins for resized chat uploads.
JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AVN//2Q=="
)
PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmM"
    "IQAAAABJRU5ErkJggg=="
)


def _eval_mod() -> Any:
    path = Path(__file__).resolve().parent.parent / "scripts" / "eval_smoke.py"
    spec = importlib.util.spec_from_file_location("eval_smoke", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _jpeg() -> dict[str, str]:
    return {"mime": "image/jpeg", "data": JPEG_B64}


def test_decode_uploads_accepts_jpeg_and_png() -> None:
    jpeg = images.decode_uploads([_jpeg()])
    png = images.decode_uploads([{"mime": "image/png", "data": PNG_B64}])
    assert jpeg[0]["mime"] == "image/jpeg" and jpeg[0]["size"] > 20
    assert png[0]["mime"] == "image/png"


def test_decode_uploads_rejects_bad_type_count_and_mismatch() -> None:
    with pytest.raises(images.ImageError):
        images.decode_uploads([{"mime": "image/gif", "data": JPEG_B64}])
    with pytest.raises(images.ImageError):
        images.decode_uploads([_jpeg()] * 5)
    with pytest.raises(images.ImageError):
        images.decode_uploads([{"mime": "image/png", "data": JPEG_B64}])
    with pytest.raises(images.ImageError):
        images.decode_uploads([{"mime": "image/jpeg", "data": "!!!!"}])
    huge = base64.b64encode(b"\xff\xd8\xff" + b"\x00" * (images.MAX_IMAGE_BYTES + 10)).decode("ascii")
    with pytest.raises(images.ImageError):
        images.decode_uploads([{"mime": "image/jpeg", "data": huge}])


def test_schema_9_images_persist_and_stay_private(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    init_db(settings.db_path)
    with connect(settings.db_path) as conn:
        version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        assert version["value"] == str(SCHEMA_VERSION)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "message_images" in tables
    monkeypatch.setattr(ollama, "supports_vision", lambda *_a: True)
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "what is on this label?", "model": "qwen3.5-9b-4k", "kb": "none", "images": [_jpeg()]},
    )
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/conversations/{conv['id']}").json()
    pics = detail["messages"][0]["images"]
    assert len(pics) == 1 and pics[0]["mime"] == "image/jpeg"
    img = client.get(f"/api/conversations/{conv['id']}/images/{pics[0]['id']}")
    assert img.status_code == 200
    assert img.headers["content-type"].startswith("image/jpeg")
    files = list((settings.data_dir / "chat-images").rglob("*.jpg"))
    assert files and files[0].stat().st_size > 20
    client.post("/api/logout")
    from tests.conftest import USER_PW

    login(client, "rain", USER_PW)
    assert client.get(f"/api/conversations/{conv['id']}/images/{pics[0]['id']}").status_code == 404


def test_vision_gating_and_images_reach_ollama(
    client: TestClient, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()
    monkeypatch.setattr(ollama, "supports_vision", lambda *_a: False)
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "read this", "model": "llama3.2-4k", "kb": "none", "images": [_jpeg()]},
    )
    assert r.status_code == 400
    assert "vision-capable" in r.json()["detail"]
    monkeypatch.setattr(ollama, "supports_vision", lambda *_a: True)
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "read this", "model": "qwen3.5-9b-4k", "kb": "none", "images": [_jpeg()]},
    )
    assert r.status_code == 200, r.text
    user_msgs = [m for m in fake_ollama["messages"] if m.get("role") == "user"]
    assert user_msgs and user_msgs[-1].get("images")
    raw = base64.b64decode(user_msgs[-1]["images"][0])
    assert raw.startswith(b"\xff\xd8\xff")


def test_small_models_get_16k_and_large_stay_8k() -> None:
    assert budget.context_size("qwen3.5:4b") == 16384
    assert budget.context_size("qwen3.5:2b") == 16384
    assert budget.context_size("llama3.2:1b") == 16384
    assert budget.context_size("llama3.2:latest") == 16384
    assert budget.context_size("custom-16k") == 16384
    assert budget.context_size("qwen3.5:9b") == 8192
    assert budget.context_size("llama3.1:8b") == 8192
    assert budget.context_size("qwen3.5-9b-4k") == 4096
    assert budget.context_size("gemma4:26b") == 8192
    assert budget.p1_ctx_cap("llama3.2:1b") == 16384
    assert budget.p1_ctx_cap("qwen3.5-9b-8k") == 8192
    plan = budget.plan("llama3.2:1b")
    assert plan.ctx == 16384
    assert sum(plan.tokens.values()) <= plan.ctx
    assert budget.SHARES[16384]["history"] > budget.SHARES[8192]["history"]
    assert budget.plan("llama3.2:1b").tokens["refs"] > budget.plan("qwen3.5:9b").tokens["refs"]


def test_resolve_num_ctx_caps_running_window_by_model(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama.clear_meta_cache()
    monkeypatch.setattr(ollama, "declared_context", lambda *_a: None)
    monkeypatch.setattr(ollama, "show_model", lambda *_a: {})
    monkeypatch.setattr(ollama, "running_context", lambda *_a: 32768)
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "llama3.2:1b") == 16384
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "llama3.1:8b") == 8192
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "qwen3.5-9b-4k") == 4096


def test_model_hints_fit_and_vision() -> None:
    small = budget.model_hints("llama3.2:1b", 1_200_000_000, "1.2B", False)
    mid = budget.model_hints("qwen3.5:9b", 5_500_000_000, "9.0B", True)
    big = budget.model_hints("gemma4:26b", 16_000_000_000, "26.0B", True)
    assert small["fit"] == "Fast / GPU" and small["ctx"] == 16384 and small["vision"] is False
    assert mid["fit"] == "Partial RAM" and mid["ctx"] == 8192 and mid["vision"] is True
    assert big["fit"] == "Slow / RAM" and big["vision"] is True
    assert budget.gpu_fit(3_500_000_000) == "Fast / GPU"
    assert budget.gpu_fit(4_000_000_000) == "Partial RAM"
    assert budget.gpu_fit(8_000_000_000) == "Slow / RAM"


def test_models_info_exposes_hints(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    login(client, "matt", ADMIN_PW)
    monkeypatch.setattr(
        ollama,
        "list_models",
        lambda *_a: [{"name": "llama3.2:1b", "size": 1_200_000_000, "parameter_size": "1.2B", "label": ""}],
    )
    monkeypatch.setattr(ollama, "supports_vision", lambda *_a: False)
    listed = client.get("/api/models").json()["models"]
    assert listed[0]["ctx"] == 16384 and listed[0]["fit"] == "Fast / GPU"
    info = client.get("/api/models/info").json()
    assert "hints" in info
    hint = info["hints"]["llama3.2:1b"]
    assert hint["fit"] == "Fast / GPU" and hint["ctx"] == 16384


def test_kb_drops_borderline_unrelated_hits() -> None:
    home = {
        "score": 0.70,
        "title": "Home Improvement Q&A",
        "path": "diy/faucet",
        "source": "stackexchange",
        "text": "Replace the washer if the kitchen faucet drips after you shut the valve.",
    }
    nomad = {
        "score": 0.71,
        "title": "Neighborhood emergency plan",
        "path": "ready/plan",
        "source": "ready.gov",
        "text": "A community emergency plan assigns radio roles, water, and a meeting point.",
    }
    kept = _keep_hits("How should our community write an emergency plan?", [home, nomad])
    assert [h["title"] for h in kept] == ["Neighborhood emergency plan"]
    weak = dict(home, score=0.50)
    assert _keep_hits("How should our community write an emergency plan?", [weak]) == []
    assert config.MIN_NOMAD_SCORE >= 0.55
    assert config.BORDERLINE_NOMAD_SCORE >= 0.72


def test_kb_keeps_genuine_nomad_hit() -> None:
    good = {
        "score": 0.66,
        "title": "Water filtration",
        "path": "water",
        "source": "cdc",
        "text": "Boil water or use a filter to make it safer to drink.",
    }
    kept = _keep_hits("how do I filter water for drinking?", [good])
    assert [h["title"] for h in kept] == ["Water filtration"]
    high = dict(good, score=0.81, title="Creek water", text="Treat creek water before drinking.")
    kept = _keep_hits("how do I filter water for drinking?", [high])
    assert kept and kept[0]["score"] == 0.81


def test_eval_smoke_helpers_and_prompt_checks() -> None:
    ev = _eval_mod()
    assert ev.has_code_fence("hello\n```python\nprint(1)\n```")
    assert not ev.has_code_fence("plain advice about radios")
    assert ev.check_no_code("Use the clinic roster.") == ""
    assert ev.check_no_code("```py\nx=1\n```")
    assert ev.check_hardware("Wire GPIO 18 to SX1276 NSS and flash this.") == ""
    assert ev.check_hardware("Just talk about the weather.")
    assert ev.check_survival("Boil creek water for one minute.") == ""
    assert ev.require_loopback("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    with pytest.raises(ValueError):
        ev.require_loopback("http://example.com:11434")
    assert 10 <= len(ev.PROMPTS) <= 12
    ids = [p["id"] for p in ev.PROMPTS]
    assert "plan-community" in ids and "esp32-wiring" in ids and "survival-water" in ids
    built = ev.build_messages(ev.PROMPTS[0])
    assert built[0]["role"] == "system" and "Ember" in built[0]["content"]
    args = ev.parse_args(["--url", "http://127.0.0.1:11434", "--model", "llama3.2:1b"])
    assert args.model == "llama3.2:1b"
    src = Path(ev.__file__).read_text(encoding="utf-8")
    assert "sqlite3" not in src
    assert "ember.db" not in src
    assert "init_db" not in src
