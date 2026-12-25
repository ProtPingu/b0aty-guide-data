"""What a withdraw list has for wearing, and the banks a deposit is made at."""
import json
import re
from pathlib import Path

GUIDE = json.loads((Path(__file__).parent.parent / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = {s["id"]: s for section in GUIDE["sections"] for s in section["steps"]}
SLOTS = {"hand": r"staff|scimitar|sword\b|crossbow|shortbow|^bow of|blackjack|macuahuitl",
         "head": r"\bhat|helm(et)?\b|mask|coif", "neck": r"amulet|necklace|pendant|symbol|seal of", "ring": r"^ring",
         "feet": r"boots", "hands": r"gloves", "legs": r"legs|chaps|desert robe|monk's robe$|trousers|tassets",
         "body": r"body|chestplate|shirt|rogue top|robe top|apron|armour 2", "back": r"cloak",
         "off": r"shield|chronicle|damaged book", "ammo": r"bolts|bronze arrow|blessing"}


def test_one_thing_to_a_slot():
    for step in STEPS.values():
        taken = [next(slot for slot, words in SLOTS.items() if re.search(words, item["name"], re.I))
                 for item in step.get("putOn", [])]
        assert len(taken) == len(set(taken)), (step["id"], step["putOn"])


def test_only_what_the_bank_step_takes_out_is_put_on():
    worn = [s for s in STEPS.values() if s.get("putOn")]
    assert len(worn) > 100
    for step in worn:
        took = {item["name"] for item in step["bankPlan"]["take"]}
        assert {item["name"] for item in step["putOn"]} <= took, step["id"]


def test_the_guides_own_count_agrees():
    # "Mind Runes, Air Staff, Leather Gloves+Boots ... (20 Inventory Spots)" lists 23 things.
    assert [i["name"] for i in STEPS["1fd71f849d"]["putOn"]] == ["Staff of air", "Leather gloves", "Leather boots"]
    assert len(STEPS["27f4e8bd7b"]["putOn"]) == 4


def test_depositing_in_a_town_means_its_bank():
    for step_id, bank in (("f8567f1dfa", [1382, 2866, 0]), ("3619528dc8", [3092, 3243, 0])):
        step = STEPS[step_id]
        assert step["depositsAll"] and step["itemGoal"] == {"empty": True}
        assert step["destination"]["points"] == [bank]
