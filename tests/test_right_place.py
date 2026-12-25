"""A step must not send the player to the wrong one of a name's places.

"Kill a giant rat" next to Lumbridge castle was read as "giant", matched
nothing, and so drew its line to a slab of rat meat in Darkmeyer.
"""
import json
from pathlib import Path

import pytest

GUIDE = json.loads((Path(__file__).parents[1] / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = [step for section in GUIDE["sections"] for step in section["steps"]]
BY_ID = {step["id"]: step for step in STEPS}


def surface(point):
    return point[0], point[1] - 6400 if point[1] > 6400 else point[1]


def apart(a, b):
    (ax, ay), (bx, by) = surface(a), surface(b)
    return max(abs(ax - bx), abs(ay - by))


def test_the_giant_rat_is_the_one_behind_lumbridge_castle():
    step = BY_ID["9b78ddbf34"]
    assert step["target"]["name"] == "Giant rat"
    assert step["target"]["ids"]
    assert min(apart(p, (3203, 3169)) for p in step["target"]["points"]) < 10
    assert not step.get("spawns")


@pytest.mark.parametrize("step_id, place", [
    ("8b568d2391", (2565, 9887)),   # Baxtorian Falls, not Brimhaven
    ("4cb0ef67d3", (2757, 3401)),   # outside Keep Le Faye, not Karamja
    ("fa2af06591", (2580, 3480)),   # the Coal Trucks
    ("9dfa1e4184", (2553, 3570)),   # Barbarian Outpost, not the Mining Guild
    ("39a1f3489a", (3058, 3488)),   # Edgeville Monastery
    ("f511c3b362", (3302, 3492)),   # Varrock sawmill
    ("6837d13f7c", (3085, 3503)),   # Edgeville well, not Ardougne's
    ("e1bc3b4685", (3008, 3498)),   # Ice Mountain, not Varrock palace
    ("99d7fef5ed", (2207, 3159)),   # Islwyn in Isafdar
    ("eb23df1b8b", (2806, 4439)),   # Abandoned Mine, not the Wilderness
])
def test_corrected_places(step_id, place):
    points = BY_ID[step_id]["target"]["points"]
    assert points and min(apart(p, place) for p in points) <= 15


def test_only_steps_that_say_so_aim_into_the_wilderness():
    said = ("wilderness", "abyss", "last man standing", "ferox")
    wrong = [(step["id"], step["text"]) for step in STEPS
             for point in (step.get("target") or {}).get("points") or []
             if 2944 <= point[0] <= 3392 and 3525 <= point[1] <= 3970
             and not any(word in step["text"].lower() for word in said)]
    assert not wrong


def test_ground_items_lie_near_the_steps_around_them():
    def places(step):
        if step.get("arrivesAt"):
            return [step["arrivesAt"]]
        for field in ("target", "destination"):
            if (step.get(field) or {}).get("points"):
                return step[field]["points"]
        return []

    known = [places(step) for step in STEPS]
    for i, step in enumerate(STEPS):
        for spawn in step.get("spawns", []):
            assert not step.get("withdraw"), step["id"]
            if step["id"] in {"813c235076", "cd4cce2c1c"}:
                continue  # written down by hand: the steps around these are far off or name no place
            around = [p for points in known[max(0, i - 6):i + 7] for p in points]
            for point in spawn["points"]:
                assert min(apart(point, p) for p in around) <= 100, (step["id"], step["text"])


def test_no_target_is_left_null():
    assert all(step["target"] for step in STEPS if "target" in step)


@pytest.mark.parametrize("step_id, place", [
    ("9980900ea7", (3148, 3177)),   # the gloves in Father Urhney's house
    ("a778106253", (3111, 3159)),   # the boots in the Wizards' Tower
    ("0cd68d667b", (3109, 9569)),   # the chicken in its basement
    ("5227d55cd4", (3152, 3401)),   # Doogle leaves behind Gertrude's
    ("260e82444c", (2967, 3480)),   # bears by the Mind Altar
])
def test_things_to_fetch_have_a_spot(step_id, place):
    assert min(apart(p, place) for p in BY_ID[step_id]["target"]["points"]) < 5


def test_scenery_is_not_given_an_items_number():
    """Nettles, Cabbage and Flax are both a plant and an item, with different ids."""
    known = json.loads((Path(__file__).parents[1] / "build" / "entities.json").read_text(encoding="utf-8"))
    items = {name.casefold(): set(e.get("ids") or []) for name, e in known.items() if e.get("kind") == "item"}
    wrong = [(step["id"], step["target"]["name"]) for step in STEPS
             if (step.get("target") or {}).get("kind") == "object" and step["target"].get("ids")
             and set(step["target"]["ids"]) <= items.get(step["target"]["name"].casefold(), set())]
    assert not wrong


def test_marked_drops_never_tick_a_step():
    marked = [step for step in STEPS if step.get("pickUps")]
    assert len(marked) > 25
    assert all(item["ids"] for step in marked for item in step["pickUps"])
