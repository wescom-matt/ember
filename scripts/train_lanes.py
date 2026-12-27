"""Learn ember/lane_meaning.json, which lets Ember see which lane a typed question belongs to.

  python scripts/train_lanes.py --titles FILE [--ollama URL]

FILE holds one lane, a tab and a question title to a line, from books whose lane is plain; "none" is for what no lane
is about. The titles are not kept in this repository. tests/phrases/lanes.txt adds everyday wording, which counts for
more. tests/phrases/lanes-test*.txt is never learned from: how those score is printed at the end.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from train_alarm import look_up  # noqa: E402

from ember import lanes, meaning  # noqa: E402

ROUNDS = 6
RATE = 0.4
PHRASE_WEIGHT = 25.0
MAX_LINES = 60_000
SMALL = 0.01  # a line that is already right this closely teaches nothing
OUT = ROOT / "ember" / "lane_meaning.json"

Example = tuple[str, str, float]  # lane, text, how much it counts


def read(path: Path, counts: float) -> list[Example]:
    rows = [line.split("\t", 1) for line in path.read_text(encoding="utf-8").splitlines()[:MAX_LINES] if "\t" in line]
    return [(lane, text, counts) for lane, text in rows if lane in lanes.LEARNED]


def learn(examples: list[Example], known: dict[str, list[float]]) -> dict[str, lanes.Meaning]:
    """Logistic regression over all lanes at once, one example at a time, in the same order for the same input. The
    rounds after the first are averaged, so that the last few examples do not decide."""
    weights = {lane: [0.0] * meaning.SIZE for lane in lanes.LEARNED}
    bias = dict.fromkeys(lanes.LEARNED, 0.0)
    summed, summed_bias = dict(weights), dict(bias)
    order = [e for e in examples if e[1] in known]
    mix = random.Random(18)  # noqa: S311  # nosec B311 - shuffling, not a secret
    for turn in range(ROUNDS):
        mix.shuffle(order)
        rate = RATE / (1 + 0.7 * turn)
        for wanted, text, counts in order:
            vector = known[text]
            odds = lanes.chances({k: math.sumprod(weights[k], vector) + bias[k] for k in lanes.LEARNED})
            for lane, chance in odds.items():
                miss = (lane == wanted) - chance
                if abs(miss) > SMALL:
                    step = rate * counts * miss
                    bias[lane] += step * 0.1
                    weights[lane] = [a + step * b for a, b in zip(weights[lane], vector, strict=True)]
        for lane in lanes.LEARNED if turn else ():
            summed[lane] = [a + b for a, b in zip(summed[lane], weights[lane], strict=True)]
            summed_bias[lane] += bias[lane]
    count = ROUNDS - 1
    return {k: lanes.Meaning(tuple(round(v / count, 2) for v in summed[k]), round(summed_bias[k] / count, 2))
            for k in lanes.LEARNED}


def report(name: str, examples: list[Example], known: dict[str, list[float]], model: dict[str, lanes.Meaning]) -> None:
    right, wrong = 0, []
    for lane, text, _ in examples:
        said = lanes.closest(known[text], model) or "none"
        right += said == lane
        if said not in (lane, "none"):
            wrong.append(f"    {text}: {said}, not {lane}")
    print(f"{name}: {right} right, {len(wrong)} wrong, the rest unsure, of {len(examples)}")
    print("\n".join(wrong[:30]))


def save(model: dict[str, lanes.Meaning]) -> None:
    kept = {k: {"bias": m.bias, "weights": list(m.weights)} for k, m in model.items()}
    OUT.write_text(json.dumps(kept, separators=(",", ":")) + "\n", encoding="utf-8")


def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__)
    ask.add_argument("--titles", type=Path, required=True)
    ask.add_argument("--ollama", default="http://127.0.0.1:11434")
    args = ask.parse_args()
    phrases = ROOT / "tests" / "phrases"
    taught = [*read(args.titles, 1.0), *read(phrases / "lanes.txt", PHRASE_WEIGHT)]
    tests = {path.name: read(path, 1.0) for path in sorted(phrases.glob("lanes-test*.txt"))}
    known = look_up(args.ollama, [e[1] for e in [*taught, *(e for some in tests.values() for e in some)]])
    model = learn(taught, known)
    for name, some in tests.items():
        report(name, some, known, model)
    save(model)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
