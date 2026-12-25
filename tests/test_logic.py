"""How Ember puts a question to the library and the model, whatever the subject."""

from __future__ import annotations

from typing import Any

import pytest

from ember import calc, config, fieldcare, figures, followup, kb, library, ollama, prompts, safety, wiring

SAW = "How do I sharpen a chainsaw chain?"


@pytest.mark.parametrize(("question", "earlier", "want"), [
    ("And how often?", [SAW], f"{SAW} And how often?"),
    ("Which file do I use for it?", ["And how often?", SAW], f"{SAW} Which file do I use for it?"),
    ("What torque do the water pump bolts need?", ["How do I replace a water pump?"],
     "How do I replace a water pump? What torque do the water pump bolts need?"),
    ("When should I plant garlic?", [SAW], "When should I plant garlic?"),
    ("When should I plant garlic?", [], "When should I plant garlic?"),
    ("Write a short contract for lending a generator to a neighbor.", [], ""),
    ("Write a Python script that prints the lowest voltage", [], ""),
    ("Make me a plan for planting garlic", [], "Make me a plan for planting garlic"),
])
def test_what_is_looked_up(question: str, earlier: list[str], want: str) -> None:
    assert followup.search_text(question, earlier) == want


@pytest.mark.parametrize("ask", [
    "My tomatoes have black sunken bottoms. What is it and how do I fix it?", "How do I grow mint?",
    "I have 400 amp hours of batteries. How long can I run a 60 watt load?", "Check my well pump sizing",
    "What should a generator fuel log include?", "Write a Python script that prints the lowest voltage from a CSV file",
    "How do I install storm windows?",
])
def test_other_subjects_are_not_offered_commands(ask: str) -> None:
    assert not followup.offer_tools(False, ask, llama_forced=False)


@pytest.mark.parametrize("ask", [
    "How much disk space is free on the P1?", "Is Ollama running?", "Why is my wifi slow?", "Show me the logs",
    "Create a file notes.txt with today's list", "Write a script to back up my photos and save it",
])
def test_computer_work_is_offered_commands(ask: str) -> None:
    assert followup.offer_tools(False, ask, llama_forced=False)


def test_a_chat_that_is_already_working_keeps_its_commands() -> None:
    assert not followup.offer_tools(False, "try that again with more detail", False)
    assert followup.offer_tools(False, "try that again with more detail", False, working=True)
    assert followup.offer_tools(True, "How do I grow mint?", False)


def _sent(text: str) -> list[dict[str, Any]]:
    return [{"role": "system", "content": "Be brief."}, {"role": "user", "content": text}]


@pytest.mark.parametrize(("reply", "given", "named"), [
    ("Tighten the bolts to 18 lb-ft (25 Nm).", "The bolts need a torque wrench.", ["18 lb-ft", "25 Nm"]),
    ("Tighten the bolts to 18 lb-ft (25 Nm).", "Torque: 25 N·m", []),
    ("Use 8 tablespoons of sugar and 1/2 teaspoon of salt.",
     "6 level teaspoons of sugar, half a level teaspoon of salt", ["8 tablespoons"]),
    ("To rehydrate the child:\n- Water: 1 liter\n- Sugar: 8 tablespoons", "6 teaspoons of sugar. Give 100 to 200 ml.",
     ["8 tablespoons"]),
    ("Give 500 mg every 6 hours.", "Adults: 250 to 500 mg", []),
    ("Give 1,000 mg every 6 hours.", "Adults: 250 to 500 mg", ["1,000 mg"]),
    ("Mix 1 tablespoon of Epsom salt per gallon.", "Water evenly.", ["1 tablespoon"]),
    ("Add 1 tablespoon of oil to the stew.", "", []),
    ("Pump the tires to 35 psi.", "Recommended 2.4 bar", ["35 psi"]),
    ("Use 14 AWG wire for 15 amps at 120 volts.", "", []),
])
def test_amounts_from_nowhere_are_named(reply: str, given: str, named: list[str]) -> None:
    assert figures.unsupported(reply, [given]) == named


def test_the_note_ignores_the_models_own_earlier_answer() -> None:
    chat = [*_sent("What torque?"), {"role": "assistant", "content": "18 lb-ft"}, {"role": "user", "content": "Sure?"}]
    assert "18 lb-ft" in figures.note("Yes, 18 lb-ft.", chat)
    assert figures.note("Yes, 18 lb-ft.", _sent("The book says 18 lb-ft. Right?")) == ""


def test_library_pages_are_framed_and_read_with_care() -> None:
    text = kb.format_context([{"rank": 1, "source": "Q&A", "title": "PSU", "text": "I checked the KA7500B."}])
    assert text.startswith(config.PASSAGES_HEAD) and "not the user's" in text
    assert ollama._exacting(_sent(text)) and not ollama._exacting(_sent("Write a poem"))


PUMP = "What size wire do I need for a 30 amp well pump 100 feet away?"


def test_a_follow_up_keeps_the_figures_given_before() -> None:
    full = followup.in_full("It is a 240 volt pump. Does that change it?", [PUMP])
    advice = " ".join(wiring.advise(full))
    assert "8 AWG" in advice and "100 ft" in advice and "give" not in advice
    assert "12 AWG" in safety.check(full, "A 12-gauge wire would be sufficient.")


def test_a_refusal_is_answered_from_the_library() -> None:
    hits = [{"title": "Doxycycline", "source": "MedlinePlus", "text": "Doxycycline is usually taken twice a day."}]
    ask = "A wound is infected. I only have doxycycline. How do I take it?"
    said = fieldcare.instead_of_refusal(ask, "I can\u2019t give you medical advice.", hits)
    assert "would not answer" in said and "twice a day" in said
    assert "Try again" in fieldcare.instead_of_refusal(ask, "I cannot provide medical advice.", [])
    assert fieldcare.instead_of_refusal(ask, "Take one capsule twice a day with water.", hits) == ""
    assert fieldcare.instead_of_refusal(ask, "I can't diagnose it, but " + "wash it well. " * 60, hits) == ""
    assert fieldcare.instead_of_refusal("Write my essay", "I can't help with that.", hits) == ""


def test_an_opening_question_has_nothing_to_lean_back_on() -> None:
    ask = "Our group of 12 is fighting over food rations. How do I calm it down and set fair rules?"
    assert followup.may_need_bench(ask) and not followup.may_need_bench(ask, opening=True)
    assert followup.may_need_bench("How do I check disk space on the P1?", opening=True)


@pytest.mark.parametrize(("ask", "bench"), [
    ("When do I plant garlic and how deep?", False), ("My child has a fever and a rash all over", False),
    ("Write a Python script that prints the lowest voltage", True), ("What antenna suits a LoRa board?", True),
    ("Write a short contract for lending a generator to a neighbor for 30 days.", False),
    ("Make it shorter", True), ("How do I check disk space on the P1?", True),
])
def test_code_rules_stay_out_of_other_subjects(ask: str, bench: bool) -> None:
    assert followup.may_need_bench(ask) is bench
    text = prompts.system_prompt(False, bench)
    assert ("US915" in text) is bench and ("galvanic" in text) is bench and "Prefer knowledge base passages" in text


def test_embers_own_sum_wins() -> None:
    sums = calc.block(["400 Ah × 12 V = 4,800 Wh stored. At a 60 W load it runs about 34 hours (using 50%)."])
    sent = _sent(f"{sums}\n[End]\n\nHow long?")
    assert "about 34 hours" in calc.left_out("You can run it for about 8 hours.", sent)
    assert calc.left_out("Roughly 34 hours, or 40 without losses.", sent) == ""
    assert calc.left_out("", sent) == "" and calc.left_out("Eight hours.", _sent("How long?")) == ""


def test_fallout_pages_wait_until_asked_for() -> None:
    def pages() -> list[dict[str, Any]]:
        return [{"title": "FM 21-76", "source": "Army", "score": 0.74, "text": "Eat animals after fallout. Skin them."},
                {"title": "Trapping", "source": "Army", "score": 0.72, "text": "Eat animals you trap. Skin them."}]
    assert library.merge("Can we eat animals we trap?", [], pages())[0]["title"] == "Trapping"
    assert library.merge("Can we eat animals after fallout?", [], pages())[0]["title"] == "FM 21-76"
