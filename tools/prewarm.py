#!/usr/bin/env python3
"""Fetch every zone/continent/cave map through the running server so it's cached."""
import json, os, sys, urllib.request
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = json.load(open(os.path.join(HERE, "zones.json")))
first = sys.argv[1] if len(sys.argv) > 1 else "1"
zones = sorted(((z.get("map") != int(first), k) for k, z in d["zones"].items() if z.get("tiles") and z.get("rect")))
caves = sorted(((c["map"] != int(first), k) for k, c in d["caves"].items()))
ovs = [o["id"] for _, k in zones for o in d["zones"][k].get("overlays", [])]
urls = [f"/art/zone/{k}" for _, k in zones] + [f"/art/cave/{k}" for _, k in caves] + [f"/art/overlay/{o}" for o in ovs]
for i, u in enumerate(urls, 1):
    try:
        urllib.request.urlopen("http://127.0.0.1:8777" + u, timeout=600).read()
        print(f"{i}/{len(urls)} {u} ok", flush=True)
    except Exception as e:
        print(f"{i}/{len(urls)} {u} FAILED {e}", flush=True)
