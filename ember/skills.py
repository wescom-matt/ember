"""Skills: short how-to sheets that Ember reads when a question calls for one.

A small model cannot hold every procedure in every prompt. Each skill is one text file: a title, the questions it is
for (`when:` lines, as patterns), and the steps. The ones in this folder come with Ember. More can be put in the
`skills` folder of Ember's data, and need no change to the program.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

LOG = logging.getLogger("ember.skills")
BUILT_IN = Path(__file__).parent / "skills"
MAX_FILES = 50
MAX_BYTES = 8_000
MAX_STEPS_CHARS = 2_600
MAX_PATTERN = 600
MAX_ASKED = 2_000


@dataclass(frozen=True)
class Skill:
    title: str
    when: tuple[re.Pattern[str], ...]
    steps: str


def read(path: Path) -> Skill | None:
    """One sheet, or None when it is not complete. A bad sheet never stops a chat."""
    try:
        head, _, steps = path.read_bytes()[:MAX_BYTES].decode("utf-8").partition("\n---\n")
        lines = [line.partition(":") for line in head.splitlines()]
        when = tuple(re.compile(text.strip(), re.IGNORECASE) for key, _, text in lines
                     if key.strip() == "when" and 0 < len(text.strip()) <= MAX_PATTERN)
    except (OSError, UnicodeDecodeError, re.error) as exc:
        LOG.warning("the skill %s was left out: %s", path.name, exc)
        return None
    title = next((text.strip() for key, _, text in lines if key.strip() == "title"), "")
    if not (title and when and steps.strip()):
        LOG.warning("the skill %s was left out: it needs a title, a when line and steps", path.name)
        return None
    return Skill(title, when, steps.strip()[:MAX_STEPS_CHARS])


def wanted(asked: str, data_dir: Path) -> Skill | None:
    """The skill a question calls for, or None. Ember's own come first."""
    text = asked[:MAX_ASKED]
    for folder in (BUILT_IN, data_dir / "skills"):
        for path in sorted(folder.glob("*.md"))[:MAX_FILES] if folder.is_dir() else ():
            skill = read(path)
            if skill and any(pattern.search(text) for pattern in skill.when):
                return skill
    return None


def named(file_name: str) -> Skill | None:
    """One of Ember's own sheets, for a chat that is already in the middle of that job."""
    return read(BUILT_IN / file_name)


def prompt(skill: Skill | None) -> str:
    return f"\n\nHow to do this job: {skill.title}\n{skill.steps}" if skill else ""
