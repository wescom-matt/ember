"""Chat-picker labels. Sizes come from Ollama; the words below are the easy-to-edit map.

Match is on the model name with ``:latest`` removed. More specific names are listed
first (``llama3.2:1b`` before ``llama3.2``). An unknown model gets no label; the
picker still shows ``details.parameter_size`` from Ollama.
"""

from __future__ import annotations

from typing import Any

# (name prefix, short label). Edit this table to change the picker text.
# Recovery models are listed first so a pulled dolphin/abliterated tag is not generic.
RECOVERY_LABEL = "uncensored · recovery"
LABEL_RULES: tuple[tuple[str, str], ...] = (
    ("dolphin-llama3", RECOVERY_LABEL),
    ("dolphin-mistral", RECOVERY_LABEL),
    ("dolphin-mixtral", RECOVERY_LABEL),
    ("dolphin-phi", RECOVERY_LABEL),
    ("dolphin3", RECOVERY_LABEL),
    ("dolphin", RECOVERY_LABEL),
    ("gemma4:26b", "deepest thinking, slow"),
    ("qwen3.5:9b", "thinking, good all-round"),
    ("qwen3.5-9b", "thinking, good all-round"),
    ("llama3.1:8b", "general, solid"),
    ("qwen2.5-coder:7b", "coding"),
    ("qwen3.5:2b", "quick, best for long texts"),
    ("qwen3.5:4b", "quick, handles long texts"),
    ("llama3.2:1b", "fastest, kinda dumb"),
    ("llama3.2-1b", "fastest, kinda dumb"),
    ("llama3.2", "fast, basic"),
)

# Second line in the picker: what the model is good for. Based on the test questions run on the P1.
GOOD_FOR: tuple[tuple[str, str], ...] = (
    ("gemma4:26b", "For the hardest questions, when you can wait. Very slow"),
    ("qwen3.5-abliterated", "Same strengths as qwen3.5 9B, refuses less"),
    ("huihui_ai/qwen3.5-abliterated", "Same strengths as qwen3.5 9B, refuses less"),
    ("qwen3.5:9b", "Best for technical and repair work. Slower"),
    ("qwen3.5-9b", "Best for technical and repair work. Slower"),
    ("llama3.1:8b", "Best for contracts, plans and letters. Slower"),
    ("qwen2.5-coder:7b", "Best for scripts and code"),
    ("qwen3.5:4b", "Best everyday choice: technical, commands, long texts"),
    ("qwen3.5:2b", "Long documents, quickly. Check its facts"),
    ("llama3.2:1b", "Fastest. Simple questions only. Often wrong"),
    ("llama3.2-1b", "Fastest. Simple questions only. Often wrong"),
    ("llama3.2", "Quick chat and short plans. May refuse medical questions"),
)

# Embedding models are not for chat. ``nomic-embed-text`` is named on purpose.
_EMBED_HINTS = ("embed", "bge-", "minilm")
_RECOVERY_HINTS = ("abliterated", "uncensored", "dolphin")
MAX_MODELS = 100
_MAX_SIZE_CHARS = 20


def model_base(name: str) -> str:
    """``qwen3.5-9b-4k:latest`` -> ``qwen3.5-9b-4k``. ``llama3.2:1b`` stays."""
    text = (name or "").strip().lower()
    if text.endswith(":latest"):
        return text[: -len(":latest")]
    return text


def label_for(name: str) -> str:
    """Short picker label, or '' when this model is not in the map."""
    base = model_base(name)
    if any(hint in base for hint in _RECOVERY_HINTS):
        return RECOVERY_LABEL
    for prefix, label in LABEL_RULES:
        if base == prefix or base.startswith(prefix + "-") or base.startswith(prefix + ":"):
            return label
    return ""


def good_for(name: str) -> str:
    """The picker's second line, or '' when this model is not in the map."""
    base = model_base(name)
    for prefix, text in GOOD_FOR:
        if base == prefix or base.startswith(prefix + "-") or base.startswith(prefix + ":"):
            return text
    return ""


def hidden_from_chat(name: str) -> bool:
    """True for embedding models, including every ``nomic-embed-text`` tag."""
    low = (name or "").strip().lower()
    base = low.split("@", 1)[0]
    if base == "nomic-embed-text" or base.startswith("nomic-embed-text:"):
        return True
    return any(hint in low for hint in _EMBED_HINTS)


def parameter_size(item: dict[str, Any]) -> str:
    """Ollama ``details.parameter_size`` (for example ``9.0B``), or ''."""
    details = item.get("details")
    if not isinstance(details, dict):
        return ""
    raw = details.get("parameter_size")
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not text or len(text) > _MAX_SIZE_CHARS:
        return ""
    if any(ch.isspace() or ord(ch) < 32 for ch in text):
        return ""
    return text


def chat_models(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn an ``/api/tags`` body into the chat picker list. Hides embedding models."""
    models = payload.get("models")
    if not isinstance(models, list):
        raise RuntimeError("Ollama returned no model list")
    out: list[dict[str, Any]] = []
    for item in models[:MAX_MODELS]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name or hidden_from_chat(name):
            continue
        size = item.get("size")
        out.append({
            "name": name,
            "size": int(size) if isinstance(size, int) else 0,
            "parameter_size": parameter_size(item),
            "label": label_for(name),
            "good_for": good_for(name),
        })
    out.sort(key=lambda row: str(row["name"]))
    return out
