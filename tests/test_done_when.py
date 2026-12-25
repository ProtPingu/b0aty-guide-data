"""Steps that finish on what the game shows, read by hand from the guide."""
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def steps():
    guide = json.loads((ROOT / "dist/guide.json").read_text(encoding="utf-8"))
    return {step["id"]: step for section in guide["sections"] for step in section["steps"]}


def rows(name):
    return yaml.safe_load((ROOT / "curated" / name).read_text(encoding="utf-8"))["steps"]


def test_the_staircase_ends_on_the_ground_floor_anywhere_near_the_castle(steps):
    [[x, y, plane, reach]] = steps["39fa224085"]["doneWhen"]["at"]
    assert plane == 0
    # Outside the kitchen, where the step used to be stuck.
    assert max(abs(x - 3212), abs(y - 3203)) <= reach


def test_the_jug_and_the_bowl_are_both_marked_and_both_needed(steps):
    step = steps["9a570ec093"]
    assert step["inventoryAction"]["highlightIds"] == [1923, 1935]
    assert step["target"]["name"] == "Sink" and step["target"]["points"]
    assert {i for item in step["doneWhen"]["have"] for i in item["ids"]} == {1937, 1921}


def test_only_steps_nothing_else_finishes_have_a_rule(steps):
    for step_id in rows("done_when.yaml"):
        step = steps[step_id]
        assert step.get("doneWhen"), step_id
        for other in ("itemGoal", "setup", "advice"):
            assert not step.get(other), (step_id, other)
        # Carrying it all is only no proof where it does not fit in one bag.
        assert not step.get("acquires") or step["doneWhen"].get("owned"), step_id
        # A diary the player ticks by hand, or a list of what to put away on a trip not begun at a bank.
        assert not step.get("completion") or step.get("completionManual"), step_id
        assert not step.get("bankPlan") or not (step.get("banking") or step.get("withdraw")), step_id
        assert (step.get("inventoryAction") or {}).get("kind") != "recipe", step_id


def test_a_quest_part_is_one_quest_helper_has(steps):
    known = {k.replace("_", "").lower() for k in
             (ROOT / "curated/quest_helper_quests.txt").read_text(encoding="utf-8").split()}
    for step in steps.values():
        for key in ("questHelper", "questContext", "questRun"):
            if step.get(key):
                assert step[key] in known, (step["id"], step[key])


def test_nothing_ticks_where_the_step_before_it_ended(steps):
    order = list(steps.values())
    same = []
    for before, step in zip(order, order[1:]):
        here = (step.get("doneWhen") or {}).get("at")
        there = (before.get("doneWhen") or {}).get("at")
        if not here or not there or set(step["doneWhen"]) != {"at"}:
            continue
        x, y, plane, _ = there[0]
        if len(there) == 1 and any(p == plane and max(abs(a - x), abs(b - y)) <= r for a, b, p, r in here):
            same.append(step["id"])
    # The bank after the box of bees: how to keep them from killing you stays up until you are there.
    assert same == ["8620eb2418"]
