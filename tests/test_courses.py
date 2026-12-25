"""Every agility step says which obstacle to click, on whichever roof the player is."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def guide():
    return json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))


def steps(guide):
    return {step["id"]: step for section in guide["sections"] for step in section["steps"]}


def next_at(course, x, y, z):
    for part in course["whenIn"]:
        for x1, y1, z1, x2, y2, z2 in part["when"]["zone"]:
            if x1 <= x <= x2 and y1 <= y <= y2 and z1 <= z <= z2:
                return part
    return course


def test_every_lap_has_its_course(guide):
    named = {"0f6d8ccd8b": "draynor", "f0e1191175": "gnome", "d162025d82": "al_kharid",
             "2a040358e1": "canifis", "8bd544a8f6": "varrock", "c7530d2ea2": "barbarian",
             "bdf5929a72": "shayzien", "b1e0ac8ded": "ape_atoll", "d857b0dc8c": "pollnivneach",
             "bdafa95c32": "seers", "35dc9b6f5a": "pyramid", "958ac65b61": "brimhaven_spikes"}
    assert {k: steps(guide)[k].get("course") for k in named} == named
    assert {s["course"] for s in steps(guide).values() if s.get("course")} == set(guide["courses"])


def test_draynor_goes_round_in_order(guide):
    course = guide["courses"]["draynor"]
    assert course["ids"] == [11404]
    stands = [(3102, 3279, 3), (3090, 3276, 3), (3092, 3266, 3), (3088, 3261, 3), (3088, 3255, 3), (3096, 3256, 3)]
    assert [next_at(course, *at)["ids"][0] for at in stands] == [11405, 11406, 11430, 11630, 11631, 11632]


def test_parts_are_complete_and_boxes_are_the_right_way_round(guide):
    for name, course in guide["courses"].items():
        assert course["whenIn"], name
        for part in [course, *course["whenIn"]]:
            assert part["kind"] == "object" and part["ids"] and part["text"] and len(part["point"]) == 3
        for part in course["whenIn"]:
            for box in part["when"]["zone"]:
                assert all(box[i] <= box[i + 3] for i in range(3)), name


def test_a_course_marked_whole_is_marked_on_the_floor_the_player_is_on(guide):
    """Its marks are found from a point, which has to be on that floor."""
    for name, course in guide["courses"].items():
        if course.get("spread"):
            for part in course["whenIn"]:
                x1, y1, z1, x2, y2, z2 = part["when"]["zone"][0]
                x, y, z = part["point"]
                assert z1 == z == z2 and x1 <= x <= x2 and y1 <= y <= y2, name
