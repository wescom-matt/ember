"""Checked cards for eye injuries, vomiting blood, diabetic emergencies, violence at home and storing food.

Same rules as fieldcare.py. Each number here has a quoted line in docs/card-sources.json: after an edit, change the
quote too, run the tests, and run scripts/check_card_sources.py where the library is.
"""

from __future__ import annotations

from ember import alarm
from ember.fieldcare import Card

_OWN = r"(?:my|his|her|their|your|our|the|an?|one|both|\w+s)"
_ANIMAL = r"dogs?|cats?|puppy|kitten|horses?|cows?|cattle|goats?|chickens?"
_BAD = (r"(?:chemicals?|bleach|acid|lye|cleaner|ammonia|gas(?:oline)?|fuel|diesel|solvent|paint|lime|cement|soap|"
        r"pepper spray|dust|sand|dirt|sawdust|metal|splinter|glass|shards?|shavings?|wood|stick|thorn|nail|hook|debris|"
        r"something)")
_HARM = r"(?:hit|punched|kicked|poked|scratched|cut|stabbed|hurt|injured|burn(?:ed|t))"
_THREW = r"(?:vomit\w*|throw(?:ing|s)? up|threw up|thrown up|puk(?:e|es|ed|ing))"
_FAMILY = (r"(?:husband|wife|partner|boyfriend|girlfriend|ex|dad|father|stepdad|stepfather|mom|mother|stepmom|son|"
           r"brother|uncle|spouse)")
_US = r"(?:me|us|the kids|my (?:kids?|child(?:ren)?|son|daughter|mom|mother|sister|brother|baby))"
_HITS = (r"(?:hits?|hitting|beats?|beating|chok(?:es|ed|ing)|strangl(?:es|ed|ing)|punch(?:es|ed|ing)|slap(?:s|ped|ping)"
         r"|kick(?:s|ed|ing)|threaten(?:s|ed|ing)|abus(?:es|ed|ing)|hurting)")
_DRY = r"(?:food|rice|(?:dried |dry )?beans|flour|grains?|wheat|oats|cornmeal|pasta|canned (?:goods|food)|dried \w+)"
_FRESH = (r"(?:(?:sweet )?potatoes|onions|carrots|beets|turnips|cabbages?|apples|pears|(?:winter )?squash|pumpkins?|"
          r"root (?:crops|vegetables)|vegetables|veggies|garden (?:produce|harvest))")
_NOT_STORE = (r"\b(?:data|database|server|python|variable|array|storage unit|breast ?milk|app store|store[- ]bought|"
              r"grocery|(?:the|a) store|can(?:ning)? (?:potatoes|carrots|beans|vegetables))\b")
_USDA_BOOK = "Canning, Freezing, Storing Garden Produce (USDA, 1977)"


def _keeping(what: str) -> str:
    return (rf"\b(?:stor(?:e|es|ed|ing)|stockpil\w+|put(?:ting)? up)\b.{{0,30}}\b{what}\b|\b{what} storage\b"
            rf"|\bhow long (?:do|does|will|can|would|is|are)\b.{{0,30}}\b{what}\b.{{0,25}}\b(?:keep|last|store|good)\b"
            rf"|\bkeep\b.{{0,20}}\b{what}\b.{{0,25}}\b(?:winter|fresh|months?|years?|from (?:going bad|spoiling))\b")


HEALTH: tuple[Card, ...] = (
    Card(alarm.EYE,
         rf"\b{_BAD}\b.{{0,40}}\b(?:in|into|in to|out of|through)\b (?:{_OWN} )?(?:\w+ )?eye(?:s|ball)?\b"
         rf"|\b(?:eye (?:injur\w+|wound|trauma)|scratched (?:cornea|eye))\b"
         rf"|\b{_HARM}\b.{{0,25}}\b{_OWN} (?:\w+ )?eye(?:s|ball|lid)?\b",
         ("**Do not rub it or press on it.** Wash your hands before you touch the eye.",
          "**A chemical: flush it now.** Turn the head so that the hurt eye is down and to the side. Hold "
          "the lids open "
          "and run a gentle stream of clean, cool water over the eye for at least 15 minutes. Lye, lime or drain "
          "cleaner: at least 20. If it still hurts, go on to 30. Then take out contact lenses that did not wash out.",
          "**Something stuck in the eyeball: leave it in.** Do not touch it. Tape a paper cup over the eye so that "
          "nothing presses on it. Loosely cover the good eye too, so that both keep still. Leave the good eye open if "
          "they have to walk or there is danger.",
          "**The eyeball is cut or poked, or the sight is going:** cover that eye only, with a cup or "
          "goggles that rest "
          "on the bone. Put nothing under the cup, and never press.",
          "**A speck:** let them blink and let the eye water. Then rinse it with clean water. Lift it off the lid or "
          "the white of the eye with a clean cotton swab, never off the colored part.",
          "**A blow:** hold something clean and cold on it, gently, with no pressure.",
          "**A cut eyelid:** wash it with care and press lightly with a clean, dry cloth, on the bone and not on the "
          "eyeball. The eye under it may be cut too.",
          "Worse sight, blood inside the front of the eye, great pain, or a cut in the eyeball: this eye can go blind. "
          "Get to an eye doctor or a hospital if there is any."),
         "MedlinePlus, US Army ATP 4-02.11 and FM 4-25.11, and Where There Is No Doctor (2025)",
         unless=rf"\b(?:keep an eye|eye ?bolts?|private eye|needle|splice|camera|photo|potato|{_ANIMAL})\b"),
    Card(alarm.BLOOD,
         rf"\b{_THREW}\b.{{0,25}}\bblood\b|\bblood\b.{{0,15}}\b(?:in|with)\b.{{0,12}}\b(?:{_THREW}|the vomit)\b"
         rf"|\bcoffee[- ]grounds?\b.{{0,40}}\b{_THREW}\b|\b{_THREW}\b.{{0,40}}\bcoffee[- ]grounds?\b"
         r"|\bbleeding ulcer\b|\bulcer\b.{0,15}\bbleed\w*\b|\b(?:black|tarry),? (?:and )?(?:tarry |sticky )?"
         r"(?:stools?|poop|poo)\b",
         ("Red blood, or bits like coffee grounds, means bleeding in the stomach or the food pipe. Black, "
          "sticky stools "
          "like tar mean the same. **They can bleed to death quickly.**",
          "Lay them down and keep them still. If they are throwing up, drowsy or passed out: on their side, so that "
          "they do not breathe it in.",
          "Nothing to eat or drink for now.",
          "**Watch for shock:** pale, cool, clammy skin, a fast weak pulse, dizzy, confused. Lay them flat, raise the "
          "legs about 12 inches, keep them warm. Turn them on their side to throw up.",
          "No aspirin, ibuprofen or naproxen, and no alcohol. They make it worse.",
          "Find out: did they swallow blood from a nosebleed? Did they throw up hard or for a long time first? Do "
          "they have an ulcer, or liver trouble from drinking?",
          "A hospital can give blood and fluids and stop the bleeding from inside. Go there if there is any."),
         "MedlinePlus, Where There Is No Doctor (2025)",
         unless=rf"\b(?:{_ANIMAL})\b"),
    Card(alarm.SUGAR,
         r"\bblood sugar\b.{0,30}\b(?:low|high|crash\w*|drop\w*|too|\d{2,3})\b|\b(?:low|high) blood sugar\b"
         r"|\b(?:his|her|my|their) sugar\b.{0,20}\b(?:low|high|crash\w*|drop\w*|\d{2,3})\b"
         r"|\bhyp(?:o|er)glyc\w+|\bketoacidosis\b|\bdka\b|\bdiabetic (?:coma|shock|emergency|attack)\b"
         r"|\b(?:without|out of|no|no more|too much|missed (?:his|her|my)) insulin\b|\binsulin (?:shock|reaction)\b"
         r"|\bdiabet\w*\b.{0,50}\b(?:shak\w+|sweat\w+|confus\w+|acting (?:weird|strange|drunk|funny)|vomit\w*"
         r"|throwing up|fruity|passed out|unconscious)\b",
         ("**Test the blood sugar if there is a meter.** Below 70 is low. Below 54: act at once.",
          "**Low looks like** shaking, sweating, hunger, a pounding heart, crankiness, being confused as if drunk. "
          "**High looks like** great thirst, peeing a lot, breath that smells of fruit, deep fast breathing, stomach "
          "pain, throwing up.",
          "**Low, awake and able to swallow: give sugar now.** Half a cup of juice or regular soda, or 1 tablespoon of "
          "sugar or honey, or 4 glucose tablets, or 5 or 6 hard candies. No honey for a baby under 1 year.",
          "Wait 15 minutes and test again. Still below 70, or no better: give the same again. Then a snack if the next "
          "meal is more than an hour away.",
          "**Passed out or having a seizure: no food or drink.** Lay them on their side and give glucagon if there is "
          "any. They usually wake within 15 minutes. If not, give one more dose. When they are awake: juice or soda, "
          "then crackers or a sandwich.",
          "**High, with throwing up, fruity breath, deep breathing or sleepiness,** can kill. It takes insulin "
          "and fluids. Go to a hospital if there is any. Never give insulin when you do not know the "
          "blood sugar."),
         "MedlinePlus, Wikibooks First Aid",
         unless=rf"\b(?:jams?|jell(?:y|ies)|recipes?|canning|pectin|wine|cookies?|cakes?|{_ANIMAL})\b"),
    Card(alarm.HOME,
         r"\b(?:domestic|intimate partner|family) (?:violence|abuse)\b"
         rf"|\babusive (?:{_FAMILY}|relationship|marriage|home|parents?)\b"
         rf"|\bmy {_FAMILY}\b.{{0,25}}\b(?:{_HITS}|hit)\b (?:on )?{_US}\b|\b(?:he|she)s? (?:keeps )?{_HITS} {_US}\b"
         rf"|\b(?:afraid|scared|terrified) of my {_FAMILY}\b|\bmy {_FAMILY} (?:is|gets) violent\b"
         r"|\bleav(?:e|ing) (?:an abuser|someone (?:abusive|violent))\b",
         ("This is not your fault, and you cannot make them stop. You can get yourself and the children safe.",
          "**In danger right now: get out,** to a neighbor, a friend, anyone. If a phone works, call 911.",
          "**Hurt?** Get looked at. If they choked you, that counts as badly hurt even with no marks to see.",
          "**Tell one person you trust:** a friend, family, someone from church, a neighbor.",
          "**Have a plan to leave fast.** Decide where you will go. Get cash, cards and papers together, and what the "
          "children need. Leave a packed bag with a friend.",
          "Keep the plan quiet. Some get more violent when someone tries to leave.",
          "The National Domestic Violence Hotline is free, day and night: 800-799-7233, or text START to 88788.",
          "They may look at your phone. Delete this chat, then open Recently deleted and choose Delete forever.",
          "**Helping someone else?** Talk in a private place, not by text. Say it is not their fault. Do not judge if "
          "they stay or go back. Offer them your home."),
         "MedlinePlus, and Wikipedia's medical pages",
         unless=r"\b(?:chess|checkers|cards|poker|game|race|video|movie|story|novel)\b"),
    Card("taking out a tick",
         r"\bticks?\b.{0,40}\b(?:remov\w*|pull\w*|get\w* (?:it |him |her )?(?:out|off)|take (?:it )?(?:out|off)|stuck"
         r"|attached|embedded|bit(?:e|es|ten)?|in|on)\b.{0,20}\b(?:my|me|his|her|him|skin|a|the|them|our|out|off|bite)\b"
         r"|\b(?:remov\w*|pull\w*|get|take|bitten by|bit by|found)\b.{0,20}\bticks?\b"
         r"|\btick (?:bites?|removal|bit me)\b",
         ("**Grasp it with tweezers, close to its head or mouth.** Not with bare fingers. No tweezers? Use a tissue or "
          "a paper towel.",
          "**Pull it straight out, slow and steady.** Do not twist, and do not squeeze or crush it. Try not to leave "
          "the head in the skin.",
          "Do not burn it, and do not smother it with oil, alcohol or petroleum jelly.",
          "Clean the skin well with soap and water. Wash your hands.",
          "Keep the tick in a jar.",
          "**Watch for a rash or fever for 30 days.** Also a headache, sore joints or swollen glands. "
          "They can mean Lyme disease or another tick sickness, which needs a doctor if there is any.",
          "**An emergency at any time after:** chest pain, a pounding heartbeat, a very bad headache, trouble "
          "breathing, or parts of the body that will not move."),
         "MedlinePlus",
         unless=rf"\b(?:tick(?:ing|s)? (?:the |a |this |that |each |every )?(?:box\w*|mark\w*|tock)"
                rf"|clock|check ?box|bed ?bugs?|stock|price|{_ANIMAL})\b"),
)

FOOD: tuple[Card, ...] = (
    Card("keeping vegetables and fruit over winter",
         rf"\broot cellars?\b|{_keeping(_FRESH)}",
         ("Store only sound, ripe, dry ones, with no cuts or bruises. Handle them gently.",
          "**Cold and damp** (a cellar mostly below the ground is best):\n"
          "   - Carrots, beets, turnips: 32 to 40°F. Cut the tops off, leave 2 to 3 inches on beets. Layers of moist "
          "sand keep them crisp.\n"
          "   - Potatoes: 45 to 48°F, or 38 to 40 to stop sprouts. Keep them **dark**: light turns them green and "
          "bitter. 6 to 8 months.\n"
          "   - Cabbage: 32 to 35°F, 3 months.\n"
          "   - Most apples: 30 to 32°F. Pears: 30 to 31°F.",
          "**Cold and dry:** onions, dried first, as near 32°F as you can, in mesh bags with air around them. 6 to 10 "
          "months.",
          "**Cool and dry:** pumpkins and winter squash at 55 to 60°F, 3 to 6 months. First keep them 10 days at 80 to "
          "85°F, but not acorn squash. Leave a piece of stem on.",
          "**Sweet potatoes:** 10 days at 80 to 85°F, somewhere damp, then 55 to 60°F. 50 or below spoils them.",
          "Keep apples and pears away from potatoes, onions and carrots.",
          "**No cellar?** Bury a barrel or a metal garbage can upright, with four inches above the ground. Lid "
          "on, then "
          "straw, then a waterproof cover. Dig a ditch so that rain runs away from it. It keeps potatoes, beets, "
          "carrots, turnips and apples through the winter.",
          "Look through it all often and take out anything that is going bad. It spreads."),
         _USDA_BOOK, unless=_NOT_STORE, kind="Kitchen card",
         note="These are the best temperatures. Get as close as you can: warmer means a shorter time."),
    Card("storing dry and canned food",
         rf"{_keeping(_DRY)}|\bweevils?\b|\b(?:bugs|insects|mice|moths) in (?:the|my|our) (?:rice|flour|grain|beans|"
         r"pantry|food)\b|\b(?:power|freezer|fridge|refrigerator)\b.{0,40}\b(?:out|off|died|quit|stopped)\b.{0,40}"
         r"\bfood\b",
         ("**Cool, dry, dark and clean.** Write the date on everything and use the oldest first.",
          "**Grain, rice and dry beans must be dry before you store them.** A dry kernel breaks between your "
          "teeth with "
          "a sharp crack. Then use containers that shut airtight. Do not mix new grain with old. Dry beans and peas "
          "keep for many years.",
          "**Insects in dried food:** heat it in the oven at 150°F for 30 minutes, or freeze it for 48 hours. Sift the "
          "insects out of grain and burn them.",
          "**Dried fruit** keeps 1 year at 60°F, 6 months at 80°F. Dried vegetables keep about half as long.",
          "**Cans and jars:** best at 50 to 70°F, never above 95°F, and do not let them freeze. Use home-canned food "
          "within a year. **Boil home-canned vegetables for 10 minutes before you even taste them.**",
          "**Throw it out, and never taste it,** if the can or lid bulges or leaks, or the food foams or smells wrong. "
          "It can kill. Do not cut mold off and eat the rest.",
          "**Power out:** keep the doors shut. A fridge stays cold about four hours. Throw out meat, fish, eggs and "
          "leftovers that were above 40°F for two hours. Frozen food can be frozen again if it still has ice in it.",
          "Keep mice and rats out: close the cracks, screen the openings, and leave no trash."),
         f"{_USDA_BOOK}, the USDA Complete Guide to Home Canning (2015), Small Farm Grain Storage (Peace Corps), "
         "Preserving Food: Drying Fruits and Vegetables, Ready.gov and MedlinePlus",
         unless=_NOT_STORE, kind="Kitchen card", note="When in doubt, throw it out."),
)
