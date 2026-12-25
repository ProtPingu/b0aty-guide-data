"""What stands where, checked against the game's own map, and lines worded as advice that are not.

Read from the cache on 2026-12-25, after the banana crate was marked two tiles away on another
crate and "Make sure to speak to Luthas again" waited for a click that nothing asked for.
"""
import json
import pathlib

import pytest

GUIDE = json.loads((pathlib.Path(__file__).parents[1] / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = {t["id"]: t for s in GUIDE["sections"] for t in s["steps"]}


@pytest.mark.parametrize("step, ident, point", [
    ("cc8071e8c7", 2072, [2939, 3149, 0]),    # the banana crate, not 9534 at 2943, 3148
    ("db9589788b", 34814, [2981, 3513, 0]),   # Mind Altar's ruins
    ("ebe3371532", 34817, [3312, 3254, 0]),   # Fire Altar's ruins
    ("8dd27b01b7", 54693, [1721, 3165, 0]),   # the museum's empty display
    ("9ea3afd8be", 30924, [3758, 3756, 0]),   # Verdant Valley's mushtree is on the ground floor
    ("5e89ead0ee", 9020, [2772, 3082, 0]),
    ("84a87776bc", 10822, [3184, 3226, 0]),
])
def test_the_marked_object_is_the_one_on_the_map(step, ident, point):
    target = STEPS[step]["target"]
    assert ident in target["ids"] and point in target["points"]


@pytest.mark.parametrize("step, key", [
    ("aec9ac1774", "talk"), ("48b0975bbd", "have"), ("923986a00b", "owned"), ("d3375888c1", "have"),
    ("3a7d8a2f75", "have"), ("7c069ccaf3", "owned"), ("84a87776bc", "owned"), ("8d2bc98870", "owned"),
    ("ecdd5dc1c9", "xp"), ("3606465ee4", "have"),
])
def test_an_errand_worded_as_advice_ticks_itself(step, key):
    assert not STEPS[step].get("advice") and STEPS[step]["doneWhen"][key]


def test_the_apron_on_the_wall_is_marked_as_well_as_the_worn_one():
    assert STEPS["2d2e048246"]["pickUps"][0]["ids"] == [7957, 1005]


def test_a_sailor_is_known_before_and_after_pandemonium():
    ids = {d["id"] for d in STEPS["0550c457c4"]["travel"]["departures"] if d["origin"] == [2956, 3146, 0]}
    assert ids == {3648, 14984, 14985}


def test_the_witchs_shed_says_nothing_about_where_to_stand():
    # Jagex's rules for third party clients: nothing may point out where to stand in a fight.
    def tiles(x):
        if isinstance(x, list):
            return any(map(tiles, x))
        return isinstance(x, dict) and (bool(x.get("tiles") or x.get("tileSays")) or any(map(tiles, x.values())))

    fights = [b for step in GUIDE["questHelpers"]["witchshouse"]["steps"].values()
              for b in step.get("whenIn", []) if b.get("ids") == [3996, 3997, 3998, 3999]]
    assert len(fights) == 2
    assert not tiles(fights)


def test_the_rum_is_carried_through_step_by_step():
    said = []

    def walk(node):
        said.append(node.get("text"))
        for one in node.get("whenIn", []):
            walk(one)
    for root in GUIDE["questHelpers"]["piratestreasure"]["steps"].values():
        walk(root)
    for part in ("white apron from the wall", "fill it with 10 bananas", "sail to Port Sarim", "Redbeard Frank"):
        assert any(part in (text or "") for text in said), part
