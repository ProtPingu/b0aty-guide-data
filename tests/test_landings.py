"""Travel steps tick where the ship or teleport sets you down, not in the middle of town."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STEPS = {s["id"]: s for section in json.loads((ROOT / "dist/guide.json").read_text(encoding="utf-8"))["sections"]
         for s in section["steps"]}


def ticks_at(step_id, x, y, plane=0, reach=10):
    step = STEPS[step_id]
    return any(p[2] == plane and max(abs(p[0] - x), abs(p[1] - y)) <= reach
               for p in [step["arrivesAt"], *step.get("arrivesAlso", [])])


@pytest.mark.parametrize("step_id, landing", [
    ("12c39282b4", (1824, 3691)),    # Port Piscarilius via Veos
    ("80c67dd81a", (2683, 3271)),    # Ardougne via Captain Barnaby
    ("24be4c0b42", (3350, 3001)),    # Pollnivneach by carpet
    ("2e81f6bc7e", (3467, 3110)),    # Ruins of Uzer by carpet
    ("f075f20b09", (2662, 3305)),    # Teleport to Ardy
    ("2fe97854d4", (1700, 3141)),    # Varlamore by quetzal
    ("479bf60acb", (2531, 3577)),    # Barbarian Assault minigame teleport
    ("e756e07c6f", (1641, 3673)),    # Kourend Castle teleport
    ("78f058f40a", (3299, 3482)),    # balloon to the Lumber Yard
])
def test_landing_counts_as_arriving(step_id, landing):
    assert ticks_at(step_id, *landing)


def test_boarding_does_not():
    assert not ticks_at("12c39282b4", 3055, 3245)
    assert not ticks_at("80c67dd81a", 2772, 3234)


def test_the_one_to_travel_with_is_the_one_at_that_dock():
    found = STEPS["12c39282b4"]["travel"]["departures"]
    assert found[0] == {"origin": [3055, 3245, 0], "id": 8630, "action": "Port Piscarilius Veos"}
    # Every one after it is Veos again under another id, at the same dock.
    assert {(tuple(d["origin"]), d["action"]) for d in found} == {((3055, 3245, 0), "Port Piscarilius Veos")}
    # From Shantay Pass; the name alone found the merchants in Nardah and Sophanem.
    assert [d["origin"] for d in STEPS["d3cac1e2cd"]["travel"]["departures"]] == [[3311, 3109, 0]]


def test_only_steps_that_tick_on_arriving_have_other_ways_in():
    assert all(s.get("arrivesAt") for s in STEPS.values() if s.get("arrivesAlso"))


def test_a_lamp_the_step_hands_out_is_ringed():
    held = {i: s for i, s in STEPS.items() if s.get("usesUp")}
    assert len(held) == 10
    for step in held.values():
        assert step.get("completion") or step.get("questFinish")
        assert not step.get("questFinishManual")
        assert {i for item in step["usesUp"] for i in item["ids"]} <= set(step["inventoryAction"]["highlightIds"])


def test_the_x_marks_lamp_is_ringed_and_ends_its_step():
    step = STEPS["90957d3c70"]
    assert step["inventoryAction"]["highlightIds"] == [23072] == step["itemGoal"]["gone"][0]["ids"]
