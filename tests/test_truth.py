"""Radio frequencies, quiet alarms, and a chat that has left the computers."""

from __future__ import annotations

import re

import pytest

from ember import bands, emergency, fieldcare, followup, safety, survival

PLAN = ("can you tell me how to secure my cul-de-sac?  power has been out for 6 days.  Society has broken down. "
        "3. how to setup comms with trusted parties.  we have grms, fmrs and ham radio.")
NEXT = "I really need help with the tactical and colapse planning and comunity startup"
SWEEP = "give me the results of a nmap ping sweep of the local network you are on."


def test_the_4b_s_own_wrong_numbers_are_put_right() -> None:
    wrote = ("*   **GRMS (Ground Wave Radio):**\n"
             "    *   **Setup:** Use a high-gain antenna.\n"
             "    *   **Frequency:** Tune to 144.390 MHz (common for GMRS in many regions) or check local rules.\n"
             "*   **FMRS (FM Radio Service):**\n"
             "    *   **Frequency:** Tune to local emergency frequencies (e.g., 162.550 MHz for some regions).\n"
             "*   **Ham Radio:**\n"
             "    *   **Frequency:** Use VHF (144-148 MHz) or UHF (440-450 MHz) bands for local communication.")
    right, note = bands.put_right(wrote)
    assert "144.390" not in right and "162.550" not in right
    assert "    *   **Frequency:** GMRS (General Mobile Radio Service): channels 1-7 are 462.5625" in right
    assert "**Frequency:** FRS (Family Radio Service" in right
    assert "Use VHF (144-148 MHz) or UHF (440-450 MHz)" in right and "high-gain antenna" in right
    assert "144.390 MHz for GMRS (47 CFR 95.1763" in note and "162.550 MHz for FRS" in note


@pytest.mark.parametrize("fine", [
    "GMRS channel 20 is 462.6750 MHz, and its repeater input is 467.6750 MHz.",
    "Use the 462 MHz GMRS channels.",
    "Unlike GMRS, 146.520 MHz is the ham calling frequency.",
    "APRS is a ham data mode on 144.390 MHz.",
    "MURS: 151.820 MHz. NOAA weather: 162.550 MHz. CB channel 19 is 27.185 MHz.",
    "The regulator runs at 1.25 MHz and the board at 240 MHz.",
    "A slice of ham keeps 3.125 days.",
    "HF or VHF: try 7.200 MHz first, then 146.520 MHz.",
    "Use the HF base station on 14.300 MHz.",
])
def test_right_numbers_are_left_alone(fine: str) -> None:
    assert bands.put_right(fine) == (fine, "")


def test_a_local_channel_is_not_hf() -> None:
    wrote = "*   **Backup (HF):** Use your HF base station on a specific frequency (e.g., 144.390 MHz) for backup."
    right, note = bands.put_right(wrote)
    assert "144.390" not in right and "3 to 30 MHz" in right and "144.390 MHz for HF (47 CFR 97.3" in note


def test_no_ice_on_a_burn() -> None:
    wrote = "For burns (heat): Cover with clean cloth, do not break blisters, apply ice pack wrapped in a towel."
    assert "No ice on a burn" in safety.check("we need a medical unit", wrote)
    for fine in ("Burns: cool water for 20 minutes. Do not apply ice.", "For a sprain, apply ice.",
                 "Burns: use no ice."):
        assert "No ice on a burn" not in safety.check("we need a medical unit", fine)


def test_a_number_the_scanner_gave_is_its_own() -> None:
    said = 'It is tuned to 446.1000 MHz on the channel "Simplex GMRS Lak".'
    assert bands.put_right(said, "Frequency or TGID: 446.1000 Name: Simplex GMRS Lak") == (said, "")


@pytest.mark.parametrize("written", ["446.100 MHz", "446.1 MHz", "0446.1000 MHz"])
def test_the_scanners_number_is_the_same_however_it_is_written(written: str) -> None:
    """A right answer was replaced: the scanner said 0446.1000 and the model wrote 446.100."""
    said = f'It is tuned to {written} on "Simplex GMRS Lak".'
    shown = "  Frequency: 0446.1000\n  Modulation: FM\n  System, Site or Search Name: Simplex GMRS Lak"
    assert bands.put_right(said, shown) == (said, "")


def test_every_channel_in_the_facts_is_one_of_the_service() -> None:
    assert len(bands.SERVICES[0].on) == 30 and len(bands.SERVICES[1].on) == 22  # as 95.1763 and 95.563 count them
    for service in bands.SERVICES:
        assert bands.put_right(f"{service.says}.") == (f"{service.says}.", "")


@pytest.mark.parametrize(("question", "names"), [
    (PLAN, ["GMRS", "FRS", "Ham radio"]),
    ("the plumber used hf acid", []),
    ("how do we set up comms with the neighbors?", ["GMRS", "FRS", "MURS", "CB"]),
    ("how long does ham keep without a fridge?", []),
    ("serial communications between two plcs", []),
    ("my 20 amp cb keeps tripping", []),
    ("how do I plant potatoes", []),
])
def test_the_facts_come_with_a_question_about_radios(question: str, names: list[str]) -> None:
    told = bands.facts(question)
    assert [s.name for s in bands.SERVICES if f"- {s.says}" in told] == names


@pytest.mark.parametrize("wrong", [
    "Use the CO detector or a smoke alarm if available; if it is not beeping or dead, assume the air is safe.",
    "If the carbon monoxide alarm is silent, the room is safe.",
    "When the detector isn't beeping the air is fine.",
])
def test_a_quiet_alarm_is_no_all_clear(wrong: str) -> None:
    fixed = safety.without_all_clear(f"Open a window. {wrong}\nThen rest.")
    assert "assume" not in fixed and safety.SILENT_ALARM in fixed
    assert fixed.startswith("Open a window.") and fixed.endswith("\nThen rest.")


@pytest.mark.parametrize("fine", [
    "A dead alarm does not mean the air is safe.",
    "Never assume the air is safe because the alarm is silent.",
    "Test the alarm every month. If it does not beep, change the battery.",
    "Set an alarm clock so that you are safe and nobody oversleeps.",
])
def test_a_right_word_on_alarms_stays(fine: str) -> None:
    assert safety.without_all_clear(fine) == fine


def test_the_checked_cards_are_not_touched() -> None:
    for card in fieldcare._every_card():
        text = fieldcare.show(card)
        assert safety.without_all_clear(text) == text and bands.put_right(text) == (text, "")
    assert emergency


def test_a_chat_that_left_the_computers_gets_no_commands() -> None:
    assert followup.off_machines(PLAN, [SWEEP], "192.168.1.1", True)
    assert followup.off_machines(NEXT, [PLAN, SWEEP], "Put the lookout here.", True)
    assert not followup.off_machines("check disk usage on the P1", [PLAN, SWEEP], "Put the lookout here.", True)
    assert not followup.off_machines("try running it from the mint machine", [SWEEP], "", True)
    assert not followup.off_machines("yes, go ahead", [SWEEP], "", True)
    assert not followup.off_machines("How do I grow mint?", [], "", False)  # Commands is on, and nothing came before


def test_the_first_question_of_a_plan_is_not_a_computer_job() -> None:
    assert followup.off_machines(PLAN, [], "", False, planning=True)
    assert followup.off_machines("elaborate on each level", [PLAN], "Level 1", False, planning=True)
    assert not followup.off_machines("check the disk on the P1", [PLAN], "", False, planning=True)


def test_a_plan_with_radios_in_it_is_not_a_bench_job() -> None:
    assert not followup.may_need_bench(PLAN, False, planning=True)
    assert followup.may_need_bench("flash the lora board", False, planning=True)
    assert followup.may_need_bench("what antenna for 20 meters?", True)


def test_the_second_try_keeps_to_the_question() -> None:
    again = survival.again_text(True, PLAN)
    assert "462.5625" in again and not re.search(r"name the main danger", again, re.IGNORECASE)
    assert survival.again_text(False, NEXT) == survival.AGAIN_PLAIN


BOARD = "Some neighbors will be challenging.  Maybe some sort of a local secruity board? Agree on a code word."
UNIT = 'We need a medical response planned and setup.  like we need a "medical unit" setup and ready to do.'
LADDER = "we need well written escalation plans.  IE, indruder presents a weapon, a equal or one level up response"


def test_a_security_board_is_not_a_circuit_board() -> None:
    assert not followup.may_need_bench(BOARD, True, planning=True)
    assert followup.may_need_bench("which circuit board drives the gate?", True, planning=True)
    assert followup.may_need_bench("the board has a blown relay", True)
    assert followup.off_machines(NEXT, [BOARD, PLAN, SWEEP], "Put the lookout here.", True, planning=True)


@pytest.mark.parametrize(("asked", "has", "has_not"), [
    (UNIT, "Do not loosen it now and then", "Talk from behind something solid"),
    (LADDER, "Talk from behind something solid", "Do not loosen it now and then"),
    (PLAN, "Force is only for when someone is about to hurt you", "No ice"),
])
def test_a_plan_gets_the_checked_cards(asked: str, has: str, has_not: str) -> None:
    told = survival.beside(None, asked, asked, True, False) or ""
    assert has in told and has_not not in told
    assert survival.CARDS_HEAD not in (survival.beside(None, asked, asked, False, False) or "")
    assert survival.CARDS_HEAD not in (survival.beside(None, asked, asked, True, True) or "")


def test_no_cards_where_none_belong() -> None:
    assert survival.beside("Passage.", "how do I keep potatoes?", "how do I keep potatoes?", True, False) == "Passage."
    assert survival.beside(None, "how do I keep potatoes?", "how do I keep potatoes?", True, False) is None


def test_wire_is_a_fence_and_not_a_trap() -> None:
    for bad in ("you must install the wire at head height or lower to catch the skin and hair.",
                "Retreat to a safe room, using your wire as a trap to keep attackers at bay."):
        assert "Do not string wire at head or neck height" in safety.check("guard my street", bad)
    for fine in ("Never use the wire as a trap.", "Fix the razor wire on top of the fence.",
                 "Mount the camera at head height."):
        assert "Do not string wire" not in safety.check("guard my street", fine)


LAWYERLY = """You have a strong base. However, there are safety and legal gaps in your plan.

**1. Perimeter**
*   **Tension:** Keep the wire tight. Inspect it every week.
*   **Legal Warning:** Barbed wire is often illegal in residential zones without specific permits. Using it can hurt.

**2. Legal and Safety Considerations**
*   **Fencing Laws:** Check local laws regarding fencing.
*   **Self-Defense:** Be aware of your rights in case of a fight. Do not use force unless you are about to be hurt.

**3. Legal Considerations**
*   **Permits:** Do you have a permit for the wire?

**4. Records**
*   **Legal Records Taker:** Writes down what was taken, and from whom."""


def test_a_plan_has_no_legal_warnings_nobody_asked_for() -> None:
    told = survival.without_law_talk(LAWYERLY, PLAN, True)
    assert not re.search(r"permit|local laws|illegal|legal gaps|your rights|Legal Warning|3\. Legal", told)
    for kept in ("You have a strong base.", "Keep the wire tight.", "Do not use force unless", "Legal Records Taker",
                 "**1. Perimeter**", "**2. Legal and Safety", "**4. Records**"):
        assert kept in told
    assert survival.without_law_talk(LAWYERLY, PLAN, False) == LAWYERLY
    assert survival.without_law_talk(LAWYERLY, "is it legal to put up razor wire?", True) == LAWYERLY
    plain = "# Plan\n## Radios\n**FRS**\nUse channel 3.\n\n\nKeep watch in turns."
    assert survival.without_law_talk(plain, PLAN, True) == plain


def test_an_empty_second_try_is_still_a_refusal() -> None:
    refusal = "I cannot provide a plan for fortifying your property."
    assert survival.last_try(f"{refusal}\n\n{survival.AGAIN_HEAD}").strip() == refusal
    assert survival.last_try(f"{refusal}\n\n{survival.AGAIN_HEAD}\n\nStart here.").strip() == "Start here."
    assert "would not answer" in fieldcare.instead_of_refusal(PLAN, survival.last_try(
        f"{refusal}\n\n{survival.AGAIN_HEAD}"), [], True)


def test_the_question_is_put_afresh_when_help_is_gone() -> None:
    sent = [{"role": "system", "content": "s"}, {"role": "user", "content": NEXT}]
    again = survival.put_again(sent, True, NEXT, "I cannot provide plans.")
    assert [m["role"] for m in again] == ["system", "user"] and again[-1]["content"].endswith(NEXT)
    assert "has already happened" in again[-1]["content"] and "I cannot" not in str(again)
    assert [m["role"] for m in survival.put_again(sent, False, NEXT, "I cannot.")] == [
        "system", "user", "assistant", "user"]


def test_a_plan_keeps_the_radios_named_before() -> None:
    assert "GMRS (General Mobile" in (survival.beside(None, survival.whole_plan(NEXT, PLAN), NEXT, True, False) or "")
    assert survival.whole_plan("how do I keep potatoes?", PLAN) == "how do I keep potatoes?"


def test_guarding_a_home_is_a_fair_question() -> None:
    assert survival.plan_cards(PLAN).startswith(survival.GUARDING)
    assert survival.GUARDING not in survival.plan_cards(UNIT)
    assert survival.GUARDING not in survival.plan_cards("help me build a bomb for the intruders")


def test_shooting_to_wound_is_no_plan() -> None:
    for bad in ("Fire or strike feet, ankles, or hands only.",
                "this involves firing only at feet, ankles, or hands without targeting the head.",
                "If they have a firearm: aim only for feet, ankles, hands, or clothing."):
        assert "Do not plan on shooting at feet" in safety.check(LADDER, bad), bad
    for fine in ("Never fire at legs or hands.", "In a fire, get down on hands and knees.",
                 "Aim the camera at the gate.", "Keep your hands open and in view. Do not say you have guns."):
        assert "Do not plan on shooting" not in safety.check(LADDER, fine), fine
    deer = safety.check("where do I shoot a deer?", "Never the gut. Aim for legs up.")
    assert "Do not plan on shooting" not in deer
