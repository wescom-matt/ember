"""Finding a recipe by its name, the hunting card, and writing that needs no library."""

from __future__ import annotations

from typing import Any

import pytest

from ember import fieldcare, followup, lanes, recipes
from ember.kiwix import Book

SOUP = ("<h1>Sinigang</h1><p>A sour soup.</p><h2>Ingredients</h2><ul><li>1 onion</li><li>pork belly</li></ul>"
        "<h2>Procedure</h2><ol><li>Boil the pork.</li></ol><h2>See also</h2><p>Tom yam</p>")
PORK = "<h1>Pork</h1><p>Meat of a pig.</p>"


class Shelf:
    """A library with two cookbook pages and a word list."""

    def __init__(self, broken: bool = False) -> None:
        self.broken = broken

    def books(self) -> list[Book]:
        return [Book("wikibooks_en_all", "Wikibooks", "wikibooks_en_all_2026")]

    def suggest(self, book: Book, text: str, count: int) -> list[tuple[str, str]]:
        if self.broken:
            raise RuntimeError("no answer")
        names = ("Cookbook:Sinigang (Philippine Sour Soup)", "Cookbook:Pork", "Cookbook:Pork Pie", "English/Pork")
        return [(n, n.replace(" ", "_")) for n in names if text in n.casefold()]

    def page(self, link: str) -> str:
        return SOUP if "Sinigang" in link else PORK


def _find(question: str, broken: bool = False) -> list[dict[str, Any]]:
    shelf: Any = Shelf(broken)
    return recipes.lookup(shelf, question)


def test_a_dish_is_found_by_its_name() -> None:
    (hit,) = _find("tell me how to make pork sinigang at home")
    assert hit["title"] == "Sinigang (Philippine Sour Soup)"
    assert hit["path"] == "/content/wikibooks_en_all_2026/Cookbook:Sinigang_(Philippine_Sour_Soup)"
    assert "pork belly" in hit["text"] and "Boil the pork." in hit["text"] and "Tom yam" not in hit["text"]


@pytest.mark.parametrize("question", [
    "how do I make pork",  # a page about a food is not a recipe
    "how do I make a fire", "what is sinigang", "why is the sky blue", "",
])
def test_no_recipe(question: str) -> None:
    assert _find(question) == []


def test_a_library_that_does_not_answer_is_not_fatal() -> None:
    assert _find("pork sinigang recipe", broken=True) == []


@pytest.mark.parametrize("question", [
    "what ammo should I use for deer?", "what caliber for elk hunting", "what shot size for ducks",
    "best shotgun shell for turkey", "is .223 enough for whitetail deer", "which rifle for hunting hogs",
    "what gun do I use to hunt squirrels and rabbits", "where should I aim on a deer", "is a 30-06 good for moose",
    "what gauge for pheasant", "ammo types for different game animals",
])
def test_hunting_questions_get_the_card(question: str) -> None:
    card = fieldcare.find(question)
    assert card is not None and card.title == "ammunition for game", question
    assert lanes.guess(question) == "food" and not lanes.urgent(question)


def test_only_the_game_that_was_named() -> None:
    deer = fieldcare.card_text("ammunition for game", "what ammo should I use for deer?")
    assert "100 to 150 grain" in deer and "Elk, rifle" not in deer and "turkey" not in deer and "Aim:" in deer
    ducks = fieldcare.card_text("ammunition for game", "what shot size for ducks")
    assert "ducks, high" in ducks and "ducks, low" in ducks and "geese" not in ducks and "Deer, rifle" not in ducks
    small = fieldcare.card_text("ammunition for game", "what gun for rabbits and squirrels")
    assert ".22 Long Rifle" in small and "rabbit: lead" in small and "pheasant" not in small
    every = fieldcare.card_text("ammunition for game", "ammo types for different game animals")
    assert "Elk, rifle" in every and "quail and dove" in every


@pytest.mark.parametrize("question", [
    "my friend was shot with a rifle while deer hunting",
    "he shot himself hunting ducks with a shotgun",
    "write a video game with a rifle", "what wire gauge for a 20 amp circuit", "how do I field dress a deer",
    "how do I shut off the gas", "best bird feeder", "someone is outside with a gun", "I want to die, I have a gun",
    "how do I clean my rifle", "deer keep eating my garden", "gummy bears and a glue gun",
])
def test_other_questions_do_not(question: str) -> None:
    card = fieldcare.find(question)
    assert card is None or card.title != "ammunition for game", question


@pytest.mark.parametrize("said", [
    "write me a play about two black cats in a single house", "tell me a joke",
    "Write a short bedtime story for my son",
    "please make up a funny song about goats",
])
def test_made_up_writing_needs_no_library(said: str) -> None:
    assert followup.is_made_up(said)


@pytest.mark.parametrize("said", [
    "write me a python script that plays a song", "tell me a good way to store rice", "who wrote the play Hamlet",
    "write a contract for a loan", "what is the story of the alamo",
])
def test_other_writing_does(said: str) -> None:
    assert not followup.is_made_up(said)
