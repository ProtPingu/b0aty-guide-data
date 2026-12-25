"""Lines with nothing to do tick themselves, and only those."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WAITS_FOR_THE_PLAYER = ("completion", "doneWhen", "itemGoal", "bankPlan", "questRun", "questStep",
                        "withdraw", "banking", "setup", "questFinish", "arrivesAt")


@pytest.fixture(scope="module")
def steps():
    guide = json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))
    return [step for section in guide["sections"] for step in section["steps"]]


def test_a_tip_is_never_something_the_game_can_check(steps):
    for step in steps:
        if step.get("tip"):
            # A video, a safespot, or what to take on a trip already under way.
            assert step["kind"] in ("step", "note", "trailing-note")
            assert not [key for key in WAITS_FOR_THE_PLAYER if step.get(key)], step["text"]


def test_more_garlic_goes_without_saying(steps):
    assert next(s for s in steps if s["id"] == "1d41a5add4")["tip"] == "hidden"


def test_only_what_goes_without_saying_is_hidden(steps):
    hidden = {s["id"] for s in steps if s.get("tip") == "hidden"}
    assert hidden == {"1d41a5add4", "332728ed58"}, "a warning has to be shown somewhere"


def test_optional_things_stay_for_the_player(steps):
    for step in steps:
        if step["text"].upper().startswith("OPTIONAL:"):
            assert not step.get("tip"), step["text"]
