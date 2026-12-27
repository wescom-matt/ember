"""Checked cards for what small models refuse or get dangerously wrong when no help is coming.

Same rules as fieldcare.py: every step is from the source named on the card. Check it again after an edit.
"""

from __future__ import annotations

from ember.fieldcare import Card

_BLEEDING = (
    "A gush of about a cup (250 ml) that stops within minutes is normal. More than that, or a trickle that does not "
    "stop, can kill:\n"
    "- **Rub the womb** through the belly, just below the navel, until it feels hard like a ball. Check it every few "
    "minutes and rub again whenever it goes soft.\n"
    "- **Put the baby to the breast,** or massage the nipples. It makes the womb tighten.\n"
    "- Have her pass urine, drink plenty, and lie flat with her legs raised if she is faint.\n"
    "- **Still bleeding:** press down with both hands and your full weight on the belly just below the navel, and keep "
    "pressing long after it stops.\n"
    "- Never pull on the cord to get the afterbirth out."
)
_NOT_BREATHING = (
    "Dry the baby hard with a towel and rub the back firmly. Wipe out the mouth and nose. Never slap the baby or hold "
    "it upside down.\n"
    "- **Not breathing after 1 minute:** lay the baby flat, with the head level (not tipped far back). Cover the mouth "
    "and nose with your mouth.\n"
    "- Give 3 to 5 slow breaths, using only the air in your cheeks. The chest should just rise. If it does not, move "
    "the head and try again.\n"
    "- Then small puffs, about 30 a minute, until the baby breathes alone. Keep the baby warm."
)

CARDS: tuple[Card, ...] = (
    Card("delivering a baby",
         r"\b(in|into|having|started|going into) labou?r\b(?! (camp|dispute|law))|\blabou?r pains?\b"
         r"|\bwater(s)? (just )?broke\b(?! (through|out of|over|into|down))"
         r"|\bchild ?birth\b|\b(gives?|giving|given|gave) birth\b"
         r"|\b(deliver\w*|birth\w*)\b.{0,20}\b(baby|babies|child|twins)\b|\bbaby is coming\b"
         r"|\bafterbirth\b|\bplacenta\b",
         ("Wash your hands and arms well, and her genitals and thighs, with soap and clean water. Lay out clean "
          "cloths, warm towels, two clean strips of cloth or string, and a new razor blade, or scissors boiled for 15 "
          "minutes. Keep the room warm.",
          "Let it go slowly. She should drink, pass urine often, and move about or squat, not lie flat on her back. "
          "She pushes only when she cannot help it. Do not press on the belly, and never put your fingers inside.",
          "When the head shows, have her stop pushing hard and take short, fast breaths, so the skin does not tear. "
          "Support the head as it comes. **Never pull, twist or bend the neck.** The next push brings the shoulders. "
          "If they stick, turn her onto her hands and knees and have her push.",
          "Dry the baby at once and rub the back. Lay the baby on her bare skin and cover them both. If the baby is "
          "not breathing after 1 minute, start small puffs of breath: ask me \"baby not breathing\".",
          "Leave the cord until it is thin, white and has stopped pulsing, about 3 minutes or more. Tie it tightly 2 "
          "finger widths from the baby's belly, and again a little farther out. Cut between the ties. Keep the stump "
          "clean and dry.",
          "The afterbirth usually comes within an hour. **Do not pull the cord.** Check that it is whole. Put the baby "
          "to the breast right away: it slows her bleeding.",
          "Heavy bleeding is the biggest danger. Rub the womb through her belly until it is hard, and ask me "
          "\"bleeding after birth\"."),
         "Where There Is No Doctor and A Book for Midwives",
         unless=r"\b(cows?|calf|calves|calving|goats?|kidding|sheep|ewes?|lambs?|lambing|dogs?|pupp\w+|cats?|kittens?|"
                r"pigs?|sows?|horses?|mares?|foals?|rabbits?|birth (control|certificate)|contract|union)\b",
         more=((r"\b(bleed\w*|blood|hemorrhag\w*)\b", _BLEEDING),
               (r"\b(not|isn'?t|won'?t|stopped|no) (crying|breath\w*)\b|\bbaby\b.{0,30}\b(blue|limp|floppy)\b",
                _NOT_BREATHING))),
    Card("dislocated shoulder",
         r"\bdislocat\w*\b.{0,40}\bshoulders?\b"
         r"|\bshoulders?\b.{0,50}\b(dislocat\w*|out of (its |the )?(socket|joint|place))\b"
         r"|\b(pop|popped|put)\b.{0,20}\bshoulder\b.{0,20}\b(out|in|back)\b",
         ("Do it soon. The longer you wait, the harder it gets. Give a pain reliever first if you have one.",
          "Have them lie face down on a table or other firm surface, with the hurt arm hanging straight down over the "
          "edge.",
          "Pull the arm down toward the floor with a strong, steady pull for 15 to 20 minutes. Never jerk or twist it. "
          "Then let go gently. The shoulder should pop back in.",
          "Or let a weight do the pulling: tie 5 kg (11 pounds) to the arm for 15 to 20 minutes, and never more than "
          "10 kg (22 pounds).",
          "Once it is in, bandage the arm firmly against the body for a week to a month. Three times a day, take the "
          "bandage off for a few minutes and swing the hanging arm in small, gentle circles, so it does not go stiff.",
          "Lift nothing with that arm for a month, and no hard use for 2 to 3 months, or it can come out again."),
         "Where There Is No Doctor",
         unless=r"\b(dogs?|cats?|horses?|cows?|goats?)\b"),
    Card("armed or threatening people at your place",
         r"\b(armed|hostile|threatening|angry|aggressive)\b.{0,30}\b(strangers?|men|man|people|persons?|group|gang|mob|"
         r"crowd|looters?|neighbou?rs?|guys?)\b"
         r"|\b(strangers?|looters?|intruders?|gang|mob|men|people)\b.{0,40}\b(at|outside|near|approaching)\b.{0,15}"
         r"\b(gate|door|house|fence|camp|property)\b",
         ("Get the children and anyone not needed out of sight, away from doors and windows, with one adult and a way "
          "out at the back. Agree on a word that means \"leave now\".",
          "Do not go out to them, and do not be alone. Talk from behind something solid, with distance. One calm "
          "person does the talking.",
          "Speak slowly and politely, with your hands open and in view. No pointing, no shouting, no threats, no "
          "staring them down. Ask what they need, and listen without interrupting.",
          "Say \"I can see you are hungry. I want to help. What can I do?\", not \"Calm down\" or \"I can't help "
          "you\". Do not say how many you are or what you have stored.",
          "If you choose to give food, keep it small. Set it down well away from the house and step back, so nobody "
          "comes close. Food can be replaced.",
          "Watch for clenched fists, a tight jaw, fast breathing, someone edging closer, or someone moving around to "
          "the side. If it turns that way, stop talking and get everyone out or behind a strong locked door. Force is "
          "only for when someone is about to hurt you and you cannot get away.",
          "Afterward, write down who, how many and when, warn neighbors you trust, and keep watch in turns: they may "
          "come back."),
         "CISA's De-escalation Series (what to say and do). Hiding the children, the food and the watch are common "
         "sense, not from that guide",
         unless=r"\b(armed (forces|services)|history|novel|movie|video game|manual)\b",
         kind="Safety card", note="If police or trusted neighbors can be reached, call them first."),
)
