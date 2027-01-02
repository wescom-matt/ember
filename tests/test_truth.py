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
])
def test_right_numbers_are_left_alone(fine: str) -> None:
    assert bands.put_right(fine) == (fine, "")


def test_a_number_the_scanner_gave_is_its_own() -> None:
    said = 'It is tuned to 446.1000 MHz on the channel "Simplex GMRS Lak".'
    assert bands.put_right(said, "Frequency or TGID: 446.1000 Name: Simplex GMRS Lak") == (said, "")


def test_every_channel_in_the_facts_is_one_of_the_service() -> None:
    assert len(bands.SERVICES[0].on) == 30 and len(bands.SERVICES[1].on) == 22  # as 95.1763 and 95.563 count them
    for service in bands.SERVICES:
        assert bands.put_right(f"{service.says}.") == (f"{service.says}.", "")


@pytest.mark.parametrize(("question", "names"), [
    (PLAN, ["GMRS", "FRS", "Ham radio"]),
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


def test_a_plan_with_radios_in_it_is_not_a_bench_job() -> None:
    assert not followup.may_need_bench(PLAN, False, planning=True)
    assert followup.may_need_bench("flash the lora board", False, planning=True)
    assert followup.may_need_bench("what antenna for 20 meters?", True)


def test_the_second_try_keeps_to_the_question() -> None:
    again = survival.again_text(True, PLAN)
    assert "462.5625" in again and not re.search(r"name the main danger", again, re.IGNORECASE)
    assert survival.again_text(False, NEXT) == survival.AGAIN_PLAIN
