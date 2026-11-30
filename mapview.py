#!/usr/bin/env python3
"""Netherscape Navigator: screen reader + web server.

Finds the WoW window via mmsg (MangoWC), screenshots the top-left corner with
grim ~10x/s, decodes the Netherscape Navigator addon's colour strip and serves a live map at
http://127.0.0.1:8777/. Read-only: never sends input to the game.
"""
import io
import json
import re
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("MAPVIEW_PORT", "8777"))
CACHE = os.path.expanduser("~/.cache/wow-mapview")
SCAN_W, SCAN_H = 940, 40          # captured area (strip is ~872px wide)
MARKER_MAX_X = 200                # marker search only looks this far right
BLOCK = 2                         # block size in pixels: measured from the marker (1, 2 or 4)
NUM_BYTES = 11
NUM_DATA_BLOCKS = 8
NUM_CAL = 16
CHUNK_BYTES = 288
CHUNK_START = 2 + NUM_DATA_BLOCKS + NUM_CAL
CHUNK_BLOCKS = CHUNK_BYTES * 2 // 3
MAP_URL = "https://wow.zamimg.com/images/wow/classic/maps/enus/original/{}.jpg"

with open(os.path.join(HERE, "zones.json")) as f:
    DATA = json.load(f)
ZONES = DATA["zones"]
OVERLAYS = {str(o["id"]): o for z in ZONES.values() for o in z.get("overlays", [])}

state = {"ok": False, "status": "starting", "t": 0}
lock = threading.Lock()


def find_wow():
    out = subprocess.run(["mmsg", "get", "all-clients"], capture_output=True, text=True, timeout=2).stdout
    for c in json.loads(out).get("clients", []):
        if c.get("appid", "").lower() == "wow.exe" and c.get("is_visible"):
            return c
    return None


def grab(x, y, w, h):
    raw = subprocess.run(["grim", "-g", f"{x},{y} {w}x{h}", "-t", "ppm", "-"],
                         capture_output=True, timeout=2).stdout
    # P6\n<w> <h>\n255\n<data>
    parts = raw.split(b"\n", 3)
    pw, ph = map(int, parts[1].split())
    return pw, ph, parts[3]


def px(data, w, x, y):
    i = (y * w + x) * 3
    return data[i], data[i + 1], data[i + 2]


def near(c, ref, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(c, ref))


def find_marker(data, w, h):
    global BLOCK
    green = lambda x, y: 0 <= x < w and 0 <= y < h and near(px(data, w, x, y), (0, 255, 0))
    for y in range(h - 1):
        for x in range(min(MARKER_MAX_X, w - 2)):
            if near(px(data, w, x, y), (255, 0, 255)) and green(x + 1, y):
                # Anchor on the green block (the magenta one can be clipped by a rounded
                # window corner) and measure its size: the strip may use 1, 2 or 4 px blocks.
                gx, gy = x + 1, y
                while gy > 0 and green(gx, gy - 1):
                    gy -= 1
                wd = ht = 0
                while green(gx + wd, gy):
                    wd += 1
                while green(gx, gy + ht):
                    ht += 1
                size = min(wd, ht)
                if size not in (1, 2, 4):
                    continue
                BLOCK = size
                return gx - BLOCK, gy
    return None


def block(data, w, mx, my, i):
    # sample the middle of block i (marker may be clipped by a rounded window corner,
    # so measure from the right edge of the magenta block via the green one)
    return px(data, w, mx + BLOCK + (i - 1) * BLOCK + BLOCK // 2, my + BLOCK // 2)


def calibration(data, w, mx, my):
    """Calibration greys tell us what each nibble level looks like on screen."""
    cal = [block(data, w, mx, my, 2 + NUM_DATA_BLOCKS + n) for n in range(NUM_CAL)]
    for ch in range(3):
        levels = [c[ch] for c in cal]
        if any(b - a < 3 for a, b in zip(levels, levels[1:])):
            return None  # levels not distinguishable (strip covered / partial frame)
    return cal


def read_bytes(data, w, mx, my, cal, start, nblocks, nbytes):
    nibs = []
    for b in range(nblocks):
        for ch, v in enumerate(block(data, w, mx, my, start + b)):
            nibs.append(min(range(NUM_CAL), key=lambda n: abs(cal[n][ch] - v)))
    return [nibs[2 * i] * 16 + nibs[2 * i + 1] for i in range(nbytes)]


def decode(data, w, mx, my, cal):
    p = read_bytes(data, w, mx, my, cal, 2, NUM_DATA_BLOCKS, NUM_BYTES)
    if (sum(p[:10]) + 0xA5) % 256 != p[10]:
        return None
    u16 = lambda i: p[i] * 256 + p[i + 1]
    flags = p[9]
    map_id = u16(1)
    zone = ZONES.get(str(map_id), {})
    return {
        "seq": p[0],
        "mapId": map_id,
        "zone": zone.get("name", f"Map {map_id}" if map_id else "Unknown"),
        "area": zone.get("area"),
        "hasPos": bool(flags & 1),
        "x": u16(3) / 65535,
        "y": u16(5) / 65535,
        "hasFacing": bool(flags & 2),
        "facing": u16(7) / 65535 * 6.283185307179586,
        "combat": bool(flags & 4),
        "dead": bool(flags & 8),
    }


def reader():
    global state
    win, win_t, marker = None, 0, None
    while True:
        try:
            if win is None or time.time() - win_t > 3:
                win, win_t = find_wow(), time.time()
                marker = None
            if win is None:
                set_state({"ok": False, "status": "WoW window not visible"})
                time.sleep(1)
                continue
            w, h, data = grab(win["x"], win["y"], SCAN_W, SCAN_H)
            d = None
            for attempt in range(2):
                if marker is None or attempt:
                    marker = find_marker(data, w, h)
                cal = calibration(data, w, *marker) if marker else None
                d = decode(data, w, *marker, cal) if cal else None
                if d:
                    break
            if d and marker[0] + (CHUNK_START + CHUNK_BLOCKS) * BLOCK <= w:
                read_chunk(data, w, *marker, cal)
            if d is None:
                set_state({"ok": False, "status": "Netherscape Navigator strip not found (addon loaded? UI hidden? strip covered?)"})
            else:
                d.update(ok=True, status="live")
                set_state(d)
        except Exception as e:  # keep running whatever happens
            win = None
            set_state({"ok": False, "status": f"error: {e}"})
            time.sleep(1)
        time.sleep(0.06)


quests = {"version": None, "quests": [], "error": None, "have": 0, "total": 0}
_parts = {"version": None, "chunks": {}}


def read_chunk(data, w, mx, my, cal):
    c = read_bytes(data, w, mx, my, cal, CHUNK_START, CHUNK_BLOCKS, CHUNK_BYTES)
    if sum(c[:-2]) % 65536 != c[-2] * 256 + c[-1]:
        return  # torn or misread frame
    version, idx, count, n = c[0], c[1], c[2], c[3] * 256 + c[4]
    if count == 0 or idx >= count or n > CHUNK_BYTES - 7:
        return
    if _parts["version"] != version:
        _parts.update(version=version, chunks={}, count=count, done=False)
    _parts["chunks"][idx] = bytes(c[5:5 + n])
    with lock:
        quests["have"], quests["total"] = len(_parts["chunks"]), count
    if len(_parts["chunks"]) == count and not _parts.get("done"):
        _parts["done"] = True
        text = b"".join(_parts["chunks"][i] for i in range(count)).decode("utf-8", "replace")
        try:
            parsed, err = parse_quests(text)
        except Exception as e:  # show it on the page rather than silently stalling
            parsed, err = None, f"reader could not parse the quest log: {e}"
        with lock:
            quests.update(version=version, quests=parsed["list"] if parsed else [],
                          explored=parsed["explored"] if parsed else {}, error=err, t=time.time())
            if parsed and parsed["books"] is not None:
                quests["books"] = parsed["books"]


def parse_quests(text):
    if text.startswith("E\x1f"):
        return None, text[2:]
    out = []
    explored = {}
    books = None
    for rec in filter(None, text.split("\x1e")):
        f = rec.split("\x1f")
        if f[0] == "B" and len(f) == 3:
            ids = lambda v: [int(x) for x in v.split(",") if x.isdigit()]
            books = {"done": ids(f[1]), "held": ids(f[2])}
            continue
        if len(f) == 3 and f[0] == "X":
            explored[f[1]] = [int(v) for v in f[2].split(",") if v.isdigit()]
            continue
        if len(f) < 8 or f[0] != "Q":
            continue
        objs = [{"done": o[:1] == "1", "text": o[1:]} for o in f[7].split("\x1d") if o]
        out.append({"id": int(f[1] or 0), "level": int(f[2] or 0), "title": f[3],
                    "state": {"C": "complete", "F": "failed"}.get(f[4], "active"),
                    "tracked": f[5] == "1", "header": f[6], "objectives": objs,
                    "areas": [{"map": int(m), "x": float(x), "y": float(y)}
                              for m, x, y in (a.split(":") for a in (f[8] if len(f) > 8 else "").split(";") if a.count(":") == 2)]})
    return {"list": out, "explored": explored, "books": books}, None


# WoW Forever's folder (the one holding WTF/ and Interface/). Set NETHERSCAPE_WOW_DIR if yours differs.
WOW_DIR = os.path.expanduser(os.environ.get(
    "NETHERSCAPE_WOW_DIR", "~/Games/battlenet/drive_c/Program Files (x86)/World of Warcraft/_forever_"))
_townsfolk = {"mtime": None, "data": None}


def lua_string_after(text, key):
    """The Lua string literal assigned to ["key"] in a SavedVariables file, unescaped."""
    i = text.find(f'["{key}"] = "')
    if i < 0:
        return None
    i += len(f'["{key}"] = "')
    out = []
    while i < len(text):
        c = text[i]
        if c == '"':
            return "".join(out)
        if c == "\\":
            n = text[i + 1]
            if n.isdigit():
                j = i + 1
                while j < len(text) and j < i + 4 and text[j].isdigit():
                    j += 1
                out.append(chr(int(text[i + 1:j])))
                i = j
                continue
            out.append({"n": "\n", "t": "\t", "r": "\r"}.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return None


def townsfolk():
    """NPCs exported by the addon (Questie's database), with positions on the world plane."""
    import glob
    sv = os.path.join(WOW_DIR, "WTF", "Account", "*", "SavedVariables")
    # (MapView.lua: the addon's file from before it was renamed, until the new one is saved)
    files = glob.glob(os.path.join(sv, "NetherscapeNavigator.lua")) or glob.glob(os.path.join(sv, "MapView.lua"))
    if not files:
        return {"npcs": [], "status": "not exported yet: log in with the addon, then /reload"}
    path = max(files, key=os.path.getmtime)
    mtime = os.path.getmtime(path)
    if _townsfolk["mtime"] == mtime:
        return _townsfolk["data"]
    raw = lua_string_after(open(path, encoding="utf-8", errors="replace").read(), "townsfolk")
    if not raw:
        return {"npcs": [], "status": "not exported yet: log in with the addon, then /reload"}
    d = json.loads(raw)
    area2ui = {}
    for uid, z in ZONES.items():
        if z.get("area") and z.get("rect") and z.get("type") == 3:
            area2ui.setdefault(str(z["area"]), z)
    npcs = []
    for n in d["npcs"]:
        pts = []
        for area, coords in n.pop("spawns").items():
            z = area2ui.get(area)
            if not z:
                continue
            r = z["rect"]
            for x, y in coords:
                pts.append([z["map"], round(r[0] + x / 100 * (r[2] - r[0]), 1), round(r[1] + y / 100 * (r[3] - r[1]), 1)])
        if pts:
            n["at"] = pts
            npcs.append(n)
    data = {"faction": d.get("faction"), "class": d.get("class"), "npcs": npcs, "status": "ok"}
    _townsfolk.update(mtime=mtime, data=data)
    return data


# ---------------------------------------------------------------------------
# Library books: locations from books.json; which ones this character has handed in or
# is carrying comes live from the addon's "B" record.
# ---------------------------------------------------------------------------
with open(os.path.join(HERE, "books.json"), encoding="utf-8") as f:
    BOOKS = json.load(f)["books"]
for _b in BOOKS:
    for _l in _b["locs"]:
        _z = ZONES[str(_l["uiMap"])]
        _r = _z["rect"]
        _l.update(map=_z["map"], zone=_z["name"], coords=f"{_l['x']:.1f}, {_l['y']:.1f}",
                  x=round(_r[0] + _l["x"] / 100 * (_r[2] - _r[0]), 1),
                  y=round(_r[1] + _l["y"] / 100 * (_r[3] - _r[1]), 1))
ICON_URL = "https://wow.zamimg.com/images/wow/icons/large/{}.jpg"


def books():
    with lock:
        live = quests.get("books")
    done, held = (set(live["done"]), set(live["held"])) if live else (set(), set())
    out = []
    for b in BOOKS:
        b = dict(b)
        b["state"] = None if live is None else ("done" if b["quest"] in done
                                               else "held" if b["item"] in held else "missing")
        out.append(b)
    return {"books": out, "status": "ok" if live is not None else "waiting for the game"}


def named_icon(name):
    """An item icon by its texture name (inv_misc_book_12), from Wowhead's icon CDN, cached."""
    d = os.path.join(CACHE, "icons")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{name}.jpg")
    with _lock_for(("icon", name)):
        if not os.path.exists(path):
            with urllib.request.urlopen(urllib.request.Request(ICON_URL.format(name), headers=UA), timeout=20) as r:
                data = r.read()
            tmp = f"{path}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
    with open(path, "rb") as f:
        return f.read()


def set_state(d):
    global state
    d["t"] = time.time()
    with lock:
        state = d


WH = "https://www.wowhead.com/classic/{}={}"
QUEST_URL = WH.replace("{}={}", "quest={}")
quest_lock = threading.Lock()
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"}


def wh_page(kind, id_):
    req = urllib.request.Request(WH.format(kind, id_), headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return ""
        raise


def js_value(html, marker):
    """Decode the JSON value that follows `marker` in a page, or None."""
    i = html.find(marker)
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(html[i + len(marker):].lstrip())[0]
    except ValueError:
        return None


def entity_coords(kind, id_):
    """{areaId: [[x, y], ...]} for an npc/object page (g_mapperData)."""
    data = js_value(wh_page(kind, id_), "g_mapperData =") or {}
    out = {}
    for area, entries in data.items():
        for e in entries if isinstance(entries, list) else []:
            out.setdefault(area, []).extend(e.get("coords") or [])
    return out


def listview(html, lv_id):
    i = html.find(f"id: '{lv_id}'")
    if i < 0:
        return []
    j = html.find("data:", i)
    nxt = html.find("new Listview(", i)
    if j < 0 or (0 <= nxt < j):
        return []
    try:
        return json.JSONDecoder().raw_decode(html[j + 5:].lstrip())[0]
    except ValueError:
        return []


def item_sources(item_id, max_sources=4):
    """Main mobs/objects an item comes from: [(kind, id, name)]."""
    html = wh_page("item", item_id)
    found = []
    for lv_id, kind in (("dropped-by", "npc"), ("contained-in-object", "object"),
                        ("gathered-from-object", "object"), ("mined-from-object", "object")):
        for row in listview(html, lv_id):
            pct = row.get("count", 0) / row["outof"] if row.get("outof") else 0
            found.append((pct, kind, row["id"], row.get("name", "")))
    found.sort(key=lambda r: -r[0])
    best = found[0][0] if found else 0
    return [(k, i, n) for pct, k, i, n in found[:max_sources] if pct >= best * 0.25]


def objective_refs(html):
    """Ordered (kind, id, name) links from the quest's objective list."""
    i = html.find('<h1 class="heading-size-1">')
    i = html.find('<table class="icon-list">', i)
    if i < 0:
        return []
    table = html[i:html.find("</table>", i)]
    return [(m.group(1), int(m.group(2)), m.group(3)) for m in
            re.finditer(r'href="/classic/(item|npc|object)=(\d+)[^"]*"[^>]*>([^<]*)<', table)]


def quest_points(qid):
    """Objective/start/end points for a quest from Wowhead's quest page, cached on disk.

    Returns {areaId: [{"point", "name", "objective", "coords": [[x, y], ...]}]} (coords 0-100),
    or {} if Wowhead has no map data for it (e.g. Forever-only quests)."""
    d = os.path.join(CACHE, "quests")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{qid}.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < 14 * 86400:
        with open(path) as f:
            return json.load(f)
    with quest_lock:  # one Wowhead request at a time
        html = wh_page("quest", qid)
        out = {}
        mapper = js_value(html, "new Mapper(") or {}
        for area, z in (mapper.get("objectives") or {}).items():
            pts = []
            for level in z.get("levels", []):
                for p in level:
                    pts.append({"point": p.get("point"), "name": p.get("name"),
                                "objective": p.get("objective"), "item": p.get("item"),
                                "coords": p.get("coords") or ([p["coord"]] if p.get("coord") else [])})
            out[area] = pts
        # Fallback: objectives Wowhead's quest map leaves out (e.g. items from clickable objects)
        mapped = {p["objective"] for pts in out.values() for p in pts
                  if p["point"] in ("requirement", "sourcerequirement")}
        for idx, (kind, rid, rname) in enumerate(objective_refs(html)):
            if idx in mapped:
                continue
            sources = item_sources(rid) if kind == "item" else [(kind, rid, rname)]
            for skind, sid, sname in sources:
                for area, coords in entity_coords(skind, sid).items():
                    out.setdefault(area, []).append({
                        "point": "sourcerequirement" if kind == "item" else "requirement",
                        "name": sname, "objective": idx,
                        "item": rname if kind == "item" else None, "coords": coords})
        with open(path + ".tmp", "w") as f:
            json.dump(out, f)
        os.replace(path + ".tmp", path)
        return out


map_fetch_slots = threading.Semaphore(4)


# --- game art from the Forever client's files (served by wago.tools by file ID) ---
CASC_URL = "https://wago.tools/api/casc/{}?download&branch=wowf"
art_locks = {}
art_locks_lock = threading.Lock()


def _lock_for(key):
    with art_locks_lock:
        return art_locks.setdefault(key, threading.Lock())


wago_lock = threading.Lock()
wago_next = [0.0]
WAGO_GAP = 0.4   # seconds between requests: wago.tools rate-limits bursts


def wago_fetch(fdid):
    """Download one game file, politely: one at a time, spaced out, backing off on HTTP 429."""
    delay = 2.0
    for attempt in range(8):
        with wago_lock:
            wait = wago_next[0] - time.time()
            if wait > 0:
                time.sleep(wait)
            try:
                req = urllib.request.Request(CASC_URL.format(fdid), headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                wago_next[0] = time.time() + WAGO_GAP
                return data
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    raise
                retry = e.headers.get("Retry-After")
                pause = float(retry) if retry and retry.replace(".", "").isdigit() else delay
                wago_next[0] = time.time() + pause
                delay = min(delay * 2, 30)
    raise RuntimeError(f"wago.tools kept rate-limiting file {fdid}")


def blp_image(fdid):
    """Decoded game texture (PIL image) for a file ID, cached as PNG."""
    from PIL import Image
    d = os.path.join(CACHE, "blp")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{fdid}.png")
    with _lock_for(("blp", fdid)):
        if not os.path.exists(path):
            raw = wago_fetch(fdid)
            img = Image.open(io.BytesIO(raw))
            img.load()
            tmp = f"{path}.{threading.get_ident()}.tmp"
            img.save(tmp, "PNG")
            os.replace(tmp, path)
    img = Image.open(path)
    img.load()
    return img


def encode(img, quality=92):
    """JPEG when opaque (much smaller), PNG when the art has transparency."""
    buf = io.BytesIO()
    if img.mode in ("RGBA", "LA", "P") and img.convert("RGBA").getextrema()[3][0] < 255:
        img.convert("RGBA").save(buf, "PNG", optimize=True)
        return buf.getvalue(), "image/png"
    img.convert("RGB").save(buf, "JPEG", quality=quality)
    return buf.getvalue(), "image/jpeg"


def stitched_art(kind, id_):
    """A zone/continent/cave map stitched from its 256px art tiles and cropped to 1002x668."""
    from PIL import Image
    d = os.path.join(CACHE, "art")
    os.makedirs(d, exist_ok=True)
    for ext, ctype in (("jpg", "image/jpeg"), ("png", "image/png")):
        path = os.path.join(d, f"{kind}{id_}.{ext}")
        if os.path.exists(path):
            with open(path, "rb") as f:
                return f.read(), ctype
    entry = {"zone": DATA["zones"], "cave": DATA["caves"], "overlay": OVERLAYS}[kind].get(str(id_))
    if not entry or not entry.get("tiles"):
        raise KeyError(f"no art for {kind} {id_}")
    with _lock_for(("art", kind, id_)):
        rows = max(r for r, _, _ in entry["tiles"]) + 1
        cols = max(c for _, c, _ in entry["tiles"]) + 1
        canvas = Image.new("RGBA", (cols * 256, rows * 256))
        for row, col, fdid in entry["tiles"]:
            t = blp_image(fdid).convert("RGBA")
            canvas.paste(t, (col * 256, row * 256))
        size = (entry["w"], entry["h"]) if kind == "overlay" else (1002, 668)
        body, ctype = encode(canvas.crop((0, 0) + size))
        path = os.path.join(d, f"{kind}{id_}.{'png' if ctype == 'image/png' else 'jpg'}")
        with open(path + ".tmp", "wb") as f:
            f.write(body)
        os.replace(path + ".tmp", path)
        return body, ctype


def minimap_tile(fdid):
    d = os.path.join(CACHE, "mini")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{fdid}.jpg")
    if not os.path.exists(path):
        body, _ = encode(blp_image(fdid), quality=88)
        with open(path + ".tmp", "wb") as f:
            f.write(body)
        os.replace(path + ".tmp", path)
        try:
            os.remove(os.path.join(CACHE, "blp", f"{fdid}.png"))  # keep only the small JPEG
        except OSError:
            pass
    with open(path, "rb") as f:
        return f.read()


def map_image(area):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{area}.jpg")
    if not os.path.exists(path):
        with map_fetch_slots:
            req = urllib.request.Request(MAP_URL.format(area), headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read()
            tmp = f"{path}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as f:
                f.write(body)
            os.replace(tmp, path)
    with open(path, "rb") as f:
        return f.read()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, ctype, body, cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            with open(os.path.join(HERE, "web", "index.html"), "rb") as f:
                self.send(200, "text/html; charset=utf-8", f.read())
        elif p == "/state":
            with lock:
                body = json.dumps(state).encode()
            self.send(200, "application/json", body)
        elif p == "/townsfolk":
            try:
                body = json.dumps(townsfolk()).encode()
                self.send(200, "application/json", body)
            except Exception as e:
                self.send(500, "text/plain", str(e).encode())
        elif p == "/books":
            try:
                self.send(200, "application/json", json.dumps(books()).encode())
            except Exception as e:
                self.send(500, "text/plain", str(e).encode())
        elif re.fullmatch(r"/iconname/[a-z0-9_]+", p):
            try:
                self.send(200, "image/jpeg", named_icon(p[10:]), cache=True)
            except Exception as e:
                self.send(502, "text/plain", str(e).encode())
        elif p == "/quests":
            with lock:
                body = json.dumps(quests).encode()
            self.send(200, "application/json", body)
        elif p.startswith("/questmap/") and p[10:].isdigit():
            try:
                self.send(200, "application/json", json.dumps(quest_points(int(p[10:]))).encode())
            except Exception as e:
                self.send(502, "text/plain", str(e).encode())
        elif p == "/favicon.png":
            with open(os.path.join(HERE, "tray", "icons", "netherscape-live.png"), "rb") as f:
                self.send(200, "image/png", f.read(), cache=True)
        elif p in ("/zones.json", "/minimap.json"):
            with open(os.path.join(HERE, p[1:]), "rb") as f:
                self.send(200, "application/json", f.read(), cache=False)
        elif re.fullmatch(r"/art/(zone|cave|overlay)/\d+", p):
            _, _, kind, id_ = p.split("/")
            try:
                body, ctype = stitched_art(kind, int(id_))
                self.send(200, ctype, body, cache=True)
            except KeyError as e:
                self.send(404, "text/plain", str(e).encode())
            except Exception as e:
                self.send(502, "text/plain", str(e).encode())
        elif re.fullmatch(r"/icon/\d+", p):
            try:
                buf = io.BytesIO()
                blp_image(int(p[6:])).convert("RGBA").save(buf, "PNG")
                self.send(200, "image/png", buf.getvalue(), cache=True)
            except Exception as e:
                self.send(502, "text/plain", str(e).encode())
        elif re.fullmatch(r"/mini/\d+", p):
            try:
                self.send(200, "image/jpeg", minimap_tile(int(p[6:])), cache=True)
            except Exception as e:
                self.send(502, "text/plain", str(e).encode())
        elif p.startswith("/map/") and p.endswith(".jpg") and p[5:-4].lstrip("-").isdigit():
            try:
                self.send(200, "image/jpeg", map_image(int(p[5:-4])), cache=True)
            except Exception as e:
                self.send(404, "text/plain", str(e).encode())
        else:
            self.send(404, "text/plain", b"not found")


if __name__ == "__main__":
    threading.Thread(target=reader, daemon=True).start()
    print(f"Netherscape Navigator on http://127.0.0.1:{PORT}/")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
