"""Quest Helper stays shut for a quest while its supplies are bought; see curated/quest_supplies.yaml."""
import json
import pathlib

import yaml

ROOT = pathlib.Path(__file__).parents[1]
GUIDE = json.loads((ROOT / "dist" / "guide.json").read_text(encoding="utf-8"))
ORDER = [t for s in GUIDE["sections"] for t in s["steps"]]
STEPS = {t["id"]: t for t in ORDER}


def opens(step):
    """What the plugin's questToRun asks Quest Helper for."""
    if step.get("questStep"):
        return step.get("questRun") or step.get("questHelper")
    return step.get("questContext")


def test_plague_city_opens_after_heckel_funch():
    shopping = STEPS["6a6c86ab84"]
    assert opens(shopping) is None
    assert {i["name"] for i in shopping["doneWhen"]["have"]} == {"Dwellberries", "Bucket of milk", "Chocolate dust"}
    assert shopping["target"]["ids"] == [16]
    assert opens(ORDER[ORDER.index(shopping) + 1]) == "plaguecity"


def test_supplies_never_open_the_quest_they_are_for():
    rows = yaml.safe_load((ROOT / "curated" / "quest_supplies.yaml").read_text(encoding="utf-8"))["steps"]
    assert len(rows) == 20
    for step_id in rows:
        step = STEPS[step_id]
        assert opens(step) in (None, "elementalworkshopi"), step["text"]
        assert step["doneWhen"]["have"], step["text"]


def test_each_of_them_has_something_marked():
    rows = yaml.safe_load((ROOT / "curated" / "quest_supplies.yaml").read_text(encoding="utf-8"))["steps"]
    for step_id in rows:
        step = STEPS[step_id]
        target = step.get("target") or {}
        thing = target.get("kind") in ("npc", "object") and target.get("ids")
        assert thing or step.get("inventoryAction"), step["text"]
