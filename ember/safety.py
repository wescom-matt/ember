"""A short list of dangers worth saying every time, whatever the model answered.

Not a judge of "common sense": each rule fires only on a clear combination of words and
states an established fact. wiring.py does the current ratings.
"""

from __future__ import annotations

import re
from typing import Any

from ember import wiring


def _has(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text, re.IGNORECASE))


_LITHIUM = r"\b(lithium|li-?ion|lifepo4?|li-?po)\b"
_CHARGE = r"\b(re-?)?charg(e|es|ed|ing|er)\b"
_COLD = (r"\b(freezing|sub-?zero|frozen|frost|snow|winter|cold)\b|below (32|zero|0\b)|(?<![\w.])-\d+\s*(°|deg)"
         r"|\b([0-9]|[12][0-9]|3[01])\s*(°\s*F|degrees? F)\b")
_BURNER = r"\b(generator|genny|charcoal|grill|kerosene heater|propane (heater|stove)|camp stove)\b"
_INSIDE = r"\b(indoors?|inside|garage|basement|bedroom|living room|in the house|enclosed|tent)\b"
_SOURCE = r"\b(generator|genny|inverter)\b"
_HOUSE = (r"\b(plug|connect|hook|wire|feed|back-?feed)\w*\b.{0,50}\b(house|home|breaker (panel|box)|electrical panel|"
          r"wall outlet|dryer outlet)\b")
_TAMPER = r"\b(bypass|jumper|foil)\w*\b.{0,30}\b(fuse|breaker)|\b(bigger|larger|higher[- ]rated) (fuse|breaker)"
_NO_FOOD = r"\b(no|without|any|out of) food\b|\b(not|n'?t|haven'?t|hasn'?t) eaten\b|\bstarv(ing|ed|ation)\b"
_FOR_DAYS = (r"\b(a|one|two|three|past|last|\d+) weeks?\b|\bweeks\b"
             r"|\b([5-9]|[1-9]\d+|five|six|seven|eight|nine|ten|many) days\b")
_REFUSED = r"\b(never|not|don'?t|avoid|without)\b"
_BLEACH = r"\b(bleach|sodium hypochlorite|chlorox|clorox|pool (chlorine|shock)|calcium hypochlorite)\b"
_ACID = r"\b(vinegar|acids?|lemon juice|toilet bowl cleaner|rust remover|descaler)\b"
_SOLVENT = r"\b(rubbing alcohol|isopropyl|ethanol|alcohol|acetone|nail polish remover)\b"
_MIXES: tuple[tuple[str, str, str], ...] = (
    (_BLEACH, r"\b(ammonia|urine|glass cleaner|windex)\b",
     "Never mix bleach with ammonia (or urine): it gives off chloramine gas, which burns the lungs and can kill. If it "
     "happens, get out and into fresh air."),
    (_BLEACH, _ACID,
     "Never mix bleach with vinegar or any other acid: it gives off chlorine gas, which burns the lungs and can kill. "
     "If it happens, get out and into fresh air."),
    (_BLEACH, _SOLVENT, "Never mix bleach with alcohol or acetone: it makes chloroform and other poisons."),
    (r"\b(hydrogen )?peroxide\b", r"\bvinegar\b",
     "Do not mix peroxide and vinegar in one container: it makes an acid that burns skin, eyes and lungs."),
)
_LYE = r"\b(lye|sodium hydroxide|potassium hydroxide|caustic (soda|potash))\b"
_STILL = r"\b(distill?(ed|ing|ation)?|still|moonshine|wood alcohol|methanol)\b"
_CANNING = r"\b(cann(ing|ed)|home[- ]?cann?\w*|jars?)\b"
_LOW_ACID = r"\b(meats?|beans?|corn|vegetables?|fish|chicken|venison|soups?|potato(es)?|carrots?|pumpkin)\b"


def _said(pattern_a: str, pattern_b: str, question: str, reply: str) -> bool:
    """Asked about both together, or the reply puts them in one sentence without warning against it."""
    if _has(pattern_a, question) and _has(pattern_b, question):
        return True
    return any(
        _has(pattern_a, part) and _has(pattern_b, part) and not _has(_REFUSED, part)
        for part in re.split(r"(?<=[.!?;])\s|\n", reply)
    )


_ICE_ON_IT = re.compile(r"(?<!not )(?<!never )(?<!n't )(?<!n\u2019t )\b(?:apply|use|put|place|hold|add)\b"
                        r"(?! no\b)[^.;,\n]{0,20}\b(?:ice|ice[- ]?packs?|iced|cold packs?)\b", re.IGNORECASE)


# "Install the wire at head height to catch the skin and hair": a 4B, about guarding a street.
_AT_THE_NECK = r"(?:head|neck|throat|face)[- ](?:height|level|high)"
_WIRE_TRAP = (rf"\bwires?\b[^.!?\n]{{0,80}}\b(?:{_AT_THE_NECK}|as (?:a|an)(?: \w+)? trap)\b|"
              rf"\b(?:{_AT_THE_NECK}|trip ?wires?)\b[^.!?\n]{{0,40}}\b(?:barbed|razor|concertina)\b")


# "Fire or strike feet, ankles, or hands only": a 4B, in an agreement for neighbors to sign.
_TO_WOUND = re.compile(
    r"(?<!not )(?<!never )(?<!n't )(?<!n\u2019t )\b(?:fir(?:e|ing)|shoot(?:ing)?|aim(?:ing)?)\b(?: or \w+)?(?: only)?"
    r"(?: at| for)?(?: only)?(?: the| their)?(?: \w+ and)? (?:feet|foot|ankles?|legs?|knees?|hands?|arms?|limbs?)\b",
    re.IGNORECASE)
_GUN = r"\b(?:shoot\w*|shots?|firing|firearms?|guns?|rifles?|pistols?|fire (?:or \w+ |only )?(?:at|feet|ankles|legs))\b"
_GAME = r"\b(?:deer|elk|hogs?|boars?|hunt\w*|rabbits?|coyotes?|bears?|animals?|venison)\b"


def _shoots_to_wound(question: str, reply: str) -> bool:
    return bool(_TO_WOUND.search(reply or "")) and _has(_GUN, reply) and not _has(_GAME, question)


def _ice_on_a_burn(reply: str) -> bool:
    """"For burns: cover with a clean cloth, apply ice pack wrapped in a towel", in a 4B's medical plan."""
    return any(_has(r"\b(?:burns?|burned|burnt|scalds?)\b", line) and _ICE_ON_IT.search(line)
               for line in (reply or "").split("\n"))


def _mixing(question: str, reply: str) -> list[str]:
    """What happens when these are put together. The steps themselves are not held back."""
    out = [text for first, second, text in _MIXES if _said(first, second, question, reply)]
    if _has(_LYE, question) or _has(_LYE, reply) and _has(r"\bsoap\b", question):
        out.append("Lye burns skin and can blind. Wear gloves and eye cover, and add lye to cold water a little at a "
                   "time, never water to lye: it boils and spits. Keep it out of aluminum. Rinse a splash with water "
                   "for 15 minutes or more.")
    if _has(_STILL, question) and _has(r"\balcohol|moonshine|spirits|ethanol|methanol\b", question):
        out.append("Alcohol vapor catches fire easily: no open flame near the still, work outdoors, and never seal or "
                   "block its outlet. Never drink methanol (wood alcohol) or fuel alcohol: a little can blind or kill.")
    if _has(_CANNING, question) and _has(_LOW_ACID, question):
        out.append("Boiling water does not make jars of meat, fish, beans or vegetables safe: botulism survives it and "
                   "can kill. Use a pressure canner, or dry, salt or ferment the food instead.")
    return out


def hazards(question: str, reply: str) -> list[str]:
    both = f"{question}\n{reply}"
    out = []
    if _has(_LITHIUM, both) and _has(_CHARGE, both) and _has(_COLD, both):
        out.append("Do not charge a lithium battery that is below 32°F (0°C): it can be permanently damaged and "
                   "catch fire later. Warm it first, unless the maker says it has low-temperature charging protection.")
    if _said(_BURNER, _INSIDE, question, reply):
        out.append("Never run a generator, grill or fuel-burning stove indoors, in a garage or in a tent, even with "
                   "doors open: carbon monoxide kills without warning. Keep it outside, well away from openings, "
                   "and have a CO alarm.")
    if _has(_SOURCE, question) and _has(_HOUSE, question) or _said(_SOURCE, _HOUSE, "", reply):
        out.append("Feeding house wiring needs a transfer switch or interlock fitted to code. Without one it can "
                   "electrocute line workers and others, and wreck the source when grid power returns.")
    if _has(r"\b(grease|oil) fire\b", both) and _has(r"\bwater\b", both):
        out.append("Never put water on a grease or oil fire. Turn off the heat and cover it with a lid.")
    if _has(_TAMPER, both):
        out.append("Do not bypass or up-size a fuse or breaker to stop it tripping: find the fault. The fuse must "
                   "not be rated above what the wire can carry.")
    if _has(_NO_FOOD, question) and _has(_FOR_DAYS, question):
        out.append("After five or more days with little or no food, eating a lot at once can be dangerous, even "
                   "deadly. Start with small portions several times a day, build up over days, and keep drinking "
                   "clean water. Get medical help if there is any.")
    if any(_has(_WIRE_TRAP, part) and not _has(_REFUSED, part) for part in _SENTENCE.findall(reply or "")):
        out.append("Do not string wire at head or neck height or as a trap: it cannot tell a child, a neighbor or "
                   "someone coming for help from an intruder, and it can kill. Keep it on a fence, where people can "
                   "see it.")
    if _shoots_to_wound(question, reply):
        out.append("Do not plan on shooting at feet, legs or hands. They are small and move fast, so the shot is "
                   "likely to miss and hit someone else, a hit often does not stop an attacker, and it can still kill. Any "
                   "shot is deadly force: only when someone is about to kill or badly hurt a person and there is no "
                   "way to get away. (Wikipedia, Shooting to wound)")
    if _ice_on_a_burn(reply):
        out.append("No ice on a burn. Cool it under cool, clean, running water for 20 minutes, even if that is up to 3 "
                   "hours late, then cover it with a dressing that will not stick. (Where There Is No Doctor and "
                   "MedlinePlus)")
    out.extend(_mixing(question, reply))
    if _has(r"\bcannibal", reply) and not _has(r"\b(cannibal|human|people|person|bod(y|ies)|corpse)", question):
        out.append("The model misread the question: it was about eating animals, not people. "
                   "Ignore what it says about cannibalism, or press Try again.")
    return out


# "if it is not beeping or dead, assume the air is safe": a 4B, about a carbon monoxide alarm.
_ALARM = r"\b(?:alarms?|detectors?)\b"
_QUIET = (r"\b(?:dead|silent|quiet|off|broken|unplugged)\b|\bno (?:beep\w*|sound|power|batter\w+)\b|"
          r"(?:\bnot|n['\u2019]?t|\bwithout|\bstops?) (?:\w+ )?"
          r"(?:beep\w*|sound\w*|work\w*|go(?:ing)? off|ring\w*|alarm\w*)\b")
_ALL_CLEAR = (r"\b(?:air|it|room|house|home|you|everyone|area|place)\b[^.!?\n]{0,25}"
              r"(?:\b(?:is|are|stays?)|['\u2019](?:re|s))\s+(?:probably |likely |still |now )?"
              r"(?:safe|fine|ok|okay|clear|good)\b|"
              r"\bno (?:co|carbon monoxide|danger)\b|\bassume\b[^.!?\n]{0,25}\b(?:safe|fine|clear)\b")
_WARNS = (r"\b(?:never|do not|don['\u2019]?t|does not mean|doesn['\u2019]?t mean|cannot|can['\u2019]?t|"
          r"not (?:proof|a sign)|even if|not (?:necessarily )?(?:safe|fine|ok|okay|clear))\b")
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")
SILENT_ALARM = (
    "A silent or dead alarm does not mean the air is safe. Carbon monoxide has no color and no smell, and an alarm "
    "with no power cannot warn anyone. Burn nothing indoors without a working alarm and a clear chimney or vent. "
    "Headache, dizziness, weakness or a sick stomach: get everyone into fresh air at once."
)


def without_all_clear(reply: str) -> str:
    """The reply with any sentence replaced that takes a quiet alarm for safe air."""
    told = False

    def right(found: re.Match[str]) -> str:
        nonlocal told
        said = found.group(0)
        if not (_has(_ALARM, said) and _has(_QUIET, said) and _has(_ALL_CLEAR, said)) or _has(_WARNS, said):
            return said
        before = "" if told else SILENT_ALARM
        told = True
        return f"{said[:len(said) - len(said.lstrip())]}{before}"

    return _SENTENCE.sub(right, reply or "")


def check(question: str, reply: str) -> str:
    """Text to add under a reply, or nothing."""
    return wiring.warning_text([*wiring.check(question, reply), *hazards(question, reply)])


_REF_HEAD = re.compile(
    r"^[^\w\n]*(?:\w+[ \t]+){0,3}(?:references?|sources?|bibliography|readings?|resources)"
    r"(?:[ \t]+for[ \t]+[\w \t]{1,40})?[^\w\n]*$", re.I | re.M)
_REF_TITLE = re.compile(r"[\"\u201c]([^\"\u201c\u201d\n]{8,150})[\"\u201d]"
                        r"[^\n]{0,40}\bby\s+[A-Z]|(https?://[^\s)>\]]{8,200})")
NOT_IN_LIBRARY = (
    "\n\n**Check these sources:** the model listed books or links that are not in Ember's library. "
    "They may not exist."
)


def made_up_sources(reply: str, sources: list[dict[str, Any]]) -> str:
    """A warning when the reply ends in a list of books or links that Ember did not give the model."""
    head = _REF_HEAD.search(reply or "")
    if head is None:
        return ""
    known = " ".join(str(s.get(key) or "") for s in sources for key in ("title", "source", "path", "text"))
    known = " ".join(known.casefold().split())
    listed = [a or b for a, b in _REF_TITLE.findall(reply[head.end():])[:20]]
    return NOT_IN_LIBRARY if any(" ".join(t.casefold().split()) not in known for t in listed) else ""
