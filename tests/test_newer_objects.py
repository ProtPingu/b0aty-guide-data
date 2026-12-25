"""RuneLite keeps object ids in two classes, and the data has to have both halves."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = json.loads((ROOT / "dist/guide.json").read_text(encoding="utf-8"))
STEPS = {t["id"]: t for s in GUIDE["sections"] for t in s["steps"]}


def instructions(record):
    yield record
    for branch in record.get("whenIn", ()):
        yield from instructions(branch)


def test_quest_objects_have_their_numbers():
    unnamed = {i["constant"]
               for quest in GUIDE["questHelpers"].values()
               for step in quest["steps"].values()
               for i in instructions(step)
               if i.get("kind") == "object" and i.get("constant") and not i.get("ids")}
    # Names Quest Helper has for places of its own; RuneLite has no such object.
    assert all(n.startswith(("GRAND_TREE_F", "LUMBRIDGE_CASTLE_F0")) for n in unnamed), unnamed


def test_yarlo_leads_through_his_furniture():
    step = STEPS["711ae4d841"]
    assert step["questFollow"] and step["questHelper"] == "daddyshome" and "doneWhen" not in step
    remove = GUIDE["questHelpers"]["daddyshome"]["steps"]["2"]["whenIn"][0]
    pieces = [remove, *remove["whenIn"]]
    assert all(p["ids"] and p["point"] for p in pieces) and len(pieces) == 7
    # Every piece the quest wants gone is one the step waits for.
    wanted = {p["var"]["id"] for p in remove["when"]["any"]}
    assert wanted == {p["var"]["id"] for p in step["questStopCondition"]["all"]}


def test_talk_then_do_more_steps_follow_the_quest():
    for step_id, quest, item in (("61f682ce39", "thegolem", 4618), ("874cd6b5f1", "ghostsahoy", 4247)):
        step = STEPS[step_id]
        assert step["questFollow"] and step["questHelper"] == quest
        assert step["questStopItems"][0]["ids"] == [item]
        assert not any(k in step for k in ("doneWhen", "itemGoal"))
