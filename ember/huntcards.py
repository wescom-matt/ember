"""The checked card for hunting: which ammunition for which game, and where to aim.

Same rules as homecards.py: each number has a quoted line in docs/card-sources.json. After an edit, change the quote
too, run the tests, and run scripts/check_card_sources.py where the source PDFs are.
"""

from __future__ import annotations

import re
from dataclasses import replace

from ember.fieldcare import Card

_ANIMAL = (r"(?:deer|bucks?|does|elk|moose|caribou|antelope|pronghorn|bears?|hogs?|boars?|turkeys?|ducks?|goose|geese"
           r"|waterfowl|pheasants?|grouse|partridges?|quails?|doves?|squirrels?|rabbits?|hares?|coyotes?"
           r"|(?:big|small|wild|upland) game|game (?:animals?|birds?)|birds?|venison)")
_HUNT = rf"(?:{_ANIMAL}|hunt(?:ing|ers?)?)"
_AMMO = (r"(?:ammo|ammunition|calib(?:er|re)s?|cartridges?|bullets?|grains?|shot ?sizes?|size shot|bird ?shot"
         r"|buck ?shot|steel shot|lead shot|shot ?shells?|shotgun|slugs?|shells?|gauge|rifles?|guns?|chokes?"
         r"|(?<![\w.])\.?(?:22|223|243|270|308)\b|30-06|30-30|5\.56|7\.62)")
_HURT = (r"\b(?:was|got|been|is|accidentally) (?:shot|hit)\b"
         r"|\b(?:shot|hit) (?:him|her|me|my|someone|himself|herself|myself|a person)\b"
         r"|\bbleed|\bbroken (?:a |his |her |my )?(?:arm|leg|bone)"
         r"|\bwound(?:ed)? (?:in|on|to) (?:his|her|my)\b")
_NOT_HUNTING = (rf"{_HURT}|\b(?:video|board|card|computer) games?\b|\b(?:teddy|gummy) bears?\b|\bgun safe\b"
                r"|\bbear arms\b|\bcode|\bcooking? times?\b|\bnail gun|\bglue gun|\bwire\b|\begg ?shells?\b")

CARDS: tuple[Card, ...] = (
    Card("ammunition for game",
         rf"(?<!\w){_AMMO}.{{0,70}}\b{_HUNT}\b|\b{_HUNT}\b.{{0,70}}{_AMMO}"
         rf"|\bwhere (?:to|do i|should i|do you) (?:aim|shoot|hit)\b.{{0,30}}\b{_HUNT}\b",
         ("**Deer, rifle:** .243, .25-06, .270, 7mm-08, .280, .308, .30-06 or 7mm Magnum, with a 100 to 150 grain "
          "hunting bullet. With .243 or smaller, use a premium bullet and place it with extra care.",
          "**Elk, rifle:** .270, 7mm Magnum, .308, .30-06 or .300 Magnum. Move up to a 180 grain bullet where the "
          "caliber has one.",
          "**Too small for deer and elk:** any .22 rimfire. Washington's hunting guide sets .24 caliber as the least "
          "for big game, which also rules out .223.",
          "**Shotgun on big game:** deer and bear, 20 to 10 gauge with slugs or #1 or larger buckshot. Elk, 10 or 12 "
          "gauge with slugs. Best under 100 yards.",
          "**Small game, rifle:** .22 Long Rifle for squirrels and rabbits. It works on animals up to coyote size.",
          "**Shotgun on birds and small game** (a bigger number is a smaller pellet):\n"
          "   - turkey: lead #4 to #6, full choke\n"
          "   - geese: lead #2 to #4, steel T to #3\n"
          "   - ducks, high: lead #2 to #4, steel BB to #2\n"
          "   - ducks, low: lead #4 to #6, steel #1 to #4\n"
          "   - squirrel: lead #4 to #6, steel #2 to #4\n"
          "   - rabbit: lead #4 to #7½, steel #2 to #5\n"
          "   - pheasant: lead #4 to #7½, steel #2 to #6\n"
          "   - grouse: lead #5 to #8, steel #3 to #6\n"
          "   - quail and dove: lead #7½ to #9, steel #6",
          "**Match the shell to the gun.** Fire only the cartridge named on the barrel: a .308 fits into a .270 "
          "chamber and can wreck the rifle and hurt you. No steel shot in an old barrel made for lead. No loose shot "
          "through a rifled barrel.",
          "**Aim:** wait until the animal stands side-on and shoot for the lungs. Do not "
          "shoot at one facing straight away. Then give it about 30 minutes before you follow the blood trail."),
         "hunting guides by Washington and Rhode Island, a whitetail guide, and Wikipedia", unless=_NOT_HUNTING,
         kind="Hunting card", note="The law on calibers, shot and seasons differs by state."),
)

_DEER, _ELK, _SMALL, _SLUGS, _RIMFIRE, _PELLETS, _MATCH, _AIM = range(8)  # the steps above, in order
_BIG = {
    r"\b(?:deer|bucks?|venison)\b": {_DEER}, r"\b(?:elk|moose|caribou)\b": {_ELK},
    r"\b(?:bears?|hogs?|boars?|antelope|pronghorn|big game)\b": {_DEER, _ELK},
}
_LINES = {  # the line of the pellet list, by the animal that was named
    r"\bturkeys?\b": "turkey", r"\b(?:geese|goose)\b": "geese", r"\bducks?\b": "ducks", r"\bsquirrels?\b": "squirrel",
    r"\b(?:rabbits?|hares?)\b": "rabbit", r"\bpheasants?\b": "pheasant", r"\b(?:grouse|partridges?)\b": "grouse",
    r"\b(?:quails?|doves?)\b": "quail",
}


def only_for(card: Card, question: str) -> Card:
    """The card with just the steps for the game that was named. All of it when none was."""
    text = question.casefold()
    big = [steps for asks, steps in _BIG.items() if re.search(asks, text)]
    lines = [name for asks, name in _LINES.items() if re.search(asks, text)]
    if not big and not lines:
        return card
    keep = {_MATCH}.union(*big)
    if big:
        keep |= {_SMALL, _SLUGS, _AIM}
    if lines:
        keep.add(_PELLETS)
    if {"squirrel", "rabbit"} & set(lines):
        keep.add(_RIMFIRE)
    steps = [step for n, step in enumerate(card.steps) if n in keep]
    if lines:
        head, *rows = card.steps[_PELLETS].split("\n")
        wanted = [row for row in rows if any(row.strip(" -").startswith(name) for name in lines)]
        steps[steps.index(card.steps[_PELLETS])] = "\n".join((head, *wanted))
    return replace(card, steps=tuple(steps))
