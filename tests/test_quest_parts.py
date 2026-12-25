"""A quest step is over when its own part of the quest is, not at the next visit."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OTHER_EVIDENCE = ("questDoneAtPanel", "doneWhen", "itemGoal", "completion", "questFinish", "questStopItems",
                  "questStopCondition", "questStopValue", "questStartOnly", "questStopUnresolved")
# Nothing the game shows on its own separates these from the step before: ticked by hand.
BY_HAND = {
    "57a1db2f90",  # only if the Duke will talk of nothing else
    "db72315353",  # Droalak twice, with Melina between
    "f86a40f86a",  # three repairs below deck
    "bc3613b036", "ec3510625c", "460d1939d9",  # patches, a vine and a statue in Garden of Tranquillity
}


@pytest.fixture(scope="module")
def guide():
    return json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def steps(guide):
    return [step for section in guide["sections"] for step in section["steps"]]


def by_id(steps, step_id):
    return next(s for s in steps if s["id"] == step_id)


def test_reading_the_notice_board_starts_a_porcine_of_interest(steps):
    step = by_id(steps, "6c98804f8c")
    assert step["questHelper"] == "aporcineofinterest"
    assert step["questStopValue"] == 5
    assert "questDoneAt" not in step


def test_starting_a_quest_is_not_finishing_it(guide, steps):
    late = []
    for step in steps:
        if not step.get("questStep") or not re.search(r"\bstart\b", step["text"], re.I):
            continue
        stages = [int(v) for v in guide["questHelpers"].get(step.get("questHelper"), {}).get("steps", {})]
        if len(stages) > 3 and step.get("questDoneAt") == max(stages):
            late.append((step["id"], step["text"]))
    assert not late


def test_no_step_waits_for_a_stage_the_quest_has_already_passed(guide, steps):
    reached, stuck = {}, set()
    for step in steps:
        quest = step.get("questHelper")
        if not step.get("questStep") or quest not in guide["questHelpers"]:
            continue
        due = step.get("questDoneAt")
        if due is not None and not any(step.get(k) for k in OTHER_EVIDENCE) and reached.get(quest, -1) >= due:
            stuck.add(step["id"])
        if not step.get("questDoneAtPanel"):
            for value in (due, step.get("questStopValue")):
                if value is not None:
                    reached[quest] = max(reached.get(quest, -1), value)
    # Blue Moon Inn: the chart is read there, and Redbeard Frank is where the step before leaves off.
    assert stuck - {"7b273e0687"} == BY_HAND


def test_stopping_values_are_stages_of_the_quest(guide, steps):
    for step in steps:
        if step.get("questStopValue") is not None:
            stages = {int(v) for v in guide["questHelpers"][step["questHelper"]]["steps"]}
            assert 0 < step["questStopValue"] <= max(stages), step["text"]


def test_holy_grail_goes_from_the_king_to_merlin(steps):
    assert by_id(steps, "1a2e75fb03")["questStopValue"] == 2
    assert by_id(steps, "626618df18")["doneWhen"]["var"]["value"] == 2
    assert by_id(steps, "2896e4d60f")["doneWhen"]["var"]["value"] == 3
