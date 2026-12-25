"""The way up to somebody on a first floor; see curated/stairs.yaml."""
import json
import pathlib

import yaml

ROOT = pathlib.Path(__file__).parents[1]
GUIDE = json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = {t["id"]: t for s in GUIDE["sections"] for t in s["steps"]}


def test_sanfew_has_his_own_staircase():
    assert STEPS["9455408cda"]["approach"]["ids"] == [16671]
    assert STEPS["9455408cda"]["approach"]["point"] == [2898, 3428, 0]


def test_traced_stairs_are_on_the_ground_under_a_first_floor():
    rows = yaml.safe_load((ROOT / "curated" / "stairs.yaml").read_text(encoding="utf-8"))["steps"]
    traced = [STEPS[step] for step in rows]
    assert len(traced) >= 38
    for step in traced:
        point = step["approach"]["point"]
        places = [p for p in (step.get("target") or {}).get("points", []) if p[1] < 6400]
        assert point[2] == 0
        assert not places or min(max(abs(p[0] - point[0]), abs(p[1] - point[1])) for p in places) <= 40, step["text"]
