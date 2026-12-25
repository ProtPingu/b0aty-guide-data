"""Items the guide banks and never asks for again, and which minigame to pick in the menu."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUIDE = json.loads((ROOT / "dist/guide.json").read_text(encoding="utf-8"))
STEPS = {s["id"]: s for section in GUIDE["sections"] for s in section["steps"]}
AMULET = 552
# https://oldschool.runescape.wiki/w/Minigame_Teleport
MENU = {"Barbarian Assault", "Blast Furnace", "Bounty Hunter", "Burthorpe Games Room", "Castle Wars", "Clan Wars",
        "Fishing Trawler", "Giants' Foundry", "Guardians of the Rift", "Last Man Standing", "Mage Training Arena",
        "Mastering Mixology", "Nightmare Zone", "Pest Control", "Rat Pits", "Shades of Mort'ton",
        "Sorceress's Garden", "Soul Wars", "Tithe Farm", "Trouble Brewing", "TzHaar Fight Pit"}


@pytest.mark.parametrize("bank, step", [("2c911ab617", "64c83f7e13"), ("310e518db0", "12dcf63ace")])
def test_the_amulet_is_taken_out_before_it_is_needed(bank, step):
    taken = [i for i in STEPS[bank]["bankPlan"]["take"] if AMULET in i["ids"]]
    assert len(taken) == 1 and taken[0]["why"]
    assert STEPS[step]["bring"][0]["wear"] is True and AMULET in STEPS[step]["bring"][0]["ids"]
    ids = [s["id"] for section in GUIDE["sections"] for s in section["steps"]]
    between = ids[ids.index(bank) + 1:ids.index(step)]
    assert not [i for i in between if (STEPS[i].get("bankPlan") or {}).get("deposit") == "all"]


@pytest.mark.parametrize("step, quest, wear", [("ce4913f789", 107, {552}), ("7b84101455", 60, {284, 285})])
def test_being_handed_it_is_not_wearing_it(step, quest, wear):
    done = STEPS[step]["doneWhen"]
    assert done["var"] == {"kind": "varplayer", "id": quest, "value": 2}
    assert wear <= {i for item in done["wear"] for i in item["ids"]}


def test_every_minigame_is_one_the_menu_has():
    assert {s["minigame"] for s in STEPS.values() if s.get("minigame")} <= MENU


def test_no_minigame_teleport_is_missed():
    says = {i for i, s in STEPS.items() if re.search(r"minigames? teleport", s["text"], re.I) and not s.get("tip")}
    marked = {i for i, s in STEPS.items() if s.get("minigame") and not s.get("tip")}
    # The first only says where the last such teleport set you down.
    assert says - marked == {"3fff52c3f6"}
    assert marked <= says


def test_the_minigame_is_the_one_the_step_names():
    def words(text):
        return set(re.findall(r"[a-z]{4,}", text.lower().replace("pits", "pit")))
    for step in STEPS.values():
        if step.get("minigame") and step["id"] not in ("0f30887b3b", "64b03c25ba"):
            assert words(step["minigame"]) - {"burthorpe"} <= words(step["text"]) | {"giants"}, step["text"]


# shortest-path's teleportation_minigames table: where each one sets you down.
LANDS = {"Barbarian Assault": (2531, 3577), "Blast Furnace": (2934, 10184), "Burthorpe Games Room": (2899, 3553),
         "Castle Wars": (2442, 3093), "Fishing Trawler": (2658, 3157), "Giants' Foundry": (3361, 3149),
         "Last Man Standing": (3150, 3635), "Pest Control": (2658, 2663), "Soul Wars": (2018, 5929),
         "Tithe Farm": (1792, 3501), "Trouble Brewing": (3801, 3015), "TzHaar Fight Pit": (2399, 5177)}
# More to do than the teleport: an errand, a quest, or stairs to climb afterwards.
MORE = {"3785bbdf37", "70db9ae3de", "afe4f77f8a", "64b03c25ba", "b9d0e73998"}


def test_a_minigame_teleport_ticks_or_leads_on_where_it_lands():
    for step in STEPS.values():
        if not step.get("minigame") or step["id"] in MORE:
            continue
        x, y = LANDS[step["minigame"]]
        if step.get("journey"):
            assert any(z[0] <= x <= z[3] and z[1] <= y <= z[4]
                       for part in step["journey"]["whenIn"] for z in part["when"]["zone"]), step["text"]
        else:
            assert any(max(abs(p[0] - x), abs(p[1] - y)) <= p[3] for p in step["doneWhen"]["at"]), step["text"]


def test_every_step_through_the_soul_wars_portal_ticks_where_it_comes_out():
    # shortest-path's teleportation_portals table: Portal 40476, choice 1, Edgeville.
    x, y = 3081, 3475
    through = [s for s in STEPS.values()
               if any(40476 in p.get("ids", []) for p in s.get("journey", {}).get("whenIn", []))]
    assert len(through) == 6
    for step in through:
        places = list(step.get("doneWhen", {}).get("at", []))
        places += [[*p, 5] for p in [step.get("arrivesAt"), *step.get("arrivesAlso", [])] if p]
        assert any(max(abs(p[0] - x), abs(p[1] - y)) <= p[3] for p in places), step["text"]
