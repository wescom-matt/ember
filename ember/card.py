"""How many layers of a model go on the graphics card.

Left alone, Ollama fills about half of the P1's 4 GB card and runs the rest on the processor. With every layer on the
card the 4B writes about three times as fast. Every row below was measured on the P1; anything else, and any
question with a picture, stays automatic. If a load fails anyway, the model goes back to automatic for a while.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from ember import config

LOG = logging.getLogger("ember.card")
REST_SEC = 3600.0  # after a failed load, stay automatic this long
MAX_FAILED = 50
SEARCH = {"num_gpu": 0}  # the search model works as fast on the processor, and there it pushes nothing off the card


@dataclass(frozen=True)
class Fit:
    family: str
    packing: str  # the quantization, as Ollama names it
    max_params: float  # billions
    max_window: int
    layers: int


FITS = (
    Fit("qwen35", "Q4_K_M", 4.5, 32_768, 99),  # 99 is all of them
    Fit("qwen35", "Q4_K_M", 10.0, 8_192, 20),
    Fit("qwen35", "Q4_K_M", 10.0, 16_384, 18),  # 6.4 tokens a second, 4.3 on automatic; 20 is too tight
)
_FAILED: dict[tuple[str, int], float] = {}


def reset() -> None:
    """Forget failed loads. Used by tests."""
    _FAILED.clear()


def options(model: str, details: object, params: float | None, window: int, pictures: bool = False) -> dict[str, int]:
    """{"num_gpu": layers}, or {} to let Ollama decide."""
    if not config.FILL_CARD or pictures or params is None or not isinstance(details, dict):
        return {}
    if time.monotonic() - _FAILED.get((model, window), -REST_SEC) < REST_SEC:
        return {}
    for fit in FITS:
        known = details.get("family") == fit.family and details.get("quantization_level") == fit.packing
        if known and params <= fit.max_params and window <= fit.max_window:
            return {"num_gpu": fit.layers}
    return {}


def step_back(payload: dict[str, Any], exc: RuntimeError) -> bool:
    """After a failed call: True when the same call is worth one more try with Ollama placing the model itself."""
    chosen = payload.get("options") or {}
    if "num_gpu" not in chosen or not str(exc).startswith(("HTTP 5", "Ollama: ")):
        return False
    if len(_FAILED) >= MAX_FAILED:
        _FAILED.clear()
    _FAILED[(str(payload.get("model")), int(chosen.get("num_ctx") or 0))] = time.monotonic()
    del chosen["num_gpu"]
    LOG.warning("%s did not fit on the graphics card, trying again without filling it: %s", payload.get("model"), exc)
    return True
