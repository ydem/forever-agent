#!/usr/bin/env python3
"""Bake every terrain map the client ships (all MinimapTiles blocks).

The addon's Data/Minimap.lua is generated per map:  ns.MinimapTiles[<map>][key] =
fileDataID, key = tx*64+ty.  Each block is its own 64x64 key grid in that map's
own world coordinates, so one canvas cannot hold two maps: the page switches.

For each block this writes
  map/minimap/<fdid>.png          the 512px tile (shared cache, skipped if present)
  map/world_<map>.png             one sea-filled base image at the map's art size
and one manifest  map/maps.json:
  {maps:[{id,name,art:[w,h],bounds:{xN,xS,y0,y1},base,tiles:[{file,xN,xS,y0,y1}]}]}

bounds = tile union (the terrain really there).  art = 1024 wide, height follows
the bounds' aspect, so nothing is stretched.  Map 0 keeps the known
WorldMapArea bounds so the existing markers and atlas art do not move.

Run:  python bake_maps.py [--force]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
HEADLESS = HERE.parent
sys.path.insert(0, str(HERE))
import blp                      # noqa: E402

MAP = HEADLESS / "map"
OUT = MAP / "minimap"
BLP_CACHE = HEADLESS / "casc" / "minimap"
CASCX = HEADLESS / "casc" / "bin" / "cascx.exe"
STORE = "D:/Games/World of Warcraft"
PRODUCT = "wowf"
T = 533.3333333333334

NAMES = {0: "Eastern Kingdoms", 1: "Kalimdor", 2991: "Zephras Isle"}
# Map 0's frame is fixed by the atlas art and the existing markers.
EK_BOUNDS = {"xN": 7466.6, "xS": -18933.325, "y0": -19199.9, "y1": 16000.0}
# UiMapAssignment 46724 (UiMap 1414 Kalimdor) Region:
# x -11733.3..12799.9 (north-south), y -19733.21..17066.6 (east-west).
# That rectangle IS the client's 1002x668 Kalimdor parchment
# (map/zone/1414_full.png), so the terrain base is baked into it and Atlas and
# Terrain share one projection. Read the row with bake_zones.py's META_ASSIGN.
FRAMES = {1: {"xN": 12799.9, "xS": -11733.3, "y0": -19733.21, "y1": 17066.6}}
# UiMap 947 world placements (AzerothGPS/Data/Maps.lua worldFrames, from
# UiMapAssignment 46784 EK / 46785 Kalimdor): {minX,minY,maxX,maxY,u0,v0,u1,v1}.
# This is the client's own transform for a marker on the one-parchment map.
FRAME947 = {
    0: [-16000.0, -7466.7, 6933.3, 8000.0, 0.55050, 0.09940, 0.89660, 0.86910],
    1: [-12800.0, -9600.0, 12266.7, 6933.3, 0.03990, 0.08550, 0.40830, 0.92340],
}


def land_crop(path: Path) -> list[int]:
    """Land bbox of a sea-filled base at the 0.5/99.5 percentile.

    Same recipe the world overlay's crop was measured with: brightness above
    0.18, percentile box so a stray island cannot span the frame. The crop is
    in that image's own art px, which is what app4.html's mParch expects.
    """
    a = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0
    m = a.max(axis=2) > 0.18
    yy, xx = np.where(m)
    x0, x1 = np.percentile(xx, [0.5, 99.5])
    y0, y1 = np.percentile(yy, [0.5, 99.5])
    return [int(round(v)) for v in (x0, y0, x1, y1)]


def blocks() -> dict[int, dict[int, int]]:
    src = (HEADLESS / "data" / "addon" / "Minimap.lua").read_text(encoding="utf-8", errors="replace")
    out = {}
    for m in re.finditer(r"\n  \[(\d+)\] = \{(.*?)\n  \}", src, re.S):
        out[int(m.group(1))] = {int(a): int(b) for a, b in re.findall(r"\[(\d+)\]=(\d+)", m.group(2))}
    return out


def tile_rect(key: int) -> dict:
    tx, ty = key // 64, key % 64
    return {"xN": (31 - ty + 1) * T, "xS": (31 - ty) * T,
            "y0": (31 - tx) * T, "y1": (31 - tx + 1) * T}


def ensure_blps(fdids):
    missing = [f for f in fdids if not (BLP_CACHE / ("%d.blp" % f)).exists()]
    if not missing:
        return
    BLP_CACHE.mkdir(parents=True, exist_ok=True)
    lst = BLP_CACHE / "fdids.txt"
    lst.write_text("\n".join(map(str, missing)))
    print("cascx: %d missing" % len(missing))
    r = subprocess.run([str(CASCX), STORE, PRODUCT, str(BLP_CACHE), "@" + str(lst)],
                       capture_output=True, text=True)
    bad = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
    if bad:
        raise SystemExit("extraction failed:\n" + "\n".join(bad[:10]))


def convert(fdid: int) -> None:
    p = OUT / ("%d.png" % fdid)
    if p.exists():
        return
    img, w, h = blp.decode(str(BLP_CACHE / ("%d.blp" % fdid)))
    Image.fromarray(img, "RGBA").save(p, compress_level=3)


def art_size(b: dict) -> tuple[int, int]:
    # 2048 wide: the base is the only layer above 12 yd/px, so it must stay sharp
    # while the view upscales it on the way in to the fine tiles.
    span_x = b["xN"] - b["xS"]
    span_y = b["y1"] - b["y0"]
    w = 2048
    h = max(64, int(round(w * span_x / span_y)))
    return w, h


def bake_base(mid: int, tiles: list[dict], art: tuple[int, int]) -> Path:
    b = BOUNDS[mid]
    A, B = art
    can = Image.new("RGBA", (A, B), (16, 26, 32, 255))
    n = 0
    for t in tiles:
        p = OUT / t["file"]
        if not p.exists():
            continue
        u0 = (t["y0"] - b["y1"]) / (b["y0"] - b["y1"]) * A
        u1 = (t["y1"] - b["y1"]) / (b["y0"] - b["y1"]) * A
        v0 = (t["xN"] - b["xN"]) / (b["xS"] - b["xN"]) * B
        v1 = (t["xS"] - b["xN"]) / (b["xS"] - b["xN"]) * B
        if u1 < u0:
            u0, u1 = u1, u0
        if v1 < v0:
            v0, v1 = v1, v0
        w, h = max(1, int(round(u1 - u0))), max(1, int(round(v1 - v0)))
        im = Image.open(p).convert("RGBA").resize((w, h), Image.LANCZOS)
        can.alpha_composite(im, (int(round(u0)), int(round(v0))))
        n += 1
    out = MAP / ("world_%d.png" % mid)
    can.save(out, optimize=True)
    print("  base %s %dx%d tiles %d (%.1f MB)" % (out.name, A, B, n, out.stat().st_size / 1048576))
    return out


BOUNDS: dict[int, dict] = {}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    if (MAP / "maps.json").exists() and not args.force:
        print("refusing to overwrite maps.json (use --force)", file=sys.stderr)
        return 2

    bs = blocks()
    all_fd = sorted({f for p in bs.values() for f in p.values()})
    print("blocks", {k: len(v) for k, v in bs.items()}, "fdids", len(all_fd))
    OUT.mkdir(parents=True, exist_ok=True)
    ensure_blps(all_fd)
    todo = [f for f in all_fd if not (OUT / ("%d.png" % f)).exists()]
    print("converting %d tiles" % len(todo))
    for i, f in enumerate(todo, 1):
        convert(f)
        if i % 200 == 0:
            print("  %d/%d" % (i, len(todo)))

    # Keep the hand-measured overlays (947 placement + pbox, atlas art) across
    # a rebake; only the frame and the terrain land crop are regenerated.
    old = {}
    if (MAP / "maps.json").exists():
        try:
            prev = json.loads((MAP / "maps.json").read_text(encoding="utf-8"))
            old = {m["id"]: m for m in prev.get("maps", [])}
        except Exception:
            old = {}

    maps = []
    for mid in sorted(bs):
        tiles = [{"file": "%d.png" % fdid, "fdid": fdid, **tile_rect(key)}
                 for key, fdid in sorted(bs[mid].items())]
        b = FRAMES.get(mid) or (EK_BOUNDS if mid == 0 else {
            "xN": max(t["xN"] for t in tiles), "xS": min(t["xS"] for t in tiles),
            "y0": min(t["y0"] for t in tiles), "y1": max(t["y1"] for t in tiles)})
        BOUNDS[mid] = b
        art = art_size(b)
        base = bake_base(mid, tiles, art)
        entry = {"id": mid, "name": NAMES.get(mid, "map %d" % mid), "art": list(art),
                 "bounds": b, "base": "/map/" + base.name, "tiles": tiles}
        prev = old.get(mid, {})
        world = dict(prev.get("world") or {})
        world["crop"] = land_crop(base)
        if mid in FRAME947:
            world["frame"] = FRAME947[mid]
        if world.get("frame"):
            entry["world"] = world
            print("  world overlay map %d crop %s pbox %s" % (mid, world["crop"], world.get("pbox")))
        if prev.get("atlas"):
            entry["atlas"] = prev["atlas"]
        maps.append(entry)
        print("map %-5d %-18s %4d tiles  x %.0f..%.0f  y %.0f..%.0f  art %dx%d" %
              (mid, NAMES.get(mid, "?"), len(tiles), b["xS"], b["xN"], b["y0"], b["y1"], art[0], art[1]))

    meta = {"source": "client MinimapTiles (addon Data/Minimap.lua) + tile grid",
            "tile_yd": T, "maps": maps}
    (MAP / "maps.json").write_text(json.dumps(meta), encoding="utf-8")
    print("wrote", MAP / "maps.json", "maps", len(maps))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
