"""Learn ember/alarm_words.json, which lets Ember notice an emergency in words no rule foresaw.

  python scripts/train_alarm.py --titles FILE [--ollama URL] [--held-back]

tests/phrases/*.txt holds the examples: urgent*.txt must bring up the emergency button, despair*.txt the card for
someone who may be thinking about suicide, and calm*.txt neither. --titles adds everyday questions, one to a line, that
are not kept in this repository. Ollama must have the search's embedder. --held-back keeps every fourth example out of
the learning, reports how those score, and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ember import alarm, meaning  # noqa: E402

ROUNDS = 12
RATE = 0.3
SHRINK = 2e-6
MEANING_ROUNDS = 15
MEANING_RATE = 2.0
MEANING_SHRINK = 1e-5
# A missed emergency costs more than a false alarm, and everyday talk about family is closer to one than any title is.
URGENT_WEIGHT, CHAT_WEIGHT, TITLE_WEIGHT = 6.0, 8.0, 1.0
KEEP_ABOVE = 0.15
MAX_LINES = 60_000
MAX_TITLES_FOR_MEANING = 5_000
BATCH = 64
BATCH_WAIT_SEC = 120
OUT = ROOT / "ember" / "alarm_words.json"

Group = tuple[list[str], int, float]  # lines, whether they should set it off, how much each counts


def read(pattern: str) -> list[str]:
    lines: list[str] = []
    for path in sorted((ROOT / "tests" / "phrases").glob(pattern)):
        lines += [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return lines[:MAX_LINES]


def _miss(total: float, wanted: int) -> float:
    return wanted - 1 / (1 + math.exp(-max(-30.0, min(30.0, total))))


def learn_words(groups: list[Group]) -> alarm.Words:
    """Logistic regression, one example at a time, always in the same order for the same input."""
    weights: dict[str, float] = {}
    bias = 0.0
    order = [(alarm.features(line), wanted, counts) for lines, wanted, counts in groups for line in lines]
    mix = random.Random(18)  # noqa: S311  # nosec B311 - shuffling, not a secret
    for turn in range(ROUNDS):
        mix.shuffle(order)
        rate = RATE / (1 + turn)
        for words, wanted, counts in order:
            size = 1 / math.sqrt(len(words) or 1)
            step = rate * counts * _miss(bias + size * sum(weights.get(w, 0.0) for w in words), wanted)
            bias += step * 0.1
            for w in words:
                weights[w] = weights.get(w, 0.0) * (1 - SHRINK) + step * size
    return alarm.Words({w: round(v, 2) for w, v in sorted(weights.items()) if abs(v) >= KEEP_ABOVE}, round(bias, 3))


def learn_meaning(groups: list[Group], known: dict[str, list[float]]) -> alarm.Meaning:
    """The same for the numbers of a whole message."""
    weights, bias = [0.0] * meaning.SIZE, 0.0
    order = [(known[line], wanted, counts) for lines, wanted, counts in groups for line in lines if line in known]
    mix = random.Random(18)  # noqa: S311  # nosec B311 - shuffling, not a secret
    for turn in range(MEANING_ROUNDS):
        mix.shuffle(order)
        rate = MEANING_RATE / (1 + turn)
        for vector, wanted, counts in order:
            step = rate * counts * _miss(sum(a * b for a, b in zip(weights, vector, strict=True)) + bias, wanted)
            bias += step * 0.1
            keep = 1 - rate * MEANING_SHRINK
            weights = [a * keep + step * b for a, b in zip(weights, vector, strict=True)]
    return alarm.Meaning(tuple(round(v, 3) for v in weights), round(bias, 3))


def look_up(ollama_url: str, lines: list[str]) -> dict[str, list[float]]:
    known: dict[str, list[float]] = {}
    for at in range(0, len(lines), BATCH):
        some = lines[at:at + BATCH]
        known.update(zip(some, meaning.vectors(ollama_url, some, BATCH_WAIT_SEC), strict=True))
    return known


def report(name: str, lines: list[str], wanted: bool, model: tuple[alarm.Words, alarm.Meaning, alarm.Meaning],
           known: dict[str, list[float]]) -> None:
    """How the two learned nets do by themselves. The rules catch more, and tests/test_home.py checks them together."""
    lines = [line for line in lines if line in known]
    wrong = [line for line in lines if wanted is not (
        alarm.words_score(line, model[0]) + alarm.meaning_score(known[line], model[1]) > alarm.WORDS_AND_MEANING)]
    print(f"{name}: {len(wrong)} wrong of {len(lines)} ({100 * len(wrong) / max(1, len(lines)):.1f}%)")
    for line in wrong[:25]:
        print("   ", line)


def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__)
    ask.add_argument("--titles", type=Path)
    ask.add_argument("--ollama", default="http://127.0.0.1:11434")
    ask.add_argument("--held-back", action="store_true")
    args = ask.parse_args()
    titles = args.titles.read_text(encoding="utf-8").splitlines()[:MAX_LINES] if args.titles else []
    urgent, chat, despair = read("urgent*.txt"), read("calm*.txt"), read("despair*.txt")
    known = look_up(args.ollama, [*urgent, *chat, *despair, *titles[:MAX_TITLES_FOR_MEANING]])

    def taught(lines: list[str]) -> list[str]:
        return [line for i, line in enumerate(lines) if not args.held_back or i % 4 != 3]

    calm: list[Group] = [(taught(chat), 0, CHAT_WEIGHT), (taught(titles), 0, TITLE_WEIGHT)]
    calm_meaning: list[Group] = [(taught(chat), 0, 2.0), (taught(titles), 0, 1.0)]
    hurt = [line for line in urgent if not alarm.crisis(line)]
    sad = [*despair, *(line for line in urgent if alarm.crisis(line))]
    model = (learn_words([(taught(urgent), 1, URGENT_WEIGHT), *calm]),
             learn_meaning([(taught(urgent), 1, 3.0), *calm_meaning], known),
             learn_meaning([(taught(sad), 1, 6.0), (taught(hurt), 0, 1.0), *calm_meaning], known))
    if args.held_back:
        report("urgent, held back", urgent[3::4], True, model, known)
        report("everyday talk, held back", chat[3::4], False, model, known)
        report("question titles, held back", titles[3::4], False, model, known)
        return 0
    save = {"bias": model[0].bias, "words": model[0].weights}
    save |= {name: {"bias": part.bias, "weights": list(part.weights)}
             for name, part in (("urgent", model[1]), ("despair", model[2]))}
    OUT.write_text(json.dumps(save, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(model[0].weights)} words written to {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
