from pathlib import Path
import json
from pipeline.build_quest_steps import line_points
from pipeline.build_diary_tasks import whole_diary
from pipeline.annotate import split_item_list


def test_literal_route_keeps_order_and_repeated_points():
    source = "p = List.of(new WorldPoint(1, 2, 0), new WorldPoint(3, 4, 0), new WorldPoint(1, 2, 0)); step.setLinePoints(p);"
    assert line_points(source) == {"step": [[1, 2, 0], [3, 4, 0], [1, 2, 0]]}


def test_dynamic_or_reassigned_routes_stay_unresolved():
    source = "p = List.of(new WorldPoint(1, 2, 0), new WorldPoint(3, 4, 0)); p = other; step.setLinePoints(p);"
    assert line_points(source) == {}
    assert line_points("step.setLinePoints(List.of(new WorldPoint(x, 2, 0), new WorldPoint(3, 4, 0)));") == {}


def test_cast_and_inline_route():
    assert line_points("((NpcStep) (step)).setLinePoints(Arrays.asList(new WorldPoint(1, 2, 0), new WorldPoint(3, 4, 0)));") == {"step": [[1, 2, 0], [3, 4, 0]]}


def _tier(name, reward, done=None):
    row = {"title": name, "reward": {"varbit": reward, "varbitName": "R", "value": 1}}
    if done:
        row["done"] = {"varbit": done, "varbitName": "D", "value": 1}
    return row


SIGNALS = {
    "Falador Easy Diary": _tier("Falador Easy Diary", 4503, 4462),
    "Desert Easy Diary": _tier("Desert Easy Diary", 4523, 4483),
    "Desert Medium Diary": _tier("Desert Medium Diary", 4524, 4484),
    "Ardougne Easy Diary": _tier("Ardougne Easy Diary", 4499, 4458),
    "Karamja Easy Diary": _tier("Karamja Easy Diary", 3609),  # no tasks-done varbit exists
}


def _varbits(text):
    found = whole_diary(text, SIGNALS)
    return None if found is None else [v["varbit"] for v in found["varbits"]]


def test_whole_diary_does_not_complete_individual_or_compound_tasks():
    assert _varbits("Complete Falador Easy Diary [Lamp on Herblore]") == [4503]
    assert _varbits("Complete the Falador Easy Diary") == [4503]
    assert _varbits("Complete a lap [Falador Easy Diary]") is None
    assert _varbits("Complete Falador Easy Diary and use the lamp") is None
    assert _varbits("Complete Unknown Easy Diary") is None


def test_handing_a_tier_in_to_its_npc_waits_for_the_reward():
    """The guide's usual wording; matching only "Complete X Diary" caught 5 of 13."""
    assert _varbits("Talk to Elise & complete Falador Easy Diary") == [4503]
    assert _varbits("Talk to Toby and complete Falador Easy Diary [Use lamps on Herblore]") == [4503]
    assert _varbits("Talk to Tyss to complete Falador Easy Diary (Lamp on Herblore)") == [4503]
    assert _varbits("Talk to Elise & complete Falador Easy Diary, then bank") is None


def test_a_step_ending_two_tiers_needs_both():
    assert _varbits("Talk to Jarr to complete both Desert Easy & Medium diary (Lamps on Herblore)") == [4523, 4524]
    assert _varbits("Talk to Jarr and complete Desert Easy & Elite Diary") is None  # one tier unknown


def test_finishing_the_last_task_waits_for_the_tier_not_the_reward():
    assert _varbits("Enter Combat Training Camp to complete Ardougne Easy Diary") == [4458]
    # Karamja has no tasks-done varbit; borrowing the reward would tick early.
    assert _varbits("Mine a Gold Ore to complete Karamja Easy Diary") is None


def test_every_whole_diary_step_in_the_guide_is_covered():
    guide = json.loads((Path(__file__).resolve().parents[1] / "dist/guide.json").read_text(encoding="utf-8"))
    steps = {s["id"]: s for sec in guide["sections"] for s in sec["steps"]}
    ticked = {i for i, s in steps.items() if "varbits" in (s.get("completion") or {})}
    assert ticked == {
        "ce775cbcd8", "24e1b238e5", "e087004b89", "35211f7fcd", "c6a73dd66a",  # Complete X Diary
        "e5bcaa4af0", "16ff1e0f71", "b644d4460b", "78ffa161a6", "26a8b99a23",  # Talk to ... complete
        "7b0250cd46", "4828da0471",                                            # two tiers
        "d7392068be",                                                          # last task
    }
    assert [v["varbitName"] for v in steps["4828da0471"]["completion"]["varbits"]] == [
        "MORYTANIA_MEDIUM_REWARD", "MORYTANIA_HARD_REWARD"]
    assert "completion" not in steps["03c7e6fba6"]  # Mine a Gold Ore to complete Karamja Easy Diary


def test_dragonhide_shared_prefix_is_scoped_and_keeps_counts():
    assert split_item_list("Green D hide Chaps, 2x Vambs & Coif") == [
        {"name": "green d'hide chaps"}, {"name": "green d'hide vambraces", "count": 2}, {"name": "Coif"}]
    assert split_item_list("Green D hide Chaps, Coif, Vambs")[-1] == {"name": "Vambs"}


def test_any_material_is_shared_with_the_bare_piece_after_it():
    """The same shorthand as Scavvo's, in leather: "Chaps" alone is no item."""
    names = lambda blob: [item["name"] for item in split_item_list(blob)]
    assert names("Iron Chainbody, Studded Body & Chaps") == ["Iron Chainbody", "Studded Body", "studded chaps"]
    assert names("Studded Body+ Chaps, Coins") == ["Studded Body", "studded chaps", "Coins"]
    assert names("Rune Platebody & Platelegs") == ["Rune Platebody", "rune platelegs"]
    # Coif is an item by itself and keeps its own name.
    assert names("Studded Body & Chaps & Coif") == ["Studded Body", "studded chaps", "Coif"]
    assert names("Chaps, Coins") == ["Chaps", "Coins"]


def test_studded_chaps_resolve_wherever_the_guide_shortens_them():
    guide = json.loads((Path(__file__).resolve().parents[1] / "dist/guide.json").read_text(encoding="utf-8"))
    steps = {s["id"]: s for sec in guide["sections"] for s in sec["steps"]}
    for step_id in ("aa672471fe", "4767abc393", "549decdf7d"):
        chaps = [item for item in steps[step_id]["items"] if "chaps" in item["name"].lower()]
        assert [item["ids"] for item in chaps] == [[1097]], steps[step_id]["text"]


def test_published_lost_tribe_route_is_preserved():
    guide = json.loads((Path(__file__).resolve().parents[1] / "dist/guide.json").read_text(encoding="utf-8"))
    def leaves(value):
        if isinstance(value, dict):
            yield value
            for child in value.values(): yield from leaves(child)
        elif isinstance(value, list):
            for child in value: yield from leaves(child)
    routes = [s["linePoints"] for s in leaves(guide["questHelpers"]["thelosttribe"]) if "Travel through the tunnels." in str(s.get("text", "")) and "linePoints" in s]
    assert routes and all(len(route) == 36 for route in routes)
    assert routes[0][0] == [3222, 9618, 0]
    assert routes[0][-1] == [3317, 9612, 0]


def test_static_reverse_routes_and_null_segments_are_preserved():
    source = "path = Arrays.asList(new WorldPoint(1, 2, 0), null, new WorldPoint(3, 4, 0)); step.setLinePoints(Lists.reverse(path));"
    assert line_points(source) == {"step": [[3, 4, 0], None, [1, 2, 0]]}
    assert line_points(source + " path.add(new WorldPoint(5,6,0));") == {}
