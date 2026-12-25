"""Menu buttons, Slayer steps and "bank anywhere": the right rows on the right steps."""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
GUIDE = json.loads((ROOT / "dist/guide.json").read_text(encoding="utf-8"))
STEPS = {t["id"]: t for s in GUIDE["sections"] for t in s["steps"]}


@pytest.mark.parametrize("name", ["menus.yaml", "any_bank.yaml"])
def test_each_row_sits_under_its_own_step(name):
    """The sentence above each entry is how a wrong id shows."""
    rows = re.findall(r"  # (.+)\n  \"(\w+)\":", (ROOT / "curated" / name).read_text(encoding="utf-8"))
    assert rows
    for said, step_id in rows:
        assert " ".join(STEPS[step_id]["text"].split()).startswith(said), step_id


def test_buttons_are_runelites_own():
    known = set(json.loads((ROOT / "build/ids.json").read_text(encoding="utf-8"))["interface"].values())
    marked = [t for t in STEPS.values() if t.get("buttons")]
    assert marked and all(set(t["buttons"]) <= known for t in marked)


def test_any_bank_goes_to_a_bank_and_keeps_no_other_target():
    banks = yaml.safe_load((ROOT / "curated/any_bank.yaml").read_text(encoding="utf-8"))
    for step_id in banks["steps"]:
        step = STEPS[step_id]
        assert step["banking"] and "target" not in step
        assert len(step["destination"]["points"]) == len(banks["banks"])


def test_ground_items_put_there_by_hand_are_kept():
    assert STEPS["813c235076"]["spawns"] and STEPS["cd4cce2c1c"]["spawns"]
