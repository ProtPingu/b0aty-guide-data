"""Stage 5: schema-check dist/guide.json and report coverage against a baseline.

Fails the build when the shape is wrong, when structural invariants break, or
when resolved coverage drops more than --tolerance points below
data/coverage-baseline.json. A drop is usually a wiki edit that broke a parsing
assumption, and it should stop a release rather than ship quietly.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import jsonschema

REPO = Path(__file__).resolve().parent.parent

ACTION_IDS = {"type": "array", "minItems": 1, "uniqueItems": True,
              "items": {"type": "integer", "minimum": 0}}
ACTION_ITEM = {"type": "object", "required": ["ids", "count"],
               "properties": {"ids": ACTION_IDS, "count": {"type": "integer", "minimum": 1}}}
INVENTORY_ACTION = {
    "type": "object", "required": ["kind", "highlightIds"],
    "properties": {
        "kind": {"enum": ["interact", "recipe"]}, "highlightIds": ACTION_IDS,
        "source": {"type": "string", "minLength": 1},
        "count": {"type": "integer", "minimum": 1},
        "word": {"type": "string", "minLength": 1},
        "consumed": {"type": "array", "minItems": 1, "items": ACTION_ITEM},
        "produced": ACTION_ITEM,
    },
    "if": {"properties": {"kind": {"const": "recipe"}}},
    "then": {"required": ["source", "count", "consumed", "produced"]},
}

NAMED_ITEMS = {
    "type": "array", "minItems": 1,
    "items": {
        "type": "object", "required": ["name", "ids"], "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "minLength": 1},
            "ids": {"type": "array", "minItems": 1, "uniqueItems": True,
                    "items": {"type": "integer", "minimum": 0}},
        },
    },
}

ITEM_GOAL = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "have": {"type": "array", "minItems": 1, "items": {
            "type": "object", "required": ["name", "ids"], "additionalProperties": False,
            "properties": {**NAMED_ITEMS["items"]["properties"],
                           "count": {"type": "integer", "minimum": 1}}}},
        "gone": NAMED_ITEMS,
        "deposit": {"const": True}, "empty": {"const": True}, "afterBank": {"const": True},
    },
    "anyOf": [{"required": ["have"]}, {"required": ["gone"]}, {"required": ["empty"]}],
    "dependentRequired": {"deposit": ["gone"]},
}

COUNTED_ITEM = {
    "type": "object", "required": ["name", "ids"], "additionalProperties": False,
    "properties": {**NAMED_ITEMS["items"]["properties"], "count": {"type": "integer", "minimum": 1},
                   "all": {"const": True}, "noted": {"const": True}, "optional": {"const": True}, "atLeast": {"const": True},
                   "why": {"type": "string", "minLength": 1}},
    "not": {"required": ["count", "all"]},
}

BANK_PLAN = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "take": {"type": "array", "minItems": 1, "items": COUNTED_ITEM},
        "open": {"type": "array", "minItems": 1, "uniqueItems": True,
                 "items": {"type": "string", "minLength": 1}},
        "openKinds": {"type": "array", "items": {"type": "array", "uniqueItems": True, "items": {
            "enum": ["runes", "food", "potions", "gear"]}}},
        "loadout": {"const": True},
        "deposit": {"enum": ["all", "except", "items"]},
        "items": NAMED_ITEMS,
    },
    "anyOf": [{"required": ["take"]}, {"required": ["open"]}, {"required": ["deposit"]},
              {"required": ["loadout"]}],
    "dependentRequired": {"open": ["openKinds"], "openKinds": ["open"]},
    "if": {"properties": {"deposit": {"enum": ["except", "items"]}}, "required": ["deposit"]},
    "then": {"required": ["items"]}, "else": {"not": {"required": ["items"]}},
}

NAMES = {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string", "minLength": 1}}

DONE_VAR = {"type": "object", "required": ["kind", "id"], "additionalProperties": False,
        "properties": {"kind": {"enum": ["varbit", "varplayer"]},
                       # TROLL_FREED_EADGAR is varbit 0
                       "id": {"type": "integer", "minimum": 0},
                       "value": {"type": "integer", "minimum": 0},
                       "below": {"type": "integer", "minimum": 1},
                       "bit": {"type": "integer", "minimum": 0, "maximum": 31}},
        # Reaching nought proves nothing: only what counts down may ask for it.
        "if": {"properties": {"value": {"const": 0}}, "required": ["value"]}, "then": {"required": ["below"]},
        "dependentRequired": {"below": ["value"]},
        "oneOf": [{"required": ["value"]}, {"required": ["bit"]}]}

DONE_XP = {"type": "object", "required": ["skill", "amount"], "additionalProperties": False,
           "properties": {"skill": {"type": "string", "pattern": "^[A-Z]+$"},
                          "amount": {"type": "integer", "minimum": 1, "maximum": 200000000},
                          "gained": {"const": True}}}
PLACES = {"type": "array", "minItems": 1, "items": {
    "type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "integer", "minimum": 0}}}
COUNTED = {"type": "array", "minItems": 1, "items": COUNTED_ITEM}

# What the game shows once a step is done; see curated/done_when.yaml.
DONE_WHEN = {
    "type": "object", "additionalProperties": False, "minProperties": 1,
    "properties": {
        "at": {"type": "array", "minItems": 1, "items": {
            "type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "integer", "minimum": 0}}},
        "talk": NAMES,
        "kill": {"type": "object", "required": ["names"], "additionalProperties": False,
                 "properties": {"names": NAMES, "count": {"type": "integer", "minimum": 1}}},
        "have": {"type": "array", "minItems": 1, "items": COUNTED_ITEM},
        "wear": {"type": "array", "minItems": 1, "items": COUNTED_ITEM},
        "gone": {"type": "array", "minItems": 1, "items": COUNTED_ITEM},
        "xp": DONE_XP,
        "xps": {"type": "array", "minItems": 2, "items": DONE_XP},
        "var": DONE_VAR,
        "vars": {"type": "array", "minItems": 2, "items": DONE_VAR},
        "anyVars": {"type": "array", "minItems": 2, "items": DONE_VAR},
        "owned": COUNTED, "noneLeft": COUNTED, "only": COUNTED,
        "left": PLACES, "full": {"const": True}, "shut": {"const": True},
        "did": {"type": "object", "minProperties": 1, "additionalProperties": False,
                "properties": {"option": NAMES, "on": NAMES, "count": {"type": "integer", "minimum": 2}}},
        "room": {"type": "object", "required": ["ids"], "additionalProperties": False, "properties": {
            "ids": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "integer", "minimum": 1}},
            "side": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "integer", "minimum": -3, "maximum": 3}}}},
        "boost": {"type": "object", "required": ["skill", "by"], "additionalProperties": False, "properties": {
            "skill": {"type": "string", "pattern": "^[A-Z]+$"}, "by": {"type": "integer", "minimum": 1, "maximum": 20}}},
        "house": {"const": True},
        "orHolding": {"type": "object", "required": ["zone", "have"], "additionalProperties": False,
                      "properties": {"zone": {"type": "array", "minItems": 6, "maxItems": 6,
                                              "items": {"type": "integer", "minimum": 0}},
                                     "have": {"type": "array", "minItems": 1, "items": COUNTED_ITEM}}},
    },
}

JOURNEY_PART = {
    "kind": {"enum": ["object", "npc", "walk"]}, "text": {"type": "string", "minLength": 1},
    "items": {"type": "array", "minItems": 1, "items": COUNTED_ITEM},
    "dialogue": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
    "ids": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 0}},
    "point": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "integer", "minimum": 0}},
    "inventoryHighlightIds": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 1}},
    "inventoryLabels": {"type": "object", "minProperties": 1, "additionalProperties": {
        "type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 1}}},
}
ZONE = {"type": "array", "minItems": 6, "maxItems": 6, "items": {"type": "integer", "minimum": 0}}


def only(name: str, value: dict) -> dict:
    return {"type": "object", "required": [name], "additionalProperties": False, "properties": {name: value}}


IN_ZONE = only("zone", {"type": "array", "minItems": 1, "items": ZONE})
HOLDS = only("item", {**COUNTED_ITEM, "properties": {**COUNTED_ITEM["properties"], "bank": {"const": True}}})
JOURNEY_TEST = {"oneOf": [IN_ZONE, HOLDS, only("not", HOLDS), only("var", {
    "type": "object", "required": ["kind", "id", "value", "op"], "additionalProperties": False,
    "properties": {"kind": {"enum": ["varbit", "varplayer"]}, "op": {"enum": ["==", ">=", "<"]},
                   "id": {"type": "integer", "minimum": 1},
                   "value": {"type": "integer", "minimum": 0}}})]}

# What to do next by where the player stands and what they carry; see curated/journeys.yaml.
JOURNEY = {
    "type": "object", "required": ["kind", "text", "whenIn"], "additionalProperties": False,
    "dependentRequired": {"ids": ["point"]},
    "properties": {**JOURNEY_PART, "whenIn": {"type": "array", "minItems": 1, "items": {
        "type": "object", "required": ["kind", "text", "when"], "additionalProperties": False,
        "dependentRequired": {"ids": ["point"]},
        "properties": {**JOURNEY_PART, "when": {"oneOf": [JOURNEY_TEST, only("all", {
            "type": "array", "minItems": 2, "items": JOURNEY_TEST})]}}}}},
}

SETUP = {"type": "array", "minItems": 1, "items": {
    "type": "object", "required": ["say"], "additionalProperties": False,
    "properties": {
        "say": {"type": "string", "minLength": 1}, "atBank": {"const": True},
        "order": NAMED_ITEMS, "row": NAMED_ITEMS, "within": {"type": "integer", "minimum": 1, "maximum": 8},
        "varbit": {"type": "integer", "minimum": 1}, "value": {"type": "integer", "minimum": 0},
        "pin": {"const": True}, "click": {"type": "integer", "minimum": 1}, "npc": {"type": "object"},
        "dialogue": {"type": "array", "items": {"type": "string", "minLength": 1}},
        "said": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
    },
    "dependentRequired": {"row": ["within"], "varbit": ["value"], "npc": ["said"]},
    "oneOf": [{"required": [kind]} for kind in ("order", "row", "varbit", "pin", "npc")],
}}

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["schemaVersion", "sections", "episodes", "contentHash", "migrations"],
    "properties": {
        "schemaVersion": {"const": 1},
        "sourceRevid": {"type": ["integer", "null"]},
        "sourcePage": {"type": ["string", "null"]},
        "contentHash": {"type": "string", "minLength": 8},
        "generatedAt": {"type": "string"},
        "migrations": {
            "type": "object",
            "additionalProperties": {"type": "string", "pattern": "^[0-9a-f]{10}$"},
        },
        "preamble": {"type": "array", "items": {"type": "string"}},
        "episodes": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["ordinal", "title", "videoIds", "sectionIds"],
                "properties": {
                    "ordinal": {"type": "integer", "minimum": 1},
                    "title": {"type": "string", "minLength": 1},
                    "videoIds": {"type": "array", "items": {"type": "string"}},
                    "sectionIds": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "sections": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["id", "slug", "ordinal", "title", "steps", "imageUrls"],
                "properties": {
                    "id": {"type": "string", "pattern": "^[0-9a-f]{10}$"},
                    "slug": {"type": "string", "minLength": 1},
                    "ordinal": {"type": "integer", "minimum": 0},
                    "title": {"type": "string", "minLength": 1},
                    "bankNumber": {"type": ["integer", "null"]},
                    "bankSuffix": {"type": ["string", "null"]},
                    "episodeOrdinal": {"type": ["integer", "null"]},
                    "continuationOf": {"type": ["string", "null"]},
                    "imageUrls": {
                        "type": "array",
                        "items": {"type": "string", "pattern": "^https://"},
                    },
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["id", "ordinal", "depth", "kind", "text"],
                            "properties": {
                                "id": {"type": "string", "pattern": "^[0-9a-f]{10}$"},
                                "ordinal": {"type": "integer", "minimum": 0},
                                "depth": {"type": "integer", "minimum": 1, "maximum": 4},
                                "kind": {"enum": ["step", "note", "trailing-note"]},
                                "text": {"type": "string", "minLength": 1},
                                "inventoryAction": INVENTORY_ACTION,
                                # Items the step says to drop or sell, ringed while carried.
                                "drops": NAMED_ITEMS,
                                "pickUps": NAMED_ITEMS,
                                "sells": NAMED_ITEMS,
                                # A reward of this step, to be used before it is done.
                                "usesUp": NAMED_ITEMS,
                                "itemGoal": ITEM_GOAL,
                                "bankPlan": BANK_PLAN,
                                "putOn": NAMED_ITEMS,
                                "bring": {"type": "array", "minItems": 1, "items": {
                                    "type": "object", "required": ["name", "ids"], "additionalProperties": False,
                                    "properties": {**NAMED_ITEMS["items"]["properties"], "wear": {"const": True}}}},
                                "minigame": {"type": "string", "minLength": 1},
                                "fairyRing": {"type": "string", "pattern": "^[A-D][I-L][P-S]$"},
                                "journey": JOURNEY,
                                "quiz": {"type": "array", "minItems": 1, "items": {
                                    "type": "object", "required": ["question", "options", "answer"],
                                    "additionalProperties": False, "properties": {
                                        "question": {"type": "string", "minLength": 1},
                                        "answer": {"type": "string", "minLength": 1},
                                        "options": {"type": "array", "minItems": 2,
                                                    "items": {"type": "string", "minLength": 1}}}}},
                                # What to pick in a make menu, besides what finishes the step.
                                "makes": {"type": "array", "minItems": 1, "items": {
                                    "type": "object", "required": ["name", "ids"], "additionalProperties": False,
                                    "properties": {**NAMED_ITEMS["items"]["properties"],
                                                   "level": {"type": "integer", "minimum": 1, "maximum": 99}}}},
                                # Components of the game's menus to ring while they are open.
                                "buttons": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 65536}},
                                "slayerTask": {"const": True},
                                "answers": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
                                "hubPlugin": {"type": "object", "required": ["id", "name"], "additionalProperties": False,
                                              "properties": {"id": {"type": "string", "pattern": "^[a-z0-9-]+$"},
                                                             "name": {"type": "string", "minLength": 1}}},
                                "setup": SETUP,
                                "doneWhen": DONE_WHEN,
                                # Key into the guide's agility courses.
                                "course": {"type": "string", "minLength": 1},
                                # The step it is about, for the box; it ticks itself.
                                "tip": {"enum": ["above", "below", "both", "hidden"]},
                                "questRun": {"type": "string", "pattern": "^[a-z0-9]+$"},
                                "completionManual": {"type": "boolean"},
                                "completion": {
                                    "type": "object",
                                    "properties": {
                                        # Every listed varbit must hold its value: a
                                        # step ending two diary tiers needs both.
                                        "varbits": {"type": "array", "minItems": 1, "items": {
                                            "type": "object", "required": ["varbit", "varbitName", "value"],
                                            "additionalProperties": False,
                                            "properties": {"varbit": {"type": "integer", "minimum": 1},
                                                           "varbitName": {"type": "string", "minLength": 1},
                                                           "value": {"type": "integer", "minimum": 1}}}},
                                        "varplayer": {"type": "integer", "minimum": 1},
                                        "bit": {"type": "integer", "minimum": 0, "maximum": 31},
                                        "skill": {"type": "string", "minLength": 1},
                                        "level": {"type": "integer", "minimum": 1, "maximum": 99},
                                    },
                                    "dependentRequired": {"varplayer": ["bit"], "bit": ["varplayer"],
                                                          "skill": ["level"], "level": ["skill"]},
                                    "anyOf": [{"required": ["varplayer", "bit"]},
                                              {"required": ["varbits"]},
                                              {"required": ["skill", "level"]}],
                                },
                                "collects": {"type": "boolean"},
                                "inventorySlots": {"type": "integer", "minimum": 0},
                                "questFollow": {"type": "boolean"},
                                "questStartOnly": {"type": "boolean"},
                                "questStopValue": {"type": "integer", "minimum": 1},
                                "questStopCondition": {"type": "object"},
                                "questStopUnresolved": {"type": "boolean"},
                                "questFinish": {"type": "array", "minItems": 1, "uniqueItems": True,
                                                "items": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]+$"}},
                                "questFinishManual": {"const": True},
                                "questPart": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]+$"},
                                "questStopItems": {
                                    "type": "array", "minItems": 1,
                                    "items": {
                                        "type": "object", "required": ["name", "count", "ids"],
                                        "properties": {
                                            "name": {"type": "string", "minLength": 1},
                                            "count": {"type": "integer", "minimum": 1},
                                            "ids": {"type": "array", "minItems": 1, "uniqueItems": True,
                                                    "items": {"type": "integer", "minimum": 0}},
                                        },
                                    },
                                },
                                "dialogue": {
                                    "type": "array",
                                    "items": {"type": "array", "items": {"type": "integer"}},
                                },
                                "target": {
                                    "type": "object",
                                    "required": ["name", "confidence"],
                                    "properties": {
                                        "name": {"type": "string", "minLength": 1},
                                        "kind": {"type": ["string", "null"]},
                                        "ids": {"type": "array", "items": {"type": "integer"}},
                                        "points": {
                                            "type": "array",
                                            "items": {
                                                "type": "array",
                                                "minItems": 3,
                                                "maxItems": 3,
                                                "items": {"type": "integer"},
                                            },
                                        },
                                        "confidence": {
                                            "enum": [
                                                "linked", "wiki-exact", "wiki-redirect",
                                                "inferred", "manual",
                                            ]
                                        },
                                    },
                                },
                                "items": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "required": ["name"],
                                        "properties": {
                                            "name": {"type": "string", "minLength": 1},
                                            "ids": {"type": "array", "items": {"type": "integer"}},
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            },
        },
    },
}


# The branch of the plugin repository the screenshots are served from. Loading
# them from a third-party host put every player's IP in front of a server the
# RuneLite developers cannot vouch for, and the install page said so.
IMAGE_PREFIX = ("https://raw.githubusercontent.com/previns/"
                "b0aty-hcim-guide-v3/images/")

def invariants(guide: dict) -> list[str]:
    """Structural truths a schema cannot express."""
    errors: list[str] = []

    step_ids = [st["id"] for s in guide["sections"] for st in s["steps"]]
    if len(step_ids) != len(set(step_ids)):
        duplicates = [i for i, c in Counter(step_ids).items() if c > 1]
        errors.append(f"{len(duplicates)} duplicate step id(s), e.g. {duplicates[:3]}")

    slugs = [s["slug"] for s in guide["sections"]]
    if len(slugs) != len(set(slugs)):
        errors.append("duplicate section slugs")

    section_ids = {s["id"] for s in guide["sections"]}
    for section in guide["sections"]:
        parent = section.get("continuationOf")
        if parent and parent not in section_ids:
            errors.append(f"{section['slug']} continues a section that does not exist")
        if [st["ordinal"] for st in section["steps"]] != list(range(len(section["steps"]))):
            errors.append(f"{section['slug']} has non-dense step ordinals")

    for episode in guide["episodes"]:
        for sid in episode["sectionIds"]:
            if sid not in section_ids:
                errors.append(f"episode {episode['ordinal']} references unknown section {sid}")
                break

    known = set(step_ids)
    dangling = [old for old, new in guide["migrations"].items() if new not in known]
    if dangling:
        errors.append(f"{len(dangling)} migration(s) point at ids that no longer exist")

    return errors


def image_problems(guide: dict) -> list[str]:
    """Every screenshot must be on the allowed host and carry a hash.

    The links come from a wiki page anyone can edit, and the plugin refuses an
    image with no recorded hash -- so a missing one is a silently blank panel
    rather than a loud failure. Catching it here is the difference between a
    build that fails and a release that quietly loses its screenshots.
    """
    hashes = guide.get("imageHashes", {})
    problems = []
    for section in guide.get("sections", []):
        for url in section.get("imageUrls", []) or []:
            if not url.startswith(IMAGE_PREFIX):
                problems.append(f"{section.get('title')}: image on an unexpected host: {url}")
            elif url not in hashes:
                problems.append(f"{section.get('title')}: no recorded hash for {url}")
            elif len(hashes[url]) != 64:
                problems.append(f"{section.get('title')}: malformed hash for {url}")
    return problems


def coverage(guide: dict) -> dict:
    steps = [st for s in guide["sections"] for st in s["steps"]]
    total = len(steps)
    with_target = sum(1 for st in steps if "target" in st)
    with_ids = sum(1 for st in steps if st.get("target", {}).get("ids"))
    with_points = sum(1 for st in steps if st.get("target", {}).get("points"))
    with_dest = sum(1 for st in steps if st.get("destination", {}).get("points"))
    with_quest = sum(
        1 for st in steps if any("constant" in t for t in st.get("tags", []))
    )
    resolved_items = sum(
        1 for st in steps for it in st.get("items", []) if it.get("ids")
    )
    all_items = sum(len(st.get("items", [])) for st in steps)

    return {
        "totalSteps": total,
        "sections": len(guide["sections"]),
        "episodes": len(guide["episodes"]),
        "stepsWithTarget": with_target,
        "stepsWithTargetIds": with_ids,
        "stepsWithTargetPoints": with_points,
        "stepsWithDestination": with_dest,
        "stepsWithQuestTag": with_quest,
        "itemMentions": all_items,
        "itemsResolved": resolved_items,
        "pct": {
            "target": round(100 * with_target / total, 2),
            "targetIds": round(100 * with_ids / total, 2),
            "targetPoints": round(100 * with_points / total, 2),
            "destination": round(100 * with_dest / total, 2),
            "questTag": round(100 * with_quest / total, 2),
            "items": round(100 * resolved_items / all_items, 2) if all_items else 0.0,
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--guide", type=Path, default=REPO / "dist" / "guide.json")
    ap.add_argument("--baseline", type=Path, default=REPO / "data" / "coverage-baseline.json")
    ap.add_argument("--out", type=Path, default=REPO / "dist" / "coverage.json")
    ap.add_argument("--tolerance", type=float, default=2.0, help="max points of regression")
    ap.add_argument("--write-baseline", action="store_true")
    args = ap.parse_args()

    guide = json.loads(args.guide.read_text(encoding="utf-8"))

    failures: list[str] = []
    try:
        jsonschema.validate(guide, SCHEMA)
        print("schema         ok")
    except jsonschema.ValidationError as exc:
        path = "/".join(str(p) for p in exc.absolute_path)
        failures.append(f"schema: {exc.message} at {path or '<root>'}")
        print(f"schema         FAILED at {path or '<root>'}")

    structural = invariants(guide)
    print(f"invariants     {'ok' if not structural else 'FAILED'}")
    failures.extend(structural)

    report = coverage(guide)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    image_issues = image_problems(guide)
    if image_issues:
        print("images        FAILED", file=sys.stderr)
        for issue in image_issues[:20]:
            print(f"  {issue}", file=sys.stderr)
        if len(image_issues) > 20:
            print(f"  ... and {len(image_issues) - 20} more", file=sys.stderr)
        return 1
    total_images = sum(len(s.get("imageUrls", []) or []) for s in guide.get("sections", []))
    print(f"images         ok   ({total_images} screenshots, all hashed)")

    print("\ncoverage:")
    for key, value in report["pct"].items():
        print(f"  {key:<14} {value:6.2f}%")

    if args.write_baseline:
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nbaseline written to {args.baseline}")
    elif args.baseline.exists():
        base = json.loads(args.baseline.read_text(encoding="utf-8"))
        print("\nvs baseline:")
        for key, value in report["pct"].items():
            before = base["pct"].get(key, 0.0)
            delta = value - before
            flag = ""
            if delta < -args.tolerance:
                flag = "  <-- REGRESSION"
                failures.append(
                    f"coverage.{key} fell {abs(delta):.2f} points "
                    f"({before:.2f}% -> {value:.2f}%), tolerance {args.tolerance}"
                )
            print(f"  {key:<14} {before:6.2f}% -> {value:6.2f}%  ({delta:+.2f}){flag}")
    else:
        print("\nno baseline yet; run with --write-baseline to create one")

    if failures:
        print(f"\nFAILED ({len(failures)}):")
        for failure in failures:
            print(f"  {failure}")
        return 1

    print("\nvalidate ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
