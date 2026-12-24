"""Steps that end when the player carries one thing and no longer another."""

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
GOALS = yaml.safe_load((ROOT / "curated" / "item_goals.yaml").read_text(encoding="utf-8"))["goals"]


@pytest.fixture(scope="module")
def steps():
    guide = json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))
    return {step["id"]: step for section in guide["sections"] for step in section["steps"]}


def test_every_goal_reaches_the_guide(steps):
    assert set(GOALS) <= {i for i, step in steps.items() if step.get("itemGoal")}
    # The rest say so in their bank plan: "deposit all", "bank the ashes".
    for step_id, step in steps.items():
        if step.get("itemGoal") and step_id not in GOALS:
            assert step["bankPlan"]["deposit"] in ("all", "items"), step_id


def test_selling_the_starter_weapons_needs_the_tools_as_well(steps):
    goal = steps["8a23a8f2c8"]["itemGoal"]
    assert {i["name"] for i in goal["have"]} == {"Spade", "Chisel", "Hammer"}
    assert len(goal["gone"]) == 4


@pytest.mark.parametrize("step_id", sorted(GOALS))
def test_a_goal_can_be_met(steps, step_id):
    goal = steps[step_id]["itemGoal"]
    have = [i for item in goal.get("have", []) for i in item["ids"]]
    gone = {i for item in goal.get("gone", []) for i in item["ids"]}
    assert len(have) == len(set(have)), "one item would count for two requirements"
    assert not gone & set(have), "carried and not carried at once"


@pytest.mark.parametrize("step_id", sorted(GOALS))
def test_a_bank_list_waits_for_the_bank_to_close(steps, step_id):
    step = steps[step_id]
    if step.get("withdraw"):
        assert step["itemGoal"].get("afterBank")


def test_nothing_else_finishes_the_same_step(steps):
    for step_id in GOALS:
        step = steps[step_id]
        assert not {"acquires", "completion", "arrivesAt"} & {k for k, v in step.items() if v}
        # "Complete Sheep Shearer and collect an egg" needs both.
        assert not step.get("questStep") or step.get("questFinish")
