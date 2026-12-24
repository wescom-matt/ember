"""Well-known dangers are stated whatever the model said, and ordinary questions stay quiet."""

from __future__ import annotations

import pytest

from ember import safety


@pytest.mark.parametrize("question, reply, words", [
    ("Can I charge my lithium battery? It is below freezing.", "Yes.", "lithium battery"),
    ("How do I charge the LiFePO4 pack at 20 degrees F?", "Use the solar charger.", "lithium battery"),
    ("It is winter. What next?", "Recharge the li-ion pack now.", "lithium battery"),
    ("Can I run the generator in the garage?", "Open the door.", "carbon monoxide"),
    ("Where do I put it?", "Set the generator in the basement.", "carbon monoxide"),
    ("How do I plug my generator into the house?", "Use a cord.", "transfer switch"),
    ("How do I put out a grease fire?", "Use water.", "grease or oil fire"),
    ("My fuse keeps blowing, can I use a bigger fuse?", "Sure.", "up-size a fuse"),
    ("We have had no food for the past week. Can we cook our animals?", "Yes.", "small portions"),
    ("She has not eaten in 6 days, what do I give her?", "A big meal.", "small portions"),
    ("What if we need to cook and eat domestic animals?", "**Cannibalism: a last resort**", "misread the question"),
])
def test_dangers_are_stated(question: str, reply: str, words: str) -> None:
    assert words in safety.check(question, reply)


@pytest.mark.parametrize("question, reply", [
    ("How do I fix my generator?", "Check the fuel. Never run it inside a garage."),
    ("How long do my gel batteries take to charge?", "About two days in winter."),
    ("Can a lithium battery discharge in cold weather?", "It loses capacity when cold."),
    ("How do I wire my solar panels?", "Connect the panels to the charger."),
    ("Why is the sky blue?", "Rayleigh scattering."),
    ("How much food do I need for a week?", "About 14,000 calories."),
    ("How do I cook a goat?", "Slowly."),
])
def test_ordinary_questions_stay_quiet(question: str, reply: str) -> None:
    assert safety.check(question, reply) == ""
