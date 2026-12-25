"""Every step that needs a person, a bank or a shop says which one."""
import json
from pathlib import Path

GUIDE = json.loads((Path(__file__).parents[1] / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = {step["id"]: step for section in GUIDE["sections"] for step in section["steps"]}


def test_sardines_are_sold_by_the_port_sarim_fishmonger():
    sellers = STEPS["63890494fb"]["sellers"]
    gerrant = [who for who in sellers if who["name"].startswith("Gerrant")]
    assert gerrant and any(abs(x - 3014) < 15 and abs(y - 3226) < 15 for x, y, _ in gerrant[0]["points"])


def test_the_deposit_box_is_the_one_on_the_dock():
    target = STEPS["9db1ac16c3"]["target"]
    assert target["ids"] == [26254] and target["points"] == [[3045, 3234, 0]]


def test_buckets_and_shears_at_both_ports():
    target = STEPS["1b277c2bf6"]["target"]
    assert target["kind"] == "npc" and "sellers" not in STEPS["1b277c2bf6"]
    assert {"Shop keeper", "Trader Crewmember"} <= set(target["names"])
    assert [2949, 3215, 0] in target["points"] and [3041, 3192, 0] in target["points"]


def test_steps_with_somebody_to_find_name_them():
    for step, name in {"7e7a31c1b6": "Cook", "df4ee4177c": "Cap'n Izzy No-Beard", "8d8e5153b1": "Glod",
                       "5941751f3d": "Chicken", "acca8df03b": "Soldier", "06b7ffc4e5": "Armoured zombie",
                       "ced7255b0d": "Chompy bird", "872968fe49": "Bandit", "7913d4ce7b": "Advisor Ghrim"}.items():
        assert STEPS[step]["target"]["kind"] == "npc" and STEPS[step]["target"]["name"] == name


def test_no_shop_is_left_out_for_being_far_down_the_list():
    assert max(len(step.get("sellers", [])) for step in STEPS.values()) > 12


def test_a_contract_ticks_only_once_amy_gives_one():
    step = STEPS["208a36b884"]
    assert "doneWhen" not in step
    part, = step["setup"]
    assert part["npc"]["name"] == "Amy" and "Beginner Contract" in part["dialogue"]
    amy = "Please could you go see Mariah in Hosidius for us? You can get another job once you have furnished her home."
    assert any(words in amy for words in part["said"])
    assert step["hubPlugin"]["id"] == "mahogany-homes"


def test_slayer_masters_are_asked_for_a_task():
    for step in ("940f9b9c64", "8d24cff641", "a9c4720fce", "ddb70afedc"):
        assert "I need another assignment." in STEPS[step]["answers"]
