"""The Stronghold of Security: led down floor by floor, with the doors' answers."""
import json
import re
from pathlib import Path

GUIDE = json.loads((Path(__file__).parent.parent / "dist" / "guide.json").read_text(encoding="utf-8"))
STEPS = {s["id"]: s for section in GUIDE["sections"] for s in section["steps"]}
FLOORS = STEPS["5405a57b1e"]

# Wrong options of the wiki's questions that read most like a right answer to one of the others.
WRONG = ["Don't tell them anything and ignore them.", "Respond quickly so as not to miss the offer.",
         "Yes, so long as you change your password when they have finished.",
         "Give them the information they asked for."]


def words(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def test_the_step_ticks_on_the_third_reward():
    assert FLOORS["doneWhen"]["var"] == {"kind": "varbit", "id": 2311, "value": 1}
    assert FLOORS["doneWhen"]["orHolding"]["have"][0]["count"] == 10000


def test_the_advice_about_floor_three_is_shown_with_it():
    assert STEPS["3c394b81d3"]["tip"] == STEPS["0d2ffd5660"]["tip"] == "above"


def test_every_part_inside_has_the_answers():
    for step in ("5405a57b1e", "b2738b149e", "5636b97737"):
        for part in STEPS[step]["journey"]["whenIn"]:
            assert len(part["dialogue"]) == 40, part["text"]


def test_no_wrong_option_is_among_them():
    answers = {words(a) for a in FLOORS["journey"]["whenIn"][0]["dialogue"]}
    assert not answers & {words(w) for w in WRONG}


# Where the game's own map puts them: south-west tile, width, height. (Two Soul Wars lobbies.)
STANDS = {
    19000: [(2021, 5215, 2, 2)], 19003: [(2042, 5246, 1, 1)], 19004: [(2026, 5218, 1, 1)],
    19005: [(2039, 5240, 1, 1)], 20656: [(1907, 5222, 1, 1)], 20784: [(1859, 5244, 1, 1)],
    20785: [(1902, 5222, 1, 1)], 20786: [(1863, 5238, 1, 1)], 20790: [(3081, 3420, 1, 1)],
    23703: [(2150, 5278, 1, 1)], 23705: [(2123, 5251, 1, 1)], 23706: [(2148, 5284, 1, 1)],
    23707: [(2120, 5258, 1, 1)], 23709: [(2144, 5280, 1, 1)], 26645: [(3127, 3626, 3, 1)],
    26646: [(3326, 4749, 4, 2)], 30386: [(3146, 3638, 1, 3)],
    40476: [(2205, 2857, 1, 3), (2013, 5929, 1, 3)],
    # Varrock Castle's kitchen. The drain is 2843 on the map, which turns into these two.
    7837: [(2804, 3464, 1, 1)], 26181: [(2817, 3444, 1, 1)],
    # Apatura's two ladders, one above the other; the crystal chest in Taverley.
    52614: [(1552, 3033, 1, 1), (1557, 3034, 1, 1)], 172: [(2914, 3452, 1, 1)],
    # On top of Aldarin's windmill; the wiki's map, since its id changes with what is in it.
    55063: [(1396, 2892, 1, 1)], 55064: [(1396, 2892, 1, 1)],
    7422: [(3224, 3494, 1, 2)], 11789: [(3218, 3496, 2, 2)], 11793: [(3218, 3496, 2, 2)],
    17423: [(3225, 3496, 1, 1)], 17424: [(3225, 3496, 1, 1)],
    # The levers to the deep Wilderness: Edgeville, the Wilderness end and Ardougne. Its many faces share a tile.
    26761: [(3090, 3475, 1, 1)], 1814: [(2561, 3311, 1, 1)],
    **{lever: [(3153, 3923, 1, 1)] for lever in (1815, 9472, 9738, 46438)},
    # The mill at Zanaris. Hoppers, controls and flour bins change id with what is in them.
    # The Varrock Museum: its stairs down, and the plaques of the fourteen displays.
    24428: [(3255, 3451, 3, 3)], 24605: [(1743, 4978, 1, 1)], 24606: [(1753, 4978, 1, 1)], 24607: [(1768, 4978, 1, 1)],
    24608: [(1778, 4978, 1, 1)], 24609: [(1737, 4963, 1, 1)], 24610: [(1744, 4963, 1, 1)], 24611: [(1735, 4957, 1, 1)],
    24612: [(1742, 4957, 1, 1)], 24613: [(1776, 4963, 1, 1)], 24614: [(1783, 4963, 1, 1)], 24615: [(1774, 4957, 1, 1)],
    24616: [(1781, 4957, 1, 1)], 24617: [(1755, 4940, 1, 1)], 24618: [(1762, 4938, 1, 1)], 6001: [(1759, 4955, 1, 1)],
    12112: [(2403, 4458, 1, 1)], 12113: [(2403, 4458, 1, 1)],
    **{hopper: [(2405, 4457, 1, 1)] for hopper in (24960, 24961, 24962, 24963, 1781, 1782)},
    **{controls: [(2404, 4456, 1, 1)] for controls in (24964, 24965, 24966, 24967)},
}


def test_every_part_points_at_the_tile_its_object_stands_on():
    for step in STEPS.values():
        journey = step.get("journey")
        for part in [journey, *journey["whenIn"]] if journey else []:
            if part["kind"] != "object":
                continue  # people walk about
            for thing in part.get("ids", []):
                x, y, _ = part["point"]
                assert any(a <= x < a + w and b <= y < b + h for a, b, w, h in STANDS[thing]), part["text"]
