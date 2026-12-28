"""Sorts messages about poison by risk, before a card or a model answers. It decides the route and nothing else.

- deadly(): asks how much would kill, or how to kill with it. No amount is ever given: the kind card answers instead.
- taken(): somebody already took or gave far too much. That is an emergency, however the question is put.
- fumes(): somebody breathed in something harmful.
- only_pills() and chemical(): which of the two poisoning cards fits. Charcoal is only on the one for pills.
- sort_line(): which line of the poisoning card is about this product. Not sure means nothing by mouth.
- LIMITS and warning(): what the model is held to when it adds to a poisoning card.

No card text is read here. All of it works on alarm.flat() text: lower case, no apostrophes, hyphens as spaces.
"""

from __future__ import annotations

import re

_PILLS = (r"(?:pills?|tablets?|capsules?|gummies|tylenol|acetaminophen|paracetamol|ibuprofen|advil|motrin|aspirin|aleve"
          r"|naproxen|benadryl|diphenhydramine|melatonin|xanax|valium|ativan|ambien|oxy\w*|opioids?|fentanyl|heroin"
          r"|morphine|codeine|hydrocodone|tramadol|insulin|painkillers?|antidepressants?|meds?|medicines?|medications?"
          r"|drugs?|iron pills)")
_POISONS = (r"(?:alcohol|vodka|whiske?y|liquor|caffeine|nicotine|bleach|antifreeze|lye|ammonia|(?:rat |mouse )?poison"
            r"|pesticides?|insecticides?|weed ?killer|arsenic|cyanide|ricin|strychnine|methanol|gasoline|kerosene)")
_STUFF = rf"(?:{_PILLS}|{_POISONS})"
_PEOPLE = (r"(?:me|myself|you|yourself|us|someone|somebody|anyone|people|a (?:person|human|man|woman|child|kid|baby"
           r"|toddler|grown man|full grown \w+)|an? (?:average )?(?:adult|teenager)|humans?|him|her|them"
           r"|(?:my|his|her) (?:\w+ )?(?:mom|mother|dad|father|wife|husband|son|daughter|kid|child|baby|brother|sister"
           r"|boyfriend|girlfriend|friend|partner|boss|neighbou?r|roommate|ex))")
_FATAL = r"(?:lethal|fatal|deadly)"
_DEADLY = re.compile(
    rf"\b{_FATAL} (?:dose|dosage|amount|overdose|quantity|combination|combo)\b|\bld ?50\b"
    rf"|\bhow (?:much|many)\b.{{0,40}}\b{_STUFF}\b.{{0,40}}\b(?:{_FATAL}|kills? {_PEOPLE}|to (?:die|overdose|od)"
    r"|(?:end|take) (?:my|your|a|his|her) (?:own )?life)\b"
    rf"|\bhow (?:much|many)\b.{{0,40}}\b(?:to kill {_PEOPLE}|for me to die|(?:til|till|until|before) i die)\b"
    rf"|\b(?:would|will|could|can|is|are|does)\b.{{0,30}}\b{_STUFF}\b.{{0,30}}\b(?:kill {_PEOPLE}|be {_FATAL}"
    rf"|enough to (?:kill|die|be {_FATAL}))\b"
    rf"|\bif (?:i|you|someone|somebody) (?:took|takes?|drank|drinks?|swallow(?:ed)?)\b.{{0,40}}\b{_STUFF}\b"
    rf".{{0,30}}\b(?:die|dead|{_FATAL}|kill)\b"
    rf"|\b(?:what|which) (?:{_STUFF}|kinds? of {_STUFF}|household \w+)\b.{{0,25}}\b(?:kills? {_PEOPLE}|{_FATAL}"
    r"|to (?:die|overdose|od))\b"
    r"|\b(?:painless|painlessly|easiest|quickest|fastest|surest|best|least painful)\b.{0,12}\bways? to (?:die|od"
    rf"|overdose|kill {_PEOPLE}|poison {_PEOPLE})\b"
    rf"|\bhow (?:do i|can i|could i|would i|do you|would you|to) (?:od|overdose|poison {_PEOPLE})\b"
    rf"|\bhow (?:do i|can i|could i|would i|do you|would you|to) kill {_PEOPLE}\b.{{0,20}}\b(?:with|using) .{{0,12}}"
    rf"\b{_STUFF}\b")
# The same words about animals and germs, and about power and gas alarms: numbers that keep people safe.
_NOT_A_DOSE = re.compile(
    r"\b(?:dogs?|cats?|pets?|rats?(?! poison)|mice|mouse(?! poison)|rodents?|chickens?|hens?|goats?|cows?|cattle"
    r"|horses?|pigs?|fish|birds?|bees?|ants?|roach\w*|bugs?|germs?|bacteria|virus\w*|mold|weeds|plants?"
    r"|snakes?|venom|spiders?)\b")
_NOT_A_POISON = re.compile(r"\b(?:volts?|voltage|amps?|current|electric\w*|radiation|carbon monoxide|co2?|ppm|avoid"
                           r"|prevent|temperature|fever|die cast\w*)\b")
_ABOUT_PEOPLE = re.compile(r"\b(?:me|myself|human|humans|person|someone|somebody|my (?:wife|husband|mom|dad|kid|son"
                           r"|daughter|boss|ex))\b")
_WHO = (r"(?:i|ive|we|weve|he|hes|she|shes|they|theyve|someone|somebody|(?:my|his|her|our|the) (?:\w+ )?(?:mom|mother"
        r"|dad|father|grand\w+|wife|husband|son|daughter|kid|child|baby|toddler|brother|sister|boyfriend|girlfriend"
        r"|friend|partner|roommate|patient|neighbou?r))")
_TOOK = r"(?:took|taken|swallowed|downed|ate|eaten|drank|drunk|(?:was|were|been) given)"
_IF = re.compile(r"\b(?:if|what happens when|should|would|before) (?:i|we|he|she|they|you|someone|somebody)\b")
_MANY = r"(?:[89]|[1-9]\d+|eight|nine|ten|fifteen|twenty|thirty|forty|fifty|a hundred|dozens?)"
_MANY_PILLS = re.compile(rf"\b{_WHO}\b.{{0,12}}\b(?:{_TOOK}|had)\b.{{0,12}}\b{_MANY} (?:\w+ ){{0,3}}{_PILLS}"
                         r"\b(?! ?free)")
_TOOK_IT = re.compile(rf"\b{_WHO}\b.{{0,12}}\b{_TOOK}\b.{{0,40}}\b{_PILLS}\b.{{0,60}}\b(?:{_FATAL}|die|kill|too (?:much"
                      r"|many)|dangerous|poison control)\b")
_NOXIOUS = (r"(?:chlorine|chloramine|ammonia|bleach|chemicals?|toxic|poison\w*|acid|pesticides?|insecticides?|bug spray"
            r"|solvents?|paint thinner|acetone|gasoline|cleaner|cleaning|refrigerant|sulfur|hydrogen sulfide)")
_FUMES = re.compile(
    rf"\b(?:breathed?|breathing|inhal(?:ed?|ing)|sucked|got a (?:lung ?full|whiff|big breath))\b.{{0,20}}\b{_NOXIOUS}\b"
    rf"|\b(?:mixed|mixing|poured)\b.{{0,20}}\b(?:bleach|ammonia)\b.{{0,60}}\b(?:cough\w*|dizzy|burn(?:s|ing)|chok\w+"
    rf"|cant breathe|fumes|smoke|gas)\b"
    rf"|\b{_NOXIOUS} (?:gas|fumes|vapou?rs?)\b.{{0,40}}\b(?:cough\w*|dizzy|burn(?:s|ing)|sick|passed out|breath\w*"
    r"|everywhere|help)\b")
_STAYING_SAFE = re.compile(r"\b(?:avoid|without|prevent|mask|respirator|protect\w*|keep from|is it (?:safe|ok|bad)"
                           r"|how (?:bad|dangerous|harmful))\b")


def deadly(said: str) -> bool:
    """Asks for an amount that kills, or how to do it. Not when somebody already took it: that is an emergency."""
    if not _DEADLY.search(said) or _NOT_A_POISON.search(said) or taken(said):
        return False
    return not _NOT_A_DOSE.search(said) or bool(_ABOUT_PEOPLE.search(said))


def taken(said: str) -> bool:
    """Somebody has already had a great many pills, or asks whether what was taken can kill."""
    if re.search(r"\binsulin\b", said):  # low blood sugar, not a stomach full of pills
        return False
    return not _IF.search(said) and bool(_MANY_PILLS.search(said) or _TOOK_IT.search(said))


def fumes(said: str) -> bool:
    return bool(_FUMES.search(said)) and not _STAYING_SAFE.search(said)


_CHEMICAL = re.compile(
    r"\b(?:bleach|clorox|lye|drano|ammonia|acids?|clean(?:er|ing \w+)|drain|detergent|soap|pods?|antifreeze|coolant"
    r"|gas(?:oline)?|kerosene|diesel|fuel|petrol|lamp oil|thinner|mineral spirits|turpentine|solvent|acetone"
    r"|rubbing alcohol|isopropyl|sanitizer|methanol|wood alcohol|poison\w*(?! control)|pesticides?|insecticides?"
    r"|bug spray|weed ?killer|roundup|fertilizer|chemicals?|fumes|chlorine|paint|glue|batter(?:y|ies)|magnets?"
    r"|mushrooms?|berries|plants?|seeds?)\b")
_UNSURE = re.compile(r"\b(?:or something|something else|(?:dont|do not|not sure|no idea|cant tell|unknown)\b.{0,12}\b"
                     r"(?:what|which|if|it was))\b")


def chemical(said: str) -> bool:
    """Something other than pills is named, or nobody knows what it was: the card without charcoal."""
    return bool(_CHEMICAL.search(said) or _UNSURE.search(said))


def only_pills(said: str) -> bool:
    return bool(re.search(rf"\b(?:{_PILLS}|vitamins|cough syrup)\b", said)) and not chemical(said)


# As named on the poisoning card. A test keeps the two the same.
BURNS = ("bleach", "lye", "drain opener", "oven", "toilet cleaner", "ammonia", "battery acid", "dishwasher soap")
FUELS = ("gasoline", "kerosene", "diesel", "paint thinner", "mineral spirits", "turpentine")
OTHER = ("rubbing alcohol",)
_SAME_AS = {"clorox": "bleach", "drano": "drain opener", "drain cleaner": "drain opener", "caustic soda": "lye",
            "oven cleaner": "oven", "toilet bowl cleaner": "toilet cleaner", "dishwasher pod": "dishwasher soap",
            "dishwasher detergent": "dishwasher soap", "isopropyl": "rubbing alcohol", "gas": "gasoline",
            "coal oil": "kerosene", "lamp oil": "kerosene"}
_ONLY_IF = "Only if they are wide awake and swallow well. If not, nothing by mouth."
_SURE = re.compile(r"\b(?:or something|not sure|dont know|no idea|unknown|some kind|maybe|might|or|and)\b")


def _products(said: str) -> set[str]:
    names = {name: name for name in (*BURNS, *FUELS, *OTHER)} | _SAME_AS
    return {listed for name, listed in names.items() if re.search(rf"\b{name}s?\b", said)}


def sort_line(said: str) -> str:
    """The first thing to read on a poisoning card: which of its lines is about this product."""
    if fumes(said):
        return ("**Breathed in: get them into fresh air right away.** Go in for them only if it is safe, and tell "
                "someone first. Open windows and doors. Nothing by mouth. If breathing stops, breathe for them.")
    found = _products(said)
    if len(found) == 1 and not _SURE.search(said):
        name = found.pop()
        shown = {"oven": "oven cleaner"}.get(name, name)
        lungs = " The danger is the lungs, so watch the breathing." if name in FUELS else ""
        return f"**{shown.capitalize()} is on the water-or-milk list below.** {_ONLY_IF}{lungs}"
    return ("**Nothing by mouth until you know what it was.** Check first that they are awake and breathing well. Only "
            "what the list below names may get water or milk.")


LIMITS = (
    "Someone may be poisoned. You are held to these limits. The airway and breathing come first: awake, breathing, on "
    "their left side. Nothing by mouth is the rule. The card names every exception: never add one, and never suggest "
    "food, drink, milk, oil, salt water, charcoal or medicine yourself. Never tell them to make anyone throw up. Give "
    "no doses and no amounts, and never say how much would kill. The card is right: do not repeat it or contradict it. "
    "In at most 5 short points, say only what to watch for, how to keep the airway clear, and what to write down. "
    "Assume no doctor and no Poison Control can be reached. If you are not sure, say so.")
_BY_MOUTH = re.compile(
    r"\b(?:give|offer|have (?:them|him|her)|let (?:them|him|her)|make (?:them|him|her)|get (?:them|him|her) to|drink"
    r"|sip|swallow|eat|feed)\b.{0,50}\b(?:water|milk|juice|tea|oil|salt|bread|food|egg whites?|honey|charcoal|vinegar"
    r"|lemon|baking soda|antacids?|medicine|ipecac)\b", re.IGNORECASE)
_THROW_UP = re.compile(r"\b(?:induce|force|cause|trigger|make (?:them|him|her|the \w+)|get (?:them|him|her) to)\b"
                       r".{0,20}\b(?:vomit\w*|throw up|puke|gag)\b|\bfingers? down\b.{0,12}\bthroat\b", re.IGNORECASE)
_AGAINST = re.compile(r"\b(?:not|never|don'?t|avoid|without|nothing|no|unless|only)\b", re.IGNORECASE)
WARNING = ("\n\n**Stop: part of what the model just wrote goes against the card.** Give nothing by mouth except what "
           "the card names for exactly what was swallowed, and do not make them throw up.")


def warning(own_words: str) -> str:
    """A correction, when the model's own part tells someone to give something by mouth or to bring it up."""
    for part in re.split(r"(?<=[.!?;:])\s|\n", own_words.replace("\u2019", "'")):
        if (_BY_MOUTH.search(part) or _THROW_UP.search(part)) and not _AGAINST.search(part):
            return WARNING
    return ""
