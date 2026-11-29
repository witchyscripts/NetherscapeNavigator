#!/usr/bin/env python3
"""Build zones.json / minimap.json for MapView.

Inputs: wago.tools DB2 CSVs for the Forever client (branch wowf) and OpenMap's generated
data files (Caves.lua, Minimap.lua) from the installed addon.
Plane coords: x = -worldY (east), y = -worldX (south); rect = [left, top, right, bottom] in yards.
"""
import csv, io, json, os, re, sys, urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WOW_DIR = os.path.expanduser(os.environ.get(
    "NETHERSCAPE_WOW_DIR", "~/Games/battlenet/drive_c/Program Files (x86)/World of Warcraft/_forever_"))
OPENMAP = os.path.join(WOW_DIR, "Interface", "AddOns", "OpenMap", "Data", "Forever")
UA = {"User-Agent": "Mozilla/5.0"}


def table(name):
    url = f"https://wago.tools/db2/{name}/csv?branch=wowf"
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return list(csv.DictReader(io.StringIO(r.read().decode("utf-8"))))


def plane_rect(min_x, min_y, max_x, max_y):
    return [round(-max_y, 2), round(-max_x, 2), round(-min_y, 2), round(-min_x, 2)]


uimap = {int(r["ID"]): r for r in table("UiMap")}
assign = table("UiMapAssignment")
x_art = {int(r["UiMapID"]): int(r["UiMapArtID"]) for r in table("UiMapXMapArt") if r["PhaseID"] == "0"}
tiles = {}
for r in table("UiMapArtTile"):
    if r["LayerIndex"] == "0":
        tiles.setdefault(int(r["UiMapArtID"]), []).append([int(r["RowIndex"]), int(r["ColIndex"]), int(r["FileDataID"])])

# explorable overlays ("fog of war"): per map art, each with its offset/size on the 1002x668 art
overlay_tiles = {}
for r in table("WorldMapOverlayTile"):
    if r["LayerIndex"] == "0":
        overlay_tiles.setdefault(int(r["WorldMapOverlayID"]), []).append(
            [int(r["RowIndex"]), int(r["ColIndex"]), int(r["FileDataID"])])
overlays_by_art = {}
for r in table("WorldMapOverlay"):
    oid = int(r["ID"])
    if oid not in overlay_tiles:
        continue
    overlays_by_art.setdefault(int(r["UiMapArtID"]), []).append({
        "id": oid, "w": int(r["TextureWidth"]), "h": int(r["TextureHeight"]),
        "x": int(r["OffsetX"]), "y": int(r["OffsetY"]), "tiles": sorted(overlay_tiles[oid])})

zones = {}
for r in assign:
    if not (r["UiMin_0"] == "0" and r["UiMin_1"] == "0" and r["UiMax_0"] == "1" and r["UiMax_1"] == "1"):
        continue
    u = int(r["UiMapID"])
    if u in zones or u not in uimap:
        continue
    rect = plane_rect(float(r["Region_0"]), float(r["Region_1"]), float(r["Region_3"]), float(r["Region_4"]))
    area = int(r["AreaID"]) or None
    art = tiles.get(x_art.get(u), [])
    zones[u] = {"name": uimap[u]["Name_lang"], "type": int(uimap[u]["Type"]), "area": area,
                "map": int(r["MapID"]), "rect": rect, "city": bool(area) and rect[2] - rect[0] < 1500,
                "tiles": sorted(art), "overlays": overlays_by_art.get(x_art.get(u), [])}
for u, r in uimap.items():
    zones.setdefault(u, {"name": r["Name_lang"], "type": int(r["Type"]), "area": None})

# Caves (Blizzard micro maps) from OpenMap's Caves.lua
caves = {}
src = open(os.path.join(OPENMAP, "Caves.lua"), encoding="utf-8").read()
for m in re.finditer(r'\[(\d+)\] = \{ "((?:[^"\\]|\\.)*)", (\d+), ([-\d.]+), ([-\d.]+), ([-\d.]+), ([-\d.]+), '
                     r'([-\d.]+), ([-\d.]+), ([-\d.]+), ([-\d.]+), \{ ([\d, ]+) \} \}', src):
    cid, name, cont = int(m[1]), m[2], int(m[3])
    min_x, min_y, max_x, max_y = map(float, m.group(4, 5, 6, 7))
    ui = list(map(float, m.group(8, 9, 10, 11)))
    fids = [int(v) for v in m[12].split(",")]
    caves[cid] = {"name": name, "map": cont, "rect": plane_rect(min_x, min_y, max_x, max_y),
                  "ui": ui, "tiles": [[i // 4, i % 4, f] for i, f in enumerate(fids)]}

# Minimap tiles from OpenMap's Minimap.lua: [continent][x * 64 + y] = file ID
mini = {}
src = open(os.path.join(OPENMAP, "Minimap.lua"), encoding="utf-8").read()
for block in re.finditer(r'\[(\d+)\] = \{(.*?)\n\t\}', src, re.S):
    mini[block[1]] = {k: int(v) for k, v in re.findall(r'\[(\d+)\] = (\d+)', block[2])}

conts = {"1": {"name": "Kalimdor", "zone": 1414}, "0": {"name": "Eastern Kingdoms", "zone": 1415}}
out = {"zones": {str(k): v for k, v in sorted(zones.items())}, "continents": conts,
       "caves": {str(k): v for k, v in sorted(caves.items())}}
json.dump(out, open(os.path.join(HERE, "zones.json"), "w"), separators=(",", ":"))
json.dump({"tile": 1600 / 3, "maps": mini}, open(os.path.join(HERE, "minimap.json"), "w"), separators=(",", ":"))
print(f"{sum(len(z.get('overlays', [])) for z in zones.values())} overlays, {len(zones)} maps ({sum(1 for z in zones.values() if z.get('tiles'))} with art), "
      f"{len(caves)} caves, minimap tiles: { {k: len(v) for k, v in mini.items()} }")
