"""Steps that had no way to tick themselves, or no place to lead to, and quest steps that waited for the wrong thing."""
import json
from pathlib import Path

import pytest

GUIDE = json.loads((Path(__file__).parents[1] / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = {step["id"]: step for section in GUIDE["sections"] for step in section["steps"]}


@pytest.mark.parametrize("step, bit", [
    ("9d1023cef9", 0),  # the Barbarian guard starts it
    ("a35ebde357", 4),  # Blurberry
    ("19e2a4c793", 3),  # the Blue Moon Inn
])
def test_each_bar_of_the_crawl_has_its_own_bit(step, bit):
    assert STEPS[step]["doneWhen"] == {"var": {"kind": "varplayer", "id": 77, "bit": bit}}


def test_both_guests_at_the_feast_have_to_be_inspected():
    for step in ("8dffbd7f03", "1d1a442c41"):
        assert len(STEPS[step]["doneWhen"]["vars"]) == 2


def test_all_the_furniture_has_to_go():
    gone = STEPS["711ae4d841"]["questStopCondition"]["all"]
    assert [v["var"]["id"] for v in gone] == list(range(10563, 10570))
    assert all(v["var"]["value"] == 2 and v["var"]["op"] == ">=" for v in gone)


@pytest.mark.parametrize("step", ["a9cdb086d4", "f28b238266"])
def test_a_level_is_not_the_end_when_there_is_more_to_do(step):
    """Finish 15 Woodcutting AND light the logs; get 45 AND cut two maples."""
    assert "completion" not in STEPS[step]
    assert set(STEPS[step]["doneWhen"]) in ({"xp", "gone"}, {"xp", "have"})
    assert "gained" not in STEPS[step]["doneWhen"]["xp"]


def test_what_is_built_is_told_by_what_it_adds():
    assert STEPS["540e400d02"]["doneWhen"]["xp"] == {"skill": "CONSTRUCTION", "amount": 580, "gained": True}


def test_romeo_and_juliet_goes_stage_by_stage():
    stages = [STEPS[i]["doneWhen"]["var"]["value"] for i in ("71a2a30aef", "72d3765c0b", "afb7695ca4")]
    assert stages == [30, 40, 60]


def test_a_place_leads_somewhere():
    led = [s for s in STEPS.values() if (s.get("target") or {}).get("points") or (s.get("destination") or {}).get("points")]
    assert len(led) > 1500
    for step in ("d3452c6dd6", "7601c7460e", "2307ddc79b", "f68c8cd51c"):
        assert STEPS[step]["target"]["points"]


def test_a_warning_is_shown_with_the_fight_it_is_about():
    assert STEPS["e93e8fdbf6"]["tip"] == "above"
