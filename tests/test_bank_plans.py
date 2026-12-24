"""What each bank trip takes out and puts away, and the steps that set things up."""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def curated(name, root):
    return yaml.safe_load((ROOT / "curated" / name).read_text(encoding="utf-8"))[root]


PLANS = curated("bank_plans.yaml", "plans")
SETUP = curated("setup_steps.yaml", "setup")


@pytest.fixture(scope="module")
def steps():
    guide = json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))
    return {step["id"]: step for section in guide["sections"] for step in section["steps"]}


def test_every_plan_and_setup_reaches_the_guide(steps):
    assert {i for i, s in steps.items() if s.get("bankPlan")} == set(PLANS)
    assert {i for i, s in steps.items() if s.get("setup")} == set(SETUP)


@pytest.mark.parametrize("step_id", sorted(PLANS))
def test_amounts_are_the_guides_own(steps, step_id):
    """A number in a plan has to be a number in the sentence it was read from."""
    said = {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", steps[step_id]["text"])}
    said |= {n * scale for n, scale in
             ((int(n), 1_000 if unit in "kK" else 1_000_000)
              for n, unit in re.findall(r"(\d+)\s*([kKmM])", steps[step_id]["text"]))}
    for item in PLANS[step_id].get("take", []):
        # One is what "a" means, and "3x Raw Rat/Chicken/Beef" is one of each.
        assert item.get("count", 1) == 1 or item["count"] in said, item


@pytest.mark.parametrize("step_id", sorted(PLANS))
def test_a_plan_does_not_deposit_what_it_takes(step_id):
    plan = PLANS[step_id]
    taken = {i for item in plan.get("take", []) for i in item["ids"]}
    if plan.get("deposit") == "items":
        assert not taken & {i for item in plan["items"] for i in item["ids"]}


def test_do_not_deposit_all_is_not_deposit_all():
    for step_id in ("766ff15c39", "419b926410", "9db1ac16c3", "179b583765"):
        assert PLANS.get(step_id, {}).get("deposit") != "all", step_id


def test_a_plan_agrees_with_the_goal_checked_before_it(steps):
    """Both were read from the same sentence by different readers."""
    # Its goal is the whole map, made from the piece taken out here.
    for step_id, plan in PLANS.items():
        if step_id == "fddf27bc2c":
            continue
        have = (steps[step_id].get("itemGoal") or {}).get("have") if plan.get("take") else None
        taken = {i for item in plan.get("take", []) for i in item["ids"]}
        for item in have or []:
            assert taken & set(item["ids"]), (step_id, item["name"])


def test_the_first_setup_asks_for_everything_the_step_names(steps):
    parts = steps["a90bd856f8"]["setup"]
    assert [next(k for k in ("order", "row", "varbit", "pin", "npc") if k in p) for p in parts] \
        == ["order", "row", "varbit", "pin", "npc"]
    assert parts[-1]["npc"]["ids"] == [7414]
    assert not any("varbitName" in p for p in parts)


def test_one_deposit_does_not_finish_a_longer_job(steps):
    for step_id in curated("bank_plans.yaml", "moreToDo"):
        assert not steps[step_id].get("itemGoal"), step_id


def test_every_loose_word_is_told_or_left_alone(steps):
    choices = curated("bank_plans.yaml", "choices")
    for step_id, plan in PLANS.items():
        if plan.get("open"):
            assert steps[step_id]["bankPlan"]["openKinds"] == [choices.get(o, []) for o in plan["open"]]
