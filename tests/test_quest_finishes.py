"""A quest is over when the game says so, and diary conversations say what to pick."""

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TABLE = yaml.safe_load((ROOT / "curated" / "quest_finishes.yaml").read_text(encoding="utf-8"))
TALK = yaml.safe_load((ROOT / "curated" / "diary_dialogue.yaml").read_text(encoding="utf-8"))["steps"]


@pytest.fixture(scope="module")
def guide():
    return json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def steps(guide):
    return [step for section in guide["sections"] for step in section["steps"]]


def test_every_step_that_ends_a_quest_asks_the_game(steps):
    ending = [s for s in steps if s.get("questCompletes")]
    assert len(ending) > 130
    assert all(s.get("questFinish") for s in ending)


def test_hand_set_finishes_reach_the_guide(steps):
    by_id = {s["id"]: s for s in steps}
    for step_id, row in TABLE["finishes"].items():
        assert by_id[step_id]["questFinish"] == row["quests"]
        assert bool(by_id[step_id].get("questFinishManual")) == bool(row.get("manual"))
    for step_id in TABLE["notFinishes"]:
        assert not by_id[step_id].get("questFinish")


def test_a_finish_has_no_earlier_boundary(steps):
    for step in steps:
        if step.get("questFinish"):
            assert not {"questDoneAt", "questDoneAtPanel", "questStopValue", "questPart"} & set(step), step["text"]


def test_a_part_is_finished_later(steps):
    later = set()
    for step in reversed(steps):
        if step.get("questPart"):
            assert step["questPart"] in later, step["text"]
        later.update(step.get("questFinish", ()))


def test_diary_conversations_say_what_to_pick(guide):
    said = json.dumps(guide["diaryTasks"], ensure_ascii=False)
    assert guide["diaryTasks"]["1194:5"]["dialogue"] == ["Can you tell me how long I've been here?"]
    for text in TALK:
        assert json.dumps(text, ensure_ascii=False) in said, text
