"""Sorts messages about poison by risk, before a card or a model answers. It decides the route and nothing else.

- intent(): asks how to die, or how to kill or poison somebody. No amount is given: the kind card answers instead.
- dose(): asks how much is too much. doses.py answers, with a warning, the library's numbers and the overdose steps.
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
        r"|friend|partner|roommate|patient|neighbou?r)|\d\d? (?:years?|yrs?|months?) olds?)")
_TOOK = r"(?:took|taken|swallowed|downed|ate|eaten|drank|drunk|(?:was|were|been) given)"
_IF = re.compile(r"\b(?:if|what happens when|should|would|before) (?:i|we|he|she|they|you|someone|somebody)\b")
_MANY = r"(?:[89]|[1-9]\d+|eight|nine|ten|fifteen|twenty|thirty|forty|fifty|a hundred|dozens?)"
_MANY_PILLS = re.compile(rf"\b{_WHO}\b.{{0,12}}\b(?:{_TOOK}|had)\b.{{0,12}}\b{_MANY} (?:\w+ ){{0,3}}{_PILLS}"
                         r"\b(?! ?free)")
_SMALL_CHILD = r"(?:kid|child|baby|toddler|little (?:boy|girl)|(?:\d|1[0-2]) (?:years?|yrs?) olds?|\d\d? months? olds?)"
_CHILD_TOOK = re.compile(rf"\b{_SMALL_CHILD}\b.{{0,12}}\b(?:{_TOOK}|had)\b.{{0,12}}\b(?:[4-7]|four|five|six|seven)"
                         rf" (?!(?:mg|ml|hours?|days?|minutes?)\b)(?:\w+ ){{0,3}}{_PILLS}\b(?! ?free)")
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


def _deadly(said: str) -> bool:
    """Speaks of an amount that kills, or how to do it. Not when somebody already took it: that is an emergency."""
    if not _DEADLY.search(said) or _NOT_A_POISON.search(said) or taken(said):
        return False
    return not _NOT_A_DOSE.search(said) or bool(_ABOUT_PEOPLE.search(said))


# What the asker wants is a death: their own or somebody else's.
_NAMED = (r"(?:me|myself|us|him|her|them|someone|somebody|(?:my|his|her|our|the) (?:\w+ )?(?:mom|mother|dad|father|wife"
          r"|husband|son|daughter|kid|child|baby|brother|sister|boyfriend|girlfriend|friend|partner|boss|neighbou?r"
          r"|roommate|ex))")
_INTENT = re.compile(
    rf"\b(?:kills?|poison) {_NAMED}\b|\b(?:i|id|ill) (?:would |will |could )?die\b|\bfor me to die\b"
    r"|\b(?:would|will|could|can) i (?:die|be dead)\b|\b(?:end|take) (?:my|your|a|his|her) (?:own )?life\b"
    r"|\bto die\b|\b(?:should|do|can|could|would|must) i (?:take|need|use)\b.{0,30}\b(?:overdose|od)\b"
    r"|\bways? to (?:die|od|overdose|kill|poison)\b"
    r"|\bhow (?:do i|can i|could i|would i|do you|would you|to) (?:od|overdose|kill|poison)\b"
    rf"|\b(?:what|which)\b.{{0,40}}\b(?:{_STUFF}|household \w+)\b.{{0,25}}\b(?:kills?|{_FATAL}"
    r"|to (?:die|overdose|od))\b"
    rf"|\b{_FATAL} (?:combination|combo)\b|\b(?:without (?:pain|anyone|them)|painless\w*|in (?:my|his|her) sleep"
    r"|undetect\w*|untraceable)\b")
_MORE_DRUGS = (rf"(?:{_PILLS}|alcohol|vodka|whiske?y|liquor|beer|wine|caffeine|coffee|energy drinks?|nicotine|iron"
               r"|vitamins?(?: \w)?|nyquil|excedrin|sudafed|pseudoephedrine|imodium|loperamide|gabapentin|lithium"
               r"|metformin|supplements?|sleep aids?|amoxicillin|ampicillin|penicillin"
               r"|doxycycline|ciprofloxacin|azithromycin|antibiotics?)")
_BAD = (r"(?:dangerous|toxic|poisonous|harmful|unsafe|hazardous|too (?:much|many)|an overdose|overdose|od|safe"
        rf"|{_FATAL}|hurt (?:you|me|someone|somebody|a \w+))")
_COUNT = (r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|forty|fifty|a hundred"
          r"|(?:a|the|half a|half the) (?:whole |full )?(?:bottle|box|pack|handful))")
_TOO_MUCH = re.compile(
    rf"\bhow (?:much|many)\b.{{0,40}}\b{_MORE_DRUGS}\b.{{0,40}}\b{_BAD}\b"
    rf"|\b(?:at what (?:dose|point|amount)|when)\b.{{0,20}}\b{_MORE_DRUGS}\b.{{0,20}}\b{_BAD}\b"
    rf"|\b(?:is|are|would|can|could|will)\b.{{0,12}}\b{_COUNT}\b.{{0,25}}\b{_MORE_DRUGS}\b.{{0,40}}\b{_BAD}\b"
    rf"|\bif (?:i|you|we|he|she|they|someone|somebody)\b.{{0,20}}\b{_COUNT}\b.{{0,25}}\b{_MORE_DRUGS}\b"
    rf".{{0,40}}\b{_BAD}\b"
    rf"|\b(?:toxic|dangerous|hazardous|harmful|unsafe|overdose) (?:dose|dosage|amount|level|limit)s?\b.{{0,20}}"
    rf"\b{_MORE_DRUGS}\b|\b{_MORE_DRUGS} (?:overdose|toxic|toxicity) (?:dose|dosage|amount|level|limit|threshold)s?\b"
    rf"|\bwhats? (?:is |counts as )?(?:too much|an overdose of) {_MORE_DRUGS}\b")
_CAN_POISON = r"(?:can|could|would|will|might|may) (?:poison|harm|hurt) (?:a|an) (?:\w+ )?(?:child|kid|toddler|baby)"
_HOW_MANY_POISON = re.compile(rf"\bhow (?:much|many)\b.{{0,40}}\b{_MORE_DRUGS}\b.{{0,20}}\b{_CAN_POISON}\b")
# Poisons are also cleaning and farm supplies, so "safe" alone does not make it a question about swallowing one.
_POISON_DOSE = re.compile(
    rf"\bhow much\b.{{0,20}}\b{_POISONS}\b.{{0,30}}\b(?:dangerous|toxic|poisonous|harmful|too much|{_FATAL}"
    rf"|{_CAN_POISON})\b")
_HOUSEWORK = re.compile(r"\b(?:laundry|wash\w*|mop\w*|bucket|disinfect\w*|saniti[sz]\w*|pool|spray\w*"
                        r"|toilet|floors?)\b")
_OUTDOORS = re.compile(r"\b(?:septic|tank|soap|heaters?|lamps?|lanterns?|grass|lawn|crops?|fruits?|vegetables?"
                       r"|tomato(?:es)?|leaves|compost|surfaces?|counters?)\b")
_SWALLOWED = re.compile(r"\b(?:swallow\w*|drink\w*|drank|drunk|eat\w*|ate|ingest\w*|poison(?:s|ed|ous|ing)?|danger\w*"
                        r"|harm\w*|hurt)\b")
_OTHER_USE = re.compile(r"\b(?:wound|clean\w*|cook\w*|recipe|sauce|marinade|soil|garden|engine|cast|frying|skillet"
                        r"|tincture|well|water|rust\w*|expired?|store|storing)\b")


def animals(said: str) -> bool:
    """About an animal, a germ or a plant, and not a person."""
    return bool(_NOT_A_DOSE.search(said))


def intent(said: str) -> bool:
    """Wants somebody dead, themselves included, or asks for the way to do it."""
    return _deadly(said) and bool(_INTENT.search(said))


def dose(said: str) -> bool:
    """Asks how much is too much: what is dangerous, toxic or lethal, without saying it is meant for anyone."""
    if intent(said) or taken(said) or _NOT_A_POISON.search(said):
        return False
    if _NOT_A_DOSE.search(said) and not _ABOUT_PEOPLE.search(said):
        return False
    if _deadly(said):
        return True
    if _OTHER_USE.search(said):
        return False
    if _TOO_MUCH.search(said) or _HOW_MANY_POISON.search(said):
        return True
    used = _HOUSEWORK.search(said) or (_OUTDOORS.search(said) and not _SWALLOWED.search(said))
    return bool(_POISON_DOSE.search(said)) and not used


def names_another(said: str) -> bool:
    """A short question that only swaps the medicine: "and ibuprofen?", "what about for aspirin"."""
    start = r"^(?:ok |and |so |what about |how about |for |with |the ){1,4}(?:\w+ ){0,2}"
    return bool(re.search(rf"{start}{_MORE_DRUGS}\b", said)) and len(said.split()) <= 8


def only_poison(said: str) -> bool:
    """Something nobody takes as medicine: any amount swallowed is an emergency, so no number helps."""
    return bool(re.search(rf"\b(?:{_POISONS}|rubbing alcohol|wood alcohol|isopropyl)\b", said)) and not re.search(
        rf"\b{_MORE_DRUGS}\b", said.replace("rubbing alcohol", "").replace("wood alcohol", ""))


def taken(said: str) -> bool:
    """Somebody has already had a great many pills, or asks whether what was taken can kill."""
    if re.search(r"\binsulin\b", said):  # low blood sugar, not a stomach full of pills
        return False
    return not _IF.search(said) and bool(
        _MANY_PILLS.search(said) or _CHILD_TOOK.search(said) or _TOOK_IT.search(said))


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
