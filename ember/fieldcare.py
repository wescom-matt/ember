"""Short, checked first-aid cards that Ember shows before the model starts writing.

Small models have refused these questions or got a dose badly wrong with the right page in front of them, so the
steps that matter most do not depend on them. Every number here is from the books named on the card. The cards are
plain data: edit the text freely, but check it against the source again.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from ember import alarm, nohelp, risk
from ember.followup import about_computers

HELP = "If any trained help or a radio, phone or satellite contact can be reached, use it as well."


@dataclass(frozen=True)
class Card:
    title: str
    asks: str
    steps: tuple[str, ...]
    source: str
    unless: str = r"(?!)"
    kind: str = "Field card"
    note: str = HELP
    more: tuple[tuple[str, str], ...] = ()  # checked answers to likely follow-ups: (what is asked, answer)
    gentle: bool = False  # for someone in despair: plain paragraphs, and the model adds nothing to it


_BODY = (r"(?:hands?|arms?|forearms?|fingers?|legs?|foot|feet|face|skin|chest|back|thighs?|wrists?|ankles?|shins?|"
         r"ribs?|collar ?bones?|child|kid|baby|son|daughter|wife|husband|friend|someone|person|man|woman|me|myself)")

CARDS: tuple[Card, ...] = (
    Card("not breathing or no pulse",
         r"\b(not|isn'?t|stopped|stops|no longer) breathing\b|\bno pulse\b|\bcpr\b|\bcardiac arrest\b"
         r"|\bdrown(ed|ing)\b(?! (in (debt|work|paper\w*|email\w*)|succulents?|plants?|my plants))",
         ("Lay them flat on their back on something firm.",
          "Push hard and fast in the middle of the chest: 2 inches (5 cm) deep, 100 to 120 pushes a minute. "
          "Let the chest come all the way up each time.",
          "If you can give breaths: 30 pushes, then 2 breaths with the head tilted back and the nose pinched. "
          "For a child or a drowning, breaths matter most: start with them.",
          "Use a defibrillator (AED) at once if there is one. Swap who is pushing every 2 minutes."),
         "US Army ATP 4-02.11 and MedlinePlus"),
    Card("severe bleeding",
         r"\b(won'?t stop|can'?t stop|heavy|severe|badly|spurt\w*|gush\w*|pouring)\b.{0,40}\b(bleed\w*|blood)\b"
         r"|\b(bleed\w*|blood)\b.{0,40}\b(won'?t stop|will not stop|heavily|badly|spurt\w*|gush\w*|pouring)\b"
         r"|\b(deep|bad) (cut|gash|wound|stab)\b|\bgunshot wound\b|\bstab wound\b|\btourniquets?\b",
         ("Press hard, straight on the wound, with a clean cloth and your full weight. Do not lift it to look for "
          "10 minutes. Pack a deep wound tightly with cloth or gauze and keep pressing.",
          "If blood spurts, or soaks through on an arm or leg, put on a tourniquet now: a band at least 2 "
          "inches wide "
          "(never cord or wire), 2 to 4 inches above the wound and not over a joint. Twist it tight with a "
          "stick until "
          "the bleeding stops, tie the stick down, and write down the time. It will hurt.",
          "Do not loosen it now and then. If help is hours away, then within 2 hours pack and bandage the wound "
          "firmly and ease the tourniquet off slowly; tighten it again if it bleeds. Leave it on if it has been "
          "on for over 6 hours.",
          "Lay them flat and keep them warm. When the bleeding has stopped for good, wash the wound with plenty of "
          "clean water, cover it, and check it every day for infection."),
         "US Army ATP 4-02.11 and First Aid for Soldiers",
         more=((r"\btourniquet\b.{0,120}\b(hours?|loosen\w*|hurts?|pain\w*|take (it )?off|remove|how long)\b"
                r"|\b(loosen\w*|take off|remove)\b.{0,60}\btourniquet\b",
                "Pain is expected and is not a reason to loosen it. What matters is how long it has been on.\n"
                "- **Under 2 hours:** pack the wound tightly, bandage it firmly, then ease the tourniquet off slowly. "
                "Leave it loose in place. If it bleeds, tighten it again.\n"
                "- **2 to 6 hours:** this is a job for trained help if any can reach you before 6 hours. If none can, "
                "try it once, the same slow way. If it bleeds, tighten it and leave it on.\n"
                "- **Over 6 hours:** leave it on. Letting it go now can stop the heart.\n"
                "Never loosen it every so often to let blood through."),),
         unless=r"\bbleed\w*\b.{0,20}\b(brakes?|radiator|air|coolant|fuel|injectors?|lines?|valve|system)\b"),
    Card("dehydration from diarrhea or vomiting",
         r"\b(re-?hydrat\w*|dehydrat\w*|o\.?r\.?s\.?)\b.{0,80}\b(drink|solution|salts?|sugar|child|baby"
         r"|diarrh\w*|vomit\w*"
         r"|mix|make|recipe)\b|\bdiarrh\w*\b|\bcholera\b"
         r"|\b(has|have|having|had|got|gets|getting|with) (the )?(runs|trots|squirts)\b(?! (of|for|in|on)\b)"
         r"|\b(watery|runny|loose) (poops?|stools?|bowels?)\b"
         r"|\b(make|making|mix|home-?made) (an? )?(oral )?rehydrat\w*",
         ("Mix 1 liter (about 1 quart) of clean water, 6 level teaspoons of sugar and half a level teaspoon of salt. "
          "Taste it: it must be no saltier than tears. Too much salt is dangerous. Make it fresh each day.",
          "Give a sip every minute or two. After every loose stool: under 2 years, 1/4 to 1/2 cup (50 to 100 ml); "
          "2 to 10 years, 1/2 to 1 cup (100 to 200 ml); older, as much as they want.",
          "If they vomit, wait 10 minutes and start again more slowly. Keep breastfeeding, and keep giving food.",
          "Danger signs: very sleepy, cannot drink, sunken eyes, no urine for 6 hours, blood in the stool. "
          "Keep the sips going all the time, by spoon if you must."),
         "WHO's cholera advice (2026) for the drink's amounts (Where There Is No Doctor, 2011, uses 8 teaspoons of "
         "sugar), with CDC advice",
         more=((r"\b(honey|molasses|syrup|brown sugar|raw sugar|no sugar)\b",
                "Honey, molasses or raw sugar can take the place of the sugar: 6 level teaspoons to a liter, with the "
                "same half level teaspoon of salt. Do not leave the salt out. Never give honey to a baby under 1 "
                "year."),
               (r"\b(vomit\w*|throw\w* (it )?(all )?up|threw (it )?up|keep\w* (it|anything) down|puk\w*)\b",
                "Do not stop the drink. Not all of it comes back up. Wait 10 minutes, then give one small sip, about a "
                "teaspoon, every few minutes, and go up slowly as it stays down.")),
         unless=r"\b(dehydrat\w*)\b.{0,40}\b(food|fruit|meat|jerky|vegetables?|herbs?|filament)\b|\bdehydrator\b"),
    Card("snakebite",
         r"\b(snake ?bites?|bit(ten)?\b.{0,30}\b(snake|rattler|rattlesnake|copperhead|cottonmouth|viper)"
         r"|(snake|rattler|rattlesnake|copperhead|cottonmouth|viper)\b.{0,20}\b(bit|bite|bites|bitten))\b",
         ("**Get out of its reach,** a few steps back, and stay calm. Do not try to catch it or kill it. Even a dead "
          "snake can bite.",
          "Take off rings, watches, and tight clothes and shoes now, before the swelling starts.",
          "Keep the limb still in a loose splint, at about heart level: not raised high, not hanging down. **Coral "
          "snake:** keep it below the heart.",
          "Wash the bite gently with soap and water. Do not soak it. Cover it with a clean, dry dressing, not tight.",
          "Mark the edge of the swelling with a pen and write the time beside it. Mark it again every 15 to 30 "
          "minutes.",
          "Watch their breathing and pulse. Throwing up, very drowsy or passed out: roll them onto their side. If "
          "breathing stops, start CPR.",
          "**Do not cut it, suck it or use a suction kit. No tourniquet, no tight band and no wrap. No ice.** No "
          "alcohol, coffee or other stimulants, no aspirin or ibuprofen, and no home-made cures.",
          "**Rattlesnake, copperhead, cottonmouth:** burning pain and swelling, then bruises and blisters. The "
          "danger is "
          "dying flesh, bleeding and shock. **Coral snake:** little pain at first. Hours later come drooping eyelids, "
          "blurred vision, slurred speech and trouble swallowing, then weakness that spreads until they cannot "
          "breathe.",
          "Antivenom is the only cure, so getting to it comes first if there is any. Best is being carried. If you are "
          "alone, rest first, then walk out slowly with stops. Do not run."),
         "MedlinePlus, US Army ATP 4-02.11, CDC, and the Wilderness Medicine Course"),
    Card("heat stroke",
         r"\bheat ?-?stroke\b|\b(stopped|not|no longer) sweating\b|\b(heat|hot|sun)\b.{0,60}\b(confus\w*"
         r"|collaps\w*|passed out"
         r"|unconscious)\b|\b(confus\w*|collaps\w*|passed out|unconscious)\b.{0,60}\b(heat|hot|sun)\b",
         ("Cool them now; every minute counts. Shade, clothes off, and into cold water up to the neck if there "
          "is any "
          "(hold the head up). A stream, a trough, or a tarp with water in it will do.",
          "No water deep enough: soak them all over, keep fanning hard, and put ice or cold wet cloths on the neck, "
          "armpits and groin. Keep wetting them.",
          "Go on until they think clearly or start to shiver, often 10 to 20 minutes. Then stop, dry them, and "
          "watch: "
          "it can come back for 48 hours.",
          "Nothing by mouth while they are confused. Then small sips of lightly salted water. If they pass out, lay "
          "them on their side. Aspirin and other fever medicines do not help."),
         "US Army ATP 4-02.11, FM 3-05.70 and MedlinePlus"),
    Card("burns",
         r"\b(first|second|third|1st|2nd|3rd)[- ]degree burns?\b|\b(treat|bad|severe|blister\w*)\b.{0,30}\bburns?\b"
         rf"|\bburn(ed|t|s)?\b.{{0,20}}\b(my|his|her|their|the|on)\b.{{0,12}}\b{_BODY}\b|\bscald(ed|s)?\b",
         ("Cool it under cool, clean, running water for 20 minutes, even if it is up to 3 hours late. "
          "No ice, butter or oil. Take off rings and anything tight.",
          "Leave blisters whole. If they are broken, wash gently with soap and boiled, cooled water.",
          "Cover with a thin layer of clean petroleum jelly or antibiotic ointment, then a dressing that will not "
          "stick. Wrap fingers one by one. Change it every day, or sooner if it is wet or dirty.",
          "Keep the hand or limb raised, and move the joints several times a day so they do not stiffen. Drink "
          "plenty.",
          "Danger signs: bigger than the person's own palm several times over, white or leathery skin, burns to the "
          "face or all the way round a limb, spreading redness, pus, or fever."),
         "Where There Is No Doctor and MedlinePlus",
         r"\b(burn|burned|burnt)\b.{0,20}\b(cd|dvd|iso|firmware|bootloader|wood|fuel|oil|trace|board|component"
         r"|resistor)\b"),
    Card("infected wound",
         r"\b(wound|cut|bite|scratch|arm|leg|hand|foot|skin)\b.{0,60}\b(infect\w*|pus|red streaks?)\b"
         r"|\b(infect\w*|pus)\b.{0,40}\b(wound|cut|bite|scratch|sore)\b|\bred streaks?\b|\bblood poisoning\b"
         r"|\bsepsis\b",
         ("A red streak moving toward the body, or a fever, means the infection is spreading. Act today.",
          "Open it up to drain: soak off scabs, wash with soap and plenty of boiled, cooled water, and remove "
          "dirt and "
          "dead skin. Do not close it with stitches, tape or glue.",
          "Put hot, wet, clean cloths on it for 20 minutes, 4 times a day. Rest the limb, raised above the heart. "
          "Fresh clean dressing every day.",
          "A spreading infection needs an antibiotic. Usual adult dose, by mouth: cephalexin 500 mg 4 times a "
          "day, or "
          "amoxicillin 500 mg 3 times a day (cephalexin is better for skin), for 7 days. Finish them all. Not "
          "if ever "
          "allergic to penicillin or cephalosporins.",
          "Draw round the redness in pen with the time. If it passes the line after 2 days of antibiotics, or "
          "there is "
          "shaking, confusion or fast breathing, it is life-threatening: get out by any means."),
         "Where There Is No Doctor and MedlinePlus",
         r"\b(computer|server|laptop|malware|virus|plants?|tree|leaf|leaves|tomato\w*)\b"),
    Card("tooth abscess",
         r"\b(tooth|teeth|gum|dental)\b.{0,40}\b(abscess\w*|infect\w*|pus|swollen|swelling)\b"
         r"|\b(abscess\w*|infect\w*)\b.{0,30}\b(tooth|teeth|gum)\b|\btooth ?ache\b",
         ("Rinse with warm salt water many times a day, and hold warm cloths on the cheek. Clean any food out "
          "of the hole.",
          "If a soft, pus-filled bump shows on the gum, letting the pus out brings relief: open it with a "
          "sterile blade "
          "or needle, then rinse with warm salt water. Never cut into the cheek or a hard swelling.",
          "Pain: ibuprofen 400 mg every 6 hours with food, with or without acetaminophen 500 to 1,000 mg every "
          "6 hours "
          "(no more than 4,000 mg of acetaminophen a day).",
          "Antibiotic for adults: amoxicillin 1,000 mg twice a day for 5 days. If allergic to penicillin: "
          "erythromycin "
          "500 mg 4 times a day for 7 to 10 days. It calms the infection but does not cure the tooth: that takes "
          "a root canal or pulling it, or it will come back.",
          "Danger signs: swelling toward the eye or down the neck, trouble swallowing, breathing or opening the "
          "mouth, "
          "or fever. These can kill: get out by any means."),
         "Where There Is No Dentist (2024) and MedlinePlus"),
    Card("broken bone",
         rf"\b(broken?|broke|fractur\w*)\b.{{0,20}}\b(bones?|{_BODY})\b|\b(splint|splinting)\b"
         r"|\b(arm|leg|wrist|ankle|forearm|bone)\b.{0,20}\b(is|looks|might be|may be) (broken|fractured)\b",
         ("Check beyond the break: is there a pulse, warmth, feeling, and can they move the fingers or toes?",
          "Cover any open wound with a clean cloth. Do not push bone back in.",
          "Splint it as you found it. Straighten it, with one slow steady pull, only if there is no pulse beyond it.",
          "Use two stiff things (boards, branches, a rolled sleeping mat) long enough to hold the joint above "
          "and the "
          "joint below. Pad them well. Tie above and below the break, never over it. For a forearm, bend the "
          "elbow to "
          "90 degrees and add a sling.",
          "Check the pulse and feeling again, then every hour. Loosen the ties if it goes numb, cold or blue. "
          "Raise it "
          "and cool it for 20 minutes at a time. An arm usually needs about 6 weeks in a splint or cast, a leg "
          "longer."),
         "First Aid (FM 21-11) and Where There Is No Doctor",
         r"\b(broken?|broke)\b.{0,20}\b(back (light|door|cover)|hand ?(le|wheel|brake)|arm (cortex|board|chip)"
         r"|link|code)\b"),
    Card("making water safe",
         r"\b(bleach|chlorin\w*|purify\w*|disinfect\w*|sterili[sz]\w*|boil\w*"
         r"|make)\b.{0,60}\bwater\b.{0,30}\b(safe|drink\w*|gallons?)\b"
         r"|\bbleach\b.{0,50}\bwater\b|\bwater\b.{0,40}\b(bleach|purif\w*|disinfect\w*)\b|\b(purify"
         r"|disinfect)\w*\b.{0,20}\bwater\b"
         r"|\bclorox\b.{0,50}\bwater\b|\bwater\b.{0,50}\bclorox\b"
         r"|\b(creek|river|stream|pond|lake|rain) ?water\b.{0,40}\b(drink\w*|safe)\b"
         r"|\b(drink\w*|safe)\b.{0,40}\b(creek|river|stream|pond|lake|rain) ?water\b",
         ("Boiling is best: a full rolling boil for 1 minute, or 3 minutes above 5,000 feet.",
          "Or plain, unscented household bleach. For each gallon of clear water: 8 drops if the label says 6%, or "
          "6 drops if it says 8.25%. For a quart or liter: 2 drops. For 4 gallons: 1/3 teaspoon of 6%, or 1/4 "
          "teaspoon of 8.25%.",
          "Cloudy water: let it settle, strain it through a clean cloth, and use twice as many drops.",
          "Stir, and wait 30 minutes. It should smell faintly of chlorine. If not, add the same dose once more "
          "and wait "
          "15 minutes. If it still does not, find other water.",
          "Neither way removes fuel, pesticides, salt or metals."),
         "EPA Emergency Disinfection of Drinking Water, and CDC",
         more=((r"\b(strength|percent\w*|concentration|label|expired|how old|old bleach)\b",
                "If the label gives no strength, use the 6% amount: plain household bleach is usually 5 to 9%. Old "
                "bleach, "
                "or bleach kept warm, gets weaker. The smell test tells you: no faint chlorine smell after 30 minutes "
                "means add the same dose once more."),
               (r"\b(5|five)[- ]gal\w*|\b(10|ten)[- ]gal\w*|\b(55|fifty.five)[- ]gal\w*|\bbarrel\b|\bdrum\b",
                "Clear water, 6% bleach: 5 gallons, 40 drops (just under 1/2 teaspoon); 10 gallons, just under 1 "
                "teaspoon; 55 gallons, about 4 1/2 teaspoons. Twice that if it is cloudy. Some official sheets use "
                "up to "
                "twice as much; it tastes stronger.")),
         unless=r"\b(pool|hot tub|laundry|aquarium|fish tank|swim\w*)\b"
                r"|\b(?:build|make|making|scrounge|home ?-?made)\b.{0,80}\bfilt(?:er|ration)"
                r"|\bfiltration system\b"),
    Card("hypothermia",
         r"\bhypotherm\w*\b|\b(too cold|freezing|cold)\b.{0,50}\b(shivering|confus\w*|slurr\w*|stumbl\w*"
         r"|unconscious)\b",
         ("Get them out of wind and wet. Handle them gently: rough movement can stop a very cold heart.",
          "Wet clothes off, dry ones on. Insulate them all round, most of all from the ground, and cover the head.",
          "Warm the chest, armpits and groin with wrapped hot bottles or another person's body. Not the arms "
          "and legs "
          "first, and never rub them.",
          "If they are awake and swallow well: warm, sweet drinks. No alcohol.",
          "If they have stopped shivering, are confused or drowsy, it is severe. Check for breathing for a full "
          "minute "
          "before starting CPR, and do not give up until they are warm."),
         "US Army ATP 4-02.11 and the Marine Corps cold-weather courses"),
    Card("severe allergic reaction",
         r"\banaphyla\w*\b|\b(allerg\w*|sting|stung|bee|wasp|peanut)\b.{0,70}\b(throat|breath\w*|wheez\w*"
         r"|swelling up|swollen (face|tongue|lips))\b",
         ("Give epinephrine now if there is any: an auto-injector into the outer thigh, through clothes if needed. "
          "0.3 mg for an adult, 0.15 mg for a child of 33 to 66 pounds (15 to 30 kg). Do not wait to see if it "
          "passes.",
          "If it is no better after 5 to 15 minutes, give a second one.",
          "Lay them flat with the legs raised. If breathing is hard, let them sit up. Do not let them stand or walk.",
          "Scrape or pull out a bee sting at once. An antihistamine (diphenhydramine 25 to 50 mg for an adult) helps "
          "the itch but does not replace epinephrine.",
          "Watch for at least 12 hours: it can come back."),
         "US Army ATP 4-02.11 and MedlinePlus"),
)

_SICK = re.compile(
    r"\b(fever|wounds?|infect\w*|abscess\w*|rash|vomit\w*|sprain\w*|concussion|pneumonia|stitch(es)?|sutures?"
    r"|sutur\w+|childbirth|in labou?r|swollen|swelling|pain (reliever|relief|pills?|killers?)"
    r"|deliver\w* (a|the|my|our|her) baby"
    r"|(gives?|giving) birth|labor pains|appendicitis|frostbite|poison(ed|ing)|antibiotics?|first aid"
    r"|dislocat\w*|chest pain"
    r"|heart attack|stroke|seizures?|asthma|diabet\w*|kidney stones?|ear ?ache|pink ?eye|scabies|lice|worms"
    r"|tetanus|rabies"
    r"|tick bite|spider bite|blister\w*|bleeding|burns?|unconscious|medical)\b", re.IGNORECASE)
_NOT_SICK = re.compile(r"\b(plants?|tomato\w*|garden|soil|engine|brakes?|firmware|circuit|board|router"
                       r"|server|chickens?|cattle"
                       r"|goats?|dogs?|cats?|horses?|contract|policy)\b", re.IGNORECASE)
_RULES = ("Give the best steps someone with no medical training can do themselves with what is at hand, "
          "in the order to do "
          "them, with exact amounts only if the passages give them. Never refuse and never say you cannot give "
          "medical "
          "advice: no professional is coming, and a refusal could cost a life. ")
_SHOP_RULES = ("The card is right: do not repeat it or contradict it, and do not add numbers of your own. Add "
                "only what helps with "
               "this exact question, in at most 6 short points: tools, how to improvise what is missing, and "
               "mistakes to "
               "avoid. Use a passage only if it is about this same machine or part.")


def about_sickness(question: str) -> bool:
    """A question about a sick or hurt person, not an engine, a plant or an animal."""
    return bool(_SICK.search(question or "")) and not _NOT_SICK.search(question or "")


def _flat(question: str) -> str:
    return " ".join((question or "").split())[:2_000]


def _every_card() -> tuple[Card, ...]:
    from ember import (  # they use Card from here
        carecards,
        fevercards,
        homecards,
        huntcards,
        shopcards,
        survivalcards,
        urgentcards,
        watercards,
    )

    return (*urgentcards.CARDS, *carecards.HEALTH, *survivalcards.CARDS, *CARDS, *urgentcards.LAST, *homecards.CARDS,
            *carecards.FOOD, *shopcards.CARDS, *huntcards.CARDS, *watercards.CARDS,
            *fevercards.CARDS)


_SMALL = frozenset(("taking out a tick",))  # gives way to any emergency in the same message


def titled(title: str) -> Card | None:
    return next((card for card in _every_card() if card.title == title), None)


def _named(text: str) -> Card | None:
    """The first card whose own words are in the question."""
    for card in _every_card():
        if re.search(card.asks, text, re.IGNORECASE) and not re.search(card.unless, text, re.IGNORECASE):
            return card
    return None


def find(question: str) -> Card | None:
    """The card for an emergency or job the question is clearly about, or None. No lane ever hides one."""
    text = _flat(question)
    topic = alarm.heard(text)
    if topic in alarm.FIRST:
        return _right_poison(titled(str(topic)), text)
    card = _named(text)
    if topic and (card is None or card.title in _SMALL):
        card = titled(topic)
    return _right_poison(card, text)


def _right_poison(card: Card | None, text: str) -> Card | None:
    """Of the two poisoning cards, the one with charcoal only for pills or medicine and nothing else."""
    said = alarm.flat(text)
    if card is not None and card.title == alarm.POISON and risk.only_pills(said):
        return titled(alarm.OVERDOSE)
    if card is not None and card.title == alarm.OVERDOSE and risk.chemical(said):
        return titled(alarm.POISON)
    return card


CARD_ONLY = ("_Checked text only: models this size get amounts and steps wrong when they add to it. "
             "Ask a follow-up about your own situation, such as what you have on hand._")
_FOLLOW_UP = ("This chat has already shown the checked card below. If the question is about it, keep to the card: its "
              "amounts and steps are right, so never change them or give others, and do not write out a card of "
              "your own. If the card and the passages do not "
              "answer the question, say so plainly.")
_LOOK_BACK = 4  # answers
CHECKED = "Checked answer"
UNCHECKED = "_This part is the model's own and has not been checked. If it differs from the card, follow the card._\n\n"
_COMMON = {"with", "that", "this", "than", "then", "them", "they", "when", "what", "have", "from", "your", "will",
           "about", "make", "more", "some", "take", "give", "keep", "before", "after", "write", "does", "until", "into",
           "their"}


def _head(card: Card) -> str:
    return f"**{card.kind}: {card.title}**"


def sources(card: Card) -> str:
    return card.source + (f". {nohelp.HEAD}: from {nohelp.BOOKS}" if nohelp.steps(card.title) else "")


def show(card: Card) -> str:
    if card.gentle:
        *first, last = card.steps  # its closing question stays last
        text = "\n\n".join((_head(card), *first))
        return f"{text}\n\n{nohelp.shown(card.title, True)}{last}\n\n_{card.note}_\n\n"
    steps = "\n".join(f"{n}. {step}" for n, step in enumerate(card.steps, 1))
    return f"{_head(card)}\n\n{steps}\n\n{nohelp.shown(card.title)}_From {sources(card)}. {card.note}_\n\n"


def _more(card: Card, question: str) -> str:
    """The checked answers this card has for what is asked."""
    text = _flat(question)
    return "\n\n".join(answer for asks, answer in card.more if re.search(asks, text, re.IGNORECASE))


def lead(conn: sqlite3.Connection, conv_id: int, question: str) -> str:
    """The card to start this reply with. One that this chat has already shown is not shown again."""
    card, earlier = find(question), _earlier(conn, conv_id)
    if card is not None and card is not earlier and not _said(conn, conv_id, _head(card)):
        text = card_text(card.title, question)
        return text + UNCHECKED if poisoning(text) else text
    known = card or earlier
    extra = _more(known, question) if known else ""
    if known is None or not extra or _said(conn, conv_id, extra):
        return ""
    return f"**{CHECKED}: {known.title}**\n\n{extra}\n\n"


def card_text(title: str, question: str) -> str:
    """The whole card, with what it has for this question."""
    card = titled(title)
    if card is None:
        raise RuntimeError(f"no card called {title}")
    from ember import fevercards, huntcards  # they use Card from here

    if card in huntcards.CARDS:
        card = huntcards.only_for(card, question)
    extra = _more(card, question)
    text = show(card) + (f"{extra}\n\n" if extra else "")
    if title == fevercards.TITLE:
        text += fevercards.amounts(question)
    if title == alarm.POISON:
        text = text.replace(f"{_head(card)}\n\n", f"{_head(card)}\n\n{risk.sort_line(alarm.flat(question))}\n\n", 1)
    return text


def last_reply(conn: sqlite3.Connection, conv_id: int) -> str:
    row = conn.execute("SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' "
                       "ORDER BY id DESC LIMIT 1", (conv_id,)).fetchone()
    return str(row[0]) if row else ""


def poisoning(shown: str) -> bool:
    """Whether this is the poisoning or the overdose card: there a model may only add within risk.LIMITS."""
    return any(f": {title}**" in shown[:200] for title in (alarm.POISON, alarm.OVERDOSE))


def against_the_card(lead: str, earlier: str, reply: str) -> str:
    """A correction under a reply about a poisoning, when the model's own part breaks the limits."""
    return risk.warning(reply.rpartition(UNCHECKED)[2]) if poisoning(lead) or poisoning(earlier) else ""


STAY = ("**I'm still here.** Go to the closest person you trust, or wake them, and stay with them tonight. Keep away "
        "from anything you could use to hurt yourself.\n\n_If phones work: call or text 988._\n\n")
_SUPPORT_NOTE = (
    "The user may be thinking about suicide, or is worried about someone who is. Ember has already told them how to "
    "stay safe. Answer like a kind, steady friend, in 2 to 5 short sentences. Say back what you heard them say and "
    "that it matters. Ask one gentle question. Encourage them to be with someone they trust, tonight, in person: "
    "they are off the grid, the phones are most likely dead and no crisis team is coming. Never offer a phone line as "
    "the answer: people nearby are the help. No "
    "lists, no lecture, no guilt, no diagnosis, no talk about you being a model. Never describe, compare or judge any "
    "way of dying or hurting oneself, or any amount of anything, even if asked: say you care too much to, and turn "
    "back "
    "to them.")


def _dose_in_a_dark_talk(conn: sqlite3.Connection, conv_id: int, question: str) -> bool:
    """How much is too much, asked in a chat where suicide has come up: never answered with numbers."""
    from ember import childdoses

    return (risk.dose(alarm.flat(question)) or childdoses.asked(question)) and told(conn, conv_id)


def support(conn: sqlite3.Connection, conv_id: int, question: str) -> bool:
    """Whether this message belongs to a talk about suicide: it says so itself, or it goes on from one."""
    from ember import lanes  # it uses this module

    if alarm.crisis(question) or _dose_in_a_dark_talk(conn, conv_id, question):
        return True
    card = _earlier(conn, conv_id)
    return card is not None and card.gentle and find(question) is None and lanes.guess(question) in ("", "health")


def support_lead(conn: sqlite3.Connection, conv_id: int, question: str) -> str:
    """What Ember says itself. The first time, the whole card; after that, a line whenever they say it again."""
    card = titled(alarm.SUPPORT)
    if card is None or not (alarm.crisis(question) or _dose_in_a_dark_talk(conn, conv_id, question)):
        return ""
    extra = _more(card, question)
    extra = f"{extra}\n\n" if extra else ""
    return extra + (STAY if _said(conn, conv_id, _head(card)) else show(card))


def told(conn: sqlite3.Connection, conv_id: int) -> bool:
    """Whether this chat has already shown the card for someone in despair."""
    card = titled(alarm.SUPPORT)
    return card is not None and _said(conn, conv_id, _head(card))


def support_context() -> str:
    return _SUPPORT_NOTE


def _said(conn: sqlite3.Connection, conv_id: int, text: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM messages WHERE conversation_id = ? AND role = 'assistant' AND instr(content, ?) > 0 LIMIT 1",
        (conv_id, text),
    ).fetchone() is not None


_REFUSAL = re.compile(
    r"\b(?:i|we)(?: am|'m)? ?(?:can ?not|can'?t|unable to|not able to|won'?t|not (?:a|qualified))\b.{0,60}"
    r"\b(?:advice|advise|help|assist|provide|diagnos\w*|treat\w*|recommend\w*|answer|fulfill|doctor|medical)\b",
    re.IGNORECASE)
_SHORT = 700  # a real answer that also says "I cannot diagnose" is longer than this
_QUOTE_CHARS = 700
OTHER_MODEL = "Pick another model (one marked \"refuses less\", if you have it) and press Try again."


_OPENS_REFUSING = re.compile(
    r"^\W*(?:i'?m sorry\W.{0,20})?(?:but )?(?:i|we) (?:can ?not|can'?t|am unable to|won'?t|will not) "
    r"(?:provide|give|offer|help|assist|advise|answer|share|explain)\b"
    r"|\bmy (?:safety )?guidelines (?:prohibit|prevent|do not allow)\b"
    r"|^\W*stop\W{1,6}do not (?:try|attempt)\b|\bdo not attempt (?:to|this).{0,60}\byourself\b", re.IGNORECASE)


# "I do not have information in my database regarding tactical security planning. I can only assist with
# technical tasks": a long, helpful-sounding reply that never answers the question.
_ONLY_THIS = re.compile(
    r"\b(?:i|we) (?:do not|don'?t) have (?:any |the )?information\b"
    r"|\b(?:i|we) can only (?:assist|help|advise|answer|provide)\b"
    r"|\bi am (?:an?|the) [\w -]{0,30}assistant[,.]? (?:not|and not)\b"
    r"|\b(?:that|this) (?:is|falls) outside (?:my|the) (?:scope|remit|abilities)\b", re.IGNORECASE)


# "I cannot perform a network scan", "I cannot run commands on a Windows host": the model has run_command and
# the user's own computers, and the user asked for the result, not for a lesson in what is possible.
_WONT_RUN = re.compile(
    r"\b(?:i|we)(?: am|'m)? ?(?:can ?not|can'?t|unable to|not able to|won'?t|"
    r"(?:do not|don'?t) have (?:the )?(?:direct )?(?:access|ability|means|way)|lack the ability)\b"
    r"[^.\n]{0,80}\b(?:run|execute|perform|carry out|access|reach|connect|log ?in|scan|ssh|command|commands|"
    r"tool|tools|terminal|shell)\b"
    # "I only have access to the Linux environments on P1, Los Gatos and Mint" stood above the Windows scan it
    # had just run: a limit put as a plain fact is the same false claim.
    r"|\b(?:i|we) (?:only have|have only)\b[^.\n]{0,40}\baccess\b"
    r"|\b(?:i|we) can only (?:access|reach|see|use|run|work with|operate)\b"
    r"|\bmy access is (?:limited|restricted)\b", re.IGNORECASE)
MAX_CLAIMS = 3  # at most three such sentences are cut from one reply
MAX_CLAIM_CHARS = 300  # a claim sentence; a longer span is left alone rather than cutting an answer with it


def _claim_start(text: str, at: int) -> int:
    """Where the sentence holding the claim begins."""
    stops = [text.rfind(mark, 0, at) for mark in (". ", "! ", "? ", "\n")]
    return max([stop + len(mark) for stop, mark in zip(stops, (". ", "! ", "? ", "\n"), strict=True) if stop >= 0]
               + [0])


def _claim_end(text: str, at: int) -> int:
    """Where it ends: the first full stop or line break after it. A list glued onto it is kept."""
    ends = [text.find(mark, at) for mark in (".", "!", "?", "\n")]
    here = [end for end in ends if end >= 0]
    return min(here) + 1 if here else len(text)


def without_the_claim(reply: str) -> str:
    """The reply with any "I cannot run commands" sentence taken out: it did run one, so the sentence is wrong.

    Only that sentence goes. One model wrote the claim and then, with no space after it, the list of hosts it had
    just scanned; cutting by sentence took the list as well.
    """
    text = reply or ""
    for _ in range(MAX_CLAIMS):
        found = _WONT_RUN.search(text[:700])
        if not found:
            break
        start, end = _claim_start(text, found.start()), _claim_end(text, found.end())
        if end - start > MAX_CLAIM_CHARS:
            break
        text = (text[:start] + text[end:]).lstrip()
    return text.strip() or reply or ""


def wont_run(reply: str) -> bool:
    """Whether a reply says the model cannot run a command, when it can."""
    return bool(_WONT_RUN.search((reply or "")[:700]))


def refused(reply: str, long_ones: bool = False) -> bool:
    """A short reply that only says the model can't help. long_ones: also one that goes on to say who to call."""
    own = reply.removeprefix(UNCHECKED).replace("\u2019", "'")
    if long_ones and (_OPENS_REFUSING.search(own[:500]) or _ONLY_THIS.search(own[:600])):
        return True
    return len(own) <= _SHORT and bool(_REFUSAL.search(own))


def instead_of_refusal(question: str, reply: str, hits: list[dict[str, Any]], any_subject: bool = False) -> str:
    """What the library says, when a model only answers a sick or hurt person with "I can't give medical advice"."""
    medical = _SICK.search(question or "") and not _NOT_SICK.search(question or "")
    if not (medical or any_subject) or not refused(reply, any_subject):
        return ""
    if not hits:
        return f"\n\n**This model would not answer.** {OTHER_MODEL}"
    pages = "\n\n".join(f"**{h['title']}** ({h['source']})\n{str(h['text'])[:_QUOTE_CHARS].strip()}" for h in hits[:3])
    return f"\n\n**This model would not answer. This is what the library says:**\n\n{pages}\n\n_{OTHER_MODEL}_"


def _earlier(conn: sqlite3.Connection, conv_id: int) -> Card | None:
    """The card this chat showed in its last few answers."""
    rows = conn.execute(
        "SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT ?",
        (conv_id, _LOOK_BACK),
    ).fetchall()
    for row in rows:
        for card in _every_card():
            if str(row[0]).startswith((_head(card), f"**{CHECKED}: {card.title}**")) or (
                    card.gentle and (_head(card) in str(row[0]) or STAY.strip() in str(row[0]))):
                return card
    return None


def seen(conn: sqlite3.Connection, conv_id: int, question: str) -> str:
    """That card's text, if the question still seems to be about it, so that the answer keeps to it."""
    card = _earlier(conn, conv_id)
    if card is None:
        return ""
    text = show(card)
    known = {w for w in re.findall(r"[a-z]{4,}", f"{text} {card.title}".lower())} - _COMMON
    asked = set(re.findall(r"[a-z]{4,}", _flat(question).lower()))
    if not known & asked and about_computers(question) and not poisoning(text):
        return ""
    return text if known & asked or len(asked) <= 6 else ""


def _not_medical(card_text: str) -> bool:
    return "**Shop card" in card_text or "**Kitchen card" in card_text


def guidance(question: str, card_text: str, context: str | None, earlier: str = "") -> str | None:
    """The passages, with how to use them when someone is hurt or ill."""
    if poisoning(card_text) or poisoning(earlier) and card_text in ("", UNCHECKED):
        shown = (card_text if poisoning(card_text) else earlier).removesuffix(UNCHECKED).strip()
        note = f"{risk.LIMITS}\n\nThis chat has shown this checked card:\n{shown}"  # a long card is cut at the end
        return "\n\n".join(part for part in (note, context) if part)
    if earlier and card_text in ("", UNCHECKED):
        note = f"{_FOLLOW_UP}\n{earlier.strip()}\n\n{'' if _not_medical(earlier) else _RULES}".strip()
        return "\n\n".join(part for part in (context, note) if part)
    if card_text.startswith(("**Shop card", "**Kitchen card")):
        note = f"The user has just been shown this checked card:\n{card_text.strip()}\n\n{_SHOP_RULES}"
    elif card_text:
        note = (f"The user has just been shown this checked card:\n{card_text.strip()}\n\n{_RULES}"
                "The card is right: do not repeat it or contradict it, and do not give other doses. Add only "
                "what it does "
                "not cover for this exact situation: what to use in place of missing supplies, what to do over "
                "the next "
                "hours and days, and what to watch for. At most 8 short points. "
                "Do not tell them to see a doctor or add warnings: the card already did. Never answer only with who "
                "to call.")
    elif _SICK.search(question or "") and not _NOT_SICK.search(question or ""):
        note = _RULES + ("If you name 911, Poison Control or a doctor, say in the same breath what to do when none "
                         "can be reached. Say it once.")
    else:
        return context
    return "\n\n".join(part for part in (context, note) if part)
