"""The checked card for a fever, with a child's amounts by weight.

Tested on 2026-12-31, the 4B told a parent to give a 6 year old "one half tablet" without saying of what strength. Same
rules as homecards.py: each number has a quoted line in docs/card-sources.json, and the amounts come from childdoses.py.
"""

from __future__ import annotations

from ember import alarm, childdoses
from ember.fieldcare import Card

TITLE = "fever"
_DEGREES = r"(?:10[0-7]|3[89]|4[0-2])(?:\.\d)?"
_WHO = r"(?:he|she|they|baby|kid|child|son|daughter|wife|husband|mom|dad|body|forehead|i|im|i'm)"
ASKS = (r"\bfever(?:s|ish)?\b"
        rf"|\b{_WHO}(?:['\u2019]?s| is| are| am|['\u2019]re)? (?:just |really |still )?burning up\b"
        r"(?! (?:the|my|our|a|old|all)\b)"
        r"|\b(?:has|have|had|got|running|spiked|with) an? (?:high |very high )?temp(?:erature)?\b"
        r"(?! (?:sensor|probe|job|tag|worker|agency|fence|file))"
        rf"|\b(?:his|her|their|my|\w+['\u2019]s|babys|sons|daughters|kids) temp(?:erature)?\b.{{0,20}}\b{_DEGREES}\b")
OTHER = (r"\b(?:hay|cabin|yellow|dengue|typhoid|scarlet|valley|rheumatic|swine|milk|gold|spotted|spring"
         r"|disco)[ -]fever\b"
         r"|\bfever (?:dream|pitch|tree|blisters?)\b|\b(?:dogs?|cats?|horses?|cows?|cattle|calf|goats?|chickens?"
         r"|pigs?|puppy|kittens?|rabbits?|sheep|engine|motor|cpu|gpu|oven|nozzle|battery|router"
         r"|server|poem|song|movie|novel)\b"
         r"|\b(?:tick|wound|cut|stitches|surgery|pregnan\w*|gave birth|belly|stomach|abdom\w*|appendi\w*|bite|bitten"
         r"|heat ?stroke|sun|overdos\w*)\b")

CARDS: tuple[Card, ...] = (
    Card(TITLE, ASKS,
         ("**An emergency if they have a fever and:** cannot be woken easily, seem confused, cannot walk, have trouble "
          "breathing, blue lips, a very bad headache, a stiff neck, or a seizure. In a child also: crying that "
          "cannot be calmed, or will not move an arm or leg.",
          "**How they act tells more than the number.** A simple cold can cause 102 to 104°F. It is probably not "
          "serious if a child still plays, eats and drinks well, is alert and smiles at you.",
          "**Drink plenty:** water, soup, ice pops; breast milk or formula for a baby. Do not force food. Little or "
          "dark urine means they need a lot more.",
          "**Do not bundle them up, even with chills.** One layer of light clothing, and one light blanket for sleep. "
          "In a hot or stuffy room a fan may help.",
          "**Medicine if they are uncomfortable:** acetaminophen (Tylenol) every 4 to 6 hours, or ibuprofen every 6 "
          "to 8 hours. The goal is to lower the fever, not to end it. **No aspirin for a child. No ibuprofen at 6 "
          "months or younger.** At 3 months or younger, ask a medic before any medicine.",
          "**Then a lukewarm sponge bath may help.** Never a cold bath, ice or an alcohol rub: the shivering makes it "
          "worse.",
          "**Over 104°F (40°C), bring it down now:** a cool place, clothes off, fan them, and cloths soaked in "
          "cool water on the chest and forehead, changed often, until it is below 100.4°F (38°C).",
          "**A doctor or medic should see them, if there is one:** 3 months or younger with 100.4°F (38°C); 3 to "
          "12 months with 102.2°F (39°C); 2 years or younger for more than 24 to 48 hours; anyone older for more "
          "than 48 to 72 hours; 105°F (40.5°C) that does not come down; or a new rash, bruises, or pain "
          "passing urine."),
         "MedlinePlus and Where There Is No Doctor (2025)", unless=OTHER, kind="Health card",
         more=((r"\b(?:cough\w*|breath\w*|wheez\w*|pneumonia)\b",
                "**Count the breaths for one minute, not while a child cries.** Fast is more than 60 in a newborn, 50 "
                "from 2 months to 1 year, 40 from 1 to 5 years. A very sick child who breathes fast and shallow "
                "probably has pneumonia."),)),
)


def amounts(question: str) -> str:
    """For a child: the checked Tylenol amount, for the weight when it is given. For a grown-up: the book's."""
    said = alarm.flat(question)
    if not childdoses.about_child(said):
        return ("**Tylenol for an adult:** 2 tablets of 500 mg every 4 to 6 hours. No more than 8 tablets in 24 hours. "
                "_From Where There Is No Doctor (2025)._\n\n")
    return childdoses.for_fever(said)
