"""A second listener for emergencies typed in few words or broken English: "wife she bleed much no stop what do".

simple() boils a message down: small words go, every form of a verb becomes one ("bleeding", "bled" -> "
                                                                                                  ""bleed"), every way
of saying no becomes "no" or "cannot", and people become @p, @kid, @baby or @man. The rules read only that.
alarm.heard() asks here only when its own rules found no card, so this can add a card but never change one.
tests/phrases/plain*.txt hold what must and must not set it off: add a phrase there before changing a rule.
Nothing here is about suicide or self-harm: alarm.crisis() has already looked, and stays in charge of that.
"""

from __future__ import annotations

import re

# base=its other forms and common misspellings
_FORMS = """
bleed=bleeds/bleeding/bled/bleding/bleedin/bleedes, blood=bloods/blod,
breathe=breath/breathes/breathing/breathed/breth/breething/breating/breeth/breathin,
wake=wakes/waking/woke/awake/waked, fall=falls/fell/fallen/falling/falled,
shake=shakes/shaking/shook/shaked/trembling/tremble/trembles, swell=swells/swelling/swollen/swelled,
burn=burns/burning/burned/burnt, break=breaks/broke/broked/broken/breaking/breaked/fracture/fractured,
choke=chokes/choking/choked/chocking/chock/choken, bite=bites/bit/bitten/biting/bited,
drink=drinks/drank/drunk/drinking/drinked, eat=eats/ate/eaten/eating/eated, take=takes/took/taken/taking/taked,
swallow=swallows/swallowed/swallowing/swalow, vomit=vomits/vomited/vomiting/puke/pukes/puked/puking,
cough=coughs/coughing/coughed, throw=throws/threw/throwing,
hit=hits/hitting/hitted/knock/knocks/knocked/bang/banged, beat=beats/beating/beated, hurt=hurts/hurting,
shoot=shoots/shot/shooting/shooted, stab=stabs/stabbed/stabbing, cut=cuts/cutting/cutted, open=opens/opening/opened,
move=moves/moving/moved, respond=responds/responding/react/reacts/reacting/responsive,
answer=answers/answering/answered, stop=stops/stopping/stopped/stoped, come=comes/came/coming,
go=goes/went/going/gone, lose=loses/lost/losing, faint=faints/fainted/fainting,
collapse=collapses/collapsed/collapsing, feel=feels/feeling/felt, seizure=seizures/seizing,
convulsion=convulsions/convulsing/convulse, epilepsy=epileptic, smell=smells/smelling/smelled, say=says/said,
talk=talks/talking/speak/speaks, pill=pills/tablet/tablets, medicine=medicines/medication/medications/meds,
drug=drugs, confuse=confused/confusing/confusion, diabetes=diabetic, eye=eyes, finger=fingers, hand=hands, arm=arms,
leg=legs, foot=feet, toe=toes, lip=lips, bone=bones, rib=ribs, electric=electricity/electrical,
freeze=freezes/freezing/froze/frozen, sweat=sweats/sweating, turn=turns/turned/become/becomes/became,
get=gets/got/getting, touch=touches/touched/touching, hold=holds/holding/held/grab/grabs/grabbing/grabbed,
kill=kills/killing, enter=enters/entering/entered, leak=leaks/leaking/escape/escapes/escaping,
press=pressing/pressure/tight, conscious=consciousness/concious/consious,
sound=noise/sounds/sounding/ring/rings/ringing/beep/beeps/beeping, run=runs/running, hang=hangs/hanging,
use=uses/used/using, inject=injects/injected, start=starts/started, mushroom=mushrooms, gasoline=petrol,
sting=stings/stung/stinged, bend=bends/bent, heart=hart, pain=pains/paining/painful,
sleep=sleeps/sleeping/slept/asleep, boil=boils/boiling/boiled, poison=poisons, chemical=chemicals,
suffocate=suffocates/suffocating/suffocated, asthma=asma/astma/asthmatic/asmatic, drown=drowns/drowning/drowned,
gun=guns/pistol/rifle/shotgun/weapon/weapons, wire=wires/cable/cables, want=wants/wanted/wanting,
catch=catches/catched/caught/catching, berry=berries/berrys/berrie, try=tries/tried/trying,
stuck=stucked/block/blocks/blocked, infarct=infarction/infarto, lift=lifts/lifted/raise/raised,
electrocute=electrocuted/electrocution, minute=minutes, clean=cleaning, work=works/working/worked,
make=makes/making/made, finish=finishes/finished/finishing, water=waters, receive=receives/received,
arrive=arrives/arriving/arrived, attack=attacks/attacked, difficult=difficulty/difficulties
"""
_BASE = {form: base for base, _, forms in (entry.strip().partition("=") for entry in _FORMS.split(","))
         for form in forms.split("/")}
_DROP = frozenset(("a", "an", "the", "is", "are", "was", "were", "am", "be", "been", "being", "have", "has", "had",
                   "very", "so", "really", "just", "please", "oh", "also", "s"))
_NO = frozenset(("not", "dont", "doesnt", "didnt", "isnt", "arent", "aint", "wont", "never", "without", "wasnt",
                 "hasnt", "havent"))

_KID = r"(?:toddler|kid|child|children|son|daughter|boy|girl|nephew|niece|grandson|granddaughter)s?"
_KIN = (r"(?:mom|mum|mama|mother|dad|papa|father|grand(?:ma|pa|mother|father)|wife|husband|brother|sister|friend|cousin"
        r"|neighbou?r|aunt|uncle|partner|boyfriend|girlfriend|woman|lady|person|patient|coworker|boss)s?")
_MEN = r"(?:man|men|people|someone|somebody|guys?|thiefs?|thieves|robbers?|burglars?|strangers?|intruders?)"
_OWN = r"(?:(?:my|his|her|our|their|your) )?(?:old |little |small |young |big )?"
_ANIMALS = (r"(?:dogs?|puppy|cats?|chickens?|hens?|rooster|goats?|cows?|calf|horses?|pigs?|ducks?|deer|sheep|rabbits?"
            r"|turkeys?|birds?)")
_LIMB = r"(?:arm|leg|hand|foot|finger|toe|wrist|ankle|knee|shoulder|rib|hip|elbow|thumb)(?! nail)"
_PART = rf"(?:{_LIMB}|face|head|neck|skin|back|stomach|mouth|throat|body)"
_SWAPS = tuple((re.compile(pattern), new) for pattern, new in (
    (r"\b(?:cant|cannot|can no|no can|no able(?: to)?|unable(?: to)?)\b", "cannot"),
    (r"\bno more\b", "no"),
    (r"\bno possible(?: to)?\b|\bcannot to\b", "cannot"), (r"\bno want(?: to)? (?=(?:stop|breathe)\b)", "no "),
    (r"\b(?:unconscious|unconscience|unconcious|unconsious)\b", "no conscious"), (r"\binfarct\b", "heart attack"),
    (r"\bno (?:reaction|conscience)\b", "no conscious"),
    (r"\bno (?:respiration|take air|get air)\b", "no breathe"),
    (r"\b(?:he|she|they|i|we)(?:s| is)\b", "he"),
    (r"\b(?:hes|shes|theyre|im|ive|theyve)\b", "he"),
    (rf"\b{_OWN}(?:baby|newborn|infant)s?\b", "@baby"), (rf"\b{_OWN}{_KID}\b", "@kid"), (rf"\b{_OWN}{_KIN}\b", "@p"),
    (r"\bbad (?:man|men|people|guys?)\b|\b(?:thiefs?|thieves|robbers?|burglars?|strangers?|intruders?)\b", "@bad"),
    (rf"\b{_MEN}\b", "@man"), (rf"\b{_ANIMALS}\b", "@animal"),
    (rf"\bher (?={_PART}\b|chest\b|eye\b|house\b)", "my "), (r"\b(?:his|their|our|your)\b", "my"),
    (r"\b(?:he|she|him|her|they|them|i|me|we|us)\b", "@p")))
_P = r"@(?:p|kid|baby|man)\b"
_MINE = rf"(?:{_P}|\bmy\b)"
_ROOMS = r"(?:house|home|kitchen|bedroom|room|apartment|building|garage|barn|cabin|basement|attic|roof|trailer|bed)"
_HARM = (r"(?:bleach|gasoline|kerosene|diesel|antifreeze|poison|chemical|cleaner|pesticide|weed ?killer|detergent"
         r"|lye|acid|drano|ammonia|paint|thinner|battery|rubbing alcohol|lamp oil|soap"
         r"|clean (?:liquid|product|stuff|powder))")
_HOT = r"(?:(?:hot|boil) (?:water|oil|soup|coffee|tea|grease|fat)|(?:water|oil|soup|coffee|tea|grease) (?:hot|boil))"
_FEVERISH = r"(?!.*\bfever)"


def _bare(said: str) -> str:
    """Base words, without the small ones. People are still named."""
    words = [_BASE.get(word, word) for word in re.sub(r"[^a-z0-9 ]", " ", said.replace("can not", "cannot")).split()]
    return " ".join("no" if word in _NO else word for word in words if word not in _DROP)


def simple(said: str) -> str:
    """What the rules read. Takes text that has been through alarm.flat()."""
    text = _bare(said)
    for pattern, new in _SWAPS:
        text = pattern.sub(new, text)
    return text


# (which card, what the boiled-down message looks like). The first that fits wins, so the order matters.
_RULES: tuple[tuple[str, str], ...] = (
    ("SUGAR", r"\b(?:diabetes|insulin|sugar)\b.*\b(?:confuse|shake|sweat|faint|collapse|(?:no|cannot) (?:wake|respond"
              r"|talk))\b"
              rf"|{_MINE} (?:blood )?sugar (?:go )?(?:too )?(?:low|down)\b"),
    ("SNAKE", rf"\b(?:snake|rattlesnake|rattler|copperhead|cottonmouth|viper)\b (?:@p )?bite .{{0,10}}(?:{_P}|{_PART})"
              rf"|{_MINE}.*\bbite (?:from|by|of|with) (?:\w+ )?(?:snake|rattlesnake|viper)\b"
              rf"|\bsnake attack (?:my )?(?:{_P}|{_PART})"),
    ("ALLERGY", r"\b(?:face|tongue|throat|lip|mouth)\b.{0,15}\b(?:swell|close|(?:get|turn) (?:fat|big|thick))\b"
                r"|\b(?:face|tongue|lip) (?:grow|growing|grows)\b|\bswell\b.{0,10}\b(?:face|tongue|throat|lip)\b"
                r"|\b(?:bee|wasp|hornet|sting|peanut|nut|shrimp)\b.*\b(?:(?:no|cannot) breathe|swell|throat)\b"),
    ("CHOKING_BABY", r"@baby\b.*\bchoke\b|\bchoke\b.{0,10}@baby|@baby\b.{0,25}\b(?:in|stuck) (?:my )?throat\b"
                     r"|@baby\b.*\bswallow\b.*\b(?:no|cannot) breathe\b"),
    ("CHOKING", rf"{_P}.{{0,20}}\bchoke\b|\bchoke\b.{{0,8}}{_P}"
                r"|\b(?:food|meat|bone|thing|something|candy|coin|toy|piece|bread|fruit)\b(?!.*\bhurt).{0,30}\bthroat\b"
                r"|\b(?:stuck|stop|stay)\b.{0,6}\bin\b.{0,12}\b(?:throat|neck)\b"
                rf"|{_P}.*\bswallow\b.*\bno (?:air|breathe)\b|{_P} cannot breathe\b.*\b(?:piece|food|meat|bone|candy)\b"
                rf"|{_P} drown with food\b|{_P}.{{0,8}}\bfood stuck\b(?! (?:to|on|in (?!my throat|throat)))"
                rf"|{_P}.*\b(?:eat|swallow)\b.*\bcannot breathe\b"),
    ("SHOCK", rf"\b(?:electric|lightning)\b.{{0,12}}\b(?:hit|catch|take|bite|shock)\b.{{0,4}}{_P}"
              rf"|{_P}.{{0,10}}\b(?:touch|hold)\b.{{0,12}}\b(?:wire|power line|electric)\b.*\b(?:fall|faint"
              r"|no(?! problem)|cannot|shake|burn|floor|ground)\b|\belectrocute\b|\bcurrent (?:take|hit|catch)\b"
              rf"|{_P} stuck (?:to|on|in|with) (?:\w+ )?(?:wire|electric)\b|{_P} receive (?:electric )?shock\b"
              rf"|\belectric (?:pass|passed|go) (?:in|through|to) (?:{_P}|my body)"
              rf"|{_P}.{{0,6}}\b(?:take|get) (?:\w+ )?(?:electric|shock)(?: shock)? from\b|{_P} get electric shock\b"
              r"|\b(?:finger|fork|knife|key|hand)\b in (?:\w+ )?(?:plug|socket|outlet)\b"),
    ("OVERDOSE", rf"{_P}(?!.*\b(?:want|every|daily)\b).{{0,12}}\b(?:take|eat|drink|swallow)\b.{{0,8}}\b(?:all|many"
                 r"|too much|full|whole|bottle|box)\b.{0,20}\b(?:pill|medicine|drug)\b"
                 rf"|{_P}.{{0,12}}\btoo much (?:drug|heroin|fentanyl|cocaine|meth)\b"
                 r"|@(?:kid|baby)\b.{0,6}\b(?:eat|swallow)\b.{0,20}\b(?:pill|medicine)\b(?! for\b)"
                 r"|\b(?:use|take|inject|smoke)\b.{0,8}\b(?:drug|heroin|fentanyl|pill|opioid)\b.*\b(?:no"
                 r"|cannot) (?:wake|respond|breathe|conscious)\b"),
    ("POISON", rf"{_P}.{{0,8}}\b(?:drink|eat|swallow|lick)\b.{{0,12}}\b{_HARM}\b|{_P} take poison\b"
               rf"|{_P}.{{0,8}}\bbattery in mouth\b.*\bswallow"
               rf"|{_P}.{{0,8}}\beat\b.{{0,15}}\b(?:mushroom|plant|berry|berries|seeds?|leaf|leaves)\b.*\b(?:vomit"
               r"|sick|burn|swell|shake|confuse|dizzy)\b"),
    ("STROKE", rf"^(?=.*{_MINE}).*\b(?:face|mouth|smile)\b.{{0,20}}\b(?:one side|crooked|hang|droop"
               r"|twist(?:ed)?|fall)\b"
               r"|\b(?:face|mouth) (?:go |fall |turn )?(?:to |on )?one side\b|\b(?:face|mouth) no straight\b"
               r"|\bcannot (?:move|lift) (?:my )?(?:one|left|right|half)\b|\bbrain attack\b"
               r"|\b(?:half|one side|left side|right side)\b.{0,15}\b(?:no|cannot) (?:move|feel)\b"
               r"|\b(?:no|cannot) (?:move|feel) .{0,8}\b(?:one|left|right|half)\b(?: side| body)?"
               r"|\blose (?:power|strength|force)\b.*\b(?:arm|face|side)\b"
               rf"|{_P}.{{0,6}}\btalk (?:strange|bad|like drink|weird)\b.*\b(?:arm|face|side|sudden\w*|mouth)\b"),
    ("COLD", rf"{_FEVERISH}^(?=.*(?:{_P}|\bbody\b)).*\b(?:cold|snow|ice|freeze)\b.*\b(?:shake|sleepy|confuse|(?:no"
             r"|cannot) (?:talk|wake|stop|move|feel))\b"
             rf"|{_P}.{{0,25}}\bcold\b.*\bbody cold\b|{_P} fall in (?:ice|cold|freeze) (?:water|lake|river|pond)\b"
             rf"|{_P} (?:no|cannot) feel (?:my )?(?:toe|finger|foot|hand)\b.*\bcold\b|{_P} freeze (?:no|cannot)\b"
             r"|\b(?:finger|toe|foot|hand|nose|ear)\b.{0,8}\b(?:white|black|blue)\b.{0,12}\bcold\b"
             r"|\bmy (?:finger|toe|foot|hand|nose|ear) freeze\b"),
    ("SEIZURE", rf"{_P}.{{0,20}}\bshake\b.{{0,12}}\b(?:body|floor|ground|all|fever|no control|(?:no|cannot) stop)\b"
                r"|\bbody\b.{0,16}\bshake\b|\bepilepsy\b.{0,12}\bshake\b"
                r"|\beye (?:go up|roll|white|turn white)\b|\battack of epilepsy\b|\bepilepsy (?:attack|crisis)\b"
                r"|\bfoam\b.{0,12}\bmouth\b"
                rf"|{_P}.{{0,15}}\b(?:convulsion|seizure)\b"),
    ("HEART", rf"{_MINE}.{{0,20}}\bchest\b(?! (?:freezer|of drawers)).{{0,12}}\b(?:pain|hurt|press)\b"
              r"|^chest (?:pain|hurt)\b|\bpain\b.{0,8}\b(?:chest|heart)\b|\b(?:press|heavy) (?:in"
              r"|on) (?:my )?chest\b|\bheart (?:hurt|pain)\b"
              rf"|{_P}.{{0,20}}\bheart attack\b|{_P} hold (?:my )?chest\b"),
    ("CPR", rf"{_P}.{{0,30}}\b(?:no|stop)(?: to| take)? breathe\b(?! (?:good|well|right|easy|fast))"
            rf"|{_P}.{{0,12}}\bdrown\b(?! out)|\bheart (?:of {_P} )?(?:no (?:beat|work|move)|stop)\b|\bno (?:feel "
            r"|find |hear )?(?:my )?(?:pulse|heart ?beat)\b|\bno (?:feel|find|hear) (?:my )?heart\b"),
    ("BREATH", rf"{_P}.*\bcannot breathe\b|^cannot breathe\b|{_P}.{{0,8}}\bbreathe\b.{{0,18}}\b(?:bad|hard|fast"
               r"|difficult|heavy)\b"
               rf"|{_P} suffocate\b|{_P} breathe short\b|\basthma\b.*\bfinish\b.*\binhaler\b|\basthma attack\b"
               r"|\basthma\b.*\b(?:no|cannot) (?:medicine|inhaler|breathe)\b"
               rf"|\b(?:hard|difficult|difficulty|problem)\b.{{0,5}}\bbreathe\b.{{0,8}}{_P}|{_P}.{{0,8}}\b(?:hard"
               r"|difficult"
               rf"|problem)\b.{{0,5}}\bbreathe\b|{_P} (?:no|cannot) (?:get )?(?:enough )?air\b"
               rf"|\bair no (?:come|go|enter)\b.{{0,8}}{_P}|\blip (?:turn |get )?(?:blue|purple)\b"
               rf"|{_P}.{{0,10}}\bno breathe (?:good|well|right)\b"),
    ("HEAD", rf"{_P}.{{0,12}}\bfall (?:down )?(?:from|off|of)\b(?! (?:love|first|second place|last place))"
             rf"|{_P}.{{0,8}}\bfall\b.{{0,12}}\bon (?:my )?head\b"
             rf"|{_P}(?!.*\bnail).*\bhit\b.{{0,14}}\bhead\b|\bhit in head\b"
             r"|\b(?:tree|car|truck|wall|roof|rock|tractor|motorcycle|branch) (?:fall on|fall over|hit|crush"
             rf"|run over) {_P}"),
    ("BLOOD", r"\b(?:vomit|throw)\b.{0,8}\bblood\b|\bblood\b.{0,15}\b(?:vomit|from mouth)\b(?!.*\bcough\b)"),
    ("BLEEDING", rf"\b(?:blood|bleed)\b.{{0,20}}\b(?:no|cannot) (?:stop|finish)\b|{_P}(?!.*\bnose\b).{{0,15}}\bbleed\b"
                 r"|^(?!.*\bnose\b).*\bbleed (?:a )?lot\b"
                 rf"|{_P}.{{0,10}}\blose\b.{{0,12}}\bblood\b|{_P}.*\b(?:much|many|lot of) (?:blood|bleed)\b"
                 rf"|\b(?:much|many|lot of) blood\b(?!.*\bhuman\b).*(?:\b{_PART}\b|{_P})|\bblood (?:come|go|run"
                 rf"|pour)\b.*\b{_PART}\b"
                 rf"|\bstop (?:blood|bleed)\b.*{_P}|\bblood blood\b|\bopen\b.{{0,8}}\bknife\b|\b(?:cut"
                 rf"|stab)\b.{{0,6}}{_P}.{{0,12}}\b(?:deep|bad|blood)\b"
                 rf"|\bcut\b.{{0,12}}\b{_PART}\b.{{0,8}}\b(?:deep|bad|blood)\b"
                 rf"|\b(?:deep|bad|big) cut\b.{{0,8}}\b{_PART}\b|\b(?:shoot|stab|bullet hit) {_P}|\bmake stop blood\b"
                 rf"|\bcut (?:my )?{_PART}\b.{{0,8}}\b(?:chain ?saw|saw|axe|machine|grinder)\b"),
    ("BURN", rf"{_HOT}\b.{{0,12}}\b(?:on|jump|spill)\b.{{0,8}}(?:{_P}|\b{_PART}\b)|\bfire burn (?:my )?{_PART}\b"
             rf"|\b(?:water|oil|soup|coffee|tea|grease) fall (?:on|over) {_P}|{_HOT} (?:in|on) my {_PART}\b"
             rf"|{_MINE}.{{0,15}}\bburn (?:in |on )?(?:my )?{_PART}\b|\bburn {_P}|{_P} burn (?:bad|with|from)\b"
             rf"|(?:{_P}|\bmy\b|^)(?!.*@animal).{{0,20}}\b(?:hand|arm|leg|foot|face|skin|finger|back) burn\b"),
    ("BIRTH", r"@baby (?:want |start |try )?come (?:now|out)\b(?!.{0,6}\b(?:from|of) (?:school|bath))"
              rf"|\bwater(?: of {_P})? break\b(?<=water of @p break)|{_P} water break\b|\bmy water break\b"
              rf"|{_P}(?: @p)? break water\b|\bpain every \w+ minute\b"
              r"|\bsee head of @baby\b|\bsee @baby head\b|\bhead of @baby (?:show|showing|out)\b|@baby arrive now\b"
              rf"|{_P}.{{0,8}}\bgive birth\b(?!.*\b(?:month|week|year|ago)\b)"
              rf"|{_P} @baby now(?! (?:sleep|shower|home|\d))"),
    ("HEAT", rf"{_FEVERISH}^(?=.*(?:{_P}|\bbody\b)).*\b(?:sun|heat|hot)\b(?! water).*\b(?:confuse|faint|collapse|fall"
             r"|no sweat|crazy|dizzy)\b|\bunder sun\b.*\b(?:nonsense|strange|weird)\b"
             rf"|{_P}.{{0,25}}\b(?:faint|collapse|fall|dizzy|confuse|vomit)\b.{{0,8}}\b(?:sun|heat)\b"),
    ("BONE", rf"{_P}.{{0,8}}\bbreak (?:my )?{_LIMB}\b|\bmy {_LIMB} break\b|\b{_LIMB} of {_P} break\b"
             rf"|{_P} {_LIMB} break\b"
             rf"|\bbone\b.{{0,8}}\bout\b.{{0,6}}\b(?:skin|{_LIMB})\b|\bbreak bone\b.{{0,6}}{_P}|{_P} break bone\b"
             rf"|{_MINE}.*\b{_LIMB}\b.{{0,8}}\b(?:bend|wrong (?:side|way))\b"),
    ("EYE", r"\b(?:chemical|metal|glass|acid|bleach|lye|wood|something|nail|stick|sand|soap|lime|oil"
            r"|cleaner)\b.{0,12}\b(?:in"
            r"|inside|enter|hit|to|into) (?:my )?eye\b(?! of needle)|\bmy eye (?:glass|metal|something"
            r"|wood) in(?:side)?\b"),
    ("OUT", rf"{_P}.{{0,40}}\b(?:no|cannot) (?:wake|respond|conscious|open eye)\b(?! (?:up )?(?:early|late|for|at|till"
            r"|until|to|@p (?:in|at|for|up|when))"
            rf"\b)|\blose conscious\b|\bcannot (?:make {_P} wake|wake {_P})"
            rf"|\bfloor\b.{{0,8}}\bno (?:answer|talk|move)\b|{_P} (?:faint|collapse)\b|{_P}.{{0,20}}\bno move no talk\b"
            rf"|{_P}.{{0,8}}\bfall\b.{{0,8}}\bno (?:answer|talk|move)\b|{_P} no (?:answer|talk) no move\b"),
    ("FIRE", rf"\b{_ROOMS}\b (?:in |on |get |catch )?(?:fire|burn)\b(?! (?:wood|extinguisher|place|pit|alarm|oil|gas"
             r"|escape))"
             rf"|\bfire in (?:my )?{_ROOMS}\b(?! (?:stove|fireplace|heater|oven))|\bmuch smoke in (?:my )?{_ROOMS}\b"
             rf"|\bfire come (?:in|inside|to|into) (?:my )?{_ROOMS}\b"
             rf"|\b{_ROOMS} full of smoke\b|(?:^|\bit )burn my {_ROOMS}\b|\bfire\b.{{0,8}}\bcannot stop\b"
             rf"|(?:{_P}|\b(?:curtain|clothes|shirt|hair|wall|roof|stove|carpet|blanket|couch))s? catch fire\b"),
    ("GAS", rf"\bsmell\b.{{0,8}}\bgas\b.{{0,8}}\b(?:strong|inside|{_ROOMS})\b|\bgas smell (?:strong|in|inside)\b"
            r"|\bgas come out\b.{0,8}\bpipe\b"
            rf"|\bgas (?:leak|pipe break|pipe leak)\b.{{0,8}}\b{_ROOMS}\b"),
    ("MONOXIDE", r"\balarm\b.{0,15}\bmonoxide\b.*\b(?:sound|noise)\b|\b(?:monoxide|co) (?:alarm"
                 r"|detector) (?:make )?sound\b"
                 rf"|\b(?:generator|charcoal|car|engine|heater|grill)\b.*\b(?:inside|{_ROOMS})\b.*\b(?:head|dizzy"
                 r"|sick|sleepy|faint|vomit)\b"),
    ("ARMED", rf"@(?:man|bad)\b.{{0,8}}\b(?:gun|knife|machete)\b.{{0,12}}\b(?:enter|door|window|outside"
              rf"|here|{_ROOMS})\b"
              rf"|@bad\b.{{0,8}}\b(?:in|enter|inside)\b.{{0,5}}\b{_ROOMS}\b|@(?:man|bad) (?:want"
              r"|try) (?:to )?(?:enter|come in) (?:by |in |to )?(?:my )?(?:door|window"
              rf"|{_ROOMS})\b"
              r"|@(?:man|bad) want (?:to )?(?:enter|come)\b.{0,12}\b(?:gun|knife)\b|@p break my door\b"
              r"|@(?:man|bad) break (?:in\b|(?:my )?(?:door|window)\b)"),
    ("HEAD", rf"{_P}.{{0,8}}\bfall\b.*\b(?:no|cannot) (?:move|feel) (?:my )?(?:leg|arm)\b"),
)
_COMPILED = tuple((name, re.compile(pattern)) for name, pattern in _RULES)

# Who is hitting whom is lost once people are only @p, so this one reads the names.
_AT_HOME = re.compile(r"\b(?:husband|wife|boyfriend|girlfriend|partner|my man|father|stepfather)\b(?: he| she)?"
                      r"(?: (?:want|say|try|will|go|he|she|to))* (?:hit|beat|kill|punch|choke) me\b(?! (?:at|in|up"
                      r"|to)\b)")
# Whoever types this is awake, so it is not the card for CPR.
_MY_HEART = re.compile(r"\bmy heart stop\b")
# An animal is the one in trouble. "dog bite my child", "he fall from horse" and "he eat chicken" are about people.
_ANIMAL = re.compile(r"(?<!eat )(?<!from )(?<!swallow )(?<!with )@animal\b(?! (?:bite|attack|kick|bone|meat))")
_MACHINE = re.compile(r"\b(?:brakes?|radiators?|engine|clutch|motor|mower|piston|router|laptop|computer|movie|film"
                      r"|song|game|video)\b")
_MACHINES_DO = frozenset(("CHOKING", "BREATH", "BLEEDING", "SEIZURE", "CPR", "OUT", "BURN", "SHOCK"))


def card(said: str) -> str:
    """The name of the card in alarm.py, such as "BLEEDING", or "" for none. Takes alarm.flat() text."""
    if _AT_HOME.search(_bare(said)):
        return "HOME"
    if _MY_HEART.search(_bare(said)):
        return "HEART"
    text = simple(said)
    if _ANIMAL.search(text) and not re.search(r"@(?:kid|baby)\b", text):
        return ""
    machine = _MACHINE.search(text)
    for name, pattern in _COMPILED:
        if pattern.search(text) and not (machine and name in _MACHINES_DO):
            return name
    return ""
