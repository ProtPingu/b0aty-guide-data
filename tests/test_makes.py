"""What a step makes on the way, for the menus that ask."""

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GUIDE = json.loads((ROOT / "dist/guide.json").read_text(encoding="utf-8"))
STEPS = {t["id"]: t for s in GUIDE["sections"] for t in s["steps"]}
FILE = ROOT / "curated/makes.yaml"


def test_each_list_sits_under_its_own_step():
    """The sentence above each entry is how a wrong id shows."""
    rows = re.findall(r"  # (.+)\n  \"(\w+)\":", FILE.read_text(encoding="utf-8"))
    assert len(rows) == len(yaml.safe_load(FILE.read_text(encoding="utf-8"))["steps"])
    for said, step_id in rows:
        assert STEPS[step_id]["text"].startswith(said.rstrip(".")), step_id


def test_the_item_numbers_are_real():
    items = set(json.loads((ROOT / "build/ids.json").read_text(encoding="utf-8"))["item"].values())
    for step in STEPS.values():
        for make in step.get("makes", ()):
            assert set(make["ids"]) <= items, make


def test_the_best_glass_goes_up_with_the_level():
    levels = [m["level"] for m in STEPS["6c8d1e3bf9"]["makes"] if "level" in m]
    assert levels == [1, 4, 12, 33, 42, 46, 49, 87]
