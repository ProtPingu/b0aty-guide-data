"""Stage 4: join resolved entities, locations, quest tags and overrides onto steps.

Reads build/annotated.json + build/entities.json + curated/, writes
build/merged.json.

Precedence, lowest to highest:
  1. the annotation grammar        (annotate.py)
  2. wiki-resolved entities        (resolve_wiki.py)
  3. RuneLite location tables      (curated/locations.generated.yaml)
  4. hand-written curated data     (curated/*.yaml)
  5. per-step overrides            (curated/overrides.yaml)

Nothing in this file guesses. Every join is an exact key match; an override that
no longer matches a step is a loud warning, because it means the wiki text moved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

try:
    from .build_diary_tasks import whole_diary
except ImportError:
    from build_diary_tasks import whole_diary

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from pipeline.annotate import strip_links  # noqa: E402
from pipeline.build_locations import normalise  # noqa: E402
from pipeline.build_quest_steps import every, resolve_ids  # noqa: E402
from pipeline.quest_milestones import (  # noqa: E402
    attach_continuations, demote_before_starts, pin_conversations, pin_explicit_milestones)

# How much to trust a target, best first. The plugin uses this to decide what to
# highlight by default.
CONFIDENCE_ORDER = ["linked", "wiki-exact", "wiki-redirect", "inferred"]


def step_keyed(rows: dict) -> dict:
    """Force step-id keys to strings.

    A step id can be all digits, and YAML reads an unquoted one as a number --
    which then matches no step, silently. Quoting in the file is the real fix;
    this makes forgetting it harmless rather than invisible.
    """
    return {str(key): value for key, value in (rows or {}).items()}


def load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_locations(path: Path) -> dict[str, list[dict]]:
    """Read the generated location table into key -> [entries]."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    table: dict[str, list[dict]] = {}
    for row in data.get("locations", []):
        table.setdefault(row["key"], []).append(row)
    return table


def load_atlas(path: Path) -> dict:
    """Quest Helper coordinates, keyed by numeric game ID. Optional."""
    if not path.exists():
        return {"npc": {}, "object": {}, "collections": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def atlas_points(atlas: dict, kind: str, ids: list[int]) -> tuple[list, bool]:
    """Coordinates Quest Helper records for any of these IDs.

    Joined on the number, never on a name: the wiki told us the ID, Quest
    Helper recorded a coordinate against the same ID, and the two agree by
    construction. Several coordinates for one ID is normal -- Quest Helper
    points at whichever instance a quest needed -- so they are all kept and the
    result is marked ambiguous rather than silently picking the first.
    """
    table = atlas.get(kind) or {}
    points: list = []
    ambiguous = False
    for game_id in ids:
        entry = table.get(str(game_id))
        if not entry:
            continue
        ambiguous = ambiguous or entry["ambiguous"]
        for point in entry["points"]:
            if point not in points:
                points.append(point)
    return points, ambiguous or len(points) > 1


# Enough shops that one is near wherever the guide has the player standing,
# few enough that the file does not carry forty answers to one question.
# The step has to BE a purchase. A step that mentions buying something later
# is not a trip to a shop.
RE_A_PURCHASE = re.compile(r"^\s*(?:buy|purchase)\b", re.I)
# Room for every shop that stocks a thing: capped at twelve, the one in the room was often left out.
MAX_SELLERS = 80
MAX_SELLER_POINTS = 40


def load_shop_sellers(path: Path) -> dict:
    """Item id -> the shopkeepers who sell it. Optional."""
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("sellers") or {}


# How few places an item can lie in before pointing at them is guidance rather
# than noise. Measured, not picked: of 240 item mentions in "acquires" steps
# that have spawn data, 196 are commodities in seven or more places -- Coins,
# Bones, Logs, Buckets -- where a marker answers a question nobody asked and
# fills the world map. The 36 that sit in three places or fewer are the ones the
# guide means when it says "when passing", Purple dye among them.
MAX_SPAWN_PLACES = 3
# One place can still be a scatter of tiles. A handful marks the spot; forty
# redraws the same room.
MAX_SPAWN_POINTS = 12
MAX_SPAWN_ITEMS = 3


def choose_sides(doc: dict) -> int:
    """Mark the dialogue option the route takes, where quest-helper says which.

    Quest Helper relabels an option to say where it leads --
    "I'll help you. (side with Hazeel)" -- and `build_quest_steps` keeps that as
    `choices`. The guide writes its decision in its own brackets: "Start Hazeel
    Cult [Side with Hazeel]". Both are real sentences from real sources, so the
    join is an exact one on a narrower alphabet, never a search.

    Only where the route is unambiguous. Two steps on one quest asking for
    opposite sides is not a majority to be taken; it is a contradiction, and the
    options are left unmarked so the player decides, as they do today.

    Nothing is removed. The losing option keeps its note and is simply not one
    of the words the highlighter is looking for.
    """
    wanted: dict[str, set[str]] = {}
    for section in doc.get("sections", ()):
        for step in section.get("steps", ()):
            merged = step.get("merged") or {}
            key = merged.get("questHelper")
            if not key:
                continue
            for tag in merged.get("tags") or ():
                name = tag.get("tag") if isinstance(tag, dict) else tag
                if name:
                    wanted.setdefault(key, set()).add(squash(name))

    marked = 0
    for key, helper in (doc.get("questHelpers") or {}).items():
        tags = wanted.get(key)
        if not tags:
            continue
        for instruction in _every_instruction(helper):
            choices = instruction.get("choices") or ()
            if not choices:
                continue
            notes = {squash(c["note"]) for c in choices}
            hit = notes & tags
            if len(hit) != 1:
                # No side named, or both named. Either way, not a decision.
                continue
            side = next(iter(hit))
            said = list(instruction.get("dialogue") or ())
            for choice in choices:
                if squash(choice["note"]) == side and choice["option"] not in said:
                    said.append(choice["option"])
                    marked += 1
            instruction["dialogue"] = said
    return marked


def _every_instruction(helper: dict):
    """Each instruction in a helper, through every level of nesting."""
    stack = list((helper.get("steps") or {}).values())
    while stack:
        node = stack.pop()
        yield node
        stack.extend(node.get("whenIn") or ())


# How the guide words a journey. "Take the boat to Rimmington", "Charter to
# Catherby", "Take Minecart to Kingstown". The place is what follows, and it is
# capitalised because it is a place.
RE_VEHICLE = re.compile(
    r"\b(?:boat|ship|sail|charter|canoe|minecart|mine cart|carpet"
    r"|glider|balloon|quetzal|spirit tree|fairy ring|mushtree|obelisk)\b",
    re.I)

RE_TRAVELS = re.compile(
    r"\b(?:to|back to)\s+([A-Z][A-Za-z'\- ()0-9]{2,160})")


# An island is not only reachable by boat. "Home Teleport to Lunar Isle"
# and "Teleport to Ape Atoll" arrive without one, and answering them with a
# dock sends the player to the wrong side of the world. Only consulted where
# the step named no vehicle at all: "Take boat to Entrana with teleport
# runes" still means the boat, because it says so.
RE_TELEPORT = re.compile(r"\btele(?:port|s)\b", re.I)


def load_transports(path: Path) -> dict:
    """Skretzo's transport table, or nothing. Optional."""
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


# The word the guide uses -> the transport files that word can mean. Without
# this, "Take boat to Keldagrim" found the Keldagrim *minecart*, because the
# label matched and nothing checked that a minecart is not a boat.
VEHICLE_KINDS = {
    "boat": ("boats", "ships"),
    "ship": ("boats", "ships"),
    "sail": ("boats", "ships"),
    "charter": ("charter_ships",),
    "canoe": ("canoes",),
    "minecart": ("minecarts",),
    "mine cart": ("minecarts",),
    "carpet": ("magic_carpets",),
    "glider": ("gnome_gliders",),
    "balloon": ("hot_air_balloons",),
    "quetzal": ("quetzals",),
    "spirit tree": ("spirit_trees",),
    "fairy ring": ("fairy_rings",),
    "mushtree": ("magic_mushtrees",),
    "obelisk": ("wilderness_obelisks",),
}


def route_endpoints(route: dict) -> list[str]:
    # Ignore a trailing variable check only for matching. Keep the source label
    # intact and preserve ordinary parenthetical qualifiers in place names.
    label = re.sub(r"\s+\([A-Z][A-Z0-9_]*/\d+\s*[<>=!]+\s*\d+:[^()]*\)\s*$",
                   "", route.get("label") or "")
    return [part.strip() for part in label.split(",")]


def travel_for(text: str, transports: dict, entities: dict, aliases: dict | None = None,
               crossings: dict | None = None) -> dict | None:
    """The vehicle a travelling step means, or None.

    Matched on the **name** of the route, never on distance. Skretzo groups its
    rows under headers naming the endpoints -- "Ardougne, Brimhaven,
    Rimmington" -- so a step naming Rimmington finds that route exactly. Trying
    it the other way round, by finding a transport whose destination lands near
    the place's own coordinate, was measured and refused: a town's coordinate is
    its centre and the dock is not, so the radius needed to reach a dock made 22
    of 29 matches ambiguous.

    Ship-group directions use coordinates only after the name match; tied or
    conflicting destinations remain unresolved. Charter headers instead name
    the origin port, whose unique dock identifies the incoming routes.

    A route also has to be the kind of thing the step said to take. The guide
    says boat, minecart or carpet, and those are different files.
    """
    routes = transports.get("routes") or []
    text = strip_links(text or "")
    said = RE_VEHICLE.search(text)
    if said:
        allowed = VEHICLE_KINDS.get(said.group(0).lower())
        if not allowed:
            return None
        # Only the journey after the vehicle matters, not an earlier
        # "Head west to".
        journey = text[said.end():]
    else:
        # "Head to Entrana" names no vehicle, but there is no walking to
        # Entrana. Which places those are is curated, because it is a fact
        # about the map and not about the sentence: decided from the text, or
        # from route-endpoint membership, this would answer "Head to Catherby"
        # with a boat. The kind is settled once the place is known, below.
        if not crossings or RE_TELEPORT.search(text):
            return None
        allowed = None
        journey = text
    found = RE_TRAVELS.search(journey.replace("->", "to "))
    if not found:
        return None
    place = re.split(r"\s+(?:and|to|by|then|for)\b", found.group(1))[0].strip().rstrip(".,")
    place = re.sub(r"\s*\((?:option\s+)?(?:[A-Z]|\d+)\)\s*$", "", place, flags=re.I)
    place = (aliases or {}).get(place, place)
    # Wiki-authored redirects are exact evidence for guide misspellings.
    entity = entities.get(place) or {}
    place = entity.get('wikiPage') or place
    key = squash(place)
    if not key:
        return None

    # A step with no vehicle only travels if this place cannot be walked to.
    if allowed is None:
        kind = (crossings or {}).get(place)
        if not kind:
            return None
        allowed = (kind,)

    # Network transports store boarding objects and arrival tiles separately.
    # Matching only routes silently dropped every Kourend minecart journey.
    # Join the named arrival to its own boarding signature; never mix networks
    # merely because both use the word "minecart" (Keldagrim is unrelated).
    arrivals = [r for r in transports.get('arrivals', [])
                if r.get('kind') in allowed and squash(r.get('label', '')) == key]
    if arrivals and allowed == ('minecarts',):
        answers = {(r['kind'], tuple(r['destination'])) for r in arrivals}
        if len(answers) != 1:
            return None
        kind, destination = next(iter(answers))
        hubs = [r for r in transports.get('hubs', []) if r.get('kind') == kind]
        signatures = {(r['id'], r['action']) for r in hubs
                      if squash(r.get('label', '')) == key}
        if len(signatures) != 1:
            return None
        departures = []
        for hub in hubs:
            if ((hub['id'], hub['action']) in signatures
                    and squash(hub.get('label', '')) != key):
                departure = {k: hub[k] for k in ('origin', 'id', 'action')}
                if departure not in departures:
                    departures.append(departure)
        if not departures:
            return None
        return {'place': place, 'kind': kind, 'departures': departures,
                'destination': list(destination)}

    named = [r for r in routes
             if r.get("kind") in allowed
             and any(squash(part) == key for part in route_endpoints(r))]
    if not named:
        return None

    # Charter headers name the DEPARTURE port, unlike ship route headers.
    # Identify that port's dock, then take incoming edges to it.
    if allowed == ("charter_ships",):
        docks = {tuple(r['origin']) for r in named}
        if len(docks) != 1:
            return None
        going = list(next(iter(docks)))
        named = [r for r in routes if r.get('kind') == 'charter_ships'
                 and r['destination'] == going]
        if not named:
            return None
    else:
        going = None

    points = entity.get("points") or (entities.get(place) or {}).get("points") or []
    if not points and going is None:
        # The route is named but nothing says which end of it is meant. Two
        # answers and no way to choose is not an answer.
        return None

    if going is None:
        answers = set()
        for px, py, pp in points:
            score = lambda r: (r['destination'][2] != pp,
                               abs(r['destination'][0] - px) + abs(r['destination'][1] - py))
            best_score = min(map(score, named))
            answers.update(tuple(r['destination']) for r in named if score(r) == best_score)
        if len(answers) != 1:
            return None
        going = list(next(iter(answers)))

    # Several docks can sail to the same place, and which one the player wants
    # is wherever they are standing. Ship them all and let the plugin outline
    # the nearest, rather than pick one here and be wrong everywhere else.
    departures = []
    for route in named:
        if route["destination"] == going:
            departure = {k: route[k] for k in ('origin', 'id', 'action')}
            if departure not in departures:
                departures.append(departure)

    return {
        "place": place,
        "kind": named[0]["kind"],
        "departures": departures,
        "destination": going,
    }


def load_item_spawns(path: Path) -> dict:
    """Item name -> the places it lies on the ground. Optional.

    Keyed through :func:`squash`, because the guide writes "Purple Dye" and the
    wiki's own spawn table writes "Purple dye". That is still an exact match,
    just of a narrower alphabet -- not a search. Two different items that squash
    alike are ambiguous and so are dropped, not guessed between.
    """
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8")).get("items") or {}
    keyed: dict[str, list] = {}
    clashed = set()
    for name, places in raw.items():
        key = squash(name)
        if key in keyed:
            clashed.add(key)
            continue
        keyed[key] = places
    for key in clashed:
        keyed.pop(key, None)
    return keyed


def load_quest_steps(path: Path) -> tuple[dict, dict, dict]:
    """Quest Helper's per-quest step lists, and the other names they answer to.

    Three spellings of a quest have to meet: the wiki's, Quest Helper's enum,
    and RuneLite's Quest constant. "Desert Treasure I" is DESERT_TREASURE in
    one and DESERT_TREASURE_I in the other; "Romeo & Juliet" is ROMEO__JULIET
    in both and romeoandjuliet in the folder. The alias table is built where
    those names are read, so nothing here has to guess at them.
    """
    if not path.exists():
        return {}, {}, {}
    doc = json.loads(path.read_text(encoding="utf-8"))
    return (doc.get("quests") or {}, doc.get("aliases") or {},
            doc.get("tasks") or {})


def fill_missing_ids(quest_steps: dict, ids: dict) -> int:
    """Numbers for the instructions build_quest_steps could only name.

    It was run against an id list that stopped at object 31,999, so 464 newer
    objects across 49 quests -- the furniture of Daddy's Home among them --
    travelled without one and could only be matched by the tile they stand on.
    An instruction keeps its name when that happens, so the numbers can still
    be put in here. Those that have theirs are left alone: their alternates
    have been used up and could not be read again.
    """
    return sum(resolve_ids({"0": record}, ids)
               for quest in quest_steps.values()
               for record in every(quest.get("steps") or {})
               if record.get("constant") and not record.get("ids"))


def load_quest_objects(path: Path) -> dict:
    """Per-quest scenery from build/quest_objects.json. Optional."""
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("quests") or {}



# "start Vampyre Slayer", "continue Rune Mysteries", "complete Druidic Ritual".
DOING = "(start|continue|complete|finish|begin)"
# Between the verb and the name: "talk to Aris and start Demon Slayer" has none,
# "start the second step of X Marks the Spot" has a few words.
RE_DOING_A_QUEST = DOING + r"\b[^.;]{0,24}?"
# The same, for comparing with punctuation and spaces removed. No word boundary
# is possible once the spaces are gone.
RE_DOING_A_QUEST_SQUASHED = DOING + r".{0,24}?"


# The step's action is getting a thing or putting it away. Acquisition only --
# not "cook", "mine" or "smith", which are sometimes literally the quest step.
RE_FETCHING = re.compile(
    r"^\s*(?:take|collect|buy|purchase|withdraw|bank|deposit|loot|grab|keep"
    r"|fill|pick(?!pocket))\b", re.I)


# The same verbs anywhere in the sentence, and the words that say the step is
# the quest rather than a trip that happens to gather something for one.
RE_FETCHING_ANYWHERE = re.compile(
    r"(?:\b(?:collect|withdraw|loot|grab|keep\s+the)\b|^\s*(?:When|During)\b[^,]*,\s*take\b)", re.I)
RE_DOING = re.compile(r"\b(start|continue|complete|finish)\b", re.I)


# A step that is telling the player something rather than asking them to do
# something. The guide is full of them and they are indistinguishable, from the
# outside, from a step whose extraction failed:
#
#   MAX HITS: Ahrim 20, Dharok 29 (57 on 1 hp), Guthan 24, Karil 20
#   Turn NPC 'Attack' Options to 'Always Right-click'
#   You can get multiple Garlic by spamclicking the cupboard [Fishing Contest]
#
# Labelling them is what makes the silence of the rest mean something. It also
# stops the last of those driving a quest: a line about garlic is not the player
# doing Fishing Contest, and the bracket is only saying what the garlic is for.
#
# Deliberately narrow. Only labels the guide writes itself, lines shouted in
# capitals, whole lines in brackets, and the second person -- the guide addresses
# the player directly when it is advising and imperatively when it is
# instructing, which is the one signal that separates the two reliably.
RE_ADVICE_LABEL = (r"(?:note|optional|important|tip|warning|recommended|mandatory"
                   r"|strategy|reminder)\b\s*:?")
RE_ADVICE_SECOND_PERSON = (
    r"you (?:can|will|should|want|need|may|might|are|have)|if you|make sure|feel free"
    r"|remember|i would|i personally|here i|keep in mind|do not|don't"
    r"|it is (?:recommended|worth|best)|this is|these are|max hits?\b|at this point you")
RE_ADVICE = re.compile(
    r"^\s*(?:\^|\[|\()?\s*(?:" + RE_ADVICE_LABEL + r"|" + RE_ADVICE_SECOND_PERSON + r")",
    re.I)
# Shouted, and long enough that it is not just a name.
RE_ADVICE_SHOUTED = re.compile(r"^[^a-z]{15,}")
# A whole line in brackets is an aside.
RE_ADVICE_ASIDE = re.compile(r"^\s*[\[(].*[\])]\s*$")


def is_advice(text: str) -> bool:
    """Whether the step is telling the player something, not asking for an action."""
    return bool(RE_ADVICE.match(text) or RE_ADVICE_SHOUTED.match(text)
                or RE_ADVICE_ASIDE.match(text))

def is_preparation(text: str, quests: int) -> bool:
    """Whether a quest is named as the reason for the step, not as its subject.

    This is the guide's own habit and it is everywhere early on: "Take 1 extra
    Rotten Apple [Mournings End Pt 1]" is collecting an apple a hundred banks
    before that quest, and the bracket says what it is *for*. Reading it as
    "you are doing Mourning's End" put that quest's first instruction on screen
    and offered to tick the step when its progress moved.

    Two things say it plainly. The step's action is fetching something rather
    than talking to anyone or going anywhere; or it names several quests at
    once, and nobody is doing three quests at the same time -- "Buy 2x Bronze
    Med Helm [Black Knights Fortress, Mournings End Pt II, Kings Ransom]".
    """
    # Training goals and gathering drops for a future quest are not the quest.
    # Inspect the imperative clause, not a later aside mentioning completion.
    action = re.split(r"[.!;]|\(", text, maxsplit=1)[0]
    if re.search(r"\b(?:xp|experience)\b", action, re.I):
        return True
    if (re.match(r"\s*(?:train|camp)\b", action, re.I)
            or (re.match(r"\s*kill\b", action, re.I)
                and re.search(r"\buntil\s+\d+\s*x\b", action, re.I))):
        return True
    if quests > 1 or RE_FETCHING.match(text):
        return True
    # "Go upstairs again and Collect 4x logs on the top floor [Tree Gnome
    # Village]" fetches too; the verb is just not the first word. Only where the
    # step does not also say it is doing the quest -- "Kill Elvarg and take the
    # head to complete Dragon Slayer" is the quest, whatever else it collects.
    return bool(RE_FETCHING_ANYWHERE.search(text)) and not RE_DOING.search(text)


def attach_quest_side_tasks(doc: dict) -> int:
    """Explicit 'During the quest' reminders accompany the preceding quest.

    Event-specific 'when/after' wording needs a source-verified stage override;
    merely finding that wording does not prove when the event occurs.
    """
    count = 0
    for section in doc['sections']:
        anchor = None
        for step in section['steps']:
            merged = step['merged']
            text = strip_links(step['raw'])
            if anchor and re.match(r'^\s*During the quest\s*,', text, re.I):
                merged['questSideTaskOf'] = anchor['id']
                count += 1
            elif merged.get('questStep') and re.match(r'^\s*(?:Start|Continue|Complete)\b', text, re.I):
                anchor = step
    return count


def is_doing_the_quest(text: str, quest: str) -> bool:
    """Whether the step says it is starting, continuing or finishing that quest.

    A quest named in prose is not enough on its own to tick anything: the guide
    mentions quests constantly, in passing -- "keep 3 Bronze Bars for Tourist
    Trap", "collect the Demon Slayer key". Those must never complete themselves
    because the quest happened to move while the player was reading them.

    Requiring the verb to sit just before the name separates the two, and it is
    the sentence the guide actually writes when it means "do this now".

    Two spellings of the name are tried, and a leading "The" dropped: the guide
    writes "Gertrudes Cat" for "Gertrude's Cat" and "Knights Sword" for "The
    Knight's Sword". Both are still exact comparisons against the closed list of
    quest names, in a narrower alphabet.
    """
    names = [quest]
    without_the = re.sub(r"^the\s+", "", quest, flags=re.I)
    if without_the != quest:
        names.append(without_the)

    for name in names:
        if re.search(RE_DOING_A_QUEST + re.escape(name), text, re.I):
            return True
        if re.search(RE_DOING_A_QUEST_SQUASHED + re.escape(squash(name)),
                     squash(text), re.I):
            return True
    return False


def quest_directory(name: str) -> str:
    """"Rune Mysteries" -> "runemysteries". A fixed rewrite, not a search."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


# Past this the "nearest staircase in the quest" is not part of the same
# building and picking it would be a guess dressed up as data.
APPROACH_MAX_TILES = 30


def approach_for(quest_objects: dict, quest_name: str, point: list) -> dict | None:
    """The way up to a target on an upper floor, from the quest's own scenery.

    Scoped to the quest the guide already tags, which is what makes this safe:
    within one quest the candidates number a handful and the nearest one on
    another plane is the right one. Across the whole game it would not be --
    Lumbridge castle alone has several staircases within a few tiles, which is
    exactly what the plugin's runtime "nearest climbable object" gets wrong.
    """
    entries = quest_objects.get(quest_directory(quest_name)) or []
    x, y, plane = point[0], point[1], point[2]

    best = None
    best_distance = APPROACH_MAX_TILES + 1
    for entry in entries:
        ex, ey, eplane = entry["point"]
        if eplane == plane:
            continue
        distance = max(abs(ex - x), abs(ey - y))
        if distance < best_distance:
            best_distance = distance
            best = entry
    if best is None:
        return None
    return {
        "ids": [best["id"]],
        "point": best["point"],
        "constant": best["constant"],
        "source": "quest-helper/" + quest_directory(quest_name),
    }



# "Collect 3x Logs next to the stairs" names an item and then says where it is.
# The whole phrase is what the extraction hands over, and no such item exists,
# so twenty-five steps rang nothing -- the beer in the Longhall, the bucket by
# the bank chest, the doogle leaf south of Gertrude.
#
# Cutting here is safe only because the shorter name still has to resolve
# through the item index. "Food for Elvarg" becomes "Food" because Food is an
# item; "Healers" stays unresolved because nothing shortens to anything real.
RE_WHERE_IT_IS = re.compile(
    r"\s+\b(inside|in|on|at|from|north|south|east|west|next|by|near|under|"
    r"behind|outside|off|before|after|while|for|with|to|and|if|when|upstairs|"
    r"downstairs|beside|across)\b.*$", re.I)


def without_where_it_is(name: str) -> str:
    """"Beer inside the Longhall" -> "Beer". Unchanged when there is no tail."""
    return RE_WHERE_IT_IS.sub("", name).strip(" ,.&")

def resolve_item_name(name, entities: dict, item_collections: dict,
                     collection_ids: dict) -> tuple[list[int], str | None]:
    """Item ids for a name, by the same rules the withdraw lists use.

    Also tries the part after a colon: the guide prefixes teleport methods with
    where you are going ("Hosidius: Ardy Cloak 1"), and the item is the tail.
    """
    for candidate in (name, name.split(": ")[-1].strip()):
        entity = entities.get(candidate)
        if entity and entity["kind"] == "item" and entity["ids"]:
            return entity["ids"], None
        collection = item_collections.get(candidate)
        if collection is not None:
            ids = collection_members(collection, collection_ids, entities)
            if ids:
                label = collection if isinstance(collection, str) else ", ".join(collection)
                return ids, label
    return [], None


# net.runelite.api.Skill, which is what the plugin looks these up by.
SKILL_NAMES = ['ATTACK', 'DEFENCE', 'STRENGTH', 'HITPOINTS', 'RANGED', 'PRAYER', 'MAGIC', 'COOKING', 'WOODCUTTING', 'FLETCHING', 'FISHING', 'FIREMAKING', 'CRAFTING', 'SMITHING', 'MINING', 'HERBLORE', 'AGILITY', 'THIEVING', 'SLAYER', 'FARMING', 'RUNECRAFT', 'HUNTER', 'CONSTRUCTION']


# The step has to BE a teleport instruction, not merely end up somewhere.
# "Return to Ardougne & complete Plague City" is about the quest.
RE_CASTS = re.compile(r"^\s*teleport\s+to\s+", re.I)
# ...and must not name a different method. "Home teleport to Lumbridge" is a
# different spell entirely, and "Teleport to Falador with Teletab" is an item.
RE_OTHER_METHOD = re.compile(
    r"\b(tab|tablet|teletab|necklace|cloak|ring|scroll|portal|glory)\b",
    re.I)


# Anchored: "Home teleport to Lumbridge" is casting it, but the Salve
# Graveyard step lists it among several routes it is not telling you to
# take. Matching it anywhere put a ring on the wrong spell there.
# "Buy X from <Name>" / "Collect X from <Name>": the seller is who you go to.
RE_BOUGHT_FROM = re.compile(r"\b(?:buy|buys|collect|withdraw|purchase)\b[^.\[\]()]{0,60}?\bfrom\s+(?-i:([A-Z][\w'-]*(?:\s+[A-Z][\w'-]*)*))", re.I)

# Prose rather than an instruction.
RE_ASIDE = re.compile(r"^\s*(optional|as mentioned|if you)\b", re.I)


# Steps that mean "end up holding these".
# "Empty Bucket", "Empty Pot": the guide means the ordinary item.
RE_EMPTY_PREFIX = re.compile(r"^empty\s+", re.I)


RE_ACQUIRES = re.compile(r"^\s*(?:buy|buys|collect|take|loot|grab|pick\s+up|purchase|withdraw|get)\b", re.I)


# A step that opens by going somewhere.
# A step that opens by naming a direction rather than a thing.
RE_BARE_DIRECTION = re.compile(r"^\s*(?:head|go|walk|run|make your way)\b", re.I)


# A step that says to put something on and leave it on.
# The point the guide stops assuming anything about what is carried.
RE_DEPOSITS_ALL = re.compile(
    r"deposit\s+all|bank\s+all|empty\s+(?:your\s+)?inventory", re.I)


RE_WEARS = re.compile(r"\b(?:wield|equip|wear)\b", re.I)


RE_TRAVEL = re.compile(r"^\s*(?:head|travel|go|return|walk|run|make your way|take the)\b", re.I)

# Anything after that which is a second thing to do.
RE_SECOND_INSTRUCTION = re.compile(r"&|,|\band\b|\bthen\b|\btalk\b|\bkill\b|\bbuy\b|\bcollect\b|\btake\b|\buse\b|\bpickpocket\b|\bsearch\b|\benter\b|\bclimb\b|\bstart\b|\bcomplete\b|\bmine\b|\bcut\b|\bfish\b", re.I)


def acquisition_blocker(raw: str, merged: dict) -> str | None:
    """Possession proves a simple pickup, not an extra operation or unknown total."""
    text = strip_links(raw)
    if merged.get("questStep") or merged.get("advice"):
        return "quest/advice has its own completion rule"
    if re.search(r"\b(?:inventory|inventories|all|noted|until|if|unless|total|hop|hopping|some|roughly|approximately)\b", text, re.I):
        # An inventory-slot note describes capacity, not an unknown amount.
        without_slots = re.sub(r"\(\d+\s+inventory\s+(?:slots?|spots?|spaces?)\)", "", text, flags=re.I)
        if re.search(r"\b(?:inventory|inventories|all|noted|until|if|unless|total|hop|hopping|some|roughly|approximately)\b", without_slots, re.I):
            return "conditional, repeated, noted, or unspecified quantity"
    if re.search(r"\b(?:drop|yoinking|hand in)\b", text, re.I):
        return "additional interaction beyond acquisition"
    # Item lists may have conjunctions; these verbs mean work beyond possession.
    prose = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", "", text)
    if re.search(r"(?:^|[.&;]|\b(?:and|then|to)\s+)\s*(?:make|cook|equip|wear|wield|deposit|bank|give|use|read|eat|drink|fill|refill|sell|bury|plant|light)\b", prose, re.I):
        return "additional interaction after or before acquisition"
    if re.search(r"\b(?:collect|take|buy|purchase|pick up|loot|get)\b", prose, re.I) and len(re.findall(r"\b(?:collect|take|buy|purchase|pick up|loot|get)\b", prose, re.I)) > 1:
        return "multiple acquisition clauses"
    ids = set()
    for item in merged.get("items", []):
        members = set(item.get("ids", []))
        if ids & members:
            return "overlapping item requirements"
        ids.update(members)
    return None


def arrival_point(raw: str, merged: dict) -> list[int] | None:
    """Pure travel only, using the fully resolved arrival rather than a boarding NPC."""
    if any(merged.get(key) for key in ("questStep", "completion", "advice")):
        return None
    cleaned = strip_links(raw).strip()
    travel = RE_TRAVEL.match(cleaned)
    teleport = re.fullmatch(r"(?:home\s*)?teleport\s+to\s+(.+?)[.!]?", cleaned, re.I)
    place = merged.get("destination")
    if teleport:
        # Exact resolved destination only. Extra actions, conditions and diary tags
        # cannot match its name and therefore cannot turn into an arrival tick.
        if not place or normalise(teleport[1]) != normalise(place.get("name", "")):
            return None
    elif not travel or RE_SECOND_INSTRUCTION.search(cleaned[travel.end():]):
        return None
    if re.search(r"\b(?:continue|until|after|before|if|unless)\b|;", cleaned, re.I):
        return None
    journey = merged.get("travel") or {}
    if journey.get("destination"):
        point = journey["destination"]
    elif place is not None:
        points = place.get("points") or []
        unique = {tuple(p) for p in points}
        if place.get("ambiguous") or len(unique) != 1:
            return None
        point = points[0]
    else:
        target = merged.get("target") or {}
        points = target.get("points") or []
        if (target.get("confidence") not in ("linked", "wiki-exact", "wiki-redirect", "manual")
                or target.get("kind") not in ("place", "object") or len(points) != 1):
            return None
        point = points[0]
    return list(point) if len(point) == 3 and all(type(v) is int for v in point) else None


# A step whose verb takes the quest itself as its object.
RE_NAMES_THE_QUEST = re.compile(r"^[^A-Za-z]*(?:complete|finish|continue|start)[^A-Za-z]", re.I)

RE_HOME_TELEPORT = re.compile(r"^\s*home\s*teleport\b", re.I)


def casts_a_spell(raw: str) -> bool:
    """Whether this step means casting the spellbook teleport for its destination."""
    return bool(RE_CASTS.match(raw)) and not RE_OTHER_METHOD.search(raw)


def check_spells(spells: dict, widgets: dict) -> list[str]:
    """Every spell must be a real MagicSpellbook constant.

    A typo would silently highlight nothing, which is indistinguishable from a
    step that never had a spell.
    """
    return [f"{place!r} -> {constant}: no such spell widget"
            for place, constant in sorted(spells.items()) if constant not in widgets]


def check_diary_aliases(aliases: dict, doc: dict) -> list[str]:
    """Every alias must correct a tag the guide really writes, into a real diary.

    A stale left-hand side means the wiki was fixed and the row is now dead
    weight; a bad right-hand side would put a diary name in front of players
    that does not exist.
    """
    regions = ["Ardougne", "Desert", "Falador", "Fremennik", "Kandarin", "Karamja",
               "Kourend", "Lumbridge", "Draynor", "Morytania", "Varrock",
               "Western Provinces", "Wilderness"]
    tiers = ["Easy", "Medium", "Hard", "Elite"]
    real = {f"{r} {t} Diary" for r in regions for t in tiers}
    real.add("Lumbridge & Draynor Easy Diary")

    written = set()
    for section in doc["sections"]:
        for step in section["steps"]:
            for tag in (step.get("annotation") or {}).get("tags", []):
                written.add(tag)

    problems = []
    for wrong, right in sorted(aliases.items()):
        if wrong not in written:
            problems.append(f"{wrong!r}: no step writes this any more")
        if right not in real:
            problems.append(f"{wrong!r} -> {right!r}: not a real diary")
    return problems


def check_skills(targets: dict, step_ids: set[str]) -> list[str]:
    """Every skill target must name a real skill, a sane level, and a live step.

    A stale step id is the dangerous one: the row would auto-tick whatever
    inherited that id when the wiki text moved.
    """
    problems = []
    for step_id, row in sorted(targets.items()):
        skill = (row or {}).get("skill")
        level = (row or {}).get("level")
        if skill not in SKILL_NAMES:
            problems.append(f"{step_id}: unknown skill {skill!r}")
        if not isinstance(level, int) or not 1 <= level <= 99:
            problems.append(f"{step_id}: level {level!r} out of range")
        if step_ids and step_id not in step_ids:
            problems.append(f"{step_id}: no such step -- the wiki text moved")
    return problems


def check_places(aliases: dict, locations: dict, entities: dict) -> list[str]:
    """Every place alias must point at a name that actually resolves.

    This file holds names, never coordinates, so the check is the whole
    guarantee: a target that stops resolving must fail the build rather than
    quietly leaving the alias pointing at nothing.
    """
    problems = []
    for spelling, target in sorted(aliases.items()):
        entity = entities.get(target)
        resolves = bool(locations.get(normalise(target))) or (
            entity is not None and entity.get("kind") in ("place", "object")
            and entity.get("points"))
        if not resolves:
            problems.append(f"{spelling!r} -> {target!r}: does not resolve to a place")
    return problems


def check_crossings(crossings: dict, transports: dict, entities: dict,
                    aliases: dict | None = None) -> list[str]:
    """Every crossing must name a real route, and must actually resolve.

    Declaring the wrong kind is the failure this exists to catch, and it is
    silent: "Fossil Island" is a label under boats as well as ships, but the
    boats rows are the rowboats already on the island. Picking boats resolved
    cleanly, produced a departure the player could only reach by first being
    where they were trying to go, and nothing complained.

    So the check is end to end -- resolve the sentence the guide would write
    and insist on a boarding point -- plus a warning wherever a second kind
    also claims the place, because that is where the wrong answer comes from
    and a human should have looked.
    """
    problems = []
    routes = transports.get("routes") or []
    for place, kind in sorted(crossings.items()):
        offered = set()
        for route in routes:
            if place in route_endpoints(route):
                offered.add(route.get("kind"))
        if not offered:
            problems.append(f"{place!r}: not an endpoint of any route -- check the spelling")
            continue
        if kind not in offered:
            problems.append(f"{place!r}: no {kind} route, only {sorted(offered)}")
            continue
        # Direction comes from the place's own coordinate, so a place the guide
        # does not yet mention has none and cannot resolve. That is dormant,
        # not wrong: it starts working the day a step names it. Say so out
        # loud, because dormant also means nobody has checked it against a map.
        resolved = entities.get((aliases or {}).get(place, place)) or entities.get(place) or {}
        going = travel_for(f"Head to {place}", transports, entities, aliases, crossings)
        if not going and not resolved.get("points"):
            problems.append(f"NOTE {place!r}: dormant -- no step names it yet, so "
                            f"the {kind} route is unverified against the map")
        elif not going:
            problems.append(f"{place!r}: names a {kind} route but does not resolve")
        elif not going.get("departures"):
            problems.append(f"{place!r}: resolves with no boarding point")
        elif len(offered) > 1:
            others = sorted(offered - {kind})
            problems.append(f"NOTE {place!r}: {others} also claims this place; "
                            f"{kind} boards at {going['departures'][0]['origin']}")
    return problems


def check_entity_aliases(aliases: dict, entities: dict) -> list[str]:
    """Every alias must name entities the wiki actually resolved.

    A phrase pointing at a page that does not exist would resolve to an empty
    target -- no error, just a step that never highlights. Same silent
    under-reporting as the resolver bugs.
    """
    problems = []
    for phrase, names in sorted(aliases.items()):
        if not names:
            problems.append(f"{phrase!r}: no entities listed")
        for name in names or []:
            entity = entities.get(name)
            if entity is None:
                problems.append(f"{phrase!r} -> {name!r}: not resolved by the wiki")
            elif not entity.get("ids"):
                problems.append(f"{phrase!r} -> {name!r}: resolved but carries no ids")
    return problems


def check_diary(tasks: dict, varplayers: dict[str, int], step_ids: set[str]) -> list[str]:
    """Every diary row must name a real VarPlayer and a step that still exists.

    A stale step id means the wiki text moved: the row must be re-decided
    against the new wording, not carried over. Silently keeping it would
    auto-tick whatever step inherited that id.
    """
    problems = []
    for step_id, row in sorted(tasks.items()):
        if row.get("varplayer") not in varplayers:
            problems.append(f"{step_id}: unknown VarPlayer {row.get('varplayer')!r}")
        if not isinstance(row.get("bit"), int) or not 0 <= row["bit"] <= 31:
            problems.append(f"{step_id}: bit {row.get('bit')!r} out of range")
        if step_ids and step_id not in step_ids:
            problems.append(f"{step_id}: no such step -- the wiki text moved")
    return problems


def collection_members(value, available: dict[str, list], entities: dict) -> list[int] | None:
    """Resolve one curated mapping to item ids, or None if anything is unknown.

    A value is either a single Quest Helper collection, or a list of them. A
    list entry may also name a wiki entity, because some categories span both:
    "Teleport Runes" is the four elemental rune collections plus the law rune,
    and Quest Helper has no collection for law runes.
    """
    names = [value] if isinstance(value, str) else list(value or [])
    if not names:
        return None
    ids: list[int] = []
    for name in names:
        if name in available:
            source = available[name]
        elif entities.get(name, {}).get("ids"):
            source = entities[name]["ids"]
        else:
            return None
        for item in source:
            if item not in ids:
                ids.append(item)
    return ids


def check_collections(mapping: dict, available: dict[str, list],
                      entities: dict) -> list[str]:
    """Every mapped name must be a real collection or a resolved wiki entity.

    A typo here would silently drop a category the guide uses dozens of times,
    which is the same class of failure as the resolver bugs: no error, just
    quietly less data. The build fails instead.
    """
    problems = []
    for word, value in sorted(mapping.items()):
        if collection_members(value, available, entities) is None:
            names = [value] if isinstance(value, str) else list(value or [])
            unknown = [n for n in names
                       if n not in available and not entities.get(n, {}).get("ids")]
            problems.append(
                f"{word!r} -> {unknown or 'nothing listed'}: no such collection or entity")
    return problems


def load_quest_names(path: Path) -> dict[str, tuple[str, str]]:
    """Quest display name (normalised) -> (display name, enum constant)."""
    text = path.read_text(encoding="utf-8")
    out: dict[str, tuple[str, str]] = {}
    for constant, name in re.findall(
        r"^\s*([A-Z][A-Z0-9_]*)\s*\(\s*\d+\s*,\s*\"([^\"]+)\"", text, re.M
    ):
        out[normalise(name)] = (name, constant)
    return out


def check_aliases(aliases: dict[str, str], quests: dict[str, tuple[str, str]]) -> list[str]:
    """An alias must point at a real enum entry. No near-misses."""
    return [
        f"{key!r} -> {value!r} is not a Quest enum entry"
        for key, value in aliases.items()
        if normalise(value) not in quests
    ]


def squash(text: str) -> str:
    """Lowercase, with everything that is not a letter or digit removed.

    For comparing a quest name the guide spelled without its apostrophe against
    the real one. Still an exact comparison, just of a narrower alphabet.
    """
    return re.sub(r"[^a-z0-9]", "", text.lower())


RE_ENDS_A_QUEST = re.compile(r"\b(complete|finish)\b", re.I)
# A step whose whole instruction is to begin something.
RE_STARTS_A_QUEST = re.compile(r"^\s*start\b", re.I)



def carry_quest_into_substeps(doc: dict) -> int:
    """A sub-step of a quest step is done while inside that quest.

    The guide nests the errands you do on the way:

        Start Biohazard until you get the samples
          - Take 1 extra Rotten Apple [Mournings End Pt 1]
          - Take 5 extra Pigeon Cages [One Small Favour]

    The player picking up the apple is still running Biohazard, and the plugin
    went quiet as soon as they stepped onto it -- the apple's own bracket names
    a quest a hundred banks away, and that one is only the reason for the pickup.

    So the parent's quest travels down as `questContext`: what to *show* while
    the sub-step is current. Not `questStep`, which governs ticking -- the apple
    is picked up by hand and the quest moving on says nothing about it.
    """
    carried = 0
    for section in doc["sections"]:
        ancestors: dict[int, dict] = {}
        for step in section["steps"]:
            merged = step.get("merged", {})
            depth = step.get("depth", 1)
            for deeper in [d for d in ancestors if d >= depth]:
                ancestors.pop(deeper)
            ancestors[depth] = merged

            # Advice guides nowhere, so pointing a quest at it only means the
            # overlay starts talking over a line that was telling the player
            # something. "You can't die in the fights!" is not a step of Death
            # on the Isle.
            if depth <= 1 or merged.get("questStep") or merged.get("advice"):
                continue
            for above in sorted(ancestors, reverse=True):
                if above >= depth:
                    continue
                parent = ancestors[above]
                if parent.get("questStep") and parent.get("questHelper"):
                    merged["questContext"] = parent["questHelper"]
                    carried += 1
                break
    return carried



# A verb that comes away with something. Travel is excluded by name: "Take the
# boat to Brimhaven" is a journey, and every vehicle the guide uses is spelled
# out rather than guessed at.
RE_FETCHED_FOR_LATER = re.compile(
    r"\b(?:take(?!\s+(?:the\s+)?(?:boat|ship|canoe|carpet|cart"
    r"|minecart|glider|charter|barge|ferry|raft|gnome))"
    r"|buy|purchase|mine|chop|fletch|catch)\b", re.I)

# What a step says when it is the quest itself rather than an errand for one.
RE_WORKING_A_QUEST = re.compile(
    r"\b(?:start|continue|complete|finish|talk\s+to)\b", re.I)


def demote_supplies(doc: dict, curated: Path) -> int:
    """The shopping and making the two rules around this one cannot tell from the quest."""
    rows = load_yaml(curated / "quest_supplies.yaml")["steps"]
    steps = {step["id"]: step for section in doc["sections"] for step in section["steps"]}
    for step_id in rows:
        if step_id not in steps:
            raise SystemExit(f"quest_supplies.yaml: no step {step_id}")
        steps[step_id]["merged"]["questStep"] = False
    return len(rows)


def demote_fetches_to_preparation(doc: dict) -> int:
    """A bracket on a fetch says what the item is for, not what you are doing.

    A tag alone used to be taken as proof: "Head North and take Jug of Water
    [Monk's Friend]" was read as doing Monk's Friend, so the plugin answered a
    step about a jug with "talk to Brother Omad in the monastery south of West
    Ardougne" -- a quest the player would not reach for another sixty banks.
    It is the same category error that had a Rotten Apple taken during Biohazard
    starting Mourning's End Part 1, and it is the guide's single most common
    shape: collect the thing now, use it much later.

    Verb alone cannot separate them. "Catch 8 rats [Ratcatchers]" is the quest;
    "Kill a cow and take the cowhide [Mournings End Pt 1]" is a cowhide. What
    separates them is the bank: a quest being worked in this bank is named by a
    step that starts, continues, completes it or talks to someone for it. A
    fetch tagged with a quest the bank is not working is a fetch for later.

    Twenty-one steps move. Two of the twenty-one are arguably wrong, and they
    are wrong in the cheap direction: a step demoted to preparation still shows
    its own target and items, where a step wrongly left as the quest hands the
    player an instruction from somewhere across the world.
    """
    demoted = 0
    for section in doc["sections"]:
        worked = {
            step["merged"]["questHelper"] for step in section["steps"]
            if step.get("merged", {}).get("questStep")
            and step["merged"].get("questHelper")
            and RE_WORKING_A_QUEST.search(step["raw"])
        }
        for step in section["steps"]:
            merged = step.get("merged", {})
            quest = merged.get("questHelper")
            if not merged.get("questStep") or not quest or quest in worked:
                continue
            if RE_WORKING_A_QUEST.search(step["raw"]):
                continue
            if not RE_FETCHED_FOR_LATER.search(step["raw"]):
                continue
            merged["questStep"] = False
            demoted += 1
    return demoted


def carry_quest_across_its_span(doc: dict) -> int:
    """Everything between starting a quest and finishing it is inside it.

    The guide does a quest in named pieces, and puts the errands you do along
    the way between them as plain siblings rather than as nested sub-steps::

        Start Tourist Trap
        You need to safespot the Mercenary Captain on his soldiers. [...]
        Take his bones [Demon Slayer]
        Complete Tourist Trap

    Only the first and last of those carried the quest, so for the seven
    minutes the player spent on the middle two the plugin had nothing to say --
    while Quest Helper, open beside it, guided the same stretch without a gap.
    That is the whole of what a session log showed for The Tourist Trap.

    The middle steps are inside the quest by position: the player is running it
    at the time. So the quest travels across the span as ``questContext`` --
    what to *show* -- and never as ``questStep``, which governs ticking. The
    bones are picked up by hand and the quest moving on says nothing about it.

    This is also what settles the bracket on the bones. ``[Demon Slayer]`` says
    what they are *for*, a hundred banks later; where the player actually is, is
    Tourist Trap. Position beats the bracket, which is the same rule that
    stopped a Rotten Apple taken during Biohazard from starting Mourning's End.

    Narrow on purpose: the span has to open with a step that *starts* the quest
    and close on the next step naming it. "Complete 3rd Step of X Marks the
    Spot" does not open one -- that quest is done in numbered pieces with a trip
    to Draynor between them, and treating the gaps as inside it put five errands
    and an agility lap under a quest the player had walked away from. Eleven
    spans match, and every step inside them says as much itself: "During the
    quest, safespot the Headless Beast", "Collect 2x Purple Dye when passing".

    Advice is left out. It has nothing to guide to, and an audit rule says so.
    """
    carried = 0
    for section in doc["sections"]:
        steps = section["steps"]
        doing = [(index, step["merged"]["questHelper"])
                 for index, step in enumerate(steps)
                 if step.get("merged", {}).get("questStep")
                 and step["merged"].get("questHelper")]

        for (opens, quest), (closes, next_quest) in zip(doing, doing[1:]):
            if quest != next_quest or not RE_STARTS_A_QUEST.match(steps[opens]["raw"]):
                continue
            for index in range(opens + 1, closes):
                merged = steps[index].get("merged", {})
                # A step doing a quest of its own is not inside this one, a
                # sub-step already carries its parent's, and advice guides
                # nowhere by definition.
                if (merged.get("questStep") or merged.get("questContext")
                        or merged.get("advice")):
                    continue
                merged["questContext"] = quest
                carried += 1
    return carried


def pin_quest_boundaries(doc: dict, quest_steps: dict, aliases: dict) -> dict:
    """Say how far into a quest each guide step is meant to take the player.

    The route does a quest a piece at a time, and until now a step that touched
    one was ticked the moment the quest moved at all. "Head North East &
    continue Gertrude's Cat" is four of Quest Helper's steps -- climb the
    ladder, the milk, the sardine, the kitten -- so ticking on the first of them
    dropped the player onto the next guide step with three still to do.

    What a step is worth is the distance to the *next* one. So each step is
    placed on the quest's timeline by the ids it names -- "Talk to Shilop"
    names npc 3501 and quest-helper names 3501 at progress 1, an exact match
    against its own table -- and then a step is finished when the quest reaches
    where the following step begins.

    Two things are derivable and one is not:

    * `questDoneAt`, when the next step could be placed.
    * `questCompletes`, for the last step of a quest in the guide -- it is done
      when the quest is past everything Quest Helper describes.
    * nothing, for a step whose successor names nothing placeable. Those keep
      the old behaviour of ticking when the quest moves, which is right for the
      many steps that are one instruction long and is no worse than before for
      the rest.

    Placement only ever moves forward: the same npc appears at several progress
    values -- Gertrude at 0 and again at 5 -- and a step is where the quest
    has not been yet.
    """
    ordered: dict[str, list[dict]] = {}
    for section in doc["sections"]:
        for step in section["steps"]:
            merged = step.get("merged", {})
            # Only the steps that are the quest. A step collecting something for
            # it much later sits between two real ones and would take a slice of
            # the timeline it has nothing to do with.
            if merged.get("questHelper") and merged.get("questStep"):
                ordered.setdefault(merged["questHelper"], []).append(step)

    stats = {"questDoneAt": 0, "questCompletes": 0, "no boundary": 0,
             "questDoneAtPanel": 0}
    for key, steps in ordered.items():
        quest = quest_steps.get(aliases.get(key, key))
        if not quest:
            continue
        anchors = quest.get("anchors") or {}
        last = quest.get("lastValue", 0)

        placed: list[int | None] = []
        floor = 0
        for step in steps:
            ids = (step["merged"].get("target") or {}).get("ids") or []
            found = sorted({value for game_id in ids
                            for value in anchors.get(str(game_id), [])
                            if value >= floor})
            placed.append(found[0] if found else None)
            if found:
                floor = found[0]

        # A last step that says "complete" is the quest's final stretch, and
        # quest-helper's last value is by construction its final instruction.
        if placed and placed[-1] is None and RE_ENDS_A_QUEST.search(steps[-1]["raw"]):
            placed[-1] = last

        # A quest the guide only ever starts is not finished by the guide.
        # "Start Olaf's Quest until you get Sven's Last Map" is the last step
        # for it here, and marking it as ending the quest ticked it the moment
        # the quest was over -- possibly hours after the step was due.
        only_starts = (RE_STARTS_A_QUEST.match(strip_links(steps[-1]["raw"]))
                       and not RE_ENDS_A_QUEST.search(steps[-1]["raw"]))

        for index, step in enumerate(steps):
            if index == len(steps) - 1:
                if only_starts:
                    stats["no boundary"] += 1
                    continue
                step["merged"]["questCompletes"] = True
                stats["questCompletes"] += 1
                continue
            # The next step that could be placed, not only the very next one.
            # Where the following step names nothing the quest's progress value
            # can be matched against, this step used to get no boundary at all
            # and so ticked the moment the quest moved by one -- and one is
            # often several of Quest Helper's own instructions. "Head North to
            # the church then start Sheep Herder" ticked at progress 1 and the
            # guide moved on, so Quest Helper's instruction for 1 -- talk to
            # Doctor Orbon, in that same church -- was never shown to anybody.
            following = next((placed[later] for later in range(index + 1, len(placed))
                              if placed[later]), None)
            if not following:
                # None, or zero. A quest sits at 0 before it is started, so
                # "finished when progress reaches 0" is true the moment the step
                # opens -- thirteen steps ticked themselves and the guide walked
                # past them. A real boundary is somewhere the quest can get to.
                stats["no boundary"] += 1
                continue
            step["merged"]["questDoneAt"] = following
            stats["questDoneAt"] += 1

        # Where the value cannot say. The guide runs a quest to a stated point,
        # goes off for twenty banks and comes back to finish it -- and for a
        # quest whose progress value is coarse, the point it stops at and the
        # point it resumes at are the same value. Sheep Herder's goes 0, 1, 2,
        # and prodding four sheep, feeding them, collecting the bones and
        # burning them all happen at 2, so "continue until all 4 Sheep bones are
        # burnt" opened at 2 and was told it was finished at 2.
        #
        # Quest Helper's own sidebar can say. `getPanels()` lists its steps in
        # the order they happen, and where the guide's next step is the one that
        # finishes the quest, this step ends when Quest Helper reaches the last
        # entry -- for Sheep Herder, when it stops saying "incinerate the bones"
        # and starts saying "return to Halgrive".
        #
        # Only where the value boundary is missing or says nothing. Ninety-seven
        # steps have a good one, and handing "Talk to Father Aereck" over at the
        # end of The Restless Ghost would be far worse than what it replaced.
        panels = quest.get("panelCount") or 0
        if panels > 1:
            # Place each step on quest-helper's own timeline the same way it is
            # placed on the progress value: by the entities it names, only ever
            # moving forward. The sidebar has an entry per action where the
            # value has one per handful, so this reaches the stopping points the
            # value cannot express -- "until you get the samples" sits inside a
            # single value and between two sidebar entries.
            panel_anchors = quest.get("panelAnchors") or {}

            # The positions the plugin can actually observe: a hand-over is met
            # by comparing against the panel of the instruction being shown, so
            # a position no instruction carries is one it can never reach. Set
            # there, the step would wait for ever -- which is worse than the
            # coarse boundary it replaced.
            reachable = set()
            for record in (quest.get("steps") or {}).values():
                for candidate in [record] + (record.get("whenIn") or []):
                    if candidate.get("panel") is not None:
                        reachable.add(candidate["panel"])
            placed_panel: list[int | None] = []
            floor = 0
            for step in steps:
                ids = (step["merged"].get("target") or {}).get("ids") or []
                found = sorted({position for game_id in ids
                                for position in panel_anchors.get(str(game_id), [])
                                if position >= floor})
                placed_panel.append(found[0] if found else None)
                if found:
                    floor = found[0]

            opens_at = 0
            for index, step in enumerate(steps):
                boundary = step["merged"].get("questDoneAt")
                degenerate = boundary is None or boundary <= opens_at
                if boundary is not None:
                    opens_at = boundary
                if step["merged"].get("questCompletes") or index + 1 >= len(steps):
                    continue

                # Where the next step for this quest begins, on the sidebar.
                # Failing that -- and only when the next step is the one that
                # finishes the quest -- the last entry there is.
                hand_over = next(
                    (placed_panel[later] for later in range(index + 1, len(steps))
                     if placed_panel[later]), None)
                if hand_over is None and RE_ENDS_A_QUEST.search(steps[index + 1]["raw"]):
                    hand_over = panels - 1

                # Only where the value cannot answer, and only forward of where
                # this step itself starts. Applied wherever it could be, it
                # displaced ninety-seven perfectly good value boundaries and
                # would have run "Talk to Father Aereck" to the end of The
                # Restless Ghost.
                own = placed_panel[index] or 0
                if (degenerate and hand_over is not None and hand_over > own
                        and hand_over in reachable
                        and not RE_ENDS_A_QUEST.search(step["raw"])):
                    step["merged"]["questDoneAtPanel"] = hand_over
                    stats["questDoneAtPanel"] += 1
    return stats

def apply_override(merged: dict, override: dict) -> None:
    """A person's fields win; one set to null is taken away altogether."""
    merged.update(override)
    for field in [k for k, v in override.items() if v is None]:
        merged.pop(field, None)


SPAWN_REACH = 100
SPAWN_NEIGHBOURS = 4


def attach_pick_ups(doc: dict, curated: Path) -> int:
    """Drops to mark on the ground, for steps whose own words do not list them.

    Kept apart from "items": those tick a step off once carried, and "Take 1
    extra Rotten Apple" is not done because one was already in the bag.
    """
    rows = dict(load_yaml(curated / "pick_ups.yaml").get("steps") or {})
    done = 0
    for section in doc["sections"]:
        for step in section["steps"]:
            wanted = rows.pop(str(step["id"]), None)
            if wanted:
                step["merged"]["pickUps"] = wanted
                done += 1
    if rows:
        raise SystemExit(f"pick_ups.yaml names steps the guide does not have: {sorted(rows)}")
    return done


def keep_nearby_spawns(doc: dict, by_hand: set[str]) -> int:
    """Forget ground items that lie nowhere near the steps around them.

    "Kill a giant rat and collect the Raw Rat Meat" had no place of its own, so
    the route went to where rat meat lies on the ground: Darkmeyer, from
    Lumbridge. A spawn is only an answer when the guide is already passing it.
    A step that takes things out of the bank gets none: they are in the bank.
    `by_hand` are the steps whose spawns a person wrote down; those stay.
    """
    step_ids = [step["id"] for section in doc["sections"] for step in section["steps"] if step.get("merged")]
    flat = [step["merged"] for section in doc["sections"] for step in section["steps"]
            if step.get("merged")]

    def places(merged: dict) -> list:
        if merged.get("arrivesAt"):
            return [merged["arrivesAt"]]
        for field in ("target", "destination"):
            points = (merged.get(field) or {}).get("points")
            if points:
                return points
        return []

    def surface(point: list) -> tuple[int, int]:
        return point[0], point[1] - 6400 if point[1] > 6400 else point[1]

    def near(a: list, b: list) -> bool:
        (ax, ay), (bx, by) = surface(a), surface(b)
        return max(abs(ax - bx), abs(ay - by)) <= SPAWN_REACH

    known = [places(merged) for merged in flat]
    dropped = 0
    for i, merged in enumerate(flat):
        if not merged.get("spawns"):
            continue
        around = [p for points in known[max(0, i - SPAWN_NEIGHBOURS):i + SPAWN_NEIGHBOURS + 1]
                  for p in points]
        kept = []
        if step_ids[i] in by_hand:
            continue
        for spawn in [] if merged.get("withdraw") else merged["spawns"]:
            points = [p for p in spawn["points"] if any(near(p, q) for q in around)]
            if points:
                kept.append({**spawn, "points": points})
        if len(kept) < len(merged["spawns"]):
            dropped += 1
        if kept:
            merged["spawns"] = kept
        else:
            merged.pop("spawns")
    return dropped


def lend_targets_forward(doc: dict) -> int:
    """Give a bare direction the target of the step that follows it.

    "Head North" followed by "Talk to Romeo" is one instruction written as two,
    and on its own the first half names nothing to walk to. Borrowing the next
    step's target means the route is drawn the moment the player reads it.

    Only where the direction step really is bare: no target, destination or
    items of its own, and no second thing to do. "Head South to the Sword Shop
    and go up the ladder" keeps its own job -- pointing that at the NPC waiting
    at the top would walk the player past the ladder they were told to climb.
    """
    borrowed = 0
    for section in doc["sections"]:
        steps = section["steps"]
        for i, step in enumerate(steps[:-1]):
            mine = step.get("merged") or {}
            if mine.get("target") or mine.get("destination") or mine.get("items"):
                continue
            heading = RE_BARE_DIRECTION.match(strip_links(step["raw"]))
            if not heading:
                continue
            if RE_SECOND_INSTRUCTION.search(strip_links(step["raw"])[heading.end():]):
                continue

            ahead = (steps[i + 1].get("merged") or {}).get("target") or {}
            if ahead.get("kind") not in ("npc", "object") or not ahead.get("ids"):
                continue

            aim = dict(ahead)
            # Marked, so the panel can say where the aim came from and nobody
            # mistakes it for something this step's own words named.
            aim["borrowedFromNext"] = True
            mine["target"] = aim
            step["merged"] = mine
            borrowed += 1
    return borrowed


# A Quest Helper instruction telling the player to do something with an item:
# "Search the coffin to put the skull back", "Give the Bar magnet to Ava". The
# verb can sit anywhere in the sentence, which the text-keyed table from
# build_inventory_actions does not look for -- it reads a leading verb only.
RE_USES_AN_ITEM = re.compile(
    r"[^A-Za-z](use|put|give|show|hand|place|insert|offer|feed|pour|sprinkle|add|plant)"
    r"[ ]+(?:the|your|a|an|both|all|[0-9]+x?)?[ ]*([A-Za-z' ]{3,40}?)"
    r"(?=[ ]+(?:on|in|into|to|back|onto|over|at|with|inside|under)[^A-Za-z]|[.,!]|$)",
    re.I)
NOT_AN_ITEM = {"it", "them", "this", "that", "one", "these", "those", "him", "her",
               "everything", "all", "both"}


def own_item_operands(text: str, items: list) -> list[int]:
    """The step's own required items that its sentence says to use.

    Resolved against the instruction's own item requirements -- the two or
    three things Quest Helper lists for that step, with exact ids -- and not
    against every item in the game, so "the skull" can only ever be the Ghost's
    skull the coffin step requires. A noun that fits two of them is left
    unresolved rather than choosing.
    """
    candidates = [item for item in items or () if item.get("ids") and item.get("name")]
    ids: set[int] = set()
    for found in RE_USES_AN_ITEM.finditer(" " + text):
        noun = squash(found.group(2))
        if not noun or noun in NOT_AN_ITEM:
            continue
        named = [item for item in candidates
                 if squash(item["name"]) == noun or squash(item["name"]).endswith(noun)]
        if len(named) == 1:
            ids.update(named[0]["ids"])
    return sorted(ids)


def quest_item_highlights(value: dict, actions: dict, drops: dict) -> list[int]:
    """What to ring in the inventory for one Quest Helper instruction.

    Three sources, together. What its sentence says to click; what Quest Helper
    itself marks ``.highlighted()`` on that instruction, which is exactly what
    it rings; and what the sentence says to drop, read by a person into
    curated/quest_drops.yaml because "it" and "all leftover discs" name nothing.
    """
    text = value.get("text")
    if not isinstance(text, str):
        return []
    items = value.get("items") or []
    ids = set(actions.get(text) or own_item_operands(text, items))
    for item in items:
        if item.get("highlight"):
            ids.update(item.get("ids") or [])
    ids.update(drops.get(text, ()))
    return sorted(ids)


# The word drawn on a ringed item, by the verb Quest Helper's sentence uses.
ITEM_VERBS = {
    "Use": "use put place insert pour sprinkle add feed".split(),
    "Give": "give hand offer deliver".split(),
    "Equip": "equip wear wield".split(),
    **{word.capitalize(): [word] for word in (
        "show", "plant", "read", "eat", "drink", "rub", "open", "light", "bury",
        "fill", "empty", "clean", "drop", "throw", "play", "break")},
}
VERB_LABEL = {verb: label for label, verbs in ITEM_VERBS.items() for verb in verbs}
# As a verb: at the start of a clause or after the words that lead into one.
# "Use the empty vial" and "a clean guam" are not instructions to empty or clean.
RE_ITEM_VERB = re.compile(
    r"(?:^\W*|,\s*|\b(?:and|then|to|or|now|can|must|should)\s+)(" + "|".join(VERB_LABEL) + r")\b", re.I)


def verb_for(name: str, text: str) -> str | None:
    """The instruction's own verb for one of its items, or None.

    Only where the sentence names the item, and only from the words in front of
    it in the same clause: "Equip your ice gloves and rub the dragon token" is
    Equip for one and Rub for the other. A sentence that never says what to do
    with the item gets no word rather than a guessed one.
    """
    words = re.findall(r"[A-Za-z0-9]+", name)
    if not words:
        return None
    named = re.compile(r"\b" + r"\W*".join(words) + r"(?:s|es)?\b", re.I)
    for clause in re.split(r"[.;!?]\s+", text):
        found = named.search(clause)
        if not found:
            continue
        verbs = list(RE_ITEM_VERB.finditer(clause[:found.start()]))
        if not verbs:
            continue
        word = VERB_LABEL[verbs[-1][1].casefold()]
        # "Open the chest with the key": the chest is opened, the key is used.
        if re.search(r"\bwith\s+(?:the|your|a|an)?\s*$", clause[:found.start()], re.I) and word != "Give":
            return "Use"
        return word
    return None


def head_noun(name: str) -> str:
    """The last word of an item's name, without the notes Quest Helper adds to it."""
    words = re.findall(r"[a-z0-9]+", re.split(r"[(.]", name, maxsplit=1)[0].lower())
    return words[-1] if words else ""


def quest_item_labels(value: dict, actions: dict, drops: dict) -> dict[str, list[int]]:
    """Word -> the ringed items it belongs on, for one instruction."""
    text = value.get("text")
    if not isinstance(text, str):
        return {}
    said: dict[int, str] = {}
    leading = RE_ITEM_VERB.match(text.lstrip())
    if leading:
        # The stage's table is the operands of the sentence's first verb.
        for item_id in actions.get(text) or ():
            said[item_id] = VERB_LABEL[leading[1].casefold()]
    items = value.get("items") or []
    # "Use the key on the chest" for the Chest key, where no other item is a key.
    heads = [head_noun(item.get("name") or "") for item in items]
    for item, head in zip(items, heads):
        word = verb_for(item.get("name") or "", text)
        if not word and len(head) > 2 and heads.count(head) == 1:
            word = verb_for(head, text)
        if word:
            for item_id in item.get("ids") or []:
                said.setdefault(item_id, word)
    for item_id in drops.get(text, ()):
        said[item_id] = "Drop"
    labels: dict[str, list[int]] = {}
    for item_id in quest_item_highlights(value, actions, drops):
        if item_id in said:
            labels.setdefault(said[item_id], []).append(item_id)
    return labels


def attach_inventory_interactions(value, actions, drops=None):
    if isinstance(value, dict):
        ids = quest_item_highlights(value, actions, drops or {})
        labels = quest_item_labels(value, actions, drops or {})
        if ids:
            value["inventoryHighlightIds"] = ids
        if labels:
            value["inventoryLabels"] = labels
        for child in list(value.values()):
            attach_inventory_interactions(child, actions, drops)
    elif isinstance(value, list):
        for child in value:
            attach_inventory_interactions(child, actions, drops)


def attach_quest_marks(helpers: dict, curated: Path, interfaces: dict) -> int:
    """Something to point at for the instructions Quest Helper gives words alone; see quest_marks.yaml.

    Only a record with nothing marked is touched, so Quest Helper's own marks always win and a row
    whose instruction has since gained some is reported rather than quietly ignored.
    """
    from quest_puzzles import SOLVERS, emote

    marks = ("ids", "point", "widgets", "tiles", "inventoryHighlightIds", "inventoryLabels",
             "widgetPuzzles", "combinationLocks", "dialogue", "items")
    worn = [i for name, i in interfaces.items() if re.fullmatch(r"Wornitems\.SLOT\d+", name)]
    count, unused = 0, []

    def widget(name):
        return {"interface": name if isinstance(name, int) else interfaces[name]}

    def give(record: dict, row: dict) -> None:
        if row.get("from") == "branches":
            first = next(b for b in record["whenIn"] if b.get("ids") or b.get("point"))
            row = {k: first[k] for k in ("kind", "ids", "point", "text") if first.get(k)}
        for key in ("kind", "ids", "point", "items", "tiles"):
            if row.get(key):
                record[key] = row[key]
        if row.get("text"):
            record["text"] = row["text"]
        if row.get("all") and row.get("point"):
            record["spread"] = True
        if row.get("ring"):
            record["inventoryLabels"] = row["ring"]
            record["inventoryHighlightIds"] = sorted({i for ids in row["ring"].values() for i in ids})
        found = [widget(name) for name in row.get("widgets") or []]
        found += [{"interface": slot, "children": True, "item": i} for i in row.get("worn") or [] for slot in worn]
        if row.get("emote"):
            found.append(emote(row["emote"]))
        if found:
            record["widgets"] = found
        if row.get("puzzle"):
            record["whenIn"] = (record.get("whenIn") or []) + SOLVERS[row["puzzle"]]()

    def walk(record: dict, rows: dict, used: set) -> None:
        nonlocal count
        for part in record.get("whenIn") or []:
            walk(part, rows, used)
        said = record.get("text") or ""
        said = next((key for key in rows if key.endswith("*") and said.startswith(key[:-1])), said)
        if said in rows and rows[said].get("replace"):
            # Words and marks that were never this instruction's own: start again.
            for key in (*marks, "constant", "text", "panel"):
                record.pop(key, None)
            record["constant"] = None
        if said in rows and not any(record.get(m) for m in marks):
            give(record, rows[said])
            used.add(said)
            count += 1

    table = load_yaml(curated / "quest_marks.yaml")
    for quest, rows in (table.get("marks") or {}).items():
        used: set = set()
        for record in helpers[quest]["steps"].values():
            walk(record, rows, used)
        unused += [f"{quest}: {said or '(no words)'}" for said in rows if said not in used]
    if unused:
        raise SystemExit("quest_marks.yaml rows that match nothing unmarked:\n  " + "\n  ".join(unused))
    return count


def attach_quest_finishes(doc: dict, curated: Path, quests: Path) -> int:
    """`questFinish`: the quests the game must report complete to end a step.

    Quest Helper's last progress value is where its instructions stop, which is
    not always where the quest does, and it cannot speak for a step that names
    two quests or a quest it does not know. The game's own answer covers all of
    them. `questPart` names the quest on the steps before that, so the player
    is told it is not finished yet.
    """
    known = set(re.findall(r"^\s*([A-Z][A-Z0-9_]+)\(", quests.read_text(encoding="utf-8"), re.M))
    table = load_yaml(curated / "quest_finishes.yaml")
    known.update(table.get("newer") or [])
    finishes = step_keyed(table.get("finishes"))
    not_finishes = step_keyed(table.get("notFinishes"))
    by_name = {re.sub(r"[^A-Z0-9]", "", name): name for name in known}
    renamed = table.get("helpers") or {}
    named = [name for row in finishes.values() for name in row["quests"]] + list(renamed.values())
    unknown = sorted(set(named) - known)
    if unknown:
        raise ValueError(f"not RuneLite quests: {unknown}")
    steps = [step for section in doc["sections"] for step in section["steps"]]
    stale = sorted((set(finishes) | set(not_finishes)) - {step["id"] for step in steps})
    if stale:
        raise ValueError(f"quest finishes for steps that no longer exist: {stale}")

    def quest_of(merged: dict) -> str | None:
        key = merged.get("questHelper") or ""
        return renamed.get(key) or by_name.get(re.sub(r"[^A-Z0-9]", "", key.upper()))

    count = 0
    later: set[str] = set()
    for step in reversed(steps):
        merged = step["merged"]
        if step["id"] in not_finishes:
            merged.pop("questCompletes", None)
        row = finishes.get(step["id"])
        if row is None and merged.get("questCompletes"):
            quest = quest_of(merged)
            if quest is None:
                raise ValueError(f"{step['id']} completes {merged.get('questHelper')!r}, "
                                 "which is not a RuneLite quest")
            row = {"quests": [quest]}
        if row is not None:
            merged["questFinish"] = row["quests"]
            if row.get("manual"):
                merged["questFinishManual"] = True
            # The game's answer replaces every guess at where the quest ends.
            for field in ("questDoneAt", "questDoneAtPanel", "questStartOnly"):
                merged.pop(field, None)
            later.update(row["quests"])
            count += 1
        elif merged.get("questStep") and quest_of(merged) in later:
            merged["questPart"] = quest_of(merged)
    return count


def attach_diary_dialogue(doc: dict, curated: Path) -> int:
    """Quest Helper's options for diary conversations, matched by its own step text.

    Read from its source rather than carried by the quest-step extraction, which
    keeps a diary's targets and items but not what to say.
    """
    said = load_yaml(curated / "diary_dialogue.yaml").get("steps") or {}
    count = 0

    def visit(node):
        nonlocal count
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            row = said.get(node.get("text")) if "kind" in node else None
            if row:
                node.update(row)
                count += 1
            for value in list(node.values()):
                visit(value)

    visit(list(doc["diaryTasks"].values()))
    return count


def attach_item_goals(doc: dict, curated: Path) -> int:
    """Steps whose end a person read off the text as "carrying this, not that".

    Only for steps nothing else can finish: a quest, a diary bit or a recipe is
    better evidence than an inventory, so naming one here is a mistake in the file.
    """
    goals = step_keyed(load_yaml(curated / "item_goals.yaml").get("goals"))
    steps = {step["id"]: step for section in doc["sections"] for step in section["steps"]}
    stale = sorted(set(goals) - set(steps))
    if stale:
        raise ValueError(f"item goals for steps that no longer exist: {stale}")
    for step_id, goal in goals.items():
        merged = steps[step_id]["merged"]
        # Both may be asked of one step: "Complete Sheep Shearer and collect an egg".
        taken = [k for k in ("questStep", "completion", "arrivesAt")
                 if merged.get(k) and not (k == "questStep" and merged.get("questFinish"))]
        if taken or (merged.get("inventoryAction") or {}).get("kind") == "recipe":
            raise ValueError(f"{step_id} already finishes another way: {taken or 'recipe'}")
        merged.pop("acquires", None)
        merged["itemGoal"] = goal
    return len(goals)


def attach_by_step(doc: dict, curated: Path, filename: str, root: str, field: str) -> int:
    """Hand-read facts keyed by step, copied as they are; build notes stay behind."""
    source = load_yaml(curated / filename)
    rows, kinds = step_keyed(source.get(root)), source.get("choices") or {}
    steps = {step["id"]: step for section in doc["sections"] for step in section["steps"]}
    stale = sorted(set(rows) - set(steps))
    if stale:
        raise ValueError(f"{filename}: steps that no longer exist: {stale}")
    for step_id, value in rows.items():
        if isinstance(value, dict) and value.get("open"):
            value = {**value, "openKinds": [kinds.get(name, []) for name in value["open"]]}
        if isinstance(value, list):
            value = [{k: v for k, v in part.items() if k != "varbitName"} for part in value]
        steps[step_id]["merged"][field] = value
    return len(rows)


def attach_courses(doc: dict, curated: Path) -> int:
    """Agility courses, as the same branch-by-zone instructions the quests use."""
    source = load_yaml(curated / "courses.yaml")
    count = attach_by_step(doc, curated, "courses.yaml", "steps", "course")
    doc["courses"] = {}
    for name in sorted(set(source["steps"].values())):
        course = source["courses"][name]
        first = {"kind": "object", "ids": course["ids"], "point": course["point"], "text": course["text"]}
        branches = [{"kind": "object", "ids": part["ids"], "point": part["point"], "text": part["text"],
                     "when": {"zone": [part["zone"]]}} for part in course.get("then", [])]
        for box in course.get("levels", []):
            x, y, _ = course["point"]
            if not (box[0] <= x <= box[3] and box[1] <= y <= box[4]):
                x, y = (box[0] + box[3]) // 2, (box[1] + box[4]) // 2
            first["spread"] = True
            branches.append({**first, "point": [x, y, box[2]], "when": {"zone": [box]}})
        doc["courses"][name] = {**first, "whenIn": branches}
    return count


def attach_fairy_rings(doc: dict, curated: Path) -> int:
    """The one ring a step says to take, by its code."""
    source = load_yaml(curated / "fairy_rings.yaml")
    code = "|".join(source["codes"])
    named = re.compile(rf"(?:->|\bto|\bring|(?<=ring)\s-)\s*({code})\b|\b({code}) fairy ring", re.I)
    skip, count = set(source["not"]), 0
    for step in (step for section in doc["sections"] for step in section["steps"]):
        found = {(a or b) for a, b in named.findall(step["raw"].replace("[", "").replace("]", "")) if (a or b).isupper()}
        if len(found) == 1 and step["kind"] == "step" and step["id"] not in skip:
            step["merged"]["fairyRing"] = found.pop()
            count += 1
    return count


def attach_journeys(doc: dict, curated: Path) -> int:
    """Several journeys in one step, as the same branch-by-zone instructions the courses use."""
    rows = step_keyed(load_yaml(curated / "journeys.yaml").get("steps"))
    steps = {step["id"]: step["merged"] for section in doc["sections"] for step in section["steps"]}
    stale = sorted(set(rows) - set(steps))
    if stale:
        raise ValueError(f"journeys.yaml: steps that no longer exist: {stale}")

    def instruction(part: dict) -> dict:
        out = {"kind": part.get("kind", "object"), "text": part["text"],
               **{k: part[k] for k in ("ids", "point", "dialogue") if k in part}}
        if "take" in part:
            out["items"] = part["take"]
        if "use" in part:
            out["inventoryHighlightIds"] = sorted({i for ids in part["use"].values() for i in ids})
            out["inventoryLabels"] = part["use"]
        return out

    def when(part: dict) -> dict:
        tests = [{"zone": [part["zone"]]}] if "zone" in part else []
        if "var" in part:
            tests.append({"var": {"kind": "varbit", "op": "==", **part["var"]}})
        tests += [{"item": {"count": 1, **item}} for item in part.get("have", [])]
        tests += [{"not": {"item": {"count": 1, **item}}} for item in part.get("lack", [])]
        return tests[0] if len(tests) == 1 else {"all": tests}
    for step_id, row in rows.items():
        steps[step_id]["journey"] = {**instruction(row), "whenIn": [
            {**instruction(part), "when": when(part)} for part in row.get("then", [])]}
    return len(rows)


def attach_menus(doc: dict, curated: Path, interfaces: dict) -> tuple[int, int]:
    """Buttons of the game's menus to ring, by RuneLite's name for them, and the Slayer steps."""
    source = load_yaml(curated / "menus.yaml")
    steps = {step["id"]: step["merged"] for section in doc["sections"] for step in section["steps"]}
    buttons, slayer = step_keyed(source.get("buttons")), step_keyed(source.get("slayer"))
    stale = sorted((set(buttons) | set(slayer)) - set(steps))
    unknown = sorted({name for names in buttons.values() for name in names} - set(interfaces))
    if stale or unknown:
        raise ValueError(f"menus.yaml: steps that no longer exist {stale}, names RuneLite does not have {unknown}")
    for step_id, names in buttons.items():
        steps[step_id]["buttons"] = [interfaces[name] for name in names]
    for step_id in slayer:
        steps[step_id]["slayerTask"] = True
    return len(buttons), len(slayer)


def attach_any_bank(doc: dict, curated: Path) -> int:
    """"Bank anywhere" is every bank the player can surely use; the nearest is picked in game."""
    source = load_yaml(curated / "any_bank.yaml")
    steps = {step["id"]: step["merged"] for section in doc["sections"] for step in section["steps"]}
    rows = step_keyed(source.get("steps"))
    stale = sorted(set(rows) - set(steps))
    if stale:
        raise ValueError(f"any_bank.yaml: steps that no longer exist: {stale}")
    for step_id in rows:
        steps[step_id].pop("target", None)
        steps[step_id].update(banking=True, destination={
            "name": "Nearest bank", "points": list(source["banks"].values()), "source": "manual"})
    return len(rows)


def attach_bank_spots(doc: dict, curated: Path) -> tuple[int, int]:
    """A bank to walk to for every step done at one; see bank_spots.yaml. Returns (one bank, the nearest)."""
    source = load_yaml(curated / "bank_spots.yaml")
    near = source["near"]
    known = {**near, **source["only"]}
    rows = step_keyed(source.get("steps"))
    goes = ("sellers", "spawns", "journey", "travel", "teleport", "questStep", "arrivesAt", "minigame", "course",
            "fairyRing", "spell", "advice", "tip")
    one = any_near = 0
    for section in doc["sections"]:
        for step in section["steps"]:
            merged = step["merged"]
            goal = merged.get("itemGoal") or {}
            at_bank = merged.get("banking") or goal.get("empty") or merged.get("depositsAll")
            if not (at_bank or merged.get("withdraw") or goal.get("deposit") or step["id"] in rows):
                continue
            target = merged.get("target") or {}
            points = target.get("points") or (merged.get("destination") or {}).get("points") or []
            # "Bank the Mahogany Planks" names an item, but the bank is where to go.
            thing = target.get("kind") == "npc" or (target.get("ids") and target.get("points"))
            done_at = (merged.get("doneWhen") or {}).get("at") or []
            name = rows.pop(step["id"], None)
            spot = None
            if name:
                spot = None if name == "Nearest" else known[name]
            elif thing or len(points) > 5:
                continue
            elif at_bank and done_at:
                spot = done_at[0][:3]
            elif points and at_bank:
                x, y, _ = points[0]
                away, spot = min((max(abs(b[0] - x), abs(b[1] - y)), b) for b in known.values())
                if away > BANK_OF_TOWN:
                    continue
            elif points or any(merged.get(field) for field in goes):
                continue
            merged.pop("target", None)
            if spot:
                merged["destination"] = {"name": "Bank", "points": [spot], "source": "manual"}
                one += 1
            else:
                merged["destination"] = {"name": "Nearest bank", "points": list(near.values()), "source": "manual"}
                any_near += 1
    if rows:
        raise SystemExit(f"bank_spots.yaml names steps the guide does not have, or that are not at a bank: {sorted(rows)}")
    return one, any_near


def attach_crews(doc: dict, curated: Path) -> int:
    """Everyone who runs a trip, not only the one id the transport table has for it."""
    crews = load_yaml(curated / "transport_aliases.yaml").get("people") or {}
    count = 0
    for section in doc["sections"]:
        for step in section["steps"]:
            going = step["merged"].get("travel") or {}
            more = [{**d, "id": who} for d in going.get("departures") or [] for who in crews.get(d["id"], ())]
            more = [d for d in more if d not in going["departures"]] if more else []
            if more:
                going["departures"] = going["departures"] + more
                count += 1
    return count


# How far a town's middle may be from its own bank.
BANK_OF_TOWN = 60


def attach_landings(doc: dict, curated: Path, transports: dict) -> int:
    """Where a journey really sets you down, against the middle of the town.

    `steps` replaces the arrival for one journey, `places` adds every other way in.
    A ride is looked up by its two ends, so whoever runs it comes from the table.
    """
    source = load_yaml(curated / "landings.yaml")
    rows, places = step_keyed(source.get("steps")), source.get("places") or {}
    steps = {step["id"]: step["merged"] for section in doc["sections"] for step in section["steps"]}
    stale = sorted(set(rows) - set(steps))
    for step_id in set(rows) & set(steps):
        row, merged = rows[step_id], steps[step_id]
        where = row.get("at")
        if row.get("ride"):
            ride = row["ride"]
            runs = {(r["id"], r["action"]) for r in transports.get("routes") or []
                    if r["kind"] == ride["kind"] and r["origin"] == ride["from"] and r["destination"] == ride["to"]}
            if len(runs) != 1:
                raise ValueError(f"landings.yaml: {step_id}: {len(runs)} routes from {ride['from']} to {ride['to']}")
            who, action = next(iter(runs))
            where = ride["to"]
            merged["travel"] = {"place": (merged.get("destination") or {}).get("name", ""), "kind": ride["kind"],
                                "departures": [{"origin": ride["from"], "id": who, "action": action}],
                                "destination": where}
        merged["arrivesAt"] = list(where)
        merged["destination"] = {**(merged.get("destination") or {}), "points": [list(where)],
                                 "ambiguous": False, "source": "shortest-path/landing"}
        # A town is where it is; a person to click stays the one to click.
        if (merged.get("target") or {}).get("kind") == "place":
            merged["target"]["points"] = [list(where)]
    used = set()
    for merged in steps.values():
        name = (merged.get("destination") or {}).get("name")
        if merged.get("arrivesAt") and name in places:
            used.add(name)
            merged["arrivesAlso"] = [p for p in places[name] if p != merged["arrivesAt"]]
    stale += sorted(set(places) - used)
    if stale:
        raise ValueError(f"landings.yaml: names nothing in the guide: {stale}")
    return len(rows) + sum(1 for merged in steps.values() if merged.get("arrivesAlso"))


def attach_item_use(doc: dict, curated: Path) -> int:
    """Every item a step has you click, and what to use them on.

    Read by hand: "Fill the jug & bowl on the sink" names two items and the
    build only recognised the first.
    """
    rows = step_keyed(load_yaml(curated / "item_use.yaml").get("steps"))
    steps = {step["id"]: step for section in doc["sections"] for step in section["steps"]}
    stale = sorted(set(rows) - set(steps))
    if stale:
        raise ValueError(f"item_use.yaml: steps that no longer exist: {stale}")
    for step_id, row in rows.items():
        merged = steps[step_id]["merged"]
        if row.get("highlight") and (merged.get("inventoryAction") or {}).get("kind") != "recipe":
            merged["inventoryAction"] = {"kind": "interact", "highlightIds": sorted(
                {i for item in row["highlight"] for i in item["ids"]})}
            if row.get("word"):
                merged["inventoryAction"]["word"] = row["word"]
            if row.get("usesUp"):
                merged["usesUp"] = row["highlight"]
        if row.get("on"):
            on = row["on"]
            merged["target"] = {"name": on["name"], "names": [on["name"]], "kind": on["kind"],
                                "ids": on.get("ids") or [], "points": on["points"],
                                "confidence": "manual", "scattered": False}
    return len(rows)


def attach_bank_goals(doc: dict, curated: Path) -> int:
    """A plan that only puts things away says by itself when the step is done.

    Reaching the bank used to tick "Bank at Draynor and deposit all" before
    anything was deposited; having deposited it is the better evidence.
    """
    more = load_yaml(curated / "bank_plans.yaml").get("moreToDo") or {}
    added = 0
    for section in doc["sections"]:
        for step in section["steps"]:
            merged = step["merged"]
            plan = merged.get("bankPlan") or {}
            if (step["id"] in more or plan.get("take") or plan.get("open") or plan.get("deposit") not in ("all", "items")
                    or any(merged.get(k) for k in ("itemGoal", "questStep", "completion", "inventoryAction"))):
                continue
            merged["itemGoal"] = {"empty": True} if plan["deposit"] == "all" \
                else {"gone": plan["items"], "deposit": True}
            for other in ("arrivesAt", "acquires"):
                merged.pop(other, None)
            added += 1
    return added


def attach_wear(doc: dict, curated: Path) -> int:
    """What to put on out of a withdraw list, by the names the step's own bank plan gives it; see wear.yaml."""
    rows = step_keyed(load_yaml(curated / "wear.yaml").get("steps"))
    count = len(rows)
    for section in doc["sections"]:
        for step in section["steps"]:
            names = rows.pop(step["id"], None)
            if not names:
                continue
            take = {item["name"]: item for item in (step["merged"].get("bankPlan") or {}).get("take") or []}
            missing = [name for name in names if not (take.get(name) or {}).get("ids")]
            if missing:
                raise SystemExit(f"wear.yaml {step['id']}: not on the step's list: {missing}")
            step["merged"]["putOn"] = [{"name": name, "ids": take[name]["ids"]} for name in names]
    if rows:
        raise SystemExit(f"wear.yaml: steps that no longer exist: {sorted(rows)}")
    return count


def quest_drops(curated: Path) -> dict[str, list[int]]:
    """Instruction text -> the items it says to drop."""
    rows = load_yaml(curated / "quest_drops.yaml").get("drops") or []
    return {row["text"]: row["ids"] for row in rows}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--annotated", type=Path, default=REPO / "build" / "annotated.json")
    ap.add_argument("--entities", type=Path, default=REPO / "build" / "entities.json")
    ap.add_argument("--curated", type=Path, default=REPO / "curated")
    ap.add_argument("--quests", type=Path, default=REPO / "build" / "runelite" / "Quest.java")
    ap.add_argument("--atlas", type=Path, default=REPO / "build" / "atlas.json")
    ap.add_argument("--quest-objects", type=Path,
                    default=REPO / "build" / "quest_objects.json")
    ap.add_argument("--quest-steps", type=Path,
                    default=REPO / "build" / "quest_steps.json")
    ap.add_argument("--shops", type=Path, default=REPO / "build" / "shops.json")
    ap.add_argument("--spawns", type=Path,
                    default=REPO / "build" / "item_spawns.json")
    ap.add_argument("--transports", type=Path,
                    default=REPO / "build" / "transports.json")
    ap.add_argument("--images", type=Path, default=REPO / "build" / "images.json")
    ap.add_argument("--out", type=Path, default=REPO / "build" / "merged.json")
    ap.add_argument("--check-aliases", action="store_true", help="validate aliases and exit")
    ap.add_argument("--check-collections", action="store_true",
                    help="validate curated item collections and exit")
    ap.add_argument("--check-diary", action="store_true",
                    help="validate curated diary task bits and exit")
    ap.add_argument("--check-diary-aliases", action="store_true",
                    help="verify curated/diary_aliases.yaml and stop")
    ap.add_argument("--check-entity-aliases", action="store_true",
                    help="validate curated entity aliases and exit")
    ap.add_argument("--check-crossings", action="store_true",
                    help="verify curated/crossings.yaml and stop")
    ap.add_argument("--check-places", action="store_true",
                    help="validate curated place aliases and exit")
    ap.add_argument("--check-skills", action="store_true",
                    help="validate curated skill targets and exit")
    ap.add_argument("--check-spells", action="store_true",
                    help="validate curated spellbook entries and exit")
    ap.add_argument("--ids", type=Path, default=REPO / "build" / "ids.json")
    args = ap.parse_args()

    quests = load_quest_names(args.quests)
    quest_cfg = load_yaml(args.curated / "quest_aliases.yaml")
    aliases: dict[str, str] = quest_cfg.get("aliases", {}) or {}
    not_a_quest: dict[str, str] = quest_cfg.get("not_a_quest", {}) or {}

    problems = check_aliases(aliases, quests)
    if problems:
        print("curated/quest_aliases.yaml has invalid targets:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_aliases:
        print(f"{len(aliases)} aliases, all resolve to real Quest enum entries")
        return 0

    # Loaded before the curated checks: a collection row may name a wiki entity
    # where Quest Helper has no collection for it.
    entities = json.loads(args.entities.read_text(encoding="utf-8"))
    atlas = load_atlas(args.atlas)
    collection_ids: dict[str, list[int]] = atlas.get("collections") or {}
    item_collections: dict[str, str] = (
        load_yaml(args.curated / "item_collections.yaml").get("collections") or {})

    problems = check_collections(item_collections, collection_ids, entities)
    if problems:
        print("curated/item_collections.yaml references unknown collections:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_collections:
        total = sum(len(collection_members(v, collection_ids, entities))
                    for v in item_collections.values())
        print(f"{len(item_collections)} category words -> {total} item ids")
        return 0

    quest_objects = load_quest_objects(args.quest_objects)
    diary_signals = json.loads((REPO / "build" / "diary_tasks.json").read_text(encoding="utf-8")).get("completions", {})
    quest_steps, quest_step_aliases, diary_task_steps = load_quest_steps(args.quest_steps)
    if args.ids.exists():
        filled = fill_missing_ids(quest_steps, json.loads(args.ids.read_text(encoding="utf-8")))
        print(f"quest ids filled in  {filled:5}")
    shop_sellers = load_shop_sellers(args.shops)
    item_spawns = load_item_spawns(args.spawns)
    transports = load_transports(args.transports)
    used_diary_tasks: set[str] = set()
    # Longest first, so "Fairytale II - Cure a Queen" wins over "Fairytale".
    # The alias table as written -> real, for matching prose as well as tags.
    quest_alias_names = {
        str(k): str(v) for k, v in
        (load_yaml(args.curated / "quest_aliases.yaml").get("aliases") or {}).items()
    }

    quest_names_by_length = sorted(
        (q[0] for q in quests.values()), key=len, reverse=True)

    entity_aliases: dict[str, list] = (
        load_yaml(args.curated / "entity_aliases.yaml").get("aliases") or {})

    spells: dict[str, str] = (
        load_yaml(args.curated / "spells.yaml").get("spells") or {})
    spell_widgets: dict[str, int] = {}
    if args.ids.exists():
        spell_widgets = json.loads(args.ids.read_text(encoding="utf-8")).get("spell", {})

    problems = check_spells(spells, spell_widgets)
    if problems:
        print("curated/spells.yaml is invalid:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_spells:
        print(f"{len(spells)} destinations -> spellbook entries, all real")
        return 0

    skill_targets: dict[str, dict] = step_keyed(
        load_yaml(args.curated / "skill_targets.yaml").get("targets"))

    diary_tasks: dict[str, dict] = step_keyed(
        load_yaml(args.curated / "diary_tasks.yaml").get("tasks"))
    varplayers: dict[str, int] = {}
    if args.ids.exists():
        varplayers = json.loads(args.ids.read_text(encoding="utf-8")).get("varplayer", {})

    place_aliases: dict[str, str] = (
        load_yaml(args.curated / "places.yaml").get("aliases") or {})
    transport_aliases = load_yaml(args.curated / "transport_aliases.yaml").get("aliases") or {}
    crossings = load_yaml(args.curated / "crossings.yaml").get("crossings") or {}

    locations = load_locations(args.curated / "locations.generated.yaml")
    banks = {
        normalise(k): v for k, v in (load_yaml(args.curated / "banks.yaml").get("banks") or {}).items()
    }
    overrides: dict[str, dict] = step_keyed(
        load_yaml(args.curated / "overrides.yaml").get("steps"))

    diary_aliases = {
        str(k): str(v) for k, v in
        (load_yaml(args.curated / "diary_aliases.yaml").get("names") or {}).items()
    }

    doc = json.loads(args.annotated.read_text(encoding="utf-8"))
    action_path = args.annotated.parent / "inventory_actions.json"
    if not action_path.exists():
        raise ValueError("Missing inventory_actions.json: run build_inventory_actions first")
    action_doc = json.loads(action_path.read_text(encoding="utf-8"))
    if action_doc.get("sourceHash") != hashlib.sha256(args.annotated.read_bytes()).hexdigest():
        raise ValueError("Stale inventory_actions.json: rerun build_inventory_actions")
    if action_doc.get("questSourceHash") != hashlib.sha256(args.quest_steps.read_bytes()).hexdigest():
        raise ValueError("Stale quest inventory actions: rerun build_inventory_actions")
    item_actions = action_doc["actions"]

    problems = check_places(place_aliases, locations, entities)
    if problems:
        print("curated/places.yaml is invalid:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_places:
        print(f"{len(place_aliases)} place aliases, all resolving")
        return 0

    reported = check_crossings(crossings, transports, entities, transport_aliases)
    problems = [p for p in reported if not p.startswith("NOTE ")]
    if problems:
        print("curated/crossings.yaml is invalid:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_crossings:
        dormant = sum(1 for note in reported if "dormant" in note)
        print(f"{len(crossings)} crossings, {len(crossings) - dormant} resolving to a "
              f"boarding point, {dormant} dormant")
        for note in reported:
            print(f"  {note}")
        return 0

    problems = check_entity_aliases(entity_aliases, entities)
    if problems:
        print("curated/entity_aliases.yaml is invalid:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    problems = check_diary_aliases(diary_aliases, doc)
    if problems:
        print("curated/diary_aliases.yaml is invalid:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_diary_aliases:
        print(f"{len(diary_aliases)} diary tags corrected, all live and all real")
        return 0

    if args.check_entity_aliases:
        total = sum(len(entities[n]["ids"]) for ns in entity_aliases.values() for n in ns)
        print(f"{len(entity_aliases)} phrases -> {total} npc ids, all wiki-resolved")
        return 0

    all_step_ids = {s["id"] for sec in doc["sections"] for s in sec["steps"]}
    problems = check_skills(skill_targets, all_step_ids)
    if problems:
        print("curated/skill_targets.yaml is invalid:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_skills:
        print(f"{len(skill_targets)} skill targets, all naming a real skill and a live step")
        return 0

    problems = check_diary(diary_tasks, varplayers, all_step_ids)
    if problems:
        print("curated/diary_tasks.yaml is invalid:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    if args.check_diary:
        print(f"{len(diary_tasks)} diary rows, all naming a real VarPlayer and a live step")
        return 0

    stats: Counter[str] = Counter()
    used_quest_helpers: set[str] = set()
    seen_override_keys: set[str] = set()
    alias_norm = {normalise(k): v for k, v in aliases.items()}
    skip_tags = {normalise(k) for k in not_a_quest}

    for section in doc["sections"]:
        for step in section["steps"]:
            ann = step.get("annotation") or {}
            merged: dict = {}

            # --- a teleport item written where a verb would go ----------------
            # "Chronicle to Varrock" and "Ectophial" name the thing to click and
            # nothing else, and annotate can only see the shape. The item index
            # decides: a name that is not an item is dropped whole, so the same
            # shape in "Head North to Draynor and Deposit all" stays a walk.
            #
            # Promoted before the destination is read, so a teleport that names
            # where it lands resolves that place by the ordinary rules.
            if ann.get("teleportItem") and not ann.get("teleportVia"):
                item = ann["teleportItem"]
                if resolve_item_name(item, entities, item_collections,
                                     collection_ids)[0]:
                    ann = dict(ann)
                    ann["teleportVia"] = item
                    if ann.get("teleportItemTo") and not ann.get("destination"):
                        ann["destination"] = ann["teleportItemTo"]
                    stats["teleport item named as the step"] += 1

            # --- target entity ------------------------------------------------
            links = ann.get("links", [])
            candidates = []
            if ann.get("targetName"):
                candidates.append(ann["targetName"])
            candidates.extend(links)

            for name in candidates:
                entity = entities.get(name)
                if not entity:
                    continue
                if name in links:
                    confidence = "linked"
                elif entity.get("viaRedirect"):
                    confidence = "wiki-redirect"
                else:
                    confidence = "wiki-exact"
                points = entity["points"]
                point_source = "wiki" if points else None
                # Only ever fills a gap. The wiki's own coordinate wins when it
                # has one, and curated/ overrides both further down.
                if not points and entity["ids"]:
                    points, ambiguous = atlas_points(atlas, entity["kind"], entity["ids"])
                    if points:
                        point_source = "quest-helper"
                        stats["  points from quest-helper"] += 1
                        if ambiguous:
                            stats["    (several candidates)"] += 1
                merged["target"] = {
                    "name": name,
                    # The name is kept as something to match on, not only to
                    # display. An npc whose id changes as it transforms -- and
                    # the game does that constantly -- matches nothing by id,
                    # and Quest Helper carries an npcName for exactly this. It
                    # is an exact comparison, so a name that is not in the room
                    # matches nothing rather than something near enough.
                    "names": [name],
                    "kind": entity["kind"],
                    "ids": entity["ids"],
                    "points": points,
                    "wikiPage": entity["wikiPage"],
                    "confidence": confidence,
                }
                if point_source:
                    merged["target"]["pointSource"] = point_source
                stats[f"target:{confidence}"] += 1
                break
            else:
                # A phrase a person mapped to entities, for targets the grammar
                # cannot reach: "Pickpocket a man/woman" is lowercase, plural in
                # meaning and split by a slash. Applied only when nothing else
                # produced a target, so it can never override the wiki.
                alias_names = None
                lowered_text = step["raw"].lower()
                for phrase, names in entity_aliases.items():
                    if phrase.lower() in lowered_text:
                        alias_names = names
                        break

                if alias_names:
                    merged_ids: list[int] = []
                    for name in alias_names:
                        for game_id in entities[name]["ids"]:
                            if game_id not in merged_ids:
                                merged_ids.append(game_id)
                    merged["target"] = {
                        "name": "/".join(alias_names),
                        "names": alias_names,
                        "kind": entities[alias_names[0]]["kind"],
                        "ids": merged_ids,
                        "confidence": "manual",
                    }
                    # A phrase naming one entity can be walked to. One naming
                    # several cannot: "a man/woman" is 29 npcs standing all over
                    # the world, and their first coordinate is not where the
                    # player is being sent.
                    if len(alias_names) == 1 and entities[alias_names[0]]["points"]:
                        merged["target"]["points"] = entities[alias_names[0]]["points"]
                        merged["target"]["wikiPage"] = entities[alias_names[0]]["wikiPage"]
                    stats["target:manual (entity alias)"] += 1
                elif ann.get("targetName") and ann.get("intent") != "quest":
                    # Unresolved, but still usable: the plugin can match the raw
                    # name against the loaded scene.
                    #
                    # Except a quest. "Complete Knights Sword" is not a thing
                    # standing anywhere, and 222 steps carried a target named
                    # after a quest that could never match an npc or a piece of
                    # scenery -- it only made the step look answered.
                    merged["target"] = {
                        "name": ann["targetName"],
                        "kind": ann.get("intent"),
                        "ids": [],
                        "points": [],
                        "confidence": "inferred",
                    }
                    stats["target:inferred"] += 1

            # --- who you buy it from ------------------------------------------
            # "Buy a Newspaper from Benny" extracted the newspaper, which is
            # what you leave with but not what you walk to. The person named
            # after "from" is the thing to highlight; the item stays in
            # `items` for the shop and inventory to ring.
            #
            # The verb and the "from" have to sit in one instruction, hence the
            # span cap: without it "OPTIONAL: if you planted 3 teak trees ...
            # from Tempoross" retargets a whole step onto a boss.
            if merged.get("target", {}).get("kind") != "npc":
                seller = RE_BOUGHT_FROM.search(strip_links(step["raw"]))
                if seller and not RE_ASIDE.match(step["raw"]):
                    who = entities.get(seller.group(1).strip())
                    if who and who["kind"] == "npc" and who.get("ids"):
                        was = merged.get("target", {}).get("name")
                        merged["target"] = {
                            "name": seller.group(1).strip(),
                            "kind": "npc",
                            "ids": who["ids"],
                            "points": who.get("points", []),
                            "confidence": who.get("confidence", "wiki-exact"),
                        }
                        if who.get("wikiPage"):
                            merged["target"]["wikiPage"] = who["wikiPage"]
                        stats["target: the seller, not the goods"] += 1
                        if was:
                            stats["  (replacing an item target)"] += 1

            # --- gear that stays on ------------------------------------------
            # A bank that does not say "deposit all" expects you to still be
            # wearing what an earlier step told you to wield. Only worn gear:
            # a running model of everything withdrawn was measured and reaches
            # 60 items at 61 banks, which does not fit in an inventory, because
            # 165 of 211 banks never say what gets deposited.
            if RE_DEPOSITS_ALL.search(strip_links(step["raw"])):
                merged["depositsAll"] = True
                stats["deposits everything"] += 1

            # --- provable completion ------------------------------------------
            # Only ever a signal the game itself sets. The plugin ticks on it;
            # everything else stays a manual checkbox.
            # A step can need more than one thing to be true. "Train Draynor
            # Agility to 5 Agility [Lumbridge Easy Diary]" is done when the
            # diary bit is set AND the level is reached; ticking on either
            # alone marks work complete that the player has not done. These
            # used to be two assignments, so whichever ran second won.
            completion = {}

            skill_row = skill_targets.get(step["id"])
            if skill_row:
                completion["skill"] = skill_row["skill"]
                completion["level"] = skill_row["level"]
                stats["skill target"] += 1

            diary_row = diary_tasks.get(step["id"])
            if diary_row:
                completion["varplayer"] = varplayers[diary_row["varplayer"]]
                completion["varplayerName"] = diary_row["varplayer"]
                completion["bit"] = diary_row["bit"]
                stats["diary completion bit"] += 1

            whole = whole_diary(strip_links(step["raw"]), diary_signals)
            if whole and not diary_row:
                completion.update(whole)
                stats["whole diary completion"] += 1

            if completion:
                parts = []
                if "bit" in completion or "varbits" in completion:
                    parts.append("diary")
                if "skill" in completion:
                    parts.append("skill")
                # kind is descriptive only; the plugin requires every
                # condition present, whatever kind says.
                completion["kind"] = "+".join(parts)
                if len(parts) > 1:
                    stats["completion needs both"] += 1
                merged["completion"] = completion

                # --- what Quest Helper does for this diary task ---------------
                # A diary helper has no progress value to key on, so it keys its
                # tasks on the task's own bit -- the same two numbers already in
                # `completion`, read from the same VarPlayerID constants. Two
                # integers matching two integers: no names, nothing to get
                # wrong, and it reaches all but one of the guide's diary steps.
                if "bit" in completion:
                    task = f"{completion['varplayer']}:{completion['bit']}"
                    if task in diary_task_steps:
                        merged["diaryTask"] = task
                        used_diary_tasks.add(task)
                        stats["diary task step"] += 1

            # --- items --------------------------------------------------------
            items = []
            for entry in ann.get("items", []):
                item_name = entry["name"] if isinstance(entry, dict) else entry
                count = entry.get("count", 1) if isinstance(entry, dict) else 1
                # curated/ first for the category words. A phrase like "Desert
                # Robes" has a wiki page of its own -- the legs -- so resolving
                # it there returned one item and a player wearing only those
                # looked fully equipped. Where a person has said what a phrase
                # covers, that is the answer; the rule is that curated wins.
                collection = item_collections.get(item_name)
                member_ids = (collection_members(collection, collection_ids, entities)
                              if collection is not None else None)
                if member_ids:
                    record = {
                        "name": item_name,
                        "ids": member_ids,
                        "collection": collection if isinstance(collection, str)
                        else ", ".join(collection),
                    }
                    if count > 1:
                        record["count"] = count
                    items.append(record)
                    stats["item resolved"] += 1
                    stats["  via item collection"] += 1
                    continue

                # "Empty Bucket" has a wiki page of its own that is a different
                # item from a bucket -- 3727 against 1925 -- so the guide asking
                # for an empty bucket rang the wrong thing. The guide means the
                # ordinary item every time it writes this, so the word is
                # dropped and the stem resolved instead. Only when the stem
                # really is an item, so nothing is invented.
                bare = RE_EMPTY_PREFIX.sub("", item_name)
                if bare != item_name:
                    stem = entities.get(bare) or entities.get(bare.capitalize())
                    if stem and stem["kind"] == "item" and stem.get("ids"):
                        record = {"name": item_name, "ids": stem["ids"]}
                        if count > 1:
                            record["count"] = count
                        items.append(record)
                        stats["item resolved"] += 1
                        stats["  dropping a leading Empty"] += 1
                        continue

                entity = entities.get(item_name)
                if entity and entity["kind"] == "item":
                    record = {"name": item_name, "ids": entity["ids"]}
                    if count > 1:
                        record["count"] = count
                    items.append(record)
                    stats["item resolved"] += 1
                    continue
                # The item, then where to find it. Resolved only if the
                # shorter name is itself an item -- see without_where_it_is.
                shorter = without_where_it_is(item_name)
                if shorter and shorter != item_name:
                    ids, collection_label = resolve_item_name(
                        shorter, entities, item_collections, collection_ids)
                    if ids:
                        record = {"name": item_name, "ids": ids}
                        if collection_label:
                            record["collection"] = collection_label
                        if count > 1:
                            record["count"] = count
                        items.append(record)
                        stats["item resolved"] += 1
                        stats["  dropping where to find it"] += 1
                        continue

                unresolved = {"name": item_name, "ids": []}
                if count > 1:
                    unresolved["count"] = count
                items.append(unresolved)
                stats["item unresolved"] += 1
            if items:
                merged["items"] = items
                if ann.get("withdraw"):
                    # Which step is the trip to the bank. Everything else in a
                    # section may mention an item without asking you to take it
                    # out -- logs you light, a bucket you pick up on the way --
                    # and ringing those made the bank list wrong at every bank.
                    merged["withdraw"] = True
                    stats["withdraw step"] += 1
                # A step that says to acquire things is finished when you hold
                # them. Flagged here rather than sniffed at runtime so the
                # plugin never has to guess what a step means, and only when
                # every item resolved -- a partly-known list cannot be checked
                # and must stay manual.
                if ((RE_ACQUIRES.match(strip_links(step["raw"]))
                        or ann.get("buys") or ann.get("collects"))
                        and not is_advice(strip_links(step["raw"]))
                        # Identifying the goods does not establish how many
                        # fit in an inventory, or prove several trips happened.
                        and not re.search(r"\binventor(?:y|ies)\s+(?:of|with)\b", step["raw"], re.I)
                        # 'All Water Runes' identifies an item, not a numeric
                        # stopping quantity. One rune cannot prove 'all'.
                        and not re.search(r"\bAll\s+\w+\s+Runes?\b", step["raw"], re.I)
                        and all(i["ids"] for i in items)):
                    merged["acquires"] = True
                    stats["acquired when held"] += 1
            if ann.get("inventorySlots") is not None:
                merged["inventorySlots"] = ann["inventorySlots"]

            # --- whoever sells it ---------------------------------------------
            # The guide names a shop's goods and trusts the player to find the
            # counter: "Buy 2x Bronze Med Helm in Barbarian Village" never says
            # Peksa, because you are standing in the village and there is one
            # shop. So the plugin walked them to the village and left them.
            #
            # Every shop that sells the item is offered instead, and the plugin
            # marks whichever is nearest. In Barbarian Village that is Peksa,
            # and in Varrock it is somebody else, without either being written
            # down anywhere. Nothing is invented: the stock comes from the shop
            # pages and the shopkeepers resolve like any other npc.
            if merged.get("items") and RE_A_PURCHASE.match(strip_links(step["raw"])) \
                    and merged.get("target", {}).get("kind") != "npc":
                offered = []
                seen_sellers = set()
                for item in merged["items"]:
                    for game_id in item.get("ids", []):
                        for who in shop_sellers.get(str(game_id), []):
                            entity = entities.get(who)
                            if (who in seen_sellers or entity is None
                                    or entity["kind"] != "npc" or not entity["ids"]):
                                continue
                            seen_sellers.add(who)
                            offered.append({"name": who, "ids": entity["ids"],
                                            "points": entity["points"][:MAX_SELLER_POINTS]})
                if offered:
                    # Capped. A bucket is sold in forty places and shipping all
                    # of them would put more in the file than it takes out of
                    # the player's way.
                    merged["sellers"] = offered[:MAX_SELLERS]
                    stats["shops that sell it"] += 1
                    if len(offered) > MAX_SELLERS:
                        stats["  (more shops than were shipped)"] += 1

            # --- where it lies on the ground ----------------------------------
            # "Collect 2x Purple Dye when passing" never says where. The author
            # wrote "when passing" because the spawn is on the way, but the step
            # named no place, so the dye only ever outlined once the player was
            # already standing on it. That is a highlight, not guidance, and 175
            # "acquires" steps had no target at all.
            #
            # The wiki's own spawn table answers it, so nothing is typed in by
            # hand. Only for items in a few places: see MAX_SPAWN_PLACES for why
            # a bucket gets nothing. A step that already knows where it is going
            # keeps its own coordinate -- this fills silence, it does not argue.
            if merged.get("items") and not merged.get("target", {}).get("points"):
                lying = []
                for item in merged["items"]:
                    places = item_spawns.get(squash(item["name"])) or []
                    if not places or len(places) > MAX_SPAWN_PLACES:
                        continue
                    points = []
                    for place in places:
                        for point in place["points"]:
                            if point not in points:
                                points.append(point)
                    if not points or len(points) > MAX_SPAWN_POINTS:
                        continue
                    lying.append({"name": item["name"],
                                  "ids": item.get("ids", []),
                                  "points": points,
                                  "places": [p["location"] for p in places]})
                if lying:
                    merged["spawns"] = lying[:MAX_SPAWN_ITEMS]
                    stats["lies on the ground"] += 1

            # --- how the route gets there -------------------------------------
            # "Take the boat to Rimmington" never says Captain Barnaby, so the
            # plugin walked the player to a dock and went quiet. 98 of the
            # guide's 140 travelling steps pointed at nothing.
            #
            # Only where the step names a vehicle, or names a place that
            # cannot be walked to. "Head to Catherby" is a walk, and answering
            # it with a boat would be a different instruction; "Head to
            # Entrana" is not a walk, and answering it with the coordinate of
            # an island was leaving the plugin pointed across open water.
            if RE_VEHICLE.search(step["raw"]) or crossings:
                going = travel_for(step["raw"], transports, entities,
                                   transport_aliases, crossings)
                if going:
                    merged["travel"] = going
                    stats["a vehicle to catch"] += 1

            # --- destination --------------------------------------------------
            place = ann.get("destination") or (
                ann["targetName"] if ann.get("intent") == "nav" and ann.get("targetName") else None
            )
            if place:
                # A human saying which real place the guide's spelling means.
                # Applied before every lookup, so the alias target goes through
                # exactly the same resolution as any other name.
                place = place_aliases.get(place, place)
                key = normalise(place)
                rows = locations.get(key) or []
                if not rows and key in banks:
                    rows = [{"name": place, "kind": "bank", "point": banks[key],
                             "source": "curated/banks.yaml"}]
                if not rows:
                    # The wiki already gave us {{Map}} coordinates for many of
                    # these. Places and scenery both count -- Wintertodt is a
                    # scenery page carrying a map, and a brazier is as real a
                    # destination as a town. NPCs do not: there is an NPC named
                    # Ferox, and it is not where "Teleport to Ferox" goes.
                    entity = entities.get(place)
                    if entity and entity["kind"] in ("place", "object") and entity["points"]:
                        rows = [
                            {"name": place, "kind": entity["kind"], "point": point,
                             "source": f"wiki/{entity['wikiPage']}"}
                            for point in entity["points"]
                        ]
                # Several RuneLite enums list the same place a few tiles apart
                # -- Castle Wars is in both the minigame and the teleport table
                # -- which left the destination ambiguous and the map marker
                # drawing nothing at all. For "Teleport to X" the teleport
                # table is the authoritative answer: it is where you actually
                # land.
                if len({tuple(r["point"]) for r in rows}) > 1:
                    landing = [r for r in rows if r["kind"] == "teleport"]
                    if len({tuple(r["point"]) for r in landing}) == 1:
                        rows = landing[:1]
                        stats["  destination pinned to the teleport"] += 1

                if rows:
                    merged["destination"] = {
                        "name": place,
                        "points": [r["point"] for r in rows],
                        "kinds": sorted({r["kind"] for r in rows}),
                        "ambiguous": len({tuple(r["point"]) for r in rows}) > 1,
                        "source": rows[0]["source"],
                    }
                    stats["destination resolved"] += 1
                else:
                    merged["destination"] = {"name": place, "points": []}
                    stats["destination unresolved"] += 1

            # --- quest tags ---------------------------------------------------
            quest_tags = []
            for tag in ann.get("tags", []):
                key = normalise(tag)
                if key in skip_tags:
                    continue
                target = alias_norm.get(key)
                lookup = normalise(target) if target else key
                if lookup not in quests:
                    # The same punctuation problem the prose matcher has:
                    # "[Ghost's Ahoy]" is 13 steps on its own, and "Kings
                    # Ransom", "Merlins Crystal" and "Gertrudes Cat" the rest.
                    # Still an exact comparison against the closed Quest list,
                    # just with the apostrophes taken out of both sides.
                    squashed = squash(tag)
                    for candidate, pair in quests.items():
                        if len(squash(pair[0])) >= 10 and squash(pair[0]) == squashed:
                            lookup = candidate
                            stats["quest tag, punctuation differing"] += 1
                            break
                if lookup in quests:
                    name, constant = quests[lookup]
                    quest_tags.append(
                        {"tag": tag, "quest": name, "constant": constant,
                         "via": "alias" if target else "exact"}
                    )
                    stats["quest tag " + ("via alias" if target else "exact")] += 1
                elif "diary" in tag.lower():
                    # The bracket tags are typed by hand on the wiki, so some
                    # misspell the diary or name two things at once. A tag that
                    # is not a real diary shows the player the wrong name and
                    # keeps the step out of diary curation, where it could
                    # never auto-tick.
                    real = diary_aliases.get(tag, tag)
                    entry = {"tag": real, "diary": True}
                    if real != tag:
                        entry["asWritten"] = tag
                        stats["diary tag corrected"] += 1
                    quest_tags.append(entry)
                    stats["diary tag"] += 1
                else:
                    quest_tags.append({"tag": tag})
                    stats["tag unresolved"] += 1
            if quest_tags:
                merged["tags"] = quest_tags

            # --- the item that gets you there ------------------------------
            # "Ardy Cloak -> CKS" says which item to use as well as where it
            # goes, and the item half was extracted and thrown away. Resolved
            # by the same rules as a withdraw list, so a category like "Ardy
            # Cloak" carries every tier.
            via = ann.get("teleportVia")
            if via:
                ids, collection = resolve_item_name(
                    via, entities, item_collections, collection_ids)
                merged["teleport"] = {"via": via, "ids": ids}
                if collection:
                    merged["teleport"]["collection"] = collection
                stats["teleport method" if ids else "teleport method unresolved"] += 1

            if is_advice(strip_links(step["raw"])):
                merged["advice"] = True
                stats["telling, not asking"] += 1

            if ann.get("banking"):
                merged["banking"] = True
                stats["banking step"] += 1

            # --- quest progress -----------------------------------------------
            # The route does "macro questing": it advances a quest a step or
            # two in passing rather than doing it in one sitting. Carrying the
            # quest's progress variable lets the plugin say what Quest Helper
            # would say at the player's current value, and tick the step when
            # that value moves.
            quest_named = next(
                (tag["quest"] for tag in merged.get("tags", []) if tag.get("quest")), None)
            # The spelling the guide used, which is not always the real name:
            # "Witches Potion" for "Witch's Potion", "Fairy Tale Part I" for
            # "Fairytale I - Growing Pains". The verb test below has to look for
            # the words that are actually on the page.
            quest_written = quest_named
            if quest_named is None:
                # The guide names a quest in prose as often as in a [tag]:
                # "Start X Marks the Spot on Veos" carries no bracket at all.
                # Matched against the RuneLite Quest names, which are a closed
                # authoritative list, as a whole phrase -- an exact lookup, not
                # a similarity search. Informational only: nothing is ticked off
                # a prose mention, because "Dragon Slayer" also appears in
                # sentences that are not about doing Dragon Slayer.
                lowered_raw = step["raw"].lower()
                squashed_raw = squash(step["raw"])
                for display in quest_names_by_length:
                    if display.lower() in lowered_raw:
                        quest_named = quest_written = display
                        stats["quest named in prose"] += 1
                        break
                    # The guide writes quest names without their apostrophes as
                    # often as with: "Ghost's Ahoy", "Dorics Quest", "Gertrudes
                    # Cat", "Witches Potion". Comparing with punctuation
                    # removed is still an exact match against the closed Quest
                    # list, not a similarity search -- and it is 18 quests and
                    # some fifty steps that were finding nothing at all.
                    #
                    # Long names only. Squashing a short one invites a match
                    # inside an unrelated word.
                    if len(squash(display)) >= 10 and squash(display) in squashed_raw:
                        quest_named = quest_written = display
                        stats["quest named in prose"] += 1
                        stats["  its punctuation differing"] += 1
                        break
                else:
                    # The aliases a person wrote for the tags apply to prose
                    # too: "Witches Potion" differs from "Witch's Potion" by a
                    # letter, not a mark, so no amount of squashing reaches it.
                    # Longest first, and only on a word boundary. "Fairytale
                    # Part I" is a substring of "Fairytale Part II", so a step
                    # continuing the second was attached to the first -- and
                    # then marked as completing it.
                    for written, real in sorted(quest_alias_names.items(),
                                                key=lambda row: -len(row[0])):
                        if re.search(re.escape(written.lower()) + r"(?![\w])",
                                     lowered_raw):
                            quest_named, quest_written = real, written
                            stats["quest named in prose"] += 1
                            stats["  via a curated alias"] += 1
                            break
            if quest_named:
                key = quest_directory(quest_named)
                key = quest_step_aliases.get(key, key)
                if key in quest_steps:
                    # Only the key. The step lists live once at guide level --
                    # inlining them here repeated the same few hundred lines
                    # across 174 steps and put 774 KiB into the shipped file.
                    merged["questHelper"] = key
                    used_quest_helpers.add(key)
                    stats["quest step list"] += 1

                    # Whether this step is the quest being done, rather than the
                    # quest being mentioned. A [tag] says so outright; in prose
                    # the verb has to say it. Only these may be ticked off by
                    # the quest's progress moving -- see QuestProgress.
                    said = strip_links(step["raw"])
                    tagged = sum(1 for t in merged.get("tags", []) if t.get("quest"))
                    if is_advice(said):
                        # A line about garlic is not the player doing Fishing
                        # Contest, however the bracket reads.
                        stats["advice, so not the quest being done"] += 1
                        tagged = 99
                    doing = (merged.get("tags")
                             or is_doing_the_quest(said, quest_named)
                             or is_doing_the_quest(said, quest_written))
                    diary_only = (merged.get("diaryTask")
                                  and not is_doing_the_quest(said, quest_named)
                                  and not is_doing_the_quest(said, quest_written))
                    if doing and not diary_only and not is_preparation(said, tagged):
                        merged["questStep"] = True
                        stats["step is the quest being done"] += 1
                        # "Complete Restless Ghost" names the quest and nothing
                        # else, so a target resolved from it came out of the
                        # quest's own title: the NPC called Restless ghost, an
                        # NPC called Children out of Children of the Sun, an
                        # item called Shadow out of Shadow of the Storm, an item
                        # called Meat out of Meat and Greet. A target with ids
                        # outranks Quest Helper, so the step stayed pinned to it
                        # for the whole quest -- the ghost highlighted while the
                        # quest wanted the skull on the coffin.
                        #
                        # Only where the verb's object is the quest. "Talk to
                        # Romeo [Romeo & Juliet]" also has a target inside the
                        # quest's name, and Romeo is exactly who to talk to.
                        target = merged.get("target") or {}
                        if (RE_NAMES_THE_QUEST.match(said) and target.get("ids")
                                and squash(target.get("name"))
                                and squash(target.get("name")) in squash(quest_named)):
                            merged.pop("target", None)
                            stats["target was the quest's own title"] += 1
                    elif doing:
                        stats["step is preparing for a quest, not doing it"] += 1

            # --- the spell that gets you there ------------------------------
            destination_now = merged.get("destination")
            constant = None
            if RE_HOME_TELEPORT.search(step["raw"]):
                # "Home teleport to Lumbridge" is one spell whose destination is
                # fixed, so the place in the text does not choose it. This used
                # to be excluded outright as "some other method", which meant
                # the one spell a new account casts constantly rang nothing.
                constant = "TELEPORT_HOME_STANDARD"
            elif destination_now and "teleport" not in merged and casts_a_spell(step["raw"]):
                # "Teleport to Varrock" names where, not how: on the standard
                # spellbook there is only one answer.
                constant = spells.get(destination_now["name"])

            if constant and constant in spell_widgets:
                merged["spell"] = {
                    "name": constant,
                    "widget": spell_widgets[constant],
                }
                stats["spellbook entry"] += 1

            # --- the way up ---------------------------------------------------
            # A target on an upper floor cannot be walked to, and the plugin's
            # runtime fallback (nearest climbable object) picks the wrong
            # staircase in a building that has several. Where the guide names
            # the quest, Quest Helper already worked out which one.
            target_now = merged.get("target")
            if target_now and quest_named and target_now.get("points"):
                first_point = target_now["points"][0]
                if len(first_point) >= 3 and first_point[2] > 0:
                    approach = approach_for(quest_objects, quest_named, first_point)
                    if approach:
                        merged["approach"] = approach
                        stats["approach from quest-helper"] += 1

            # --- passthrough --------------------------------------------------
            for key in ("dialogue", "urls"):
                if ann.get(key):
                    merged[key] = ann[key]

            if ann.get("collects"):
                merged["collects"] = True
            if merged.get("acquires") and acquisition_blocker(step["raw"], merged):
                merged.pop("acquires", None)
                if merged.get("completion"):
                    merged["completionManual"] = True
                stats["acquired when held"] -= 1
                stats["acquisition kept manual"] += 1

            where = arrival_point(step["raw"], merged)
            if where is not None:
                merged["arrivesAt"] = where
                stats["done on arrival"] += 1

            if step["id"] in item_actions:
                merged["inventoryAction"] = item_actions[step["id"]]

            # --- overrides win ------------------------------------------------
            override = overrides.get(step["id"])
            if override:
                seen_override_keys.add(step["id"])
                apply_override(merged, override)
                stats["override applied"] += 1

            # Named by hand, so whoever else sells it is not offered as well.
            if ((override or {}).get("target") or {}).get("kind") == "npc":
                merged.pop("sellers", None)
            if ann.get("buys") and "items" not in (overrides.get(step["id"]) or {}):
                alternatives = quest_steps.get(merged.get("questHelper"), {}).get("itemAlternatives", {})
                # A quest accepting a substitute does not mean the route asked
                # to buy it (e.g. empty waterskins or a poisoned spear). Require
                # the author's parenthetical to name QH's exact substitute too.
                notes = {n.strip().casefold() for n in re.findall(r"\(([^()]+)\)", step["raw"])}
                alternatives = {k: v["ids"] for k, v in alternatives.items()
                                if any(n.strip().casefold() in notes for n in v["notes"])}
                for item in merged.get("items", []):
                    item["ids"] = sorted({other for primary in item.get("ids", [])
                                          for other in alternatives.get(str(primary), [primary])})
            step["merged"] = merged
            step.pop("annotation", None)

    stale = sorted(set(overrides) - seen_override_keys)
    doc["staleOverrides"] = stale

    # Only the quests some step actually references, stored once.
    # url -> sha256, for the images this build actually saw.
    if args.images.exists():
        hashed = json.loads(args.images.read_text(encoding="utf-8")).get("images", {})
        doc["imageHashes"] = {url: entry["sha256"] for url, entry in hashed.items()}
    else:
        doc["imageHashes"] = {}

    doc["questHelpers"] = {
        key: quest_steps[key] for key in sorted(used_quest_helpers)
    }
    sided = choose_sides(doc)
    if sided:
        print(f"route's side marked  {sided:5}  (dialogue options quest-helper labels)")
    doc["diaryTasks"] = {
        key: diary_task_steps[key] for key in sorted(used_diary_tasks)
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    print(f"landings             {attach_landings(doc, args.curated, transports):5}  (where the ship or teleport sets you down)")
    print(f"crews                {attach_crews(doc, args.curated):5}  (every sailor who runs the trip)")
    borrowed = lend_targets_forward(doc)
    if borrowed:
        print(f"borrowed target      {borrowed:5}  (a bare direction, aimed at the next step)")

    before_starts = demote_before_starts(doc, quest_steps, quest_step_aliases)
    print(f"supplies before start {before_starts:3}")
    print(f"supplies, by hand    {demote_supplies(doc, args.curated):5}  (quest helper stays shut for these)")
    inherited = carry_quest_into_substeps(doc)
    if inherited:
        print(f"quest carried down   {inherited:5}  (a sub-step of a step doing a quest)")

    # Before the span and boundary passes: both read questStep.
    demoted = demote_fetches_to_preparation(doc)
    if demoted:
        print(f"fetch, not the quest {demoted:5}  (a bracket saying what the item is for)")

    continued = attach_continuations(doc)
    print(f"explicit continuations {continued:3}  (immediately preceding sibling quest)")

    spanned = carry_quest_across_its_span(doc)
    if spanned:
        print(f"quest carried across {spanned:5}  (between starting a quest and finishing it)")

    boundaries = pin_quest_boundaries(doc, quest_steps, quest_step_aliases)
    milestones = pin_explicit_milestones(doc, quest_steps, quest_step_aliases)
    print(f"explicit quest starts {milestones['start']:3}")
    print(f"quest item milestones {milestones['items']:3}")
    print(f"unresolved item stops {len(milestones['unresolved']):3}")

    print(f"conversations ended {pin_conversations(doc, quest_steps, quest_step_aliases):5}"
          "  (done when the quest stops wanting that npc)")

    print(f"explicit quest side tasks {attach_quest_side_tasks(doc):3}")

    # Overrides again, last. The file says "merged last, always wins" and until
    # now that was only true of the fields settled inside the step loop: the
    # three quest passes and the boundary pass all run after it, so a hand-set
    # questDoneAt or questDoneAtPanel was computed over and lost. Those are
    # exactly the fields a person has to set by hand, because they are the ones
    # no rule can derive.
    for section in doc["sections"]:
        for step in section["steps"]:
            override = overrides.get(step["id"])
            if override:
                if any(override.get(f) for f in ("questStopItems", "questStopValue", "questStopCondition", "questStopUnresolved")):
                    for field in ("questDoneAt", "questDoneAtPanel", "questCompletes",
                                  "questStopUnresolved", "questStartOnly", "questStopItems", "questStopValue", "questStopCondition"):
                        step["merged"].pop(field, None)
                if any(field in override for field in (
                        "questDoneAt", "questDoneAtPanel", "questCompletes")):
                    # A human-authored boundary wins over generated item goals
                    # too; leaving an unresolved flag would silently disable it.
                    step["merged"].pop("questStopItems", None)
                    step["merged"].pop("questStopUnresolved", None)
                    step["merged"].pop("questStartOnly", None)
                apply_override(step["merged"], override)
    print(f"drops to mark        {attach_pick_ups(doc, args.curated):5}")
    spawns_by_hand = {step_id for step_id, row in overrides.items() if row.get("spawns")}
    print(f"far ground items     {keep_nearby_spawns(doc, spawns_by_hand):5}"
          "  (lying nowhere near the steps around them)")
    print(f"quests to complete   {attach_quest_finishes(doc, args.curated, args.quests):5}"
          "  (waits for the game to report the quest complete)")
    print(f"diary dialogue       {attach_diary_dialogue(doc, args.curated):5}"
          "  (options quest-helper picks in diary conversations)")
    print(f"item goals           {attach_item_goals(doc, args.curated):5}  (done when what is carried proves it)")
    print(f"setup steps          {attach_by_step(doc, args.curated, 'setup_steps.yaml', 'setup', 'setup'):5}"
          "  (slots, toggles, PIN, spellbook)")
    print(f"bank plans           {attach_by_step(doc, args.curated, 'bank_plans.yaml', 'plans', 'bankPlan'):5}"
          "  (what to take out and put away)")
    print(f"  done by depositing {attach_bank_goals(doc, args.curated):5}")
    print(f"to wear              {attach_wear(doc, args.curated):5}  (off the withdraw list, onto the player)")
    print(f"items to use         {attach_item_use(doc, args.curated):5}  (every ingredient, and what it is used on)")
    print(f"stairs to somebody   {attach_by_step(doc, args.curated, 'stairs.yaml', 'steps', 'approach'):5}  (traced on the map)")
    print(f"done when            {attach_by_step(doc, args.curated, 'done_when.yaml', 'steps', 'doneWhen'):5}"
          "  (arrived, talked, killed, made)")
    print(f"fairy ring codes     {attach_fairy_rings(doc, args.curated):5}")
    print(f"several journeys     {attach_journeys(doc, args.curated):5}  (teleport, then a portal, then a walk)")
    print(f"quizzes              {attach_by_step(doc, args.curated, 'quizzes.yaml', 'steps', 'quiz'):5}  (the answer to ring)")
    print(f"things to make       {attach_by_step(doc, args.curated, 'makes.yaml', 'steps', 'makes'):5}"
          "  (what to pick in the menu)")
    print("menu buttons, slayer ", *attach_menus(doc, args.curated, json.loads(
        (REPO / "build" / "ids.json").read_text(encoding="utf-8"))["interface"]))
    print(f"any bank will do     {attach_any_bank(doc, args.curated):5}")
    print("bank to walk to      {:5}  (and the nearest one for {} more)".format(*attach_bank_spots(doc, args.curated)))
    print(f"to have on you       {attach_by_step(doc, args.curated, 'bring.yaml', 'steps', 'bring'):5}"
          "  (banked by the guide and never asked for again)")
    print(f"minigame teleports   {attach_by_step(doc, args.curated, 'minigame_teleports.yaml', 'steps', 'minigame'):5}"
          "  (which one to pick in the menu)")
    print(f"tips                 {attach_by_step(doc, args.curated, 'tips.yaml', 'tips', 'tip'):5}"
          "  (nothing to do, so they tick themselves)")
    print(f"left to the player   {attach_by_step(doc, args.curated, 'tips.yaml', 'optional', 'advice'):5}"
          "  (worth doing only when it suits)")
    print(f"agility courses      {attach_courses(doc, args.curated):5}  (the next obstacle to click)")
    print(f"quest parts to run   {attach_by_step(doc, args.curated, 'quest_run.yaml', 'steps', 'questRun'):5}"
          "  (which of quest helper's quests a step belongs to)")
    # A verified override can attach a helper that prose resolution missed.
    # Build the shipped helper set from FINAL references, not only the earlier
    # name matcher, or such a step carries a dangling key and guides nowhere.
    for section in doc["sections"]:
        for step in section["steps"]:
            for field in ("questHelper", "questContext"):
                key = step["merged"].get(field)
                if key:
                    if key not in quest_steps:
                        raise ValueError(f"Unknown {field} {key!r} on {step['id']}")
                    doc["questHelpers"][key] = quest_steps[key]
    # Substitute metadata is a build-time join, not a runtime requirement.
    doc["questHelpers"] = {key: {k: v for k, v in helper.items() if k != "itemAlternatives"}
                           for key, helper in doc["questHelpers"].items()}
    drops = quest_drops(args.curated)
    print(f"quest marks          {attach_quest_marks(doc['questHelpers'], args.curated, json.loads((REPO / 'build' / 'ids.json').read_text(encoding='utf-8'))['interface']):5}"
          "  (words alone in quest helper, now with something to point at)")
    # Inventory interaction metadata is separate from NPC/object map icons and
    # from carried requirements. Read from the earlier, exact-resolution stage.
    attach_inventory_interactions(doc["questHelpers"], action_doc.get("questActions", {}), drops)
    attach_inventory_interactions(doc["diaryTasks"], action_doc.get("questActions", {}), drops)
    unresolved_goals = [{"id": s["id"], "quest": s["merged"].get("questHelper"), "text": s["raw"]}
                        for section in doc["sections"] for s in section["steps"]
                        if s["merged"].get("questStopUnresolved")]
    (args.out.parent / "quest-milestones-unresolved.json").write_text(
        json.dumps(unresolved_goals, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"manual goals after author overrides: {len(unresolved_goals)}")
    print("inferred boundaries before explicit milestones / final human overrides:")
    print(f"quest boundaries     {boundaries['questDoneAt']:5}  (knows the value it is done at)")
    print(f"                     {boundaries['questDoneAtPanel']:5}  (hands over at quest-helper's last step)")
    print(f"                     {boundaries['questCompletes']:5}  (ends when the quest does)")
    print(f"                     {boundaries['no boundary']:5}  (no successor to measure to)")

    args.out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    for label, count in sorted(stats.items()):
        print(f"  {count:5d}  {label}")

    if stale:
        print(f"\nWARNING: {len(stale)} override key(s) no longer match any step.")
        print("The wiki text almost certainly changed under them:")
        for key in stale:
            print(f"  {key}")

    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
