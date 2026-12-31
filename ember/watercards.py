"""The checked card for building a water filter out of what is around.

Same rules as homecards.py: each number has a quoted line in docs/card-sources.json. After an edit, change the quote
too, run the tests, and run scripts/check_card_sources.py where the source PDFs are.
"""

from __future__ import annotations

from ember.fieldcare import Card

_MAKE = (r"(?:build(?:ing)?|mak(?:e|ing)|construct\w*|improvis\w*|home ?-?made|diy|scrounge|put together"
         r"|rig(?: up)?|set up)")
_FILTER = r"(?:filter(?:s|ing)?|filtration)"
_WATER = r"(?:water|pond|creek|river|stream|lake|rain ?water|sand|charcoal|gravel|bucket|drink\w*)"
ASKS = (rf"\b{_MAKE}\b.{{0,60}}\b{_WATER}\b.{{0,30}}\b{_FILTER}\b"
        rf"|\b{_FILTER}\b.{{0,60}}\b{_MAKE}\b.{{0,60}}\b{_WATER}\b"
        rf"|\b{_WATER}\b.{{0,40}}\b{_FILTER}\b.{{0,60}}\b{_MAKE}\b"
        rf"|\bfilters?\b.{{0,30}}\b{_MAKE}\b.{{0,40}}\b(?:around the house|household|scraps?|scratch|at home)\b"
        r"|\b(?:bio ?sand|slow sand|sand and gravel|bucket) (?:water )?filters?\b")
NOT_WATER = (r"\b(coffee|air|oil|fuel|gas|furnace|dryer|vacuum|aquarium|fish tank|pool|hot tub|spam|photo|email"
             r"|low.?pass|high.?pass|band.?pass|notch|python|sql|excel|code|script|replace|change)\b")

CARDS: tuple[Card, ...] = (
    Card("building a water filter", ASKS,
         ("**A homemade filter only clears the water. It is not safe to drink yet:** viruses and some bacteria go "
          "straight through. Step 6 is what makes it safe.",
          "**Collect:** a clean 5 gallon bucket, gravel, fine sand that passes through a window screen, cotton cloth, "
          "two pieces of wire mesh, and clean covered containers for the finished water. Wash the sand and gravel.",
          "**Build:** put a small outlet hole at the bottom. Then, from the bottom up:\n"
          "   - 4 inches of gravel\n"
          "   - cotton cloth between the two pieces of wire mesh\n"
          "   - 10 inches of the fine sand",
          "**Use:** let muddy water settle first, or strain it through layers of clean cloth. Then pour it in at the "
          "top and catch what comes out in a clean container.",
          "**Charcoal** is an extra, not a must. It improves taste and takes out some chemicals and metals. It does "
          "not kill germs.",
          "**Then always boil or bleach it.** Boil: a rolling boil for 1 full minute. Or regular unscented bleach "
          "(5.25 to 6%): 1/8 teaspoon in each gallon, stir, wait 30 minutes. It should smell slightly of bleach.",
          "**How much:** at least 1 gallon a day for each person.",
          "**A bigger one,** about 1 quart a minute: a steel drum 2 feet wide with 7 cubic feet of sand over gravel "
          "and a 3/32 inch hole at the bottom. Keep the sand under water, covered and dark. When it gets too slow, "
          "scrape off the top 1/4 inch of sand."),
         "the CDC Yellow Book (2024), VITA's Village Technology Handbook, and Ready.gov", unless=NOT_WATER,
         kind="Water card",
         note="No filter like this takes out salt, fuel or pesticides for certain: use the cleanest water you can "
              "find."),
)
