"""Checked cards for workshop jobs that small models got wrong. Same idea as the first-aid cards in fieldcare.py."""

from __future__ import annotations

from ember.fieldcare import Card

SHOP = "Shop card"

CARDS: tuple[Card, ...] = (
    Card("water pump on the Nissan 3.5 V6 (VQ35DE)",
         r"\b(murano|maxima|altima|quest|pathfinder|vq35\w*|nissan)\b.{0,80}\bwater ?pump\b"
         r"|\bwater ?pump\b.{0,80}\b(murano|maxima|vq35\w*)\b",
         ("This engine has a timing chain, not a belt. The chain turns the pump, which sits inside the front of the "
          "engine, at the wheel-well end.",
          "It can come out through small access covers on the front timing cover, without taking the whole cover off: "
          "one cover is over the chain tensioner, the other over the pump.",
          "Before you start: battery off, engine cold, coolant drained, drive belts off, and the engine held up from "
          "below, because the mount on that side is in the way.",
          "Set cylinder 1 at top dead center and mark the crank pulley. Remove the tensioner cover, push the tensioner "
          "in, lock it with a pin and take it out. Tie or plug anything that could fall inside.",
          "Turn the crank only by hand and only a little (about 20 degrees) to put the slack at the pump. If the chain "
          "jumps a tooth on a sprocket the engine may not start, or may be damaged. That is the big risk of this job.",
          "Remove the pump bolts. Two 8 mm bolts screwed evenly into the pump's threaded holes push it out. "
          "Work it past "
          "the chain without forcing it.",
          "Fit new O-rings, wet with coolant, and make sure the chain sits on the pump's teeth before "
          "tightening. Refit "
          "the tensioner, pull its pin, seal the covers, then turn the engine two full turns by hand. If it "
          "binds, stop.",
          "Coolant often drips into the oil: change the oil and filter before starting it. Refill, run it with the "
          "heater on hot to clear air, and check for leaks."),
         "owner and shop write-ups of this job, not the factory manual",
         kind=SHOP, note="Get the tightening values and timing marks from Nissan's service manual (section EM, "
         "and CO for "
                         "cooling) before you start: Ember's library does not have them.",
         more=((r"\b(torque\w*|tighten\w*|ft.?lbs?|lb.?ft|n.?m|how tight)\b",
                "Ember does not have the tightening values for this engine, and any number the model gives is a guess. "
                "Too tight can crack the cover or strip the soft aluminum threads, and too loose leaks inside the "
                "engine. "
                "Look in Nissan's service manual for the 2013 Murano: section CO for the pump, section EM for the "
                "chain "
                "tensioner and covers. Values from other cars do not carry over."),)),
    Card("finding a shorted capacitor",
         r"\bshort(ed|ing|s)?\b.{0,40}\b(cap|caps|capacitors?)\b|\b(caps?|capacitors?)\b.{0,40}\bshort(ed|ing|s)?\b",
         ("Unplug it, take the battery out and let big capacitors discharge. Mains power supplies can hold a dangerous "
          "charge: check across the large capacitor with the meter on DC volts.",
          "Look first: cracked, burnt or bulging parts are the best clue.",
          "Use the resistance range, not the beeper. Many healthy circuits read low enough to beep.",
          "Put one probe on ground (a metal shield, screw hole or the minus input). Touch the other to the output of "
          "each regulator or coil. A rail that reads close to what the probes read when touched together is shorted. "
          "Rails that feed a big processor can read a few ohms and be fine.",
          "Every capacitor on that rail will now read shorted, because they are all joined. That does not make them "
          "bad: only one part is, and it may be a chip, not a capacitor.",
          "Narrow it down on the lowest ohms range: readings drop slightly as you get nearer the short. Most cheap "
          "meters cannot show this. Then lift or remove suspects one at a time, and measure the rail after each. "
          "When the rail recovers, the last part was the bad one.",
          "Test the removed part by itself to be sure. Replace it with the same value and at least the same voltage."),
         "the Electronics Q&A in Ember's library and common repair practice", kind=SHOP,
         note="With a current-limited supply set no higher than the rail's own voltage, the shorted part gets warm: a "
              "faster way when you have one."),
    Card("dead switching power supply",
         r"\b(power supply|power brick|psu|smps|wall wart|ac adapter)\b.{0,60}\b(dead|repair\w*|fix\w*|diagnos\w*"
         r"|broken|blown"
         r"|no (output|voltage|power)|won'?t (start|turn on))\b"
         r"|\b(repair|fix|diagnose|dead|broken)\w*\b.{0,40}\b(power supply|power brick|psu|smps|ac adapter)\b",
         ("Rule out the easy things: the outlet, the cord, and a short in what it feeds. Unplug the load and see "
          "whether "
          "the output comes back. A steady tick or blink usually means a short on the output.",
          "Unplug it from the wall before opening it. The biggest capacitor can hold 170 to 400 volts DC for a long "
          "time, "
          "enough to kill. Measure it on DC volts, drain it through a resistor (about 10,000 ohms, 5 watts or "
          "more, held on for half a minute, "
          "with "
          "insulated clips), then measure again. Work on it only when it reads under 10 volts.",
          "Look and smell: bulging or leaking capacitors, burnt parts, cracked solder at the plug and transformer.",
          "Check the fuse. If it is blown, do not just replace it: something shorted. Still unplugged, test the bridge "
          "rectifier, the main switching transistor and the output diodes. Near zero ohms both ways means shorted.",
          "If the fuse is good but nothing comes out, suspect the small start-up capacitor next to the control chip "
          "and "
          "the output capacitors. Fit the same value, the same or higher voltage, rated 105°C and low ESR.",
          "First power-up: put a 60 to 100 watt filament bulb in series with the live wire. A quick flash then dim is "
          "good. If it stays bright there is still a short: unplug it.",
          "Check that the output is right before connecting anything to it."),
         "the Electronics Q&A in Ember's library and common repair practice", kind=SHOP,
         note="Do not take readings on the mains side while it is plugged in. For a cheap adapter, fitting another "
              "one of "
              "the same voltage and polarity, and at least the same amps, is safer than a repair."),
    Card("removing a through-hole chip",
         r"\b(desolder\w*|remov\w*|pull\w*|tak(e|ing) out)\b.{0,60}\b(through.?hole|dip|chip|ic)\b.{0,80}"
         r"\b(solder\w*|desolder\w*|pads?|board|pcb)\b",
         ("If the chip is dead anyway, cut its legs off at the body with fine cutters. Then heat each leg by itself "
          "and "
          "lift it out with tweezers. This is the safest way for the pads.",
          "To keep the chip, first add flux and a little fresh leaded solder to every joint. Old and lead-free solder "
          "melts much more easily that way.",
          "Clear one hole at a time with a solder sucker or braid. Press lightly, and take the iron off after about 3 "
          "seconds. Let the spot cool before trying again.",
          "Legs joined to a big copper area need more heat: use a wider tip, not more force.",
          "Wiggle each leg with tweezers. It must move freely in its hole. If one is stuck, add solder and clear it "
          "again.",
          "Lift the chip only when every leg is loose. Pulling while one is still held is what tears pads off.",
          "Clean the holes with braid and alcohol, and fit a socket so that the next change needs no soldering."),
         "common electronics practice, and the desoldering pages in Ember's library", kind=SHOP,
         note="Work with moving air: do not breathe the smoke."),
    Card("soldering",
         r"\b(cold|dry|bad|cracked|dull) (solder(ed)? "
         r")?joints?\b|\b(iron|tip)\b.{0,40}\b(temp\w*|hot|degrees)\b.{0,60}\bsolder"
         r"|\bsolder\w*\b.{0,60}\b(temp\w*|how hot|degrees)\b|\b(temp\w*|how hot)\b.{0,60}\bsolder\w*\b|\bwhich flux\b",
         ("Power off, unplugged, and big capacitors discharged.",
          "Iron: 600 to 700°F (315 to 370°C) for leaded solder (60/40 or 63/37), 650 to 750°F (345 to 400°C) for "
          "lead-free. If a joint takes over about 4 seconds, use a wider tip before more heat.",
          "Flux: rosin or no-clean, made for electronics. Never acid or plumbing flux: it eats the copper.",
          "A cold joint looks lumpy, grainy or balled up, often with a ring-shaped crack round the pin. Lead-free "
          "joints are dull even when good, so go by the shape: a good one curves smoothly from pad to pin.",
          "To fix it: add flux, touch the clean, tinned tip to the pad and the pin together, wait a second or "
          "two, feed in "
          "a little fresh solder until it flows, take the solder away, then the iron. Keep it still until it sets.",
          "Then check it with a meter: near zero ohms from pin to trace, and no short to the pad beside it."),
         "common electronics practice, and the soldering pages in Ember's library",
         r"\b(copper pipe|pipes?|plumbing|roof|gutter|reflow oven)\b", kind=SHOP, note="Work with moving air: do not "
         "breathe the smoke, and wash your hands after leaded solder."),
)
