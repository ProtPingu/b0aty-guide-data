"""Stage 3d: extract achievement-diary task completion bits.

Writes build/diary_tasks.json: every individual diary task Quest Helper knows,
with the VarPlayer and bit index the game sets when it is done.

Why this matters
----------------
The plugin auto-ticks only what the client can prove, which so far has meant
quests alone. Individual diary tasks are equally provable -- the game stores
them as bits in a per-diary VarPlayer -- but RuneLite's `Varbits` enum only
names the *tier* (DIARY_ARDOUGNE_EASY), not the tasks inside it. Quest Helper
carries the per-task indices:

    notHans = new VarplayerRequirement(VarPlayerID.LUMB_DRAY_ACHIEVEMENT_DIARY, false, 5);

and pairs each with a readable title through its side panel:

    PanelDetails hansSteps = new PanelDetails("Learn your Age from Hans", ...);
    hansSteps.setDisplayCondition(notHans);

Joining those two inside one file gives (tier, title, varplayer, bit). That is
an extraction, not a guess: both halves are literals in the same source file.

What this file does NOT do is decide which of *our* guide's steps a task
corresponds to. That is a prose judgement and belongs in curated/.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = REPO.parent / "B0aty Guide" / "quest-helper-master"

RE_VARP = re.compile(
    r"(\w+)\s*=\s*new\s+VarplayerRequirement\(\s*VarPlayerID\.(\w+)\s*,"
    r"\s*(?:false|true)\s*,\s*(\d+)\s*\)")
RE_PANEL = re.compile(
    r"(\w+)\s*=\s*new\s+PanelDetails\(\s*\"([^\"]+)\"", re.S)
RE_CONDITION = re.compile(r"(\w+)\.setDisplayCondition\(\s*(\w+)\s*\)")


def completion_signals(source: Path, ids: dict) -> dict:
    """Extract each diary tier's two game states, by tier title.

    ``reward`` is the reward-claimed varbit, exactly as QuestHelperQuest tests
    a diary's completion. ``done`` is the tier's tasks-finished varbit,
    ``<REGION>_DIARY_<TIER>_COMPLETE``, read as 1 the way RuneLite's own Daily
    Tasks plugin reads it. It is derived from Quest Helper's constant name and
    kept only when that exact constant exists: Karamja's easy to hard tiers
    have none, and stay without one rather than borrowing another region's.
    """
    info = source / "src/main/java/com/questhelper/questinfo"
    quest_text = (info / "QuestHelperQuest.java").read_text(encoding="utf-8")
    bit_text = (info / "QuestVarbits.java").read_text(encoding="utf-8")
    bits = dict(re.findall(r"(ACHIEVEMENT_DIARY_\w+)\(VarbitID\.(\w+)\)", bit_text))
    varbits = ids.get("varbit", {})
    signals = {}
    for title, constant, value in re.findall(
            r'"([^"\n]+ Diary)"\s*,\s*QuestVarbits\.(ACHIEVEMENT_DIARY_\w+)\s*,\s*(\d+)\s*,\s*QuestDetails\.Type\.ACHIEVEMENT_DIARY', quest_text):
        bit = bits.get(constant)
        number = varbits.get(bit)
        if not isinstance(number, int) or int(value) <= 0:
            continue
        row = {"title": title, "reward": {"varbit": number, "varbitName": bit, "value": int(value)}}
        region, _, tier = constant.removeprefix("ACHIEVEMENT_DIARY_").rpartition("_")
        done = f"{region}_DIARY_{tier}_COMPLETE"
        if isinstance(varbits.get(done), int):
            row["done"] = {"varbit": varbits[done], "varbitName": done, "value": 1}
        # Source enum gives the region and tier, including Lumbridge's short
        # regional name. No prose similarity or guessed numeric identifiers.
        short = constant.removeprefix("ACHIEVEMENT_DIARY_").replace("_", " ").title() + " Diary"
        for name in {title, short}:
            if name in signals and signals[name] != row:
                raise ValueError(f"ambiguous diary completion: {name}")
            signals[name] = row
    return signals


TIER = r"(?:Easy|Medium|Hard|Elite)"
# "Desert Easy & Medium diary": one region, one or two tiers.
TIERS = (r"(?P<region>[A-Za-z][A-Za-z'& ]*?) (?P<first>" + TIER + r")"
         r"(?:\s*(?:&|and)\s*(?P<second>" + TIER + r"))? Diar(?:y|ies)")
# The guide's three ways of ending a tier. Each must be the whole step:
# anything after the diary name is more work, and the step stays manual.
RE_COMPLETE = re.compile(r"Complete (?:the )?" + TIERS + r"(?: at [A-Za-z]+)?", re.I)
RE_CLAIM = re.compile(r"Talk to [^.,;]+? (?:to|and|&) complete (?:both )?" + TIERS, re.I)
RE_LAST_TASK = re.compile(r"(?!Talk to\b)[^.,;]+? to complete (?:the )?" + TIERS, re.I)
RE_TRAILING_NOTE = re.compile(r"\s*(?:\[[^\]]*\]|\([^()]*\))\s*$")


def whole_diary(text: str, signals: dict) -> dict | None:
    """Whole-tier commands only, never a single task or an extra action after it.

    "Complete X Diary" and "Talk to <npc> ... complete X Diary" end when the
    reward is claimed. "<last task> to complete X Diary" ends when the tier's
    tasks are done, before anyone is spoken to. Two tiers need both.
    """
    text = text.strip()
    while RE_TRAILING_NOTE.search(text):
        text = RE_TRAILING_NOTE.sub("", text).strip()
    for pattern, state in ((RE_COMPLETE, "reward"), (RE_CLAIM, "reward"), (RE_LAST_TASK, "done")):
        match = pattern.fullmatch(text)
        if match:
            break
    else:
        return None
    conditions = []
    for tier in filter(None, (match["first"], match["second"])):
        title = f"{match['region'].strip()} {tier} Diary".casefold()
        rows = [row for name, row in signals.items() if name.casefold() == title]
        if not rows or any(row != rows[0] for row in rows) or state not in rows[0]:
            return None
        conditions.append(rows[0][state])
    return {"varbits": conditions}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    ap.add_argument("--out", type=Path, default=REPO / "build" / "diary_tasks.json")
    ap.add_argument("--ids", type=Path, default=REPO / "build" / "ids.json")
    args = ap.parse_args()

    root = args.source / "src/main/java/com/questhelper/helpers/achievementdiaries"
    if not root.is_dir():
        print(f"no quest-helper diaries at {root}; writing an empty table")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"tiers": {}}), encoding="utf-8")
        return 0

    tiers: dict[str, list] = {}
    unnamed = 0
    for path in sorted(root.rglob("*.java")):
        text = path.read_text(encoding="utf-8", errors="replace")
        bits = {var: (vp, int(bit)) for var, vp, bit in RE_VARP.findall(text)}
        if not bits:
            continue
        panels = dict(RE_PANEL.findall(text))
        # panel variable -> the requirement that hides it once done
        condition = dict(RE_CONDITION.findall(text))

        tasks = []
        claimed = set()
        for panel_var, req_var in condition.items():
            if req_var in bits and panel_var in panels:
                varp, bit = bits[req_var]
                tasks.append({
                    "title": panels[panel_var],
                    "varplayer": varp,
                    "bit": bit,
                    "questHelperVar": req_var,
                })
                claimed.add(req_var)
        # A bit with no panel is still a real completion signal; keep it, named
        # only by Quest Helper's variable, so nothing is silently lost.
        for req_var, (varp, bit) in bits.items():
            if req_var not in claimed:
                tasks.append({
                    "title": None,
                    "varplayer": varp,
                    "bit": bit,
                    "questHelperVar": req_var,
                })
                unnamed += 1
        tasks.sort(key=lambda t: (t["varplayer"], t["bit"]))
        tiers[path.stem] = tasks

    out = {"source": "quest-helper (BSD 2-Clause)", "tiers": tiers, "completions": completion_signals(args.source, json.loads(args.ids.read_text(encoding="utf-8")))}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")

    total = sum(len(v) for v in tiers.values())
    named = total - unnamed
    print(f"whole-diary names {len(out['completions']):5}")
    print(f"diary tiers      {len(tiers):5}")
    print(f"task bits        {total:5}")
    print(f"  with a title   {named:5}")
    print(f"  bit only       {unnamed:5}")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
