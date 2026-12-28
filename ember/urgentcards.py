"""Checked cards for emergencies that need the right move in the first minute, and for someone in despair.

Same rules as homecards.py: every step has quoted lines in docs/card-sources.json. After an edit, change the quote too,
run the tests, and run scripts/check_card_sources.py on the machine that holds the library.
"""

from __future__ import annotations

from ember import alarm
from ember.fieldcare import Card

_MEDLINE = "MedlinePlus (US National Library of Medicine)"
_READY = "Ready.gov (FEMA)"
_ABOUT = r"\b(?:signs?|symptoms?|first aid|what to do|treat\w*|help|do) (?:of|for|if|in|with|about)\b.{0,30}"
_ANIMALS = r"\b(?:dogs?|cats?|horses?|cows?|chickens?|hens?|goats?|engine|motor|two|four|2|4)[ -](?:stroke)?\b"

CARDS: tuple[Card, ...] = (
    Card(alarm.SUPPORT, r"(?!)",  # alarm.py decides, not a pattern here
         ("I'm glad you told me. This is a lot to carry, and nobody has to carry it alone.",
          "**Stay together.** Don't be alone tonight: go to the closest person you trust, or wake them. If this is "
          "about someone else, stay with them. Don't leave them alone, not even to get help: shout, or send someone.",
          "**Put everything that could be used out of reach.** Pills, guns, knives, anything else. Hand it to "
          "someone, lock it up, or go somewhere it isn't.",
          "**Say it straight out.** Tell the person you trust: \"I'm thinking about suicide and I don't want to be "
          "alone.\" If you are the one helping, ask: \"Are you thinking about killing yourself?\" Then listen. Don't "
          "judge and don't argue.",
          "**Bring in one more person you both trust.** Take turns, so that nobody is left alone.",
          "**If something has already been taken or done,** that is an emergency. Tell me what and when: I have the "
          "steps.",
          "I'm a computer program, so please reach a person too. But you can keep talking to me here. What is "
          "happening right now?"),
         _MEDLINE, kind="You are not alone",
         note="If phones work: call or text 988 (US), free and private, day or night. Veterans: call 988, then press "
              "1. If someone has tried, call 911.", gentle=True,
         more=((r"\b(?:how (?:much|many)|lethal|fatal|deadly|ld ?50|dose|ways? to|poison|overdose)\b",
                "**I won't talk about amounts or ways with you right now, because I want you to be here.** If "
                "someone has already taken something, tell me what and when: that is an emergency, and I have the "
                "steps."),
               (r"\b(?:pills?|gun|rifle|pistol|rope|knife|razor|bridge|tonight|right now|plan|goodbye|overdos\w*"
                r"|took|already)\b",
                "**Please do one thing right now:** get away from it. Hand it to someone, or walk out of the room and "
                "leave it behind. Then go to whoever is closest to you, and wake them if they are asleep. If you have "
                "already taken or done something, tell them and tell me now: I have the steps."),)),
    Card(alarm.CHOKING_BABY, r"\bcho(?:c)?k\w*\b.{0,40}\b(?:baby|babies|infants?|newborn)\b",
         ("Coughing hard or crying strongly: do not do this. Let the cough work, and stay ready.",
          "Lay the baby face down along your forearm, resting on your thigh, with the head lower than the body. Hold "
          "the jaw with your fingers.",
          "Give up to **5 quick, forceful blows** between the shoulder blades with the palm of your free hand.",
          "Still stuck: turn the baby face up, with the head supported. Put 2 fingers on the middle of the breastbone, "
          "just below the nipples. Give up to **5 quick pushes down**, one third to one half the depth of the chest.",
          "Keep going, 5 blows then 5 pushes, until it comes out or the baby goes limp.",
          "**Limp, not breathing or blue:** shout for help and start CPR. If a phone works, call 911 after 1 minute "
          "of CPR. Take the "
          "object out with a finger only if you can see it.",
          "Have a doctor or medic check the baby afterward if there is one, even if all seems fine."),
         _MEDLINE),
    Card(alarm.CHOKING, r"\bheimlich\b|\babdominal thrusts?\b|" + _ABOUT + r"\bchok(?:ing|es)\b",
         ("Ask: \"Are you choking? Can you speak?\" If they can speak or cough hard, let them keep coughing, and stay "
          "ready. If they cannot speak or breathe, act now.",
          "Stand behind them (kneel for a child) and hold them up with one arm. Lean them well forward. Give **5 firm "
          "blows** between the shoulder blades with the heel of your hand.",
          "Still stuck: put your fist, thumb side in, just above the navel and well below the breastbone. Grab it with "
          "your other hand and pull quickly in and up, **5 times**. Pregnant or very large: pull straight back on the "
          "middle of the breastbone instead.",
          "Keep going, 5 blows then 5 thrusts, until it comes out or they pass out.",
          "**If they pass out:** lower them to the floor and start CPR. Someone else tries 911. After every 30 "
          "pushes, look in the "
          "mouth. Take out only something loose that you can see. Never grab at something stuck in the throat: that "
          "can push it deeper.",
          "Once it is out, keep them still. If there is a doctor or medic, any choking needs a check-up."),
         _MEDLINE, unless=r"\b(?:chickens?|hens?|dogs?|engine|carb\w*|lever|cable|plate|valve|coil|inductor)\b"),
    Card(alarm.SHOCK, r"\belectrocut\w*\b|" + _ABOUT + r"\belectric(?:al)? shock\b",
         ("**Do not touch them while they are still touching the power.** Turn it off at the breaker, or pull the "
          "plug. "
          "Switching off the appliance may not be enough.",
          "Can't turn it off: stand on something dry, like a rubber mat or folded newspapers. Push them clear with "
          "something that carries no current, like a broom, a chair or a rug. Nothing wet or metal.",
          "**Power lines:** stay at least 20 feet (6 meters) back, farther if you can, until the power is off. "
          "In a car with a line on it, "
          "stay inside unless there is a fire.",
          "Once they are clear, check breathing and pulse, and try 911. If they are out and you feel no pulse, start "
          "CPR.",
          "They may have been thrown: do not move the head or neck. Cool a burn under cool running water. No ice, "
          "butter or ointment.",
          "Faint or pale: lay them down with the legs raised, and cover them. Stay with them. If there is a "
          "doctor or medic, everyone hurt by electricity needs to be checked."),
         _MEDLINE, unless=r"\b(?:prevent|avoid|fence|absorbers?|code|gfci|rcd)\b"),
    Card(alarm.OVERDOSE, _ABOUT + r"\boverdos(?:e|es|ing)\b|\b(?:opioid|heroin|fentanyl|tylenol"
                                  r"|acetaminophen) overdose\b",
         ("Check their breathing. If it stops, start CPR. Someone else tries 911.",
          "**Give naloxone (Narcan) now if there is any,** in the nose or by injection, as the package says. It does "
          "no "
          "harm if the drug was something else.",
          "Naloxone works for 30 to 90 minutes, and then the drug can take over again. Stay and keep watching their "
          "breathing.",
          "Try to keep them awake. Passed out but breathing: roll them onto their left side, bend the top leg, and "
          "tilt "
          "the head back gently. Nothing by mouth, and do not make them throw up.",
          "**Too many Tylenol (acetaminophen) or other pills:** they can feel fine for 12 hours or more. Do not wait "
          "for signs. Try US Poison Help, free, day and night: 1-800-222-1222. Say what it was, how much, and when.",
          "If they meant to do it, do not leave them alone. Put pills, guns and anything else they could use out of "
          "reach."),
         _MEDLINE, unless=r"\b(?:plants?|fertili[sz]er|nitrogen|server|vaccine)\b"),
    Card(alarm.POISON, _ABOUT + r"\b(?:swallowed|poisoned|poisoning)\b(?! ivy)",
         ("**Do not make them throw up, and give nothing by mouth.** The list for when nobody can come names the few "
          "exceptions. What burns on the way down burns again on the way up. No lemon juice, vinegar or "
          "\"cure-all\".",
          "Find out what it was, how much, and when. Keep the container. If it was a plant and they throw up, save "
          "some of it.",
          "Lay them on their left side. If they throw up, wrap a cloth round your fingers and clear the mouth. "
          "Nothing by mouth if they are passed out.",
          "On the clothes or skin: take the clothes off and flush the skin with water.",
          "Keep checking their breathing. If it stops, start CPR.",
          "If any phone or radio works, get help before signs start. US Poison Help is free, day and night: "
          "**1-800-222-1222**. If they are passed out, call 911."),
         _MEDLINE, unless=r"\b(?:food|lead|ivy|oak|dogs?|cats?|chickens?|rats?|mice|alcohol|blood|monoxide|co)\b"),
    Card(alarm.SEIZURE, _ABOUT + r"\b(?:seizures?|convulsions?)\b",
         ("Ease them to the ground. Clear away furniture and anything sharp, and put something soft under the head. "
          "Loosen what is tight at the neck.",
          "Turn them on their side, so that vomit cannot get into the lungs.",
          "**Do not hold them down. Put nothing in the mouth,** not even your fingers.",
          "Time it. Most stop by themselves. **Get help if there is any** when it lasts more than 2 to 5 minutes, "
          "if another one "
          "follows, "
          "if they do not wake up as normal, if it is their first, if it was in water, or if they are pregnant, hurt "
          "or diabetic.",
          "Stay with them. They may be confused and sleepy afterward, for an hour or longer. Nothing by mouth until "
          "they "
          "are fully awake.",
          "CPR only if the seizure has clearly stopped and they are not breathing.",
          "A child with a high fever: cool slowly with lukewarm water, never a cold bath."),
         _MEDLINE, unless=r"\b(?:dogs?|cats?|property|police|asset)\b"),
    Card(alarm.STROKE, _ABOUT + r"\bstroke\b|\bf\.?a\.?s\.?t\.? (?:test|check)\b",
         ("**Face:** ask them to smile. Does one side droop? **Arms:** ask them to raise both. Does one drift down? "
          "**Speech:** ask them to repeat a simple sentence. Is it slurred or wrong?",
          "**Any one of these can be a stroke,** even if it passes: signs can come and go. If 911 or a hospital can be "
          "reached, go now.",
          "Note the time it started. One treatment for clots has to begin within 4 1/2 hours.",
          "Until then: lay them down with the head a little higher than the feet. If they pass out, turn the head to "
          "one side so that spit or vomit runs out.",
          "While they are passed out, nothing by mouth: no food, drink or medicine. If they stop breathing, start "
          "CPR."),
         _MEDLINE + ", and Where There Is No Doctor (2025) for how to lay them",
         unless=_ANIMALS + r"|\bheat ?-?stroke\b|\b(?:engine|golf|swim\w*|brush|pen|css|key|piston|width)\b"),
    Card(alarm.HEART, _ABOUT + r"\bheart attack\b",
         ("Pressure, squeezing or fullness in the chest, maybe with pain in the arm, jaw or back, a cold sweat, "
          "sickness "
          "or short breath: **treat it as a heart attack. Do not wait to see if it passes.** Try 911.",
          "Sit them down, keep them calm, and loosen tight clothes.",
          "**Aspirin:** have them chew and swallow one full dose (325 mg). Not if they are "
          "allergic to "
          "it, or have any condition that makes aspirin dangerous for them.",
          "If they have their own chest pain medicine, such as nitroglycerin, help them take it. Give nothing else by "
          "mouth.",
          "Do not leave them except to get help. Do not let them talk you out of it.",
          "**Passed out, and not breathing or no pulse:** start CPR, and use a defibrillator (AED) if there is one."),
         _MEDLINE, unless=r"\b(?:grill|prevent\w*|risk)\b"),
    Card(alarm.HEAD, _ABOUT + r"\b(?:head injur\w+|concussion|spinal injur\w+)\b|\bconcussion\b",
         ("Keep them still, and treat the neck as if it is hurt. Do not move them unless you must. Do not pick up a "
          "fallen child who shows any sign of a head injury.",
          "**Passed out but breathing:** put your hands on both sides of the head and keep it in line with the body. "
          "Not "
          "breathing: start CPR.",
          "Bleeding: press firmly with a clean cloth, and add more on top if it soaks through. **If the skull may be "
          "broken, do not press:** just cover it. Pull nothing out of the wound. Leave a helmet on.",
          "Throwing up: roll the head, neck and body together, as one piece, onto the side.",
          "**It is serious** if they pass out even briefly, get very sleepy, act or talk strangely, have a "
          "severe "
          "headache or stiff neck, a seizure, or uneven pupils, cannot move an arm or leg, or throw up more than once.",
          "Signs can take hours or days to show, so keep watching. For swelling, use ice wrapped in a towel. No "
          "alcohol "
          "for 48 hours."),
         _MEDLINE, unless=r"\b(?:cylinder|gasket|engine|nail|screw|shower)\b"),
    Card(alarm.FIRE, r"\b(?:house|home|apartment|building) fire\b.{0,30}\b(?:do|escape|get out)\b|\bescape (?:a"
                     r"|from a) "
                     r"(?:house )?fire\b",
         ("**Everyone out, now.** Try 911 from outside.",
          "Smoke: drop to the floor and crawl low, under it.",
          "Feel each door and doorknob before you open it. If it is hot, or smoke comes round it, leave it shut and "
          "use "
          "another way out.",
          "**Can't get out:** close the door and seal the cracks and vents with cloth or tape. Try 911 and say "
          "where you "
          "are. Shout, and signal at the window with a light cloth or a flashlight.",
          "**Clothes on fire:** stop, drop, cover your face and roll until it is out. Or smother it with a blanket "
          "or a "
          "towel. Then cool the burn with water.",
          "**Once out, stay out.** If firefighters come, tell them who or what is still inside, and where."),
         _READY, kind="Safety card", unless=r"\b(?:pit|place|wood|camp\w*|insurance|starter)\b", note="Smoke and gases "
         "kill more people than flames do."),
    Card(alarm.GAS, r"\bgas leak\b.{0,40}\b(?:do|safe|emergency)\b|\bsmell(?:s|ing)? (?:of |like )?(?:natural )?(?:gas|"
                    r"propane)\b.{0,30}\b(?:do|safe)\b",
         ("**Get everyone out quickly.** Open a window if you are right by it.",
          "**No flame and no spark:** no lighter, no match, no light switch.",
          "Outside, turn the gas off at the main valve if you can.",
          "Go a safe distance from the house, such as to a neighbor's. From there, try 911 or the gas company.",
          "Do not turn the gas back on yourself. Only a qualified professional can."),
         _READY + " and " + _MEDLINE, kind="Safety card", note="",
         unless=r"\b(?:gasoline|mileage|exhaust|refrigerant|freon|a/?c)\b"),
    Card(alarm.MONOXIDE, r"\bcarbon monoxide\b.{0,40}\b(?:poison\w*|symptoms?|signs?|do|sick)\b|\b(?:signs?"
                         r"|symptoms?) of "
                         r"(?:carbon monoxide|co) \w+",
         ("**Get everyone into fresh air now,** and the pets. You cannot see or smell this gas.",
          "Try 911 from outside. Headache, dizziness, weakness, a sick stomach, chest pain and confusion are all "
          "signs. "
          "They can be in danger even if they seem fine.",
          "Someone still inside: tell someone before you go in. Open windows and doors to clear the air.",
          "Passed out and not breathing: start CPR, in the fresh air.",
          "Cars, stoves, lanterns, heaters and gas ranges all make it. Have them checked before you use them again."),
         _MEDLINE, kind="Safety card", unless=r"\b(?:where|install|mount|buy|best)\b"),
)

# Broader ones. They come after the older cards, so that "passed out in the heat" still brings up heat stroke.
LAST: tuple[Card, ...] = (
    Card(alarm.OUT, r"\brecovery position\b|" + _ABOUT + r"\bunconscious\b",
         ("Keep checking their breathing and pulse. If either stops, roll them onto their back and start CPR.",
          "**No sign of a hurt neck or back:** roll them toward you, onto their side. Bend the top leg so the hip and "
          "knee are at right angles. Tilt the head back gently to keep the airway open.",
          "**A fall, a crash or a blow to the head:** leave them as you found them while they are breathing. If they "
          "throw up, roll the whole body at once onto the side, keeping the head, neck and back in line.",
          "Nothing to eat or drink. No pillow under the head. No slapping, and no water in the face. Do not leave them "
          "alone.",
          "Keep them warm, and look for the cause: heavy bleeding, heat, a blow to the head, drugs or poison, a "
          "seizure, a stroke.",
          "**It is serious** if they do not wake within a minute, or if they fell or are hurt, are pregnant, are "
          "over 50, "
          "have diabetes, or had a seizure."),
         _MEDLINE + ", and Where There Is No Doctor (2025) for the causes", unless=r"\bbias\b"),
    Card(alarm.BREATH, r"\basthma attack\b|" + _ABOUT + r"\btrouble breathing\b",
         ("Let them sit in whatever way makes breathing easiest. Loosen tight clothes. Someone else tries 911.",
          "Help them use their own medicine, such as an asthma inhaler or home oxygen.",
          "**A hole in the chest that sucks air:** cover it with plastic wrap or a plastic bag. Seal three sides and "
          "leave the fourth open.",
          "No food or drink, and no pillow under the head: it can close the airway.",
          "Keep watching. A wheeze that goes quiet does not mean they are better. If breathing stops, start CPR."),
         _MEDLINE + ", and US Army ATP 4-02.11 for how they sit", unless=r"\b(?:dogs?|cats?|chickens?|hens?)\b"),
)
