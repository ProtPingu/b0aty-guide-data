"""The ladders, stairs and exits that lead back outside, for the plugin.

    python pipeline/ways_out.py <shortest-path jar> <plugin resources>/ways-out.tsv

"Head north to Draynor" read in a basement needs the ladder before it needs the
road, and the nearest ladder is not always one that goes out. Shortest Path
(BSD-2-Clause, see NOTICE.md) records where each one leads and which tiles join
up, so every row written here is checked: from the patch of floor it stands on,
it is a step along the shortest way outside.

Left out: anything with a requirement, and anything that is not simply climbed,
walked or gone through. Exits that come up in the Wilderness are written, so
that the plugin can tell them apart and avoid them.
"""
from __future__ import annotations

import sys
import zipfile
from collections import defaultdict, deque

SURFACE_END = 4160      # nothing outdoors is this far north, Prifddinas aside
WORDS = ("climb", "walk-up", "walk-down", "exit", "leave", "enter", "open", "go-up",
         "go-down", "go-through", "ascend", "descend", "pass-through", "crawl",
         "squeeze-through", "bottom-floor")


# Not in Shortest Path's table, since each leads back to whoever sent the player in. Aubury stands for all of
# them: he sends most of the guide's visits. Tiles read from the game's map, object 34825.
ESSENCE_MINE = [(stand, (3253, 3401, 0), "Use Portal 34825") for stand in
                ((2886, 4849, 0), (2890, 4812, 0), (2931, 4853, 0), (2932, 4816, 0))]


def prifddinas(p):
    return 3136 <= p[0] < 3392 and 5952 <= p[1] < 6208


def underground(p):
    return p[1] >= SURFACE_END and not prifddinas(p)


def outside(p):
    return p[2] == 0 and not underground(p)


def read(text):
    for line in text.splitlines()[1:]:
        cells = line.split("\t")
        if line.startswith("#") or len(cells) < 7:
            continue
        try:
            start, end = (tuple(map(int, c.split())) for c in cells[:2])
        except ValueError:
            continue
        if len(start) == len(end) == 3:
            yield start, end, cells[2].strip(), any(c.strip() for c in cells[3:8])


class Floor:
    """Shortest Path's collision map: four bits a tile, the first two open north and east."""

    def __init__(self, jar):
        self.maps = {}
        with jar.open("collision-map.zip") as raw, zipfile.ZipFile(raw) as inner:
            for name in inner.namelist():
                if "/" in name:         # the sea, for boats
                    continue
                x, y = map(int, name.split("_"))
                self.maps[x, y] = inner.read(name)
        self.joins = defaultdict(set)
        self.patch = {}

    def bit(self, x, y, z, flag):
        data = self.maps.get((x >> 6, y >> 6))
        if data is None:
            return False
        at = (z * 4096 + (y & 63) * 64 + (x & 63)) * 4 + flag
        return at >> 3 < len(data) and bool(data[at >> 3] >> (at & 7) & 1)

    def around(self, p):
        x, y, z = p
        if self.bit(x, y, z, 0):
            yield x, y + 1, z
        if self.bit(x, y - 1, z, 0):
            yield x, y - 1, z
        if self.bit(x, y, z, 1):
            yield x + 1, y, z
        if self.bit(x - 1, y, z, 1):
            yield x - 1, y, z
        yield from self.joins.get(p, ())

    def patch_of(self, start):
        """Which connected piece of floor a tile is on, doors counted as open."""
        if start not in self.patch:
            self.patch[start] = start
            queue = deque([start])
            while queue:
                for n in self.around(queue.popleft()):
                    if n not in self.patch and not outside(n):
                        self.patch[n] = start
                        queue.append(n)
        return self.patch[start]


def build(jar_path):
    jar = zipfile.ZipFile(jar_path)
    rows = list(read(jar.read("transports/transports.tsv").decode("utf-8")))
    floor = Floor(jar)
    for a, b, _, _ in rows:
        if a[2] == b[2] and max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 3:
            floor.joins[a].add(b)
            floor.joins[b].add(a)
    ways = [(a, b, act) for a, b, act, needs in rows
            if not outside(a) and not needs and act.lower().startswith(WORDS)
            and act.split()[-1].isdigit()
            and not (a[2] == b[2] and max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 3)]
    into = defaultdict(set)
    hops, queue = {}, deque()
    for a, b, _ in ways:
        here = floor.patch_of(a)
        if outside(b):
            if here not in hops:
                hops[here] = 1
                queue.append(here)
        else:
            into[floor.patch_of(b)].add(here)
    while queue:
        at = queue.popleft()
        for before in into[at]:
            if before not in hops:
                hops[before] = hops[at] + 1
                queue.append(before)
    kept = [(a, b, act) for a, b, act in ways
            if (0 if outside(b) else hops.get(floor.patch_of(b), 99)) + 1 == hops.get(floor.patch_of(a))]
    return kept, floor, hops


if __name__ == "__main__":
    kept, _, _ = build(sys.argv[1])
    kept += ESSENCE_MINE
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as out:
        out.write("# Derived from Skretzo/shortest-path transports.tsv and collision-map.zip\n"
                  "# as published on the Plugin Hub in December 2026.\n"
                  "# Ways out of basements, dungeons and upper floors only.\n"
                  "# BSD-2-Clause; see NOTICE.md.\n")
        for a, b, act in sorted(set(kept)):
            out.write("%d %d %d\t%d %d %d\t%s\n" % (*a, *b, act))
    print(len(set(kept)), "ways out")
