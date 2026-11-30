<p align="center"><img src="art/NetherscapeNavigatorIcon.png" width="160" alt="Netherscape Navigator icon"></p>

# Netherscape Navigator

*The Nether's finest browser.*

A live map of **WoW Forever** in a web page, for a second monitor on Linux. It shows
where you are, your quests and objectives, and the townsfolk nearby, on a zoomable
world map built from the game's own art. WoW stays in a normal window on your main
screen, so you don't need to stretch the game window across both monitors.

By [witchyscripts](https://github.com/witchyscripts).

## Features

- **A seamless, zoomable world map**, in the style of OpenMap's: the continent map
  when zoomed out, then fully revealed zone maps fading in as you zoom, then the
  game's minimap terrain for close-up detail. Includes Forever's new zones (Mount
  Hyjal, Zephras Isle, Darkspear Islands, Riverglades, Shen'dralas).
- **You**: an arrow showing where you are and which way you face. It turns red in
  combat and grey when dead.
- **Caves**: Blizzard's old cave maps (39 of them), drawn where they lie once you
  zoom in near one.
- **Your quest log** under the map. Click a quest to open it on Wowhead. On the map,
  each quest gets its own colour:
  - dots for where to kill, loot or click things for unfinished objectives
  - a shaded circle for the game's own quest area
  - a yellow **?** where to turn completed quests in
  Click a quest's colour dot to hide or show its markers.
- **Townsfolk**: flight masters, innkeepers, your class trainers, profession
  trainers, vendors, repair, bankers, auctioneers, stable masters, battlemasters and
  spirit healers, using the in-game icons and filtered to your faction.
- **Library books**: all 38 WoW Forever library book locations. Books your character
  has handed in are ticked off and books in your bags or bank are marked, live as you play.
- **A tray icon** showing whether the map is live, with open/restart actions.

Controls: scroll to zoom, drag to pan, double-click to zoom in. **◎ Follow me** keeps
you centred. **Kalimdor / Eastern Kingdoms** jump to a whole continent. **☰ Toggles**
turns caves, each quest, library books and each kind of townsfolk on or off.

## How it works

WoW addons can't send data out of the game, so Netherscape Navigator reads it off the
screen:

1. **The addon** draws a hairline of coloured squares (2 pixels tall) along the
   top-left edge of the WoW window. The colours encode your position, facing,
   combat/dead state, quest log and library books. 16 grey reference squares let the
   reader correct for gamma, brightness and contrast settings. To keep it calm, the
   squares only change when you move, and the quest log part (about 440 pixels long)
   only appears for a few seconds after something changes, plus a brief refresh every
   15 seconds. The rest of the time the strip is about 50 pixels long.
2. **`mapview.py`** finds the WoW window, screenshots just that strip about 15 times a
   second, decodes it, and serves the web page at `http://127.0.0.1:8777/`.
3. **Townsfolk** don't change, so they don't go through the strip. After login the
   addon exports them from Questie's database into its saved variables (written on
   `/reload` or logout), and the server reads that file.

It only *reads* the screen. It never presses keys, moves your character or sends
anything to the game.

> **Use at your own risk.** Reading your own screen is the same technique some
> popular companion tools use, and Blizzard's enforcement targets tools that automate
> input. But this isn't an approved or official tool, and Blizzard is the final
> judge of its Terms of Service.

## Requirements

- **Linux** with the **MangoWC** Wayland compositor. The window is found with Mango's
  `mmsg`; other wlroots compositors would need a small change to `find_wow()` in
  `mapview.py`.
- **WoW Forever**, running through Wine/Battle.net in a normal window (not
  exclusive fullscreen).
- `grim`, Python 3 with **Pillow**.
- For the tray icon: PyGObject with GTK 3 and **libayatana-appindicator**, and a tray
  that supports StatusNotifierItem.
- In game: **[Questie](https://github.com/Questie/Questie)** for townsfolk.
  OpenMap is only needed if you rebuild the map data.

## Install

```sh
git clone https://github.com/witchyscripts/NetherscapeNavigator.git
cd NetherscapeNavigator
tools/install.sh
```

The script copies the addon into WoW's `Interface/AddOns`, then sets up two systemd
user services that start with your desktop session: the server and the tray icon.

If WoW isn't in `~/Games/battlenet/drive_c/Program Files (x86)/World of Warcraft/_forever_`,
point the script at your `_forever_` folder:

```sh
NETHERSCAPE_WOW_DIR="/path/to/World of Warcraft/_forever_" tools/install.sh
```

Then **fully restart WoW** (a `/reload` doesn't load new addons) and open
**http://127.0.0.1:8777/**. About 10 seconds after you log in, the addon says it has
exported your townsfolk. Type `/reload` once to save them.

The first time you look at each zone, its art is downloaded from wago.tools one file
at a time (it limits download speed). To fetch every zone, cave and overlay up front
(about 670 images, roughly 10–20 minutes), run `python3 tools/prewarm.py` while the
server is running.

## In game

- `/netherscape` or `/nav`: hide or show the strip. The map stops updating while it's
  hidden, and also while the UI is hidden with Alt+Z.
- `/nav size 1`, `2` or `4`: the strip's square size in pixels (default 2). Use 4 if
  the map has trouble reading it, 1 for the least visible strip.
- `/nav export`: rebuild the townsfolk list, then `/reload` to save it. This happens
  automatically when your class, faction or Questie version changes.
- Keep the top-left corner of the screen clear of other addons' frames.

## Running it

- Restart: `systemctl --user restart netherscape-navigator`
- Logs: `journalctl --user -u netherscape-navigator`
- Turn off: `systemctl --user disable --now netherscape-navigator netherscape-navigator-tray`

If the page says...
- **"WoW window not visible"**: WoW isn't running, or is on another workspace.
- **"Netherscape Navigator strip not found"**: the addon isn't enabled, the UI is
  hidden, or something covers the top-left corner.
- **"reader not running"**: the service has stopped; restart it.

## Where the data comes from

| What | Source | Stored |
|---|---|---|
| Zone, continent and cave maps, area overlays, minimap terrain, icons | The game's own textures, by file ID from [wago.tools](https://wago.tools) (WoW Forever = product `wowf`) | Downloaded at run time to `~/.cache/wow-mapview/` |
| Zone positions and overlays | WoW Forever's map tables, via wago.tools | `zones.json` |
| Cave positions, minimap tile list | OpenMap's data tables | `zones.json`, `minimap.json` |
| Quest objective and turn-in locations | [Wowhead](https://www.wowhead.com) quest, item, NPC and object pages | Downloaded at run time, cached 2 weeks |
| Position, quest log, quest areas | The game, through the addon's strip | Live |
| Townsfolk | Questie's NPC database, through the addon's saved variables | `WTF/.../SavedVariables/NetherscapeNavigator.lua` |
| Library book locations | Compiled from [foreverchanges.pro](https://foreverchanges.pro/library-books) and [Zockify](https://www.zockify.com/forever/library-books/); IDs from Wowhead | `books.json` (run `tools/build_books.py` after editing) |
| Which books you have | The game (turn-in quests completed, items held), through the addon's strip | Live |
| Book icons | Wowhead's icon CDN | Downloaded at run time, cached |

No Blizzard artwork is included in this repository. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Files

- `addon/NetherscapeNavigator/`: the WoW addon.
- `mapview.py`: the screen reader and web server.
- `web/index.html`: the page.
- `tray/`: the tray icon program and its icons.
- `art/NetherscapeNavigatorIcon.png`: the original icon. The tray icons, the page's
  tab icon and the addon's `icon.png` are made from it.
- `tools/install.sh`: installs the addon and services.
- `tools/build_data.py`: rebuilds `zones.json` and `minimap.json` (needs OpenMap
  installed). Rerun it after a game patch or OpenMap update.
- `tools/prewarm.py`: downloads all map art into the cache.
- `books.json`: library book names, IDs and locations.
- `tools/build_books.py`: regenerates the addon's `Books.lua` from `books.json`.

## Credits

- **OpenMap**: the seamless-map idea, plus the cave and minimap data tables (MIT).
- [Questie](https://github.com/Questie/Questie): the NPC database behind townsfolk.
- [Wowhead](https://www.wowhead.com): quest objective locations.
- [foreverchanges.pro](https://foreverchanges.pro/library-books) and
  [Zockify](https://www.zockify.com/forever/library-books/): library book location guides.
- [wago.tools](https://wago.tools): access to the game's data tables and files.

## License

[MIT](LICENSE) © witchyscripts. World of Warcraft is a trademark of Blizzard
Entertainment. This project is not affiliated with or endorsed by Blizzard.
