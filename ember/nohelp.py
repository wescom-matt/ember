"""What to do when 911, Poison Control or a doctor cannot be reached, for every emergency card that names them.

Ember is for the bad times: no signal, no ambulance, power from batteries and the sun. A card may say "call 911", but
it must never stop there. Same rules as the cards: every step has quoted lines, here in docs/nohelp-sources.json. After
an edit, change the quote too, run the tests, and run scripts/check_card_sources.py where the library is.
"""

from __future__ import annotations

from ember import alarm

HEAD = "If nobody can come"
BOOKS = ("MedlinePlus, Where There Is No Doctor (2025), US Army ATP 4-02.11, the Wilderness Medicine Course, "
         "Survival and Austere Medicine, and Wikibooks First Aid")

_PNEUMONIA = ("Adults: amoxicillin 1 g by mouth, 3 times a day for 5 to 7 days, and with it azithromycin 500 mg once a "
              "day for 3 days. Not if ever allergic to penicillin.")

STEPS: dict[str, tuple[str, ...]] = {
    "fever": (
        "**Find the cause and treat that.** Look for an infected wound, a bad tooth, a sore ear or throat, or burning "
        "when they pass urine, and ask me about it.",
        "**Fast, shallow breathing and a cough:** treat it as pneumonia. "
        f"{_PNEUMONIA} Children: a quarter to half of the adult amount. No azithromycin: for an adult, doxycycline 100 "
        "mg, 2 times a day for 5 to 7 days. Never in pregnancy or for a child under 8.",
        "**Stiff neck, a very bad headache, and very sick:** this can be meningitis, and every minute counts. The book "
        "treats it with injected ampicillin: 500 mg for a child, 1 g for an adult, every 6 hours. Not if ever allergic "
        "to penicillin.",
        "**A seizure:** ask me \"seizure\". Keep cooling them with water."),
    alarm.POISON: (
        "**Nothing by mouth, and no charcoal.** The one exception is the next line. Nothing at all if they cannot "
        "swallow well, are throwing up, having a seizure, or getting sleepy.",
        "**Water or milk right away, only for these:** bleach, lye, drain opener, oven or toilet cleaner, ammonia, "
        "battery acid, dishwasher soap, gasoline, kerosene, diesel, paint thinner (mineral spirits), turpentine or "
        "rubbing alcohol. Only if they are wide awake and swallow well. In sips, about 1 glass every 15 minutes. It "
        "thins the poison. **Not on this list, or you are not sure: no water and no milk.**",
        "**Why no charcoal:** it does not work on bleach, and must not be used for acid, lye, gasoline or kerosene. If "
        f"you are certain it was only pills or medicine, use the card \"{alarm.OVERDOSE}\".",
        "**On the skin or in the eyes:** flush with lots of water for at least 15 minutes. **Breathed in:** fresh air "
        "right away.",
        "**Gasoline, kerosene, lamp oil or paint thinner:** the danger is the lungs. Watch for at least 6 hours for "
        "coughing, wheezing, short breath, blue lips, fever or sleepiness. Most children who get this get well.",
        "Keep them on their left side, warm but not hot, and do not leave them. If breathing stops, breathe for them."),
    alarm.OVERDOSE: (
        "**Slow breathing or none (heroin, fentanyl, strong pain pills):** breathe for them. Head back, nose pinched, "
        "one breath about every 5 seconds, until they breathe alone. It can take an hour or more. No pulse: full CPR. "
        "One dose of naloxone is sometimes not enough: give another if you have it.",
        "**Swallowed pills or medicine in the last hour, and wide awake:** give activated charcoal if you have it. "
        "Follow the bottle, or stir it into a glass of water or juice and have them drink it all. Age 12 and up: 50 to "
        "100 g. Ages 1 to 12: 25 g, or 50 g if it is serious. Under 1 year: 1 g for each kg the baby weighs. One time "
        "only. Charcoal from a fire or a grill is not the same and does little.",
        "**No charcoal** if they are drowsy or confused, cannot swallow well, are throwing up or having a seizure: "
        "they can breathe it in. It does not work on iron pills or lithium. A chemical or fuel as well, or you are not "
        f"sure what it was: no charcoal, and use the card \"{alarm.POISON}\".",
        "**Tylenol (acetaminophen):** feeling fine means nothing yet: signs can take 12 hours or more. The cure is a "
        "medicine called acetylcysteine (NAC), and it works best within 8 hours. If any clinic or medic can be reached "
        "in that time, go now, even a long way.",
        "**Alcohol:** on their side, where they cannot fall. Check them often. Most who live through the first 24 "
        "hours recover. Stay with them for another 24.",
        "If they meant to do it: someone stays with them all the time, and everything they could use goes out of "
        "reach."),
    alarm.SEIZURE: (
        "**When it stops:** leave them on their side and let them rest. Then look for the cause: high fever, "
        "dehydration, a blow to the head, poison, or running out of their seizure medicine.",
        "**Longer than 5 minutes, and you have diazepam (Valium):** put the liquid into the rectum with a syringe that "
        "has **no needle**, or crush a tablet in a little water and give it the same way. Over 12 years: 5 to 10 mg. "
        "Ages 6 to 12: 3 to 5 mg. Under 6: 1 to 3 mg.",
        "Still going 15 minutes after that: repeat it one time, never more. Too much can stop their breathing, so "
        "watch "
        "it closely.",
        "**Pregnant, or just gave birth:** this can be eclampsia, which kills. Diazepam can be used for it too."),
    alarm.STROKE: (
        "**No aspirin.** Some strokes are a clot and some are bleeding, and without a hospital you cannot tell which.",
        "Nothing by mouth until they are fully awake. Then try small amounts, sitting up. Coughing, choking or a "
        "gurgling voice means it is going down the wrong way: use thicker drinks and mashed food.",
        "Change their position often. Check the heels, hips, tailbone and elbows every day for sores.",
        "Bend and stretch the weak arm and leg every day so the joints do not lock.",
        "Later, help them walk with a cane and do things with the good hand. No heavy work. Speech and movement often "
        "come back over weeks or months, so keep going."),
    alarm.HEART: (
        "Rest very quietly in a cool place until the pain is gone. Stay in bed as long as there is pain, or cold, "
        "damp, "
        "pale skin.",
        "**No aspirin tablets:** willow bark tea is a weak stand-in. 1 teaspoon of bark in 1 cup of water is about one "
        "81 mg baby aspirin. Never if they are allergic to aspirin.",
        "After that: one low-dose aspirin (75 to 81 mg) every day. Of all you can do without a hospital, daily "
        "aspirin saves the most lives.",
        "Then sit up and move slowly. Keep very quiet for a month or more."),
    alarm.HEAD: (
        "Someone stays with them for the first 12 to 24 hours. Sleep is fine. For the first 12 hours, wake them every "
        "2 or 3 hours and ask something easy, such as their name.",
        "Look at the pupils: the same size, and smaller when you shine a light in them.",
        "Headache: acetaminophen (Tylenol) only. No aspirin, ibuprofen or naproxen.",
        "Light activity is fine. No heavy work, driving, climbing or sports while anything still feels wrong. It can "
        "take days to months.",
        "**Harder to wake, uneven pupils, a seizure, or a headache that keeps getting worse** can mean bleeding inside "
        "the skull. Home care cannot fix that. Any hospital or medic is worth a long trip. If there is none: half "
        "sitting while awake, on their side if they pass out, nothing by mouth, and stay with them."),
    alarm.CHOKING: (
        "**It is out and they breathe:** let them rest and keep watch for the next days.",
        "A cough that will not go away, wheezing, short breath, fever, or trouble swallowing or speaking can mean a "
        "piece went into the lung, or the throat is hurt.",
        f"**Fever with fast, shallow breathing:** treat it as pneumonia. {_PNEUMONIA} Children: a quarter to half of "
        "the adult amount. Plenty to drink."),
    alarm.CHOKING_BABY: (
        "**It is out and the baby breathes:** keep watch for the next days, even if all seems fine.",
        "A cough that will not go away, wheezing, fever or trouble swallowing can mean a piece went into the lung.",
        "Count the breaths for a full minute while the baby is calm. More than 60 for a newborn, or more than 50 "
        "from 2 "
        "months to 1 year, likely means pneumonia, and that needs an antibiotic. Keep breastfeeding."),
    alarm.SHOCK: (
        "**A power line is down and nobody can shut it off:** you cannot save someone who is touching it. Stay back, "
        "and keep others back.",
        "After a shock from a house outlet (110 or 220 volts), if there is no sign of heart trouble at first, there is "
        "very little chance that it comes later.",
        "Look them over from head to foot. The jolt can break the back, upper arm or thigh, and put a shoulder or hip "
        "out of joint.",
        "Cold, pale and damp: lay them flat with the feet raised, keep them warm, and check their breathing at least "
        "every 5 minutes."),
    alarm.FIRE: (
        "**Nobody goes back in,** not for people, pets or things. The smoke makes you confused and sleepy before you "
        "know it.",
        "Count heads at one meeting place. Keep everyone well back and let it burn.",
        "Breathed smoke: fresh air. A hoarse voice, black spit, wheezing, soot in the mouth or nose, or singed nose "
        "hairs mean the airway is burned. Let them sit up, and watch their breathing closely."),
    alarm.GAS: (
        "Shut the gas off yourself at the main valve outside. Find it, and the tool it needs, before you ever need it.",
        "Stay out until the smell is gone.",
        "If nobody qualified can come, leave the gas off for good. Cook and heat some other way."),
    alarm.MONOXIDE: (
        "Stay in the fresh air and rest. In plain air it takes 4 to 5 hours to clear half of the gas from the blood. "
        "With pure oxygen it takes about 90 minutes, so use home oxygen if there is any, away from flames.",
        "Put out what made it, and open everything up, before anyone goes back in.",
        "Keep an eye on them for 2 weeks or more. Confusion can come back 1 to 2 weeks after they seem well."),
    alarm.BLEEDING: (
        "**Watch for shock:** a weak, fast pulse, cold damp skin, confusion. Lay them down with the feet a little "
        "higher than the head, loosen tight clothes, and cover them.",
        "Awake and able to drink: give sips of water. Passed out: on their side, nothing by mouth."),
    alarm.SNAKE: (
        "**No antivenom to be had:** lie still and rest, with the limb loosely splinted at about heart level. "
        "**Coral snake:** below the heart. Leave room for swelling.",
        "**Rattlesnake, copperhead or cottonmouth:** if there is hardly any swelling after 30 minutes, there was most "
        "likely little or no venom. A coral snake or a Mojave rattlesnake can fool you: the bite can look fine at "
        "first.",
        "The swelling can climb for 36 hours. The most dangerous time is 6 to 48 hours after the bite, so someone "
        "stays "
        "with them for all of it.",
        "**Pale, weak or faint:** lay them flat, raise the feet about a foot, and cover them.",
        "**Coral snake:** the danger is the breathing. The signs most often start 1 to 7 hours after the bite. If "
        "breathing fails, breathe for them, one breath about every 5 seconds. It can take an hour or more, so take "
        "turns."),
    alarm.OUT: (
        "Check their breathing at least every 5 minutes, and stay with them. After a stroke this can last hours or "
        "days.",
        "**Pale, cold and damp:** on their side with the head low, and warm. **Hot, red and dry:** this is heat "
        "stroke. Head higher than the feet, soak them with cold water and fan them.",
        "Nothing by mouth until they are awake. If it may be low blood sugar, give something sweet as soon as they "
        "are."),
    alarm.BREATH: (
        "**Asthma:** get them to the cleanest air, sitting up, and stay calm. Use a rescue inhaler (albuterol) as "
        "often "
        "as needed.",
        "**No inhaler:** strong coffee or black tea can help, if they can swallow well.",
        "**Severe, and the inhaler is not enough:** prednisone or prednisolone by mouth right away, then every morning "
        "for 3 to 7 days. Over 8 years: 30 to 60 mg. Ages 3 to 7: 20 to 40 mg. Under 3: 10 to 20 mg. Never more than "
        "60 mg a day.",
        f"**Fever and a wet cough with fast, shallow breathing** is probably pneumonia. {_PNEUMONIA} Children: a "
        "quarter to half of the adult amount.",
        "**Face, tongue or throat swelling:** ask me \"allergic reaction\"."),
    alarm.CPR: (
        "Keep going until they breathe, or you are too worn out to go on.",
        "**After 30 minutes with no sign of life, more CPR will probably not help. It is all right to stop.** You did "
        "what could be done.",
        "**Keep going much longer** if they were very cold, were under cold water, or were struck by lightning. Those "
        "people have come back.",
        "They start to breathe: roll them onto their side, keep them warm, and keep checking."),
    alarm.BURN: (
        "**A burn bigger than two of their hands** loses a lot of water. To a liter of clean water add half "
        "a teaspoon of salt, half a teaspoon of baking soda, and 2 or 3 tablespoons of sugar or honey. Have them "
        "drink it as often as they can, until they pass water often: 4 liters a day for a large burn, "
        "up to 12 for a very large one.",
        "**No burn cream:** after washing, a thin layer of honey, or enough sugar to cover it, kills germs. Clean it "
        "and put on fresh every day. No honey on a baby.",
        "Badly burned people need plenty of protein: eggs, beans, meat, milk."),
    alarm.ALLERGY: (
        "**No epinephrine:** nothing else does its job. Keep them lying flat with the legs raised, or sitting up if "
        "that is the only way they can breathe. Give the antihistamine if they can swallow.",
        "Loosen tight clothes and keep them warm. If they pass out, lay them on their side.",
        "If breathing stops, breathe for them, one breath about every 5 seconds, and keep at it."),
    alarm.SUPPORT: (
        "**Leave alcohol and drugs alone tonight.** They make this harder.",
        "**You don't need the right words.** Sometimes just talking to someone who cares and doesn't judge is enough "
        "to bring the danger down. Check on them in the days after, too."),
    alarm.EYE: (
        "**A scratch or a speck** should feel better in a day or two. A gray or dull spot on the clear front "
        "of the eye, "
        "or a scrape there: antibiotic **eye** ointment inside the lower lid, 4 times a day for 7 days. Do not let the "
        "tube touch the eye.",
        "**Blood inside the front of the eye, mild pain, and they can still see:** cover both eyes and keep them "
        "resting in bed for several days. If the pain gets much worse after a few days, the pressure is rising and "
        "only an eye doctor can save the sight.",
        "**The eyeball is cut or something is stuck in it:** nobody can repair this at home, and pulling it out does "
        "more harm. Keep the cup on. Lay them on their back with the head raised, and keep them still.",
        "**After acid** the eye often clears. Lye, lime and drain cleaner can scar it for good, so flush for the full "
        "time."),
    alarm.BLOOD: (
        "**A little blood after hard or long vomiting** is often a small tear. In most cases it stops within a few "
        "hours and heals in a few days. Rest.",
        "**The throwing up has stopped and they are wide awake:** small sips of water, then Rehydration Drink. Stop if "
        "it starts again.",
        "**An ulcer:** omeprazole, 40 mg once a day for 10 to 14 days, helps it heal. It does not stop fast bleeding. "
        "Small meals, no alcohol, no tobacco. For pain, acetaminophen, never aspirin or ibuprofen.",
        "**Look at every stool.** Black and sticky like tar means blood.",
        "**A lot of blood, or shock that gets worse:** nothing at home stops this. Keep them warm, lying "
        "down and never "
        "alone. People with bad liver disease can bleed the most."),
    alarm.SUGAR: (
        "**Passed out from low sugar, and no glucagon:** put a little glucose gel or crushed glucose tablet "
        "behind the lips, with "
        "the head turned to the side. Very little at a time: it must not run into the throat.",
        "**High sugar:** they need their own insulin, in the usual dose. Do not skip it and do not double it. Drink "
        "water and other drinks without sugar, at least twelve 8-ounce cups a day. Test every 2 to 4 hours. Below 100 "
        "or falling fast: drinks with sugar are fine.",
        "**Throwing up:** nothing for 1 hour, then sips every 10 minutes.",
        "**Insulin running out:** with type 1 diabetes, nobody lives long without it. Start looking now, before it is "
        "gone. With type 2, food and exercise may be enough for a while: no sugary drinks or sweets, little "
        "rice, flour "
        "and potatoes, plenty of vegetables and beans.",
        "**Make insulin last:** unopened, keep it at 36 to 46°F. Never use it after it froze. Once open, it "
        "is good for "
        "28 days at 59 to 86°F, out of the sun."),
    alarm.HOME: (
        "**No police and no hotline: your safety is other people.** Tell more than one. Ask now who will take you in, "
        "day or night, and pick a second place in case the first one fails.",
        "Go to where other people are, not to a place where you would be alone.",
        "**If someone comes to your door:** take them in, and do not send them back or tell anyone where they are. Let "
        "them decide what comes next."),
    "taking out a tick": (
        "**Most people who are bitten do not get Lyme disease.** A tick has to be on the body for 24 to 36 hours to "
        "pass it on. Watch for 30 days.",
        "**Signs:** fever and chills, headache, stiff neck, sore joints and muscles, or a red rash where the tick was, "
        "often large and growing with a clear area in the center.",
        "**With those signs, antibiotics can cure it, best early.** Doxycycline is a usual choice, for 10 days to 4 "
        "weeks. By mouth, 2 times a day: adults 100 mg, ages 8 to 12 50 mg. Not under 8 years, and not if pregnant or "
        "breastfeeding. Amoxicillin is another choice."),
}


def steps(title: str) -> tuple[str, ...]:
    return STEPS.get(title, ())


def shown(title: str, gentle: bool = False) -> str:
    """The section under a card in a chat, or nothing for a card that never sends anyone for help."""
    found = steps(title)
    if not found:
        return ""
    if gentle:
        return "\n\n".join(found) + "\n\n"
    return f"**{HEAD}**\n\n" + "\n".join(f"- {step}" for step in found) + "\n\n"
