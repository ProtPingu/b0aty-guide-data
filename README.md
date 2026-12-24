# Guide data for Pingu's B0aty HCIM Guide v3

> **Looking for the plugin?** It is here:
> **[Pingu's B0aty HCIM Guide v3](https://github.com/ProtPingu/b0aty-hcim-guide-v3)**.
> You do not need anything from this page to use it.

This repo holds the guide's data: every step of
[B0aty's HCIM Guide V3](https://oldschool.runescape.wiki/w/Guide:B0aty_HCIM_Guide_V3),
plus what the plugin needs to guide you through it, such as locations, NPCs,
items, dialogue options and how to tell that a step is done.

The scripts here read the guide from the OSRS Wiki, add that information and
write one file, `dist/guide.json`, which ships inside the plugin. The guide's
own words are never changed.

This is Dev Pingu's version of
[Previn's b0aty-guide-data](https://github.com/previns/b0aty-guide-data).

## Found a wrong location or step?

Please report it on the
[plugin's issues page](https://github.com/ProtPingu/b0aty-hcim-guide-v3/issues)
with the bank number, the step's text and a screenshot if you can.

If the guide's wording itself is wrong, that has to be fixed on the
[wiki page](https://oldschool.runescape.wiki/w/Guide:B0aty_HCIM_Guide_V3).

## What is in here

| Folder | What it holds |
| --- | --- |
| `curated/` | Information added and checked by hand: locations, finish rules, bank lists, items to pick up |
| `pipeline/` | The scripts that build the data |
| `dist/` | The finished `guide.json` |
| `pinned/` | Fixed copies of reference data the build uses |
| `tests/` | Checks that the data is right |

## Working on it

You need Python 3.12 or newer.

```
pip install -r requirements.txt
python pipeline/refresh.py --dry-run
```

`--dry-run` lists the build steps without running them. Some of them need the
Quest Helper source and a RuneLite jar as well; [CLAUDE.md](CLAUDE.md) explains
the whole build.

## Credits

- **[B0aty](https://twitch.tv/b0aty)** and the **[OSRS Wiki](https://oldschool.runescape.wiki)**'s
  contributors, for the guide.
- **Previn**, who made the original data and scripts.
- **Dev Pingu**, developer of this version.
- **[Quest Helper](https://github.com/Zoinkwiz/quest-helper)** by Zoinkwiz and
  **[Shortest Path](https://github.com/Skretzo/shortest-path)** by Skretzo, for
  location and route data.

Guide text is under CC BY-NC-SA. See [NOTICE.md](NOTICE.md) for where everything
comes from and its licence.
