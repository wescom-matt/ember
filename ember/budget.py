"""Context budget: split the model's context window across system prompt, project
notes, reference passages (code + knowledge base), chat history and the reply.

Token counts are estimates (about 3.5 characters per token for code and English),
good enough to stay inside the window.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ember import config

CHARS_PER_TOKEN = 3.5
AUTO_CTX = 16_384  # what every model gets unless the chat picks a size
AUTO_MIN_CTX = 12_288  # a model that sets less than this for itself still gets AUTO_CTX
MIN_CTX = 2048
MAX_CTX = 131072
MIN_REPLY_TOKENS = 4_096
MAX_REPLY_TOKENS = 16_384
CHAT_FIRST_CTX = 16384
WIDE_CTX = 32768  # from here on, a long text in the chat comes before reference passages
MESSAGE_SHARE = 0.55
CTX_CHOICES = (4096, 8192, 12288, 16384, 32768, 65536, 131072)  # what a user may pick; 0 means automatic
SMALL_MAX_PARAMS = 4.5
BIG_PARAMS = 10.0
TINY_PARAMS = 1.5
FAR_READERS = ("qwen3.5",)  # stay quick and small in memory at 128K; measured on the P1
GPU_FAST_BYTES = int(3.6 * 1024 ** 3)
GPU_PARTIAL_BYTES = int(6.8 * 1024 ** 3)
MIN_REAL_BYTES = 10_000_000
# Shares of the window per part. The rest of system's share covers tool schemas.
SHARES = {
    4096: {"system": 0.25, "notes": 0.08, "refs": 0.20, "history": 0.22, "reply": 0.25},
    8192: {"system": 0.14, "notes": 0.07, "refs": 0.31, "history": 0.26, "reply": 0.22},
    16384: {"system": 0.10, "notes": 0.06, "refs": 0.34, "history": 0.30, "reply": 0.20},
}
PARTS = ("system", "notes", "refs", "history", "reply")
_PARAM_NAME = re.compile(r"(?:[:\-])(\d+(?:\.\d+)?)b(?:[:\-]|$)", re.IGNORECASE)
_PARAM_TEXT = re.compile(r"^(\d+(?:\.\d+)?)\s*B$", re.IGNORECASE)


@dataclass(frozen=True)
class Budget:
    ctx: int
    tokens: dict[str, int]

    def chars(self, part: str) -> int:
        return int(self.tokens[part] * CHARS_PER_TOKEN)


def named_context(model: str) -> int | None:
    """Window from a '-Nk' suffix, or None when the name does not declare one."""
    m = re.search(r"-(\d{1,2})k(?::|$)", model.lower())
    if not m:
        return None
    return max(MIN_CTX, min(MAX_CTX, int(m.group(1)) * 1024))


def params_billions(model: str, parameter_size: str = "") -> float | None:
    """Parameter count in billions from Ollama details or the model name."""
    text = (parameter_size or "").strip()
    found = _PARAM_TEXT.match(text)
    if found:
        return float(found.group(1))
    named = _PARAM_NAME.search((model or "").lower().replace(":latest", ""))
    if named:
        return float(named.group(1))
    return None


def context_size(model: str, declared: int | None = None) -> int:
    """The automatic window: 16K for every model.

    A model's own setting, or the size in its name ('x-32k'), counts only when it is roomy enough to work in.
    """
    own = declared if declared is not None else named_context(model)
    return AUTO_CTX if own is None or own < AUTO_MIN_CTX else min(MAX_CTX, own)


def gpu_fit(size_bytes: int = 0, parameter_size: str = "", model: str = "") -> str:
    """Compact P1 fit hint for the model picker."""
    if size_bytes >= MIN_REAL_BYTES:
        if size_bytes <= GPU_FAST_BYTES:
            return "Fast / GPU"
        if size_bytes <= GPU_PARTIAL_BYTES:
            return "Partial RAM"
        return "Slow / RAM"
    params = params_billions(model, parameter_size)
    if params is None:
        return "Partial RAM"
    if params <= 4.5:
        return "Fast / GPU"
    if params <= 9.5:
        return "Partial RAM"
    return "Slow / RAM"


def model_hints(
    model: str, size_bytes: int = 0, parameter_size: str = "", vision: bool = False
) -> dict[str, object]:
    return {
        "vision": bool(vision),
        "ctx": context_size(model),
        "fit": gpu_fit(size_bytes, parameter_size, model),
    }


def message_chars(ctx: int) -> int:
    """The longest message that leaves room for the instructions, the chat and the reply."""
    return max(config.MAX_MESSAGE_CHARS, min(config.MAX_LONG_MESSAGE_CHARS, int(ctx * MESSAGE_SHARE * CHARS_PER_TOKEN)))


def ctx_choices(model_max: int | None, params: float | None, model: str = "") -> list[int]:
    """Sizes to offer: what the model supports, and what the P1 can read in under an hour.

    llama3.2:1b accepts 64K but missed two of three facts hidden in it, so the smallest stop at 32K.
    """
    top = model_max or WIDE_CTX
    if params is None or params > BIG_PARAMS or params < TINY_PARAMS:
        top = min(top, WIDE_CTX)
    elif params > SMALL_MAX_PARAMS or not model.lower().startswith(FAR_READERS):
        top = min(top, 2 * WIDE_CTX)
    return [c for c in CTX_CHOICES if c <= top]


def reply_tokens(window: int) -> int:
    """The most one reply may run to. Small models can repeat themselves without end."""
    return max(MIN_REPLY_TOKENS, min(MAX_REPLY_TOKENS, window // 2))


def split_refs(plan: Budget, chat_chars: int, no_notes: bool = False) -> tuple[int, int]:
    """(references, history) in characters. From 16K up, what is said in the chat comes first.

    At 16K a chat was shortened when it filled 30% of the window, while library pages could take 34% and 6% was
    kept for project notes that did not exist. no_notes: there is no project, so the chat gets that share.
    """
    refs, past = plan.chars("refs"), plan.chars("history") + (plan.chars("notes") if no_notes else 0)
    if plan.ctx < CHAT_FIRST_CTX:
        return refs, past
    least = refs // (8 if plan.ctx >= WIDE_CTX else 4)
    kept = max(least, min(refs, refs + past - chat_chars))
    return kept, refs + past - kept


def scale(limit: int, ctx: int) -> int:
    """Grow a limit tuned for the 4k window in step with a bigger one; never shrink it."""
    base = 4096
    return limit * max(ctx, base) // base


def plan(model: str, window: int | None = None) -> Budget:
    """The shares of the window this turn has, whatever its size; without one, of the automatic window."""
    ctx = context_size(model) if window is None else max(MIN_CTX, min(MAX_CTX, window))
    shares = _shares_for(ctx)
    return Budget(ctx, {p: int(ctx * shares[p]) for p in PARTS})


def _shares_for(ctx: int) -> dict[str, float]:
    if ctx >= 16384:
        return SHARES[16384]
    if ctx >= 8192:
        return SHARES[8192]
    return SHARES[4096]


def estimate(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN + 0.999)


def fit(text: str, max_chars: int) -> str:
    """Trim to max_chars, cutting at a line break when one is near the end."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    nl = cut.rfind("\n")
    return (cut[:nl] if nl > max_chars * 0.7 else cut).rstrip() + "\n…"


def usage(budget: Budget, used: dict[str, str]) -> dict[str, int]:
    """Token use per part for the UI indicator; 'reply' is the reserved space."""
    out = {p: estimate(used.get(p, "")) for p in PARTS if p != "reply"}
    out["reply"] = budget.tokens["reply"]
    out["ctx"] = budget.ctx
    out["total"] = sum(out[p] for p in PARTS)
    return out
