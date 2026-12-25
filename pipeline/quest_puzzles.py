"""Puzzles whose answer the game's own vars give away, solved one click at a time.

Quest Helper (BSD-2-Clause, see NOTICE.md) works each of these out in code of its own: the
"Solve the dice challenge." in the guide's data was only the words around it. Each solver here
returns the branches of that instruction, first match wins, in the shape of its other branches.
"""
from __future__ import annotations


def var(varbit, value, op="=="):
    return {"var": {"kind": "varbit", "id": varbit, "value": value, "op": op}}


def branch(kind, text, when, ids=None, point=None, widgets=None):
    row = {"kind": kind, "constant": None, "point": point, "text": text, "when": when}
    if ids:
        row["ids"] = ids
    if widgets:
        row["widgets"] = widgets
    return row


# Lunar Diplomacy, NumberChallenge: varbit 2417 says which pair to press, 2421 how many are pressed.
NUMBERS = {0: (16619, 1783, 5062), 1: (16620, 1786, 5065), 2: (16621, 1787, 5063), 3: (16622, 1786, 5061),
           4: (16623, 1784, 5060), 5: (16624, 1781, 5061), 6: (16625, 1780, 5063), 7: (16626, 1781, 5065),
           8: (16627, 1782, 5066), 9: (16628, 1784, 5067)}
PAIRS = [(7, 9), (3, 7), (6, 7), (1, 5), (2, 0), (4, 5), (1, 6), (3, 4), (3, 4), (3, 6), (3, 1), (8, 9),
         (4, 8), (5, 1), (5, 4), (5, 1)]


def numbers():
    rows = []
    for case, pair in enumerate(PAIRS):
        for pressed, number in enumerate(pair):
            i, x, y = NUMBERS[number]
            rows.append(branch("object", f"Press the {number}.",
                               {"all": [var(2417, case), var(2421, 0, "!=" if pressed else "==")]}, [i], [x, y, 2]))
    return rows


# MimicChallenge: 2419 is whether the man is showing an emote, 2420 which one. The sprite is its picture.
EMOTES = {1: ("Cry", 705), 2: ("Bow", 703), 3: ("Dance", 710), 4: ("Wave", 708), 5: ("Think", 702)}
EMOTE_TAB = 14155778     # InterfaceID.Emote.CONTENTS


def emote(sprite):
    return {"interface": EMOTE_TAB, "children": True, "sprite": sprite}


def mimic():
    return [branch("npc", f"Do the {name} emote.", {"all": [var(2419, 0, "!="), var(2420, value)]},
                   [784], None, [emote(sprite)]) for value, (name, sprite) in EMOTES.items()]


# ChanceChallenge: 2411 is the total asked for. Each die has two faces and a varbit for which is up.
DICE = [(2399, 17019, 1735, 5064, "centre west", (1, 6)), (2404, 17024, 1737, 5063, "centre east", (6, 1)),
        (2403, 17023, 1732, 5067, "north west", (5, 2)), (2400, 17020, 1732, 5060, "south west", (2, 5)),
        (2402, 17022, 1739, 5067, "north east", (4, 3)), (2401, 17021, 1739, 5060, "south east", (3, 4))]

TOTALS = {12: (1, 1, 2, 2, 3, 3), 13: (1, 1, 2, 2, 3, 4), 14: (1, 1, 2, 2, 4, 4), 15: (1, 1, 2, 5, 3, 3),
          16: (1, 1, 2, 5, 3, 4), 17: (1, 1, 2, 5, 4, 4), 18: (1, 1, 5, 5, 3, 3), 19: (1, 1, 5, 5, 3, 4),
          20: (1, 1, 5, 5, 4, 4), 21: (1, 6, 2, 5, 3, 4), 22: (1, 6, 2, 5, 4, 4), 23: (1, 6, 5, 5, 3, 3),
          24: (1, 6, 5, 5, 3, 4), 25: (1, 6, 5, 5, 4, 4), 26: (6, 6, 2, 5, 3, 4), 27: (6, 6, 2, 5, 4, 4),
          28: (6, 6, 5, 5, 3, 3), 29: (6, 6, 5, 5, 3, 4), 30: (6, 6, 5, 5, 4, 4)}


def dice():
    rows = []
    for at, (varbit, i, x, y, name, faces) in enumerate(DICE):
        for up in (0, 1):
            wrong = [var(2411, total) for total, want in sorted(TOTALS.items()) if want[at] != faces[up]]
            if wrong:
                rows.append(branch("object", f"Flip the {name} die.",
                                   {"all": [var(varbit, 0, "!=" if up else "=="), {"any": wrong}]}, [i], [x, y, 2]))
    return rows


# TaverleyBalloonFlight: 2884 is the screen, 2882 how far along it, 2883 the height. The next
# column's height is known, so the button is whichever closes the gap.
FLIGHT = [[5, 7, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 6, 6, 6, 5, 5, 5, 5, 5, 5],
          [5, 5, 6, 6, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 8, 8, 8, 8, 8, 8],
          [8, 8, 8, 8, 8, 8, 8, 8, 8, 6, 5, 5, 5, 5, 6, 6, 6, 6, 6, 5, 5]]
CONTROLS = 471 << 16


def balloon():
    rows = []
    for height in sorted({h for screen in FLIGHT for h in screen}):
        here = {"any": [{"all": [var(2884, screen + 1), var(2882, column - 1)]}
                        for screen, columns in enumerate(FLIGHT) for column, h in enumerate(columns)
                        if column and h == height]}
        for text, button, op, now in (("Press relax.", 27, "==", height), ("Burn a log.", 24, "==", height - 1),
                                      ("Drop a sandbag.", 17, "<", height - 1), ("Pull the brown rope.", 6, "==", height + 1),
                                      ("Pull the red rope.", 9, ">", height + 1)):
            rows.append(branch("walk", text, {"all": [here, var(2883, now, op)]}, widgets=[{"interface": CONTROLS | button}]))
    return rows


# Dream Mentor, CyrisusArmourSet: what he wants to wear follows the player's own best style.
# Per slot: the varbit of what he has been given, then the value it takes, the item and its name.
SLOTS = (3627, 3628, 3629, 3630, 3631)
OUTFITS = {
    "melee": [(15, 1149, "dragon med helm"), (2, 4712, "Ahrim's robetop"), (27, 4714, "Ahrim's robeskirt"),
              (30, 2577, "ranger boots"), (19, 4151, "abyssal whip")],
    "ranged": [(16, 3385, "splitbark helm"), (3, 4736, "Karil's leathertop"), (26, 4970, "Torag's platelegs"),
               (31, 4129, "adamant boots"), (21, 861, "magic shortbow")],
    "magic": [(17, 2581, "Robin Hood hat"), (1, 3140, "dragon chainbody"), (28, 2497, "black d'hide chaps"),
              (29, 6920, "infinity boots"), (20, 4675, "ancient staff")],
}
CHEST = 17039402         # InterfaceID.DreamArmour.BANK_LAYER


def cyrisus():
    return [branch("walk", f"Give Cyrisus the {name}.", {"all": [{"strongest": style}, var(varbit, value, "!=")]},
                   widgets=[{"interface": CHEST, "children": True, "item": item}])
            for style, outfit in OUTFITS.items() for varbit, (value, item, name) in zip(SLOTS, outfit)]


# While Guthix Sleeps, HerblorePuzzle: eight statues, each asking for one of thirteen dolmens. Varbits
# 10860 to 10867 say which; the statue's own varbit reads 3 or 35 once made (balance: 15).
STATUES = [(10868, (4041, 4454), "north-west path"), (10869, (4037, 4419), "west path"),
           (10913, (4040, 4375), "south-west path, up the north branch"),
           (10924, (4091, 4374), "south-west path, down the south branch"),
           (10925, (4101, 4468), "north-east path"), (10926, (4142, 4469), "east path"),
           (10927, (4153, 4450), "south-east path, up the north branch"),
           (10928, (4151, 4421), "south-east path, down the south branch")]
DOLMENS = [("agility", 53640, {"toadflax": 2998, "toad's legs": 2152}), ("energy", 53644, {"harralander": 255, "chocolate dust": 1975}),
           ("restoration", 53646, {"harralander": 255, "red spiders' eggs": 223}), ("attack", 53648, {"guam leaf": 249, "eye of newt": 221}),
           ("strength", 53650, {"tarromin": 253, "limpwurt root": 225}), ("defence", 53652, {"ranarr weed": 257, "white berries": 239}),
           ("combat", 53654, {"harralander": 255, "goat horn dust": 9736}), ("ranged", 53656, {"dwarf weed": 267, "wine of zamorak": 245}),
           ("prayer", 53658, {"ranarr weed": 257, "snape grass": 231}), ("hunter", 53660, {"avantoe": 261, "kebbit teeth dust": 10111}),
           ("fishing", 53662, {"avantoe": 261, "snape grass": 231}), ("magic", 53664, {"lantadyme": 2481, "potato cactus": 3138}),
           ("balance", 53642, {"harralander": 255, "red spiders' eggs": 223, "garlic": 1550, "silver dust": 7650})]
MADE = (3, 35, 15)


def dolmens():
    made = [{"any": [var(done, value) for value in MADE]} for done, _, _ in STATUES]
    table = branch("object", "Use all the dolmens on the stone table in the middle of the area.",
                   {"all": made}, [54083], [4076, 4437, 0])
    table["inventoryHighlightIds"] = list(range(29539, 29552))
    rows = [table]
    for at, (done, (x, y), where) in enumerate(STATUES):
        for kind, (name, statue, needs) in enumerate(DOLMENS):
            row = branch("object", f"Use {', '.join(needs)} on the {name} statue on the {where}.",
                         {"all": [var(10860 + at, kind + 1)] + [var(done, value, "!=") for value in MADE]},
                         [statue, statue + 1], [x, y, 0])
            row["items"] = [{"name": need.capitalize(), "count": 1, "ids": [i]} for need, i in needs.items()]
            row["inventoryHighlightIds"] = list(needs.values())
            rows.append(row)
    return rows


SOLVERS = {"numbers": numbers, "mimic": mimic, "dice": dice, "balloon": balloon, "cyrisus": cyrisus, "dolmens": dolmens}
