"""Checked cards for cleaning a fresh wound and for canning.

Same rules as fieldcare.py. Each number here has a quoted line in docs/card-sources.json: after an edit, change the
quote too, run the tests, and run scripts/check_card_sources.py where the source PDFs are.
"""

from __future__ import annotations

from ember.fieldcare import Card

_ONE_EACH = "Each food and jar size has its own time and pressure: do not borrow these for another food."
_USDA = "the USDA Complete Guide to Home Canning (2015)"
_KITCHEN = "Kitchen card"
_PUT = (r"(?:(?:how (?:do|should|would|can) (?:i|we|you)|can (?:i|we|you)|to) can|canning|jarring|bottling) "
        r"(?:(?:some|my|our|the|fresh|these) )?")
_WASH = r"(?:clean|wash|flush|rinse|disinfect|irrigat)(?:e|es|ed|ing)?"
_A = r"(?:a|an|the|my|his|her|their|our|this)"
_HURT = r"(?:wound|cut|gash|scrape|laceration|bite)"
_NOT_FOOD = r"\b(history|industry|factory|cannery row|trash can|oil can|watering can)\b"

CARDS: tuple[Card, ...] = (
    Card("cleaning a fresh wound",
         rf"\b{_WASH} (?:out |up )?{_A} (?:[\w']+ ){{0,2}}?{_HURT}\b|\b{_WASH} (?:wounds?|gashes|lacerations)\b"
         rf"|\b{_A} (?:[\w']+ ){{0,2}}?{_HURT} (?:(?:is|has|got|needs) )?(?:full of )?"
         r"(?:clean(?:ed|ing)|wash(?:ed|ing)|dirt\w*)\b"
         rf"|\bdirt (?:in|inside) {_A} (?:[\w']+ )?{_HURT}\b|\bdirty (?:wound|cut|gash|scrape)\b"
         r"|\bpuncture wound\b|\bstepped on a (?:rusty )?nail\b",
         ("Wash your hands well with soap and water. If it is bleeding or oozing, wear gloves or plastic bags. Wash "
          "the skin around the wound with soap and cool, boiled water.",
          "Wash the wound well with cool, boiled water, and soap if it is very dirty (soap can damage the flesh). "
          "Squirt it out with a syringe or suction bulb if you have one.",
          "Get all the dirt out: lift any flaps of skin and clean under them. Boil tweezers, cloth or gauze before "
          "using them. Any dirt left in can cause infection.",
          "**Never** put alcohol, tincture of iodine or Merthiolate into a wound, and never feces or mud.",
          "Put on a thin layer of antibiotic cream if you have it, then clean gauze or cloth, light enough to let air "
          "in. Change it every day and look for signs of infection.",
          "A dirty, deep or puncture wound, a bite, or a badly crushed one: **leave it open**, no stitches or tape. "
          "A deep one, a bite, or one with dirt still in it needs an antibiotic.",
          "Never had a tetanus vaccine and the wound is dirty or a puncture: get one within 2 days. An animal bite "
          "that could carry rabies: get the rabies shots right away."),
         "Where There Is No Doctor (2011)",
         unless=r"\b(meat|steak|wood|lumber|glass|metal|code|circuit|board|saw|drill|budget|hair|flowers?|paint|car|"
                r"truck|cooling|coolant|clutch|radiator|fish tank|plants?|tree)\b"),
    Card("canning tomatoes",
         rf"\b{_PUT}(?:whole |halved )?tomato(es)?\b|\b(water[- ]?bath|pressure[- ]can\w*)\b.{{0,30}}\btomato",
         ("**Add acid to every jar,** pressure canner too: per quart, 2 tablespoons bottled lemon juice or 1/2 "
          "teaspoon citric acid; per pint, 1 tablespoon or 1/4 teaspoon. Do not can tomatoes from dead or "
          "frost-killed vines.",
          "For whole or halved tomatoes in water: dip in boiling water 30 to 60 seconds until the skins split, then "
          "in cold water; peel and core. For a hot pack, boil them gently in water for 5 minutes. Fill hot jars, "
          "cover with hot liquid, leave 1/2 inch headspace, wipe the rims and put on the lids.",
          "**Boiling-water canner,** water at least 2 inches over the jars. Minutes by altitude:\n"
          "   - up to 1,000 ft: pints 40, quarts 45\n"
          "   - 1,001 to 3,000 ft: pints 45, quarts 50\n"
          "   - 3,001 to 6,000 ft: pints 50, quarts 55\n"
          "   - above 6,000 ft: pints 55, quarts 60",
          "**Or pressure canner,** 10 minutes, pints or quarts (vent steam 10 minutes first).\n"
          "   - Dial gauge: 11 lb up to 2,000 ft; 12 lb to 4,000 ft; 13 lb to 6,000 ft; 14 lb to 8,000 ft\n"
          "   - Weighted gauge: 10 lb up to 1,000 ft; 15 lb above",
          "Juice, crushed, sauce, or tomatoes packed in juice or without liquid have other times."),
         _USDA, unless=_NOT_FOOD, kind=_KITCHEN, note=_ONE_EACH),
    Card("canning green beans",
         rf"\b{_PUT}(?:green|snap|string|wax|italian) beans?\b"
         r"|\b(water[- ]?bath|pressure[- ]can\w*)\b.{0,30}\b(green|snap|string) beans?\b",
         ("**Pressure canner only.** Green beans are low in acid: a boiling-water bath can leave botulism, which "
          "can kill.",
          "Wash, trim, and leave whole or cut into 1-inch pieces. Hot pack: boil 5 minutes and fill hot jars "
          "loosely. Raw pack: fill hot jars tightly. Leave 1 inch headspace. Add 1 teaspoon canning salt per quart "
          "if you like, then boiling water, still leaving 1 inch. Remove air bubbles, wipe rims, put on lids.",
          "Put 2 to 3 inches of hot water in the canner, load the jars and lock the lid. Heat until steam flows "
          "freely from the vent, **let it flow for 10 minutes,** then put on the weight or close the petcock.",
          "Time: **pints 20 minutes, quarts 25 minutes,** at this pressure:\n"
          "   - Dial gauge: 11 lb up to 2,000 ft; 12 lb to 4,000 ft; 13 lb to 6,000 ft; 14 lb to 8,000 ft\n"
          "   - Weighted gauge: 10 lb up to 1,000 ft; 15 lb above",
          "Start timing when the pressure is reached. **If it ever drops below, bring it back and start the whole "
          "time again.**",
          "Turn off the heat and let it lose pressure by itself: no cold water, no opening the vent. Then take off "
          "the weight, wait 10 minutes, and open the lid away from you. Cool the jars 12 to 24 hours."),
         _USDA, unless=_NOT_FOOD, kind=_KITCHEN, note=_ONE_EACH),
    Card("canning peaches",
         rf"\b{_PUT}(?:halved |sliced )?peach(es)?\b|\bwater[- ]?bath\b.{{0,30}}\bpeach",
         ("Dip ripe peaches in boiling water 30 to 60 seconds until the skins loosen, then in cold water. Peel, "
          "halve and pit. Use a very light, light or medium syrup, water, apple juice or white grape juice.",
          "Hot pack: bring the fruit to a boil in the liquid and fill hot jars. Raw pack (poorer quality): fill cut "
          "side down and add hot liquid. Leave 1/2 inch headspace, remove bubbles, wipe rims, put on lids.",
          "**Boiling-water canner,** water at least 1 inch over the jars (2 inches if the time is over 30 minutes). "
          "Time from a full boil. If the boil stops, bring it back and start the whole time again.",
          "Minutes, hot pack / raw pack:\n"
          "   - up to 1,000 ft: pints 20 / 25, quarts 25 / 30\n"
          "   - 1,001 to 3,000 ft: pints 25 / 30, quarts 30 / 35\n"
          "   - 3,001 to 6,000 ft: pints 30 / 35, quarts 35 / 40\n"
          "   - above 6,000 ft: pints 35 / 40, quarts 40 / 45",
          "Turn off the heat, take off the canner lid and wait 5 minutes. Lift the jars out and cool 12 to 24 hours."),
         _USDA, unless=_NOT_FOOD, kind=_KITCHEN, note=_ONE_EACH),
    Card("canning safely",
         r"\bhome[- ]canning\b|\bpressure[- ]canning\b|\bwater[- ]?bath canning\b|\bcanning (safety|basics|food)\b"
         rf"|\b{_PUT}(?:meat|venison|beef|pork|chicken|fish|vegetables?|corn|carrots|potatoes|soup|beans)\b",
         ("**Vegetables, meat and fish are low in acid: use a pressure canner.** A boiling-water canner cannot make "
          "them safe from botulism, which can kill. Boiling water is only for acid foods, such as most fruit.",
          "Do not can in an oven, microwave or dishwasher, or by pouring hot food into jars and sealing them without "
          "processing.",
          "Use the time and pressure tested for that food, jar size and your altitude. At 1,000 feet or more, sea "
          "level times are not enough.",
          "Pressure canner: let steam flow 10 minutes before pressurizing. If the pressure drops during processing, "
          "start the whole time again.",
          "Ask me about green beans, tomatoes or peaches for a checked card. For other foods, look up the exact "
          "table in the USDA guide in the library."),
         _USDA, unless=_NOT_FOOD, kind=_KITCHEN, note=_ONE_EACH),
)
