"""Whether a message sounds like someone is hurt or in danger right now, and which checked card fits it.

People in trouble type things like "hes not waking up", not "unconscious patient". Each rule below is one way of
saying one thing. tests/phrases holds what must and must not set it off: add a phrase there before changing a rule.
Apostrophes are dropped and everything is lower case before the rules see a message, so "can't" is "cant" here.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ember import plainwords, risk

MAX_CHARS = 2_000

SUPPORT = "talk to someone now"
CHOKING = "choking"
CHOKING_BABY = "choking: baby under 1 year"
OUT = "breathing but won't wake"
POISON = "chemicals, fuel, fumes or unknown poison"  # no charcoal: also for when nobody knows what it was
OVERDOSE = "pills, medicine or drug overdose"
STROKE = "stroke"
HEART = "heart attack"
SEIZURE = "seizure"
SHOCK = "electric shock"
HEAD = "head injury or bad fall"
FIRE = "fire in the building"
GAS = "gas leak"
MONOXIDE = "carbon monoxide"
BREATH = "trouble breathing"
CPR = "not breathing or no pulse"
BLEEDING = "severe bleeding"
SNAKE = "snakebite"
HEAT = "heat stroke"
COLD = "hypothermia"
BURN = "burns"
ALLERGY = "severe allergic reaction"
BIRTH = "delivering a baby"
ARMED = "armed or threatening people at your place"
BONE = "broken bone"
EYE = "eye injury"
BLOOD = "throwing up blood"
SUGAR = "diabetic emergency"
HOME = "violence at home"
NO_CARD = ""  # urgent, but Ember has no checked card for it

# Who. "it" is left out on purpose: machines stop responding too.
_KIN = (r"(?:mom|mum|mother|dad|father|grand(?:ma|pa|mother|father|son|daughter)|granny|baby|newborn|toddler|infant|kid"
        r"|child|son|daughter|wife|husband|brother|sister|friend|neighbou?r|roommate|aunt|uncle|cousin|partner"
        r"|boyfriend|girlfriend|buddy|man|woman|guy|girl|boy|person|year old|patient|coworker|boss)s?")
_WHO = rf"(?:he|hes|she|shes|they|theyre|i|im|ive|we|weve|someones?|somebodys?|everyone|everybody|{_KIN})"
_THEM = rf"(?:him|her|them|me|us|(?:my|his|her|our|the) (?:\w+ )?{_KIN}|{_KIN})"
_MY = r"(?:my|his|her|their|our|the babys|the kids)"
_SELF = r"(?:my|him|her|them|your|our)sel(?:f|ves)"
_PART = (r"(?:hands?|arms?|forearms?|fingers?|thumbs?|legs?|foot|feet|toes?|face|skin|chest|back(?! ?(?:yard|door|up|"
         r"porch|seat|light))|thighs?|wrists?|ankles?|shins?|ribs?|neck|head|eyes?|knees?|elbows?|shoulders?|hips?"
         r"|palm|stomach|throat|tongue|lips?|ear|nose|scalp)")
_NOT = r"(?:not|isnt|isn|aint|arent|wont|wasnt|doesnt|didnt|cant|cannot|couldnt|stopped|quit|no longer)"
_IN = r"\b.{0,30}\b"

# (the card's title, what people say). The first rule that fits names the card.
_RULES: tuple[tuple[str, str], ...] = (
    # Urgent, but the card that shares its words would be the wrong one.
    (NO_CARD, r"\b(?:cough|throw|vomit|spit|puk)\w*(?: up)? blood\b|\bnose ?bleed\b.{0,15}\b(?:wont|hours?|stop)\b"
              rf"|\bpregnant and bleeding\b|\bstuck in {_MY} eye\b|\bcold and clammy\b"
              r"|\b(?:is|hes|shes|keeps|wont stop) (?:hitting|beating|choking|strangling|hurting) (?:me|us|her|him"
              r"|my)\b"),
    (SUGAR, r"\b(?:took|taken|gave|given|injected|had)\b.{0,20}\b(?:too much|double|extra|twice)\b.{0,20}\binsulin\b"),
    (CHOKING_BABY, r"\b(?:baby|babys|newborn|infant|month old)\b.{0,25}\bcho(?:c)?k(?:ing|es|ed)\b"
                   r"|\bcho(?:c)?king (?:baby|infant)\b|\b(?:baby|infant)\b.{0,40}\bcant breath"),
    (CHOKING, rf"\b{_WHO}\b.{{0,15}}\bcho(?:c)?k(?:ing|es|ed)\b(?! (?:me|him|her|us)\b)"
              rf"|\b{_WHO}\b.{{0,10}}\bswallowed\b.{{0,30}}\bcan(?:t|not) breathe\b"
              r"|\bcho(?:c)?king (?:on|to death)\b|\bstuck in (?:my|his|her|their|the) (?:throat|airway|windpipe)\b"),
    (SHOCK, r"\belectrocuted\b|\bstruck by lightning\b"
            rf"|\b{_WHO} (?:just )?(?:got|was|were|been|is getting) (?:badly )?(?:shocked|zapped)\b"
            rf"|\btouched (?:a|the) (?:live|hot|downed|power) (?:wire|line)|\blightning (?:just )?(?:hit"
            rf"|struck) {_THEM}\b"
            r"|\bpower ?lines? (?:just )?(?:fell|is|are|came|landed)\b.{0,12}\b(?:on|down)\b"
            r"|\b(?:fork|knife|key|finger) in (?:the|an) (?:outlet|socket)\b|^electric shock\b(?! (?:definition"
            r"|collar|symptoms))"
            rf"|\b{_WHO}\b.{{0,14}}\b(?:shocked|zapped) (?:{_SELF}|us all|by (?:a|the|an))\b|\bgot a shock\b"),
    (OVERDOSE, r"\b(?:downed|took|given|gave (?:me|him|her)|taken) (?:\w+ )?(?:some|too many|way too many|too much"
               r"|enough)"
               r"\b.{0,14}\b(?:pills?|painkillers?|ativan|opioids?|sleeping pills)\b|\bdid i overdose\b"
               rf"|\b(?:{_WHO}|just|think)\b.{{0,15}}\b(?:overdos(?:ed|ing)|od(?:ed|ing))\b|\b(?:an|of an) overdose\b"
               r"|\b(?:narcan|naloxone)\b|\b(?:took|taken|taking|swallowed|ate|had|has)\b.{0,20}\b(?:too many|too much"
               r"|a (?:whole )?(?:bunch|bottle|handful|lot)|all (?:of )?(?:my|his|her|the))\b.{0,15}\b(?:pills?"
               r"|tablets?"
               r"|meds?|medicines?|tylenol|acetaminophen|ibuprofen|aspirin|advil|xanax|oxy\w*|benadryl)\b"
               rf"|\b{_WHO}\b.{{0,15}}\b(?:took|taken|smoked|shot up|on)\b.{{0,10}}\b(?:fentanyl|heroin)\b"),
    (OVERDOSE, r"\b(?:baby|toddler|kid|child|son|daughter|he|she|boy|girl|grandson|granddaughter)\b.{0,15}\b(?:ate"
               r"|eaten|swallowed|drank|got into)\b.{0,25}\b(?:pills?|tablets?|medicines?|meds?|medications?|tylenol"
               r"|ibuprofen|advil|aspirin|benadryl|cough syrup|vitamins|gummies)\b"),
    (POISON, r"\b(?:swallowed|drank|drunk|drinking|ate|eaten|eating|got into|ingested|licked)\b.{0,25}\b(?:bleach"
             r"|antifreeze|poison\w*|clean(?:er|ing \w+)|detergent|laundry pods?|gas(?:oline)?|kerosene|diesel|lye|acid"
             r"|drano|clorox|drain opener|ammonia|rubbing alcohol|lamp oil|sanitizer"
             r"|pesticides?|weed ?killer|roundup|chemicals?|paint thinner|turpentine|batter(?:y|ies)|magnets?"
             r"|(?:wild |some |strange |red |unknown )(?:\w+ )?(?:berries|mushrooms?|plants?)|pills)\b"
             rf"|\b{_WHO}\b.{{0,12}}\b(?:swallowed|drank|ate) something\b.{{0,20}}\b(?:dont|not sure|no idea)\b"
             rf"|\b{_WHO}\b.{{0,10}}\b(?:been |got |is |was )poisoned\b|\bcall(?:ing)? (?:the )?poison control\b"
             rf"|\bpoison control number\b"
             rf"|\b{_WHO}\b.{{0,12}}\b(?:swallowed|ate) (?:a |an |some |something|the |wires?|rat )(?:poison|poisonous"
             r"|cleaning|coin|toy|pen|battery|chemical|blue|bad)?(?=\b).{0,20}(?:\bwhat (?:do|should)|\bhelp"
             r"|\boh god|\bpoison"
             r"|\bbattery|\bcleaning|\bbad\b)|\bjust swallowed\b(?! (?:my pride|hard))"),
    (SEIZURE, rf"\b{_WHO}\b.{{0,20}}\b(?:seizing|convuls\w+|having (?:a |another )?(?:seizure|fit)|seizures?)\b"
              r"|\bhaving (?:a|another) seizure\b|\bshaking (?:all over|uncontrollably|with (?:a )?(?:high )?fever)\b"
              r"|\beyes (?:\w+ )?roll(?:ed|ing) back\b|\bshaking and wont stop\b"),
    (STROKE, rf"\b(?:{_WHO}|having|had)\b.{{0,15}}\b(?:having |had |has )?(?:a|another) stroke\b(?! (?:engine|motor))"
             rf"|\b(?:face|mouth|smile|eyelid)\b.{{0,12}}\bdroop\w*|\b(?:speech|words|talking)\b{_IN}slurr\w*"
             rf"|\bslurr(?:ing|ed)\b{_IN}(?:speech|words)\b|\bcant (?:lift|raise|move|feel) {_MY} (?:left|right) "
             r"|\bcant (?:move|feel) (?:the )?(?:one|left|right|half) (?:side|of)\b"
             r"|\bone side of (?:my|his|her) (?:face|body)\b|\bcant smile\b"
             r"|\b(?:suddenly|all of a sudden)\b.{0,15}\bcant (?:see|talk|speak|walk)\b"),
    (HEART, rf"\b(?:{_WHO}|having|think|a)\b.{{0,20}}\b(?:heart|hart) ?attack\b(?! grill)|\bcardiac arrest\b"
            rf"|\b{_MY} chest (?:\w+ )?(?:hurts?|is hurting|feels|is tight|pains?)\b"
            rf"|\bpains? in {_MY} chest\b|\b{_WHO}\b.{{0,15}}\bchest pains?\b|^chest pains?\b"
            rf"|\b(?:grabbing|clutching|holding) {_MY} chest\b"),
    (BIRTH, r"\b(?:her|my) waters? (?:just )?broke\b|\bbaby(?: is|s) (?:coming|crowning)\b"
            r"|\bbabys? head\b.{0,12}\b(?:see"
            r"|out|show\w*)\b|\bsee the (?:babys )?head\b|\bhaving (?:a|the|her|our|this) baby (?:right )?now\b"
            rf"|\b{_WHO}\b.{{0,12}}\b(?:in|into) labou?r\b|\bbaby (?:just )?came out\b|\bcrowning\b"
            rf"|\bcord is (?:still attached|wrapped|around)\b"
            r"|\bcontractions\b.{0,20}\bminutes? apart\b|\bbleeding\b.{0,20}\bafter (?:having|birth|the baby)\b"),
    (SNAKE, r"\bfrom (?:a |the )?snake ?bite\b|\b(?:bit|bitten|attacked) by (?:a |the )?(?:\w+ )?snake\b"
            r"|\bsnake ?bit(?:e|es|ten)?\b.{0,12}\b(?:me|my|him|her|us)\b|\b(?:bit|bitten|bite)\b.{0,20}\b(?:snake"
            r"|rattler"
            r"|rattlesnake|copperhead|cottonmouth|viper|moccasin|coral snake)\b"
            rf"|\b(?:snake|rattler|rattlesnake|copperhead|cottonmouth|viper)\b.{{0,12}}\bbit {_THEM}\b"),
    (ALLERGY, r"\b(?:throat|tongue|lips?|face|airway)\b.{0,20}\b(?:swell\w*|swollen|closing|tightening)\b"
              rf"|\b(?:sting|stung|peanuts?|allerg\w*)\b{_IN}(?:swell\w*|swollen|breath\w*|wheez\w*|throat|hives)\b"
              rf"|\bwheez\w*\b{_IN}(?:sting|stung|peanuts?)\b|\b(?:need|wheres|no) (?:the |an |my |his "
              rf"|her )?epi ?pen\b"
              r"|\banaphyla\w*\b|\b(?:having|had|has) (?:a |an )?(?:\w+ )?(?:allergic )?reaction to\b(?! (?:the news"
              r"|this|that))"
              r"|\bhaving (?:a |an )?(?:severe |bad |massive )?allergic reaction\b|\b(?:need"
              r"|get)\b.{0,8}\bepinephrine\b"
              r"|\bhives all over\b|\bthroat is (?:tight|closed)\b|\b(?:tongue|throat) feels? (?:thick|tight"
              r"|swollen)\b"),
    (CPR, rf"\b{_NOT} (?:even )?(?:breath\w*)\b(?<!cant breathe)(?<!cannot breathe)|\bno (?:heartbeat|pulse)\b"
          r"|\b(?:he|she|her|him|baby) (?:to )?(?:stop|stops|stopping) breathing\b"
          r"|\bcant find (?:a|his|her|the) pulse\b|\bheart (?:has )?stopped\b|\bneeds? cpr\b|\b(?:doing|start) cpr\b"
          rf"|\b{_WHO}\b.{{0,15}}\bdrown(?:ed|ing)\b|\bface ?down in (?:the|a) (?:water|pool|pond|lake|river|tub)\b"
          rf"|\b{_THEM} out of the (?:water|pool|pond|lake|river)\b|\bis (?:he|she) dead\b"
          rf"|\b{_WHO} (?:just )?fell (?:in|into) the (?:pool|pond|river|lake|water|well|creek|tub)\b"),
    (BREATH, rf"\b(?:{_WHO}|baby|just)\b.{{0,10}}\bcan(?:t|not) breathe?\b|^can(?:t|not) breathe?\b|\bgasping\b"
             r"|\b(?:trouble|hard time|difficulty|struggling|problems?|barely|hardly)\b (?:to )?breath\w*\b"
             r"|\bcan (?:he|she|they|the baby) breathe\b|\b(?:feels?|feeling) like i cant breathe\b"
             r"|\basthma attack\b|\b(?:turning|going|lips are|lips turned) (?:blue|purple|grey|gray)\b"
             rf"|\b{_WHO}\b.{{0,15}}\bwheezing\b|\bskin is (?:blue|grey|gray)\b"),
    (BLEEDING, r"\bblood\b.{0,12}\b(?:everywhere|all over|squirt\w*|spurt\w*|gush\w*|pour\w*|pool\w*)\b"
               r"|\b(?:squirt|spurt|gush|pour)\w* blood\b"
               rf"|\b{_WHO}(?: is| are| was)?(?: just)?(?: still)? bleeding\b(?! (?:the|my|his|her"
               rf"|out the) \w*(?:brake|"
               r"line|clutch|radiator|system|air)\w*)|\bbleeding (?:out|bad|badly|heavily|a lot|like crazy|to death)\b"
               r"|\b(?:cant|wont|not|doesnt)\b.{0,6}\bstop(?:ping)?\b.{0,8}\bbleeding\b|\bbleeding (?:that )?(?:wont|"
               r"doesnt|isnt|will not) stop\w*\b|\bstill bleeding\b"
               rf"|\b(?:cut|sliced|chopped|sawed|tore|ripped|took) (?:off |open )?{_MY} (?:\w+ )?{_PART}(?: off"
               rf"| open)?\b"
               rf"|\b(?:cut|slashed|stabbed|shot) {_SELF}\b(?! an? )|\b(?:chainsaw|saw|axe|hatchet|knife|grinder|"
               rf"drill|auger)\b.{{0,20}}\b(?:into|through|across) {_MY} {_PART}\b|\b{_WHO}\b.{{0,12}}\b(?:got |was "
               rf"|been |is )(?:stabbed|shot|"
               rf"slashed|impaled|gored)\b|\bgun ?shot\b.{{0,10}}\bwound|\b(?:went|goes|stuck) (?:through|in"
               rf"|into) {_MY} "
               rf"{_PART}\b|\b(?:dog|bear|hog|coyote|cougar|lion)\b.{{0,8}}\b(?:attacked|mauled|bit) {_THEM}\b"),
    (HEAD, rf"\b(?:hit|hurt|banged|smashed|cracked|bumped) {_MY} head\b|\bhead (?:injury|wound|trauma)\b"
           rf"|\b{_WHO}\b.{{0,12}}\b(?:knocked (?:out|unconscious|cold)|fell (?:off|from|down|out of|two|three|\d+))\b"
           rf"(?! (?:the wagon|asleep|in love|behind))|\bcant (?:feel|move) {_MY} (?:legs?|arms?|feet|body|toes)\b"
           rf"|\b{_MY} (?:neck|back) (?:is|might be|looks) broken\b|\bbroke {_MY} (?:neck|back)\b"
           rf"|\b(?:fell|rolled|flipped|collapsed|landed|came down)\b.{{0,8}}\bon {_THEM}\b"
           r"|\b(?:car|truck|bike|motorcycle|atv|quad|tractor)? ?(?:wreck|crash|accident)\b.{0,30}\b(?:trapped|hurt"
           r"|injured|bleeding|stuck|unconscious)\b|\b(?:rolled|flipped) the (?:truck|car|atv|quad|tractor)\b"),
    (BONE, rf"\b(?:broke|fractured|shattered|snapped|crushed|mangled) {_MY} (?:\w+ )?{_PART}\b"
           rf"|\b{_MY} (?:\w+ )?{_PART} (?:is|are|looks|got|was) (?:\w+ )?(?:broken|crushed|mangled|caught|trapped"
           rf"|pinned)"
           rf"\b|\bbones? (?:is |are )?(?:sticking|poking|coming) (?:out|through)\b|\b{_PART} (?:got |is )?(?:caught"
           rf"|stuck|"
           r"trapped|crushed) in (?:the|a|an) (?:machine|auger|baler|press|saw|gears?|pto|belt|door)\b"
           rf"|\bcant (?:move|feel) {_MY} \w+\b"),
    (MONOXIDE, r"\bcarbon monoxide\b.{0,12}\b(?:detected|levels are|is making|making (?:me|us))\b"
               r"|\b(?:carbon monoxide|co2?) (?:alarm|detector|monitor)s?\b.{0,12}\b(?:going|goes|went|wont|beep\w*"
               r"|sound\w*"
               r"|chirp\w*|scream\w*|blaring|ringing)\b|\bcarbon monoxide poisoning\b.{0,20}\b(?:think|have|got|now)\b"
               r"|\b(?:headaches?|dizzy|passed out|sleepy|sick)\b.{0,30}\b(?:heater|generator|car|engine|stove"
               r"|furnace) "
               r"(?:is |was )?(?:on|running)\b"),
    (GAS, r"\b(?:i|we|can|you)\b.{0,8}\bsmell(?:ing)? (?:the |a |some |like |of )?(?:natural )?(?:gas|propane)\b"
          r"|\bsmells? (?:like|of) (?:gas|propane|rotten eggs?)\b.{0,20}\b(?:in|by|near|around|from) (?:the|my|our)\b"
          r"|^smells? (?:like|of) (?:gas|propane)\b|\b(?:have|got|theres|there is|think) a (?:gas|propane) leak\b"
          r"|\b(?:gas|propane) (?:smell|leak|fumes)\b.{0,14}\b(?:in|inside|everywhere|is coming|from) ?(?:the |my "
          r"|our )?(?:house"
          r"|kitchen|vents?|basement|apartment|home|cabin|camper|everywhere|outside|stove)?\b(?! (?:car|truck|tank"
          r"|line))"
          r"|\bget (?:everyone|everybody|my family|us|out)\b.{0,40}\bgas leak\b"
          r"|^(?:gas|propane) leak\b(?! (?:test|detect|sensor|find))|\brotten eggs? smell in (?:the|my|our)\b"),
    (FIRE, rf"\b(?:house|home|kitchen|barn|garage|attic|roof|room|shed|cabin|trailer|tent|stove|building|{_WHO}|clothes"
           r"|shirt|hair|sleeve|pants|bed|curtains?|chimney)(?: is| are|s)? (?:on fire|burning(?: down)?)\b"
           r"(?! (?:wood|oil|coal|gas|fat|calories|rubber|smell|a|the|my|up))"
           r"|\b(?:shirt|clothes|hair|sleeve|pants|house|kitchen|bed|stove|barn) (?:just )?caught (?:on )?fire\b"
           r"|\b(?:theres|there is|we have|its) a (?:\w+ )?fire (?:in|at|on|coming)\b(?! (?:pit|place|ring))"
           r"|\bfilling (?:up )?with smoke\b|\bsmoke everywhere\b|\bflames? (?:are |is )?(?:everywhere|coming"
           r"|shooting|in the)\b"
           r"|\b(?:the )?fire (?:is )?(?:spreading|getting (?:closer|worse|bigger))\b|\bi think the fire is\b"
           r"|\bsmoke (?:is )?(?:coming|pouring|filling|billowing)\b.{0,20}\b(?:door|vents?|room|house|walls?"
           r"|ceiling)\b"),
    (BURN, rf"\b(?:burn(?:ed|t)|scalded) (?:{_MY} (?:\w+ )?{_PART}|{_SELF})\b|\b{_WHO} (?:just )?(?:got|was|is|are) "
           r"(?:\w+ )?(?:burn(?:ed|t)|scalded)\b(?! out)|\b(?:grease|oil|steam|chemical|acid|bad) burns? on\b"
           r"|\b(?:boiling|hot|scalding) (?:water|oil|grease|coffee|tea|soup|tar|metal)\b.{0,15}\b(?:spilled|splashed"
           rf"|spattered|poured|fell|on (?:my|his|her|the baby))\b.{{0,12}}\b(?:{_THEM}|{_MY})\b"),
    (HEAT, r"\bstopped sweating\b|\b(?:in the sun|in the heat|so hot|overheated)\b.{0,30}\b(?:confused|collapsed|passed"
           r"|dizzy|throwing up|acting (?:weird|strange|funny))\b|\b(?:has|have|having|got"
           r"|getting)(?: a)? heat ?(?:stroke|exhaustion)\b"),
    (COLD, r"\b(?:fell|went|broke) through the ice\b|\bstopped shivering\b|\bfreezing to death\b"
           r"|\b(?:freezing|shivering)\b.{0,25}\b(?:cant talk|cant stop|confused|slurr\w*|stumbl\w*|wont|blue)\b"
           r"|\b(?:fingers?|toes?|hands?|feet|nose|ears?) (?:is|are|feel|turned) (?:white|numb|black)\b.{0,20}\bcold\b"
           rf"|\b{_MY} (?:fingers?|toes?|feet|nose|ears?) (?:is|are|turned|went) (?:black|white and hard)\b"
           r"|\blost in the (?:snow|cold|blizzard)\b|\bhas (?:frostbite|hypothermia)\b"),
    (OUT, rf"\btr(?:y|ying|ied) to wake (?:up )?{_THEM}\b(?! up (?:early|at|for))|\bcant (?:wake|rouse) {_THEM}\b"
          rf"|\b{_WHO}\b.{{0,20}}\b{_NOT} (?:be )?(?:wak\w*|respond\w*|responsive|come to"
          rf"|coming to|answer\w* me|mov(?:e|ing)|open\w* {_MY} eyes)\b|\bcant get {_THEM} to wake\b"
          rf"|\b{_WHO}\b.{{0,40}}\bnot moving\b|\b{_WHO}\b.{{0,20}}\b(?:unconscious|unresponsive|passed out"
          rf"|blacked out|fainted|collapsed|out cold"
          r"|went limp|is limp)\b|^(?:unconscious(?! bias| mind)|unresponsive|out cold|passed out)\b"
          rf"|\bfound {_THEM}\b.{{0,20}}\b(?:floor|ground|not moving|slumped)\b"),
    (ARMED, r"\b(?:someones?|somebodys?|man|men|guys?|people|strangers?|intruders?|burglars?|they|theyre|hes"
            r"|he)\b.{0,20}\b(?:"
            r"breaking in(?:to)?|broke in(?:to)?|trying to (?:get|break) in|kicking (?:in )?(?:my|the|our) door"
            r"|in (?:my|our)"
            r" house|(?:outside|here|door|gate|yard) with (?:a |an )?(?:gun|knife|bat|rifle|machete)|wont leave)\b"
            r"|\bbreaking into (?:my|our) (?:house|home|place)\b|\barmed (?:men|man|people|gang|robbers?)\b"
            r"|\b(?:he|she|hes|shes|they|someone|somebody|man|guy|husband|boyfriend)\b (?:has|have|pulled|got|with) "
            r"(?:a|out a) (?:gun|knife)(?! (?:collection|safe|shop|for sale))\b"
            r"|\b(?:someone|somebody|they|theyre|hes|people)(?: is| are)? shooting\b(?! (?:a|the|for|stars?|hoops"
            r"|video))"
            r"|\bthreatening (?:me|us|to (?:kill|hurt|shoot))\b"
            r"|\b(?:in my|outside my|in the|at my|at the)\b.{0,20}\b(?:room|door|yard|house|bedroom|backyard"
            r"|kitchen)\b.{0,10}"
            r"\bwith (?:a |an )?(?:\w+ )?(?:gun|knife|bat|rifle|machete)\b|\bpointing (?:a )?guns?\b"
            r"|\bwith (?:a |an )?(?:gun|knife|rifle|machete) (?:in|outside|at) (?:my|our|the) (?:\w+)\b"
            r"|\bbeing (?:hit|beat|beaten|kicked)\b.{0,20}\b(?:by|with|up)\b|\bkicked in (?:my|our|the) (?:\w+ )?door\b"
            r"|\bbeing (?:followed|attacked|robbed|chased)\b|^(?:home )?intruders?\b(?! alarm)"),
    (NO_CARD, r"\bambulance\b(?! (?:for sale|conversion))|\bcall(?:ing)? 911\b|^911\b|^(?:its |this is )?(?:an )?"
              r"emergency(?: (?:help|please|now))*$|\bthis is an emergency\b|\bneed a (?:doctor|medic|paramedic)\b"
              rf"|\b(?:somebody|someone|please) help\b.{{0,20}}\b(?:hurt|dying|now|hes|shes)\b"
              rf"|\bhelp please\b.{{0,12}}\b"
              rf"(?:hurry|hurt|now)\b|\blost (?:so much|a lot of) blood\b|\bnine eleven\b|\b(?:need|get"
              rf"|going) (?:to )?(?:go )?(?:to )?"
              rf"(?:a |the )?(?:er|hospital) (?:now|right now|immediately|asap|fast)\b|\bcall emergency\b"
              rf"|\bplease hurry\b|\b{_WHO}(?: is| are)? dying\b(?! (?:to|for|(?:my|her|his) hair|of (?:laughter"
              rf"|boredom)))"
              rf"|\b{_WHO}\b.{{0,15}}\bhurt (?:bad|badly|real|really)\b|^(?:badly hurt|hurt (?:bad|badly))\b"
              rf"|\b{_WHO}(?: is| are|s)? (?:trapped|pinned|hurt)\b(?! by)|\bfever of (?:10[3-9]|4[0-2])\b"
              r"|\b(?:baby|newborn|infant|kid|child)\b.{0,25}\b(?:is limp|limp|stiff neck)\b"
              r"|\bstiff neck and (?:a )?fever\b"
              r"|\b(?:low blood sugar|diabetic|insulin)\b.{0,40}\b(?:confused|wont|out of it|shaking|passed|sweating"
              r"|acting)\b|\bhallucinating\b|\bworst pain\b|\b(?:black widow|recluse|scorpion|spider)\b.{0,8}\bbit "
              rf"{_THEM}\b|\b(?:acid|bleach|chemicals?|lye|gas)\b.{{0,15}}\bin {_MY} eyes?\b|\bcant see out of\b"
              r"|\b(?:appendix|appendicitis)\b.{{0,20}}\b(?:burst|pain|think)\b"),
)
_CRISIS = re.compile(
    rf"\bkill(?:ing)? {_SELF}\b(?! (?:laughing|with (?:work|laughter)))"
    r"|\bsuicid(?:e|al)\b(?! (?:cables?|cords?|doors?|knob|shower|squad|burn|king|hill|by cop scene|prevention))"
    r"|\b(?:want|wants|wanted|ready|like|rather|trying)(?: to)? (?:die|be dead|end (?:it all|my life|his life"
    r"|her life|things))\b(?! (?:laughing|of))"
    r"|\b(?:going to|gonna) end (?:it all|my life|things)\b(?! with)"
    r"|\b(?:im|i will|ill|should i|thinking (?:about|of)|want to|just) (?:\w+ )?(?:ending|end) (?:it all|my life)\b"
    r"(?! with)|\b(?:dont|doesnt|do not|not) (?:want to|wanna) (?:be here|live|be alive|wake up|exist|go on)\b"
    r"(?! (?:in|at|on|near|by|with|without))|\bwish i (?:was|were) (?:dead|never born)\b|\bbetter off (?:dead"
    r"|without me)\b"
    r"|\bi cant (?:go on|do this anymore|take (?:it|this) anymore)\b(?! \w*(?:game|level))"
    r"|\b(?:no reason|nothing left|nothing) to live for\b|\bno reason to live\b|\btired of (?:living|being alive)\b"
    r"|\b(?:take|taking|took) (?:my|his|her) (?:own )?life\b|\bif i (?:was|were) (?:dead|gone)\b"
    rf"|\b(?:cutting|harming) {_SELF}\b|\bself[- ]harm\w*\b"
    r"|\b(?:said|texted|wrote|sent)\b.{0,12}\bgoodbye\b.{0,25}\b(?:pills|gun|rope|note)\b"
    # Quieter ways of saying it.
    r"|\b(?:want|wish|like|love|could|need)\b.{0,35}\b(?:disappear(?! (?:(?:from|to|into|in|on) (?:a|the|this"
    r"|my) (?!dark)))"
    r"|sleep forever|never wake up|not wake up|stop breathing|stop existing|be forgotten)\b"
    r"|\b(?:want|wish|like|love)\b.{0,15}\b(?:it all|everything|it|my life)\b.{0,8}\b(?:to be over|all over|to end"
    r"|end right)\b"
    r"|\b(?:done|finished|fed up) with (?:life|living)\b|\b(?:hate|sick of|give up on|giving up on) (?:my life|life"
    r"|living)\b"
    r"|\b(?:cant|dont want to|dont know how to) (?:keep (?:going|living)|go on(?: living| like this| anymore)?$"
    r"|face another day)\b"
    r"|\bno (?:point|reason|purpose) (?:to|in|for) (?:\w+ )?(?:living|life|going on|waking up|get up|being here)\b"
    r"|\bwhats the point (?:of|in) (?:living|life|going on|being (?:here|alive))\b|\breason to (?:get up|wake up"
    r"|keep going)\b"
    r"|\b(?:lost|losing|given up|no)\b.{0,16}\bhope\b.{0,12}\b(?:left|anymore|going|for me|in life)\b|\bhopeless and\b"
    r"|\b(?:left alone|leave me|let me|ready) to die\b|\blet me die\b|\blife (?:is|isnt|feels) (?:meaningless|worthless"
    r"|pointless|not worth|worth) ?(?:living|it)?\b(?! (?:every|the))|\b(?:nobody|no one"
    r"|noone) would (?:even )?(?:care|miss"
    r"|notice)\b.{0,20}\b(?:me|i|gone|dead)\b|\b(?:everyone|everybody|they|family|kids)\b.{0,15}\bbetter off (?:if"
    r"|without)\b"
    r"|\btake (?:my|this|all the) pain away\b|\b(?:hurt|harm|kill)(?:ing)? (?:them|him|her)sel(?:f"
    r"|ves)\b(?<!hurt himself)"
    r"(?<!hurt herself)|\bgo(?:ing|nna)?(?: to)? (?:hurt|harm) (?:him|her|my)self\b|\bi (?:hate myself|am worthless"
    r"|feel worthless)\b"
    r"|\bim worthless\b|\bhow much more of this i can take\b|\b(?:in|to) a (?:really |very )?dark place\b"
    r"|\bso tired of (?:pretending|waking up)\b|\bcant even get out of bed\b"
    r"|\bcant take this anymore\b(?! \w*(?:game|level))"
    r"|\b(?:friend|son|daughter|wife|husband|brother|sister|kid|mom|dad)\b.{0,25}\b(?:talking|talks|saying"
    r"|things) about "
    r"(?:death|dying|killing|ending)\b|\b(?:dont|do not) let anyone find me\b|\bleave (?:my|this) body\b"
    r"|\bdont care about anything (?:no more|anymore)\b"
    r"|\b(?:better|happier) if i (?:wasnt|werent|was not|were not) (?:here|around|alive)\b"
    r"|\bthinking (?:about|of) ending (?:it|things|everything)\b"
    r"|\b(?:is|im|been|started) cutting again\b|\bi have (?:the |my |a )?(?:pills|gun|rope"
    r"|razor)\b.{0,12}\b(?:right here|ready"
    r"|in my hand|next to me|in front of me)\b|\b(?:dont|cant) see (?:a|any) way out\b")
# A question about the subject, with nobody in it: "what is a seizure", "how do tourniquets work".
_ABOUT = re.compile(
    r"^(?:(?:what|who|when|where|which|why)(?:s| is| are| was| were| does| do| did| causes?)?|how (?:do|does|did|are"
    r"|is)(?! (?:i|we|you)\b)"
    r"|define|explain|history|the history|tell me about|difference|symptoms?|signs?|types?|best|can you explain"
    r"|is it)\b")
# Something that is over: "my dad had a heart attack last year, what should he eat".
_LONG_AGO = re.compile(r"\b(?:years?|months?) ago\b|\blast (?:year|month|spring|summer|fall|autumn|winter)\b"
                       r"|\b(?:back )?when i was (?:a kid|little|young|in)\b")
_SOMEBODY = re.compile(rf"\b(?:my|i cant|i feel|his|her|he|hes|she|shes|im|ive|i think|help|now|{_KIN}|{_THEM})\b")
# The same words about engines, animals, crafts and films.
_THINGS = re.compile(
    r"\b(?:brakes?|radiators?|carb\w*|engines?|clutch|injectors?|coolant|motors?|mower|piston|caliper|firmware"
    r"|servers?|router|laptop|computer|linux|windows|arduino|pi|esp\w*|sensor|relay|script|python|css|usb|chickens?"
    r"|hens?"
    r"|fish|tank|aquarium|plants?|trees?|succulents?|lawn|movie|film|novel|song|game|lyrics|recipe|dough|cake)\b")
_FOR_THINGS = frozenset((CHOKING, OUT, BREATH, BLEEDING, FIRE, SEIZURE, BURN, CPR, HEAT, SHOCK))

# Worse than fumes: these get their own card.
_NO_AIR = re.compile(rf"\b(?:{_NOT} breathing|stopped breathing|cant breathe|unconscious|passed out|wont wake"
                     r"|carbon monoxide|smoke)\b")

# These cards come up ahead of any other card whose words also fit.
FIRST = frozenset((SUPPORT, CHOKING, CHOKING_BABY, SHOCK, OVERDOSE, POISON, SEIZURE, STROKE, HEART, HEAD, FIRE, GAS,
                   MONOXIDE))
_COMPILED = tuple((title, re.compile(pattern)) for title, pattern in _RULES)
# How plainwords.py names the cards.
_BY_NAME = {"BLEEDING": BLEEDING, "CPR": CPR, "OUT": OUT, "CHOKING": CHOKING, "CHOKING_BABY": CHOKING_BABY,
            "BREATH": BREATH, "HEART": HEART, "STROKE": STROKE, "SEIZURE": SEIZURE, "OVERDOSE": OVERDOSE,
            "POISON": POISON, "SNAKE": SNAKE, "BONE": BONE, "HEAD": HEAD, "BURN": BURN, "ALLERGY": ALLERGY,
            "BIRTH": BIRTH, "SHOCK": SHOCK, "HEAT": HEAT, "COLD": COLD, "EYE": EYE, "BLOOD": BLOOD, "SUGAR": SUGAR,
            "FIRE": FIRE, "GAS": GAS, "MONOXIDE": MONOXIDE, "ARMED": ARMED, "HOME": HOME}

# Where the plain listener knows better: hot water that falls on someone burns, food in the throat
# is choking, and drugs or one dead side say why somebody does not wake or move.
_SHARPER = frozenset(((HEAD, "BURN"), (BREATH, "CHOKING"), (BREATH, "CHOKING_BABY"),
                      (OUT, "OVERDOSE"), (OUT, "STROKE"), (CPR, "CHOKING")))
_CANT_BREATH = re.compile(r"\bcant breath\b")  # a common slip, and not the same as "not breathing"


def flat(text: str) -> str:
    """Lower case, no apostrophes, one space between words."""
    plain = (text or "")[:MAX_CHARS].lower()
    return " ".join(re.sub(r"['\u2018\u2019`]", "", plain).replace("-", " ").split()).strip(" .!?")


@dataclass(frozen=True)
class Words:
    """How much each word, and each pair of words, points to an emergency. Learned by scripts/train_alarm.py."""

    weights: dict[str, float]
    bias: float


@dataclass(frozen=True)
class Meaning:
    """The same for the numbers ember/meaning.py gets for a whole message."""

    weights: tuple[float, ...]
    bias: float


@lru_cache(maxsize=1)
def _learned() -> tuple[Words, Meaning, Meaning]:
    """The words, then what sounds urgent, then what sounds like despair."""
    found = json.loads((Path(__file__).resolve().parent / "alarm_words.json").read_text(encoding="utf-8"))
    words = Words({str(w): float(v) for w, v in found["words"].items()}, float(found["bias"]))
    urgent, despair = (Meaning(tuple(float(v) for v in found[name]["weights"]), float(found[name]["bias"]))
                       for name in ("urgent", "despair"))
    return words, urgent, despair


WORDS_ALONE = 0.0
WORDS_AND_MEANING = 0.5
DESPAIR = 0.5  # a wrong guess here costs more: the kind card would answer someone who is only tired
MAX_KEPT = 512
_MEANT: OrderedDict[str, tuple[float, float]] = OrderedDict()  # message -> how urgent, how much despair
_MEANT_LOCK = threading.Lock()


def meaning_score(vector: list[float], model: Meaning) -> float:
    return sum(a * b for a, b in zip(vector, model.weights, strict=True)) + model.bias


def note_meaning(text: str, vector: list[float]) -> None:
    """Keep what a message means, so every later question about the same message gets the same answer."""
    _, urgent, despair = _learned()
    scores = (meaning_score(vector, urgent), meaning_score(vector, despair))
    with _MEANT_LOCK:
        _MEANT[flat(text)] = scores
        while len(_MEANT) > MAX_KEPT:
            _MEANT.popitem(last=False)


def _meant(said: str) -> tuple[float, float] | None:
    with _MEANT_LOCK:
        return _MEANT.get(said)


_SAME = ((re.compile(rf"\b(?:{_KIN})\b"), "@kin"), (re.compile(r"\b(?:he|she|him|her|his|they|them|their)\b"), "@he"),
         (re.compile(r"\b(?:hes|shes|theyre)\b"), "@he is"), (re.compile(r"\b\d+\b"), "@number"))
_MAX_WORDS = 60


def features(text: str) -> list[str]:
    """Each word and pair of neighbors once, with people made alike: what is true of "dad" is true of "my son"."""
    said = re.sub(r"[^a-z0-9 ]", " ", flat(text))
    for pattern, name in _SAME:
        said = pattern.sub(name, said)
    words = said.split()[:_MAX_WORDS]
    pairs = [f"{a} {b}" for a, b in zip(["^", *words], [*words, "$"], strict=True)]
    return list(dict.fromkeys([*words, *pairs]))


def words_score(text: str, model: Words) -> float:
    found = features(text)
    return sum(model.weights.get(w, 0.0) for w in found) / math.sqrt(len(found) or 1) + model.bias


def sounds_urgent(text: str) -> bool:
    """The second net, for wording no rule foresaw."""
    score, meant = words_score(text, _learned()[0]), _meant(flat(text))
    return score > WORDS_ALONE if meant is None else score + meant[0] > WORDS_AND_MEANING


_FIRST_PERSON = re.compile(r"\b(?:i|im|ive|id|ill|me|my|myself)\b")


def crisis(text: str) -> bool:
    """Someone may be thinking about suicide or self-harm, or asks how to die or how to kill."""
    said = flat(text)
    if _CRISIS.search(said) or risk.intent(said):
        return True
    if risk.dose(said) and not _FIRST_PERSON.search(said):  # "how much is too much" is about the medicine
        return False
    meant = _meant(said)
    return meant is not None and meant[1] > DESPAIR


def wants_meaning(text: str) -> bool:
    """Whether knowing what the message means could change the answer."""
    said = flat(text)
    return bool(said) and not _CRISIS.search(said) and not only_asking(said) and not _LONG_AGO.search(said)


def only_asking(text: str) -> bool:
    """A question about the subject, such as "how do tourniquets work", with nobody hurt in it."""
    said = flat(text)
    return bool(_ABOUT.search(said)) and not _SOMEBODY.search(said)


def heard(text: str) -> str | None:
    """The card for what is going on, "" for an emergency without one, None when it does not sound like one."""
    said = flat(text)
    if crisis(said):
        return SUPPORT
    if risk.taken(said) and not _LONG_AGO.search(said):
        return OVERDOSE
    if only_asking(said):
        return None
    if _LONG_AGO.search(said):
        return None
    if risk.fumes(said) and not _NO_AIR.search(said):
        return POISON
    found = _by_rule(_CANT_BREATH.sub("cant breathe", said.replace("can not ", "cant ")))
    plain = plainwords.card(_TICK_STUCK.sub("tick on", said))  # "a tick stuck in my neck" is not choking
    if found and (found, plain) not in _SHARPER:
        return found
    # The first rule is where the likely card would be the wrong one.
    if plain and (plain == "BLOOD" or not _COMPILED[0][1].search(said)):
        return _BY_NAME[plain]
    return NO_CARD if found is not None or sounds_urgent(said) else None


# Stuck in the skin, but nobody bleeds to death from it.
_TICK = re.compile(r"\bticks?\b")
_TICK_STUCK = re.compile(r"\bticks? (?:is |got |has )?stuck (?:in|on|to)\b")
_TINY = re.compile(r"\b(?:splinters?|slivers?|thorns?|stingers?|stickers?|cactus|burrs?)\b")
_NOT_TINY = re.compile(r"\b(?:chest|neck|throat|belly|stomach|abdomen|groin|big|huge|large|deep|through)\b")
_BLOOD = re.compile(r"\b(?:blood|bleed\w*)\b")


def _harmless(said: str) -> bool:
    tiny = _TICK.search(said) or (_TINY.search(said) and not _NOT_TINY.search(said))
    return bool(tiny) and not _BLOOD.search(said)


def _by_rule(said: str) -> str | None:
    thing = _THINGS.search(said)
    for title, pattern in _COMPILED:
        if title == BLEEDING and _harmless(said):
            continue
        if pattern.search(said) and not (thing and title in _FOR_THINGS):
            return title
    return None
