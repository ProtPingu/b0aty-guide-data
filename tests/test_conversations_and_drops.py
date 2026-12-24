"""Talking to somebody ends when the quest moves, and "drop it" rings it."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.merge_curated import quest_drops, quest_item_highlights, quest_item_labels  # noqa: E402
from pipeline.quest_milestones import is_conversation, pin_conversations  # noqa: E402

GUIDE = json.loads((ROOT / "dist/guide.json").read_text(encoding="utf-8"))
STEPS = {s["id"]: s for section in GUIDE["sections"] for s in section["steps"]}


def talk(raw, npc, **merged):
    return {"id": raw, "raw": raw, "merged": {
        "questHelper": "example", "questStep": True,
        "target": {"kind": "npc", "ids": [npc]}, **merged}}


def run(*steps, anchors):
    quest = {"steps": {str(v): {} for v in (0, 1, 2, 3, 4)}, "anchors": anchors}
    pin_conversations({"sections": [{"steps": list(steps)}]}, {"example": quest}, {})
    return [s["merged"].get("questDoneAt") for s in steps]


def test_starting_the_restless_ghost_ticks_when_the_quest_starts():
    aereck = STEPS["15891f6038"]
    assert aereck["questDoneAt"] == 1 and aereck["questStartOnly"] is True
    assert STEPS["ce4913f789"]["questStopValue"] == 2
    assert STEPS["64c83f7e13"]["questStopValue"] == 3


def test_a_conversation_ends_when_the_quest_stops_wanting_that_npc():
    # NPC 7 is still wanted at 1, so the conversation is not over until 2.
    assert run(talk("Talk to Someone (1)", 7, questDoneAt=4), anchors={"7": [0, 1]}) == [2]


def test_a_second_visit_is_not_measured_as_the_first():
    first = talk("Talk to Someone", 7, questDoneAt=4)
    again = talk("Talk to Someone", 7, questDoneAt=4)
    assert run(first, again, anchors={"7": [0, 2]}) == [1, 3]
    assert "questStartOnly" not in again["merged"]


def test_a_finer_boundary_does_not_push_the_next_visit_on():
    first = talk("Talk to Someone", 7, questDoneAt=1)
    again = talk("Talk to Someone", 7, questDoneAt=4)
    assert run(first, again, anchors={"7": [0, 1]}) == [1, 2]


def test_a_finer_boundary_is_left_alone():
    assert run(talk("Talk to Someone", 7, questDoneAt=1), anchors={"7": [0, 1]}) == [1]
    panel = talk("Talk to Someone", 7, questDoneAt=4, questDoneAtPanel=9)
    assert run(panel, anchors={"7": [0]}) == [4]


@pytest.mark.parametrize("text,only", [
    ("Talk to Father Aereck (3,1) [Restless Ghost]", True),
    ("Head North and talk to Fred the Farmer (3)", True),
    ("Talk to Shilop to continue Gertrudes Cat (2,2)", False),
    ("Talk to Candle maker and obtain a Black Candle", False),
    ("Continue Gertrude's Cat", False),
])
def test_only_a_bare_conversation_counts(text, only):
    assert is_conversation(text) is only


def test_drop_steps_name_what_to_drop():
    assert STEPS["4d95617033"]["drops"] == [{"name": "Glough's Key", "ids": [788]}]
    for step in STEPS.values():
        if step.get("drops"):
            assert "drop" in step["text"].lower(), step["text"]


def test_quest_helpers_own_highlight_and_drops_are_ringed():
    node = {"text": "Go there. You can drop it.", "items": [
        {"name": "IOU", "ids": [3103], "highlight": True}, {"name": "Coins", "ids": [995]}]}
    assert quest_item_highlights(node, {}, {}) == [3103]
    assert quest_item_highlights(node, {}, {node["text"]: [5]}) == [5, 3103]


def test_every_quest_drop_still_matches_an_instruction():
    from pipeline.audit import every_instruction
    texts = {node.get("text") if isinstance(node.get("text"), str) else None
             for _, _, node in every_instruction(GUIDE)}
    assert set(quest_drops(ROOT / "curated")) <= texts


def test_runes_kept_from_tutorial_island_are_enough():
    step = STEPS["a4f877a783"]
    assert step["acquires"] is True
    assert [i["ids"] for i in step["items"]] == [[556], [558]]


@pytest.mark.parametrize("text,names,labels", [
    ("Use the rope on the rock.", ["Rope"], {"Use": [0]}),
    ("Equip your ice gloves and rub the dragon token.", ["Ice gloves", "Dragon token"],
     {"Equip": [0], "Rub": [1]}),
    ("Open the chest with the key.", ["Chest key"], {"Use": [0]}),
    ("Use the empty vial on the barrel.", ["Empty vial"], {"Use": [0]}),
    ("Talk to Ava with the magnet.", ["Bar magnet"], {}),
])
def test_the_word_on_an_item_is_the_sentences_own_verb(text, names, labels):
    node = {"text": text, "items": [
        {"name": name, "ids": [i], "highlight": True} for i, name in enumerate(names)]}
    assert quest_item_labels(node, {}, {}) == labels


def test_labels_only_name_ringed_items():
    from pipeline.audit import every_instruction
    for _, _, node in every_instruction(GUIDE):
        for ids in (node.get("inventoryLabels") or {}).values():
            assert set(ids) <= set(node["inventoryHighlightIds"])


def test_sell_steps_name_what_to_sell():
    assert {i for item in STEPS["8a23a8f2c8"]["sells"] for i in item["ids"]} == {1205, 1277, 1171, 841}
    for step in STEPS.values():
        if step.get("sells"):
            assert "sell" in step["text"].lower(), step["text"]
