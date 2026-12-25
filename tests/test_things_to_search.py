"""Steps that search or use something light that thing, not only the way to it."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def steps():
    guide = json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))
    return {step["id"]: step for section in guide["sections"] for step in section["steps"]}


def test_the_garlic_cupboard_is_marked_and_the_stairs_are_the_way_there(steps):
    step = steps["1d0e75f508"]
    # Shut and open are two objects, and searching it leaves it open.
    assert step["target"]["ids"] == [2612, 2613]
    assert step["target"]["points"] == [[3096, 3270, 1]]
    assert step["approach"]["ids"] == [15645]


@pytest.mark.parametrize("step_id, object_id", [
    ("438bce61ea", 60785),  # Seth's shelves
    ("a1d7a37d6f", 68),     # beehive
    ("25410eb45a", 8927),   # Rellekka well
    ("25910e3b3e", 11742),  # Hemenster chest
    ("535c33024a", 16552),  # railing over the Salve
    ("0247d2a03b", 12308),
    ("cf60535a6f", 12308),
])
def test_the_thing_itself_is_the_target(steps, step_id, object_id):
    target = steps[step_id]["target"]
    assert target["kind"] == "object"
    assert object_id in target["ids"]
    assert target["points"]
