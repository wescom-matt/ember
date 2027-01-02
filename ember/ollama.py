"""Ollama client: list models and stream chat replies."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator
from typing import Any

from ember import budget, card, config, patience, repeats
from ember.gate import GATE, check_cancel, current_window, ollama_slot
from ember.httpjson import call_json, stream_ndjson
from ember.model_labels import chat_models

LOG = logging.getLogger("ember.ollama")
CARD_MIN_PARAMS = 10.0  # billions; on the P1 every model up to 9B got a dose or a step wrong when adding to a card
META_TIMEOUT_SEC = 3
NANO = 1_000_000_000
SHOW_TTL_SEC = 60.0
PS_TTL_SEC = 8.0
FAIL_TTL_SEC = 6.0
CUT_SHORT = "\n\n_(Cut off at the length limit for one reply. Ask for the rest if you need it.)_"
MEMORY_FULL = ("\n\n_(Cut off because this chat filled the model's memory. Ask for the rest, or pick a bigger Context "
               "under the chat box.)_")
CUT_OFF = (CUT_SHORT, MEMORY_FULL)
CACHE_MAX = 32
_SHOW: dict[str, tuple[float, dict[str, Any]]] = {}
_PS: dict[str, tuple[float, dict[str, Any]]] = {}


def clear_meta_cache() -> None:
    """Drop cached /api/show and /api/ps replies. Used by tests."""
    _SHOW.clear()
    _PS.clear()
_LLAMA_NAME = re.compile(r"llama3\.[123]", re.IGNORECASE)
_NUM_CTX = re.compile(r"^num_ctx\s+(\d{1,7})\s*$", re.MULTILINE)


def list_models(base_url: str) -> list[dict[str, Any]]:
    """Chat-capable models only. Embedding models, including nomic-embed-text, are hidden."""
    data = call_json(f"{base_url}/api/tags", None, config.OLLAMA_CONNECT_TIMEOUT_SEC)
    return chat_models(data)


def model_names(base_url: str) -> set[str]:
    return {m["name"] for m in list_models(base_url)}


def normalize_model(name: str, installed: set[str]) -> str | None:
    """Match 'qwen3.5-9b-4k' to 'qwen3.5-9b-4k:latest' and back."""
    if name in installed:
        return name
    if f"{name}:latest" in installed:
        return f"{name}:latest"
    return None


def model_capabilities(base_url: str, model: str) -> set[str]:
    data = show_model(base_url, model)
    caps = data.get("capabilities")
    if not isinstance(caps, list):
        return set()
    return {str(c) for c in caps[:20]}


def declared_context(base_url: str, model: str) -> int | None:
    """num_ctx set on the model itself, or None if it sets none or can't be asked."""
    data = show_model(base_url, model)
    if not data:
        return None
    return _num_ctx_from_show(data)


def max_context(base_url: str, model: str) -> int | None:
    """The largest window the model itself supports, or None if Ollama doesn't say."""
    info = show_model(base_url, model).get("model_info")
    if not isinstance(info, dict):
        return None
    for key, value in info.items():
        if str(key).endswith(".context_length") and isinstance(value, int) and value > 0:
            return value
    return None


def resolve_num_ctx(base_url: str, model: str) -> int:
    """The window of this turn: the size the chat picked, else the automatic one."""
    return window_for(base_url, model, current_window())


def window_for(base_url: str, model: str, chosen: int) -> int:
    """The window a turn will get when the chat asks for `chosen` tokens; 0 means automatic."""
    wanted = chosen or budget.context_size(model, declared_context(base_url, model))
    limit = max_context(base_url, model)
    return min(wanted, limit) if limit else wanted


def supports_vision(base_url: str, model: str) -> bool:
    return "vision" in model_capabilities(base_url, model)


def enrich_models(base_url: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add vision, context cap, and P1 fit hints to the chat picker list."""
    out: list[dict[str, Any]] = []
    for item in items[:100]:
        row = dict(item)
        name = str(row.get("name") or "")
        size = int(row.get("size") or 0) if isinstance(row.get("size"), int) else 0
        params = str(row.get("parameter_size") or "")
        vision = False
        try:
            vision = supports_vision(base_url, name)
        except RuntimeError as exc:
            LOG.warning("vision capability check failed: %s", exc)
        row.update(budget.model_hints(name, size, params, vision))
        row["ctx"] = window_for(base_url, name, 0)
        limit = max_context(base_url, name)
        billions = budget.params_billions(name, params)
        row["ctx_choices"] = budget.ctx_choices(limit, billions, name)
        row["read_rates"] = {str(c): patience.read_rate(billions, c) for c in budget.CTX_CHOICES}
        out.append(row)
    return out


def forced_json_template(base_url: str, model: str) -> bool:
    """True when Ollama's tool template forces a JSON function call on the last user turn."""
    data = show_model(base_url, model)
    if data:
        return _template_forces_json(data)
    return bool(_LLAMA_NAME.search(model or ""))


def supports_thinking(base_url: str, model: str) -> bool:
    return "thinking" in model_capabilities(base_url, model)


def show_model(base_url: str, model: str) -> dict[str, Any]:
    return _cached_post(_SHOW, f"{base_url}|{model}", f"{base_url}/api/show", {"model": model}, SHOW_TTL_SEC)


def running_context(base_url: str, model: str) -> int | None:
    data = _cached_get(_PS, base_url, f"{base_url}/api/ps", PS_TTL_SEC)
    models = data.get("models")
    if not isinstance(models, list):
        return None
    want = model if ":" in (model or "") else f"{model}:latest"
    for item in models[:20]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("model") or "")
        if name == model or (name if ":" in name else f"{name}:latest") == want:
            raw = item.get("context_length")
            if isinstance(raw, int) and raw > 0:
                return raw
    return None


def stream_chat(
    base_url: str, model: str, messages: list[dict[str, Any]], think: bool, tools: list[dict[str, Any]] | None = None,
    silent: int = 0,
) -> Iterator[tuple[str, Any]]:
    """Yield ('content'|'thinking', text) or ('tool_calls', list) until Ollama says done.

    silent: give up sooner than usual when nothing arrives for this many seconds.
    """
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "think": think,
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
        "options": _chat_options(base_url, model, bool(tools) or _exacting(messages), _has_long_text(messages)),
    }
    payload["options"].update(card_options(base_url, model, payload["options"]["num_ctx"], messages))
    if tools:
        payload["tools"] = tools
        if forced_json_template(base_url, model):
            payload["options"]["num_predict"] = min(
                payload["options"]["num_predict"], config.MAX_LLAMA_TOOL_TOKENS)
    limits = _patience(base_url, model)
    with ollama_slot(), patience.watched(lambda: loaded_models(base_url) is not None):
        wait = min(silent, limits.silent) if silent else limits.silent
        started = False
        try:
            for part in _stream_once(base_url, payload, wait, limits.turn):
                started = True
                yield part
            return
        except RuntimeError as exc:
            if started or not card.step_back(payload, exc):
                raise
        yield from _stream_once(base_url, payload, wait, limits.turn)


def _stream_once(base_url: str, payload: dict[str, Any], silent: int, turn: int) -> Iterator[tuple[str, Any]]:
    stream = stream_ndjson(f"{base_url}/api/chat", payload, silent, config.OLLAMA_MAX_STREAM_LINES, turn)
    try:
        yield from _read_chat(stream, payload)
    finally:
        closer = getattr(stream, "close", None)
        if closer is not None:
            closer()


def card_options(
    base_url: str, model: str, window: int, messages: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Where the model goes. Every call must agree on this, or Ollama loads the model again."""
    params = budget.params_billions(model, _model_size_hints(base_url, model)[1])
    pictures = any(m.get("images") for m in messages or [])
    return card.options(model, show_model(base_url, model).get("details"), params, window, pictures)


def complete(
    base_url: str, model: str, messages: list[dict[str, Any]], max_tokens: int,
    schema: dict[str, Any] | None = None,
) -> str:
    """One non-streaming reply (summaries, plans, code steps). No thinking, no tools.

    schema is sent as Ollama's format grammar so the reply is JSON. Callers still
    validate it; a schema is not trusted by itself.
    """
    options: dict[str, Any] = {
        "num_predict": max_tokens,
        "num_ctx": resolve_num_ctx(base_url, model),
        **config.PRECISE_OPTIONS,
    }
    payload: dict[str, Any] = {
        "model": model, "messages": messages, "stream": False, "think": False,
        "keep_alive": config.OLLAMA_KEEP_ALIVE, "options": options,
    }
    options.update(card_options(base_url, model, options["num_ctx"], messages))
    if schema is not None:
        options["temperature"] = 0
        payload["format"] = schema
    limits = _patience(base_url, model)
    with ollama_slot(), patience.watched(lambda: loaded_models(base_url) is not None):
        check_cancel()
        try:
            data = call_json(f"{base_url}/api/chat", payload, limits.silent, limits.turn)
        except RuntimeError as exc:
            if not card.step_back(payload, exc):
                raise
            data = call_json(f"{base_url}/api/chat", payload, limits.silent, limits.turn)
    msg = data.get("message")
    text = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(text, str):
        raise RuntimeError("Ollama returned no reply")
    return text.strip()


def is_loaded(base_url: str, model: str) -> bool | None:
    """True if Ollama already holds this model at the context size Ember asks for.

    None means it could not be checked. Never cached: models unload on their own.
    """
    try:
        data = call_json(f"{base_url}/api/ps", None, META_TIMEOUT_SEC)
        models = data.get("models")
        if not isinstance(models, list):
            return None
        want = model if ":" in model else f"{model}:latest"
        for item in models[:20]:
            if isinstance(item, dict) and want in (item.get("name"), item.get("model")):
                held = item.get("context_length")
                # A different context size makes Ollama load the model again.
                return not isinstance(held, int) or held == resolve_num_ctx(base_url, model)
    except (RuntimeError, ValueError) as exc:
        LOG.warning("loaded-model check failed: %s", exc)
        return None
    return False


def loaded_models(base_url: str) -> list[str] | None:
    """Names of the models Ollama holds right now; None if it isn't answering."""
    try:
        data = call_json(f"{base_url}/api/ps", None, META_TIMEOUT_SEC)
    except (RuntimeError, ValueError):
        return None
    models = data.get("models")
    if not isinstance(models, list):
        return None
    return [str(m.get("name") or m.get("model") or "") for m in models[:20] if isinstance(m, dict)]


def _patience(base_url: str, model: str) -> patience.Patience:
    """Time limits for one call, and room for them in the turn that makes it."""
    params = budget.params_billions(model, _model_size_hints(base_url, model)[1])
    limits = patience.for_model(params, resolve_num_ctx(base_url, model))
    GATE.allow(limits.turn)
    return limits


def hidden_limit(base_url: str, model: str, messages: list[dict[str, Any]]) -> int:
    """How long an optional tool call may stay hidden; 0 (the usual limit) when Ollama can't say."""
    loaded = is_loaded(base_url, model)
    if loaded is None:
        return 0
    tokens = sum(budget.estimate(str(m.get("content") or "")) for m in messages)
    params = budget.params_billions(model, _model_size_hints(base_url, model)[1])
    limit = patience.hidden_limit(params, resolve_num_ctx(base_url, model), tokens)
    return limit if loaded else limit + patience.HIDDEN_LOAD_SEC


def wait_status(base_url: str, model: str, doing: str) -> str:
    """The status line to show before a model call."""
    return _load_status(base_url, model, doing)


def wait_seconds(base_url: str, model: str, messages: list[dict[str, Any]], tools: bool = False) -> int:
    """How long the reading will take before the first word, or 0. The page counts it down."""
    params = budget.params_billions(model, _model_size_hints(base_url, model)[1])
    return patience.reading_seconds(model, params, resolve_num_ctx(base_url, model), _as_read(messages, tools),
                                    _tokens(messages))


def _as_read(messages: list[dict[str, Any]], tools: bool) -> str:
    """A request in the order the model reads it. The tools come first, so with or without them nothing is shared."""
    return ("tools\n" if tools else "") + "\n".join(f"{m.get('role')} {m.get('content') or ''}" for m in messages)


def _tokens(messages: list[dict[str, Any]]) -> int:
    return sum(budget.estimate(str(m.get("content") or "")) for m in messages)


def _note_speed(payload: dict[str, Any], item: dict[str, Any]) -> None:
    """Learn from Ollama's own figures at the end of a reply, and log them: no wait was ever written down."""
    took = item.get("prompt_eval_duration")
    if not isinstance(took, int) or took <= 0:
        return
    model, window = str(payload.get("model")), int(payload["options"].get("num_ctx") or 0)
    tokens, seconds = _tokens(payload["messages"]), took / NANO
    new = patience.learn(model, window, _as_read(payload["messages"], bool(payload.get("tools"))), tokens, seconds)
    wrote, writing = item.get("eval_count"), item.get("eval_duration")
    LOG.info("%s read about %s tokens, %s of them new, in %.0f s and wrote %s in %.0f s", model, tokens, new, seconds,
             wrote if isinstance(wrote, int) else "?", writing / NANO if isinstance(writing, int) else 0)


def _load_status(base_url: str, model: str, doing: str) -> str:
    loaded = is_loaded(base_url, model)
    if loaded is not False:
        return doing
    return f"Loading {model.removesuffix(':latest')} from disk into memory…"


def _exacting(messages: list[dict[str, Any]]) -> bool:
    """Tool results, library pages and long texts call for accuracy, not variety."""
    if messages and config.PASSAGES_HEAD in str(messages[-1].get("content") or ""):
        return True
    return _has_long_text(messages) or any(m.get("role") == "tool" for m in messages)


def _has_long_text(messages: list[dict[str, Any]]) -> bool:
    return any(len(str(m.get("content") or "")) > config.MAX_MESSAGE_CHARS for m in messages)


def _chat_options(base_url: str, model: str, precise: bool, long_text: bool = False) -> dict[str, Any]:
    window = resolve_num_ctx(base_url, model)
    options: dict[str, Any] = {"num_ctx": window, "num_predict": budget.reply_tokens(window)}
    if precise:
        options.update(config.PRECISE_OPTIONS)
    if long_text:
        options["num_predict"] = config.MAX_LONG_TEXT_REPLY_TOKENS
    return options


def _why_cut(payload: dict[str, Any] | None, item: dict[str, Any]) -> str:
    """Ollama says "length" both for a reply at its own limit and for a window with no room left."""
    limit, wrote = ((payload or {}).get("options") or {}).get("num_predict"), item.get("eval_count")
    full = isinstance(limit, int) and isinstance(wrote, int) and 0 < wrote < limit
    return MEMORY_FULL if full else CUT_SHORT


def _read_chat(stream: Iterator[dict[str, Any]], payload: dict[str, Any] | None = None) -> Iterator[tuple[str, Any]]:
    for item in stream:
        check_cancel()
        if "repeat limit" in str(item.get("error") or ""):  # the answer up to there is good, so it is not an error
            LOG.info("the model repeated one token until Ollama ended the reply")
            yield ("content", f"\n\n{repeats.STOPPED}")
            return
        if item.get("error"):
            raise RuntimeError(f"Ollama: {str(item['error'])[:200]}")
        msg = item.get("message")
        if isinstance(msg, dict):
            thinking = msg.get("thinking")
            if isinstance(thinking, str) and thinking:
                yield ("thinking", thinking)
            content = msg.get("content")
            if isinstance(content, str) and content:
                yield ("content", content)
            calls = msg.get("tool_calls")
            if isinstance(calls, list) and calls:
                yield ("tool_calls", calls[:4])
        if item.get("done"):
            if payload is not None:
                _note_speed(payload, item)
            if item.get("done_reason") == "length":
                yield ("content", _why_cut(payload, item))
            return


def _model_size_hints(base_url: str, model: str) -> tuple[int, str]:
    data = show_model(base_url, model)
    details = data.get("details") if isinstance(data.get("details"), dict) else {}
    params = ""
    raw = details.get("parameter_size") if isinstance(details, dict) else None
    if isinstance(raw, str):
        params = raw.strip()[:20]
    size = data.get("size")
    size_bytes = int(size) if isinstance(size, int) and size > 0 else 0
    return size_bytes, params


def too_small_to_advise(base_url: str, model: str) -> bool:
    """True for a model that has contradicted a checked card when asked to add to it."""
    try:
        params = budget.params_billions(model, _model_size_hints(base_url, model)[1])
    except RuntimeError:
        return False
    return params is not None and params < CARD_MIN_PARAMS


def _num_ctx_from_show(data: dict[str, Any]) -> int | None:
    params = data.get("parameters")
    found = _NUM_CTX.search(params) if isinstance(params, str) else None
    if found:
        return int(found.group(1))
    return None


def _template_forces_json(data: dict[str, Any]) -> bool:
    blob = f"{data.get('template') or ''}\n{data.get('modelfile') or ''}"
    if "Question: {{ .Content }}" in blob or "Question: {{.Content}}" in blob:
        return True
    low = blob.lower()
    return "please respond with a json for a function call" in low and "parameters" in low


def _cached_post(
    cache: dict[str, tuple[float, dict[str, Any]]], key: str, url: str, payload: dict[str, Any], ttl: float,
) -> dict[str, Any]:
    now = time.monotonic()
    hit = cache.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    try:
        data = call_json(url, payload, META_TIMEOUT_SEC)
    except (RuntimeError, ValueError) as exc:
        LOG.warning("ollama metadata failed for %s: %s", key[:80], exc)
        _store(cache, key, {}, now - ttl + FAIL_TTL_SEC)  # one turn asks several times; wait once
        return {}
    _store(cache, key, data, now)
    return data


def _cached_get(
    cache: dict[str, tuple[float, dict[str, Any]]], key: str, url: str, ttl: float,
) -> dict[str, Any]:
    now = time.monotonic()
    hit = cache.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    try:
        data = call_json(url, None, META_TIMEOUT_SEC)
    except (RuntimeError, ValueError) as exc:
        LOG.warning("ollama ps failed: %s", exc)
        return {}
    _store(cache, key, data, now)
    return data


def _store(cache: dict[str, tuple[float, dict[str, Any]]], key: str, data: dict[str, Any], now: float) -> None:
    if key not in cache and len(cache) >= CACHE_MAX:
        oldest = min(cache, key=lambda k: cache[k][0])
        cache.pop(oldest, None)
    cache[key] = (now, data)
