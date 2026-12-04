"""Bake AzerothGPS's Atlas "MapZones" art into dashboard tiles.

Source (client addon):
  D:/Games/World of Warcraft/_forever_/Interface/AddOns/AzerothGPS/Atlas/Media/Textures/MapZones/<i>_<j>.blp
  205 BLP2 files, DXT5, 512x512, mips; each tile is 512 px of which 510 are its own (1 px rim each side).

Placement, from the addon's own data:
  Atlas/Data/BakedZones.lua  -- px = 16 baked px per world unit, size 512, step 510, `tiles` = keys i*256+j
  Atlas/Engine/Zones.lua:301 -- tile (i, j) at x = i*side, y = j*side, side = step/px = 31.875 world units
  Data/Maps.lua worldFrames  -- each continent's yards rectangle on that canvas (both at 44.7 yd/unit)

Run from headless/:  python scripts/bake_atlas.py [--scale N]

Writes map/atlas/<i>_<j>.png + map/atlas.json (each tile's rectangle in 0.png ART px, so the dashboard
never repeats the projection).
"""
import json
import math
import os
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blp  # noqa: E402

ADDON = Path(r"D:/Games/World of Warcraft/_forever_/Interface/AddOns/AzerothGPS")
ZONES = ADDON / "Atlas/Media/Textures/MapZones"
OUT = Path(__file__).resolve().parent.parent / "map"
ATLAS = OUT / "atlas"

# worldFrames from AzerothGPS/Data/Maps.lua: { minX, minY, maxX, maxY, u0, v0, u1, v1 }
EK = (-16000.00, -7466.70, 6933.30, 8000.00, 0.55050, 0.09940, 0.89660, 0.86910)
KAL = (-12800.00, -9600.00, 12266.70, 6933.30, 0.03990, 0.08550, 0.40830, 0.92340)

# 0.png: the EK worldmap art and its bounds (map/0.json)
WEST, EAST, NORTH, SOUTH = 16000.0, -19199.9, 7466.6, -18933.325
ART_W, ART_H = 1024, 768

WORLD_W, WORLD_H = 1002, 668      # 947's art layer (Engine/Base.lua E.W, E.H)
SIDE = 510.0 / 16.0               # world units per tile
STEP = 510                        # a tile's own px
SIZE = 512


def art_uv(ua, va, frame=EK):
    """Atlas world canvas UV -> 0.png art px. Both axes are linear, so a tile stays a rectangle."""
    minX, minY, maxX, maxY, u0, v0, u1, v1 = frame
    y = maxY - (ua - u0) / (u1 - u0) * (maxY - minY)      # west/east yards
    x = maxX - (va - v0) / (v1 - v0) * (maxX - minX)      # north/south yards
    return ((y - WEST) / (EAST - WEST) * ART_W,
            (x - NORTH) / (SOUTH - NORTH) * ART_H)


def frame_for(ua, va):
    """Which continent's 947 frame owns a tile centre (canvas UV)."""
    for f in (EK, KAL):
        if f[4] <= ua <= f[6] and f[5] <= va <= f[7]:
            return f
    return None


def tile_world(ua0, va0, ua1, va1, frame):
    """Tile rect in WORLD yards, read through the continent's own 947 frame.

    The page maps this rect with the current map's projection, so the same tile
    set serves EK (map 0) and Kalimdor (map 1) without a second bake. Using the
    EK frame for a Kalimdor tile extrapolates it hundreds of art px off-canvas;
    that is why Kalimdor's atlas was never drawn.
    """
    minX, minY, maxX, maxY, u0, v0, u1, v1 = frame

    def y_of(ua):
        return maxY - (ua - u0) / (u1 - u0) * (maxY - minY)

    def x_of(va):
        return maxX - (va - v0) / (v1 - v0) * (maxX - minX)

    ys, xs = (y_of(ua0), y_of(ua1)), (x_of(va0), x_of(va1))
    return {"xN": round(max(xs), 1), "xS": round(min(xs), 1),
            "y0": round(min(ys), 1), "y1": round(max(ys), 1)}


def tile_keys():
    src = (ADDON / "Atlas/Data/BakedZones.lua").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"tiles\s*=\s*\{(.*?)\}", src, re.S)
    return [(int(k) // 256, int(k) % 256) for k in re.findall(r"\d+", m.group(1))]


def main():
    scale = 1
    if "--scale" in sys.argv:
        scale = int(sys.argv[sys.argv.index("--scale") + 1])

    # sanity: both continents must share one scale on the canvas, or the tile grid means nothing
    def span(f):
        minX, minY, maxX, maxY, u0, v0, u1, v1 = f
        return ((maxY - minY) / ((u1 - u0) * WORLD_W), (maxX - minX) / ((v1 - v0) * WORLD_H))
    ek, kal = span(EK), span(KAL)
    print("yards per world unit: EK %.2f/%.2f  KAL %.2f/%.2f" % (ek + kal))
    if abs(ek[0] - kal[0]) > 1.0 or abs(ek[1] - kal[1]) > 1.0:
        sys.exit("continents disagree on scale: the canvas is not uniform, stop")

    ATLAS.mkdir(parents=True, exist_ok=True)
    keys = tile_keys()
    tiles, px_total = [], 0
    for i, j in keys:
        src = ZONES / ("%d_%d.blp" % (i, j))
        if not src.exists():
            print("  missing %s" % src.name)
            continue
        img, w, h = blp.decode(str(src))
        im = Image.fromarray(img, "RGBA").crop((1, 1, SIZE - 1, SIZE - 1))   # drop the 1 px rim
        if scale != 1:
            n = (STEP + scale - 1) // scale
            im = im.resize((n, n), Image.LANCZOS)
        dst = ATLAS / ("%d_%d.png" % (i, j))
        if not dst.exists():
            im.save(dst, optimize=True)
        px_total += dst.stat().st_size

        ua0, va0 = i * SIDE / WORLD_W, j * SIDE / WORLD_H
        ua1, va1 = (i + 1) * SIDE / WORLD_W, (j + 1) * SIDE / WORLD_H
        frame = frame_for((ua0 + ua1) / 2, (va0 + va1) / 2)
        if frame is None:
            print("  tile %d_%d outside both continents" % (i, j))
            continue
        world = tile_world(ua0, va0, ua1, va1, frame)
        a = art_uv(ua0, va0)
        b = art_uv(ua1, va1)
        tiles.append({"i": i, "j": j, "map": 0 if frame is EK else 1, "w": world,
                      "u0": round(min(a[0], b[0]), 3), "u1": round(max(a[0], b[0]), 3),
                      "v0": round(min(a[1], b[1]), 3), "v1": round(max(a[1], b[1]), 3)})

    meta = {"source": "AzerothGPS Atlas MapZones (BLP2 DXT5)",
            "world": [WORLD_W, WORLD_H], "side": SIDE, "step": STEP, "scale": scale,
            "art": [ART_W, ART_H], "tiles": tiles}
    (OUT / "atlas.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print("tiles %d  png %.1f MB  -> map/atlas.json" % (len(tiles), px_total / 1e6))
    if tiles:
        t = tiles[0]
        print("first tile art rect u %.1f..%.1f v %.1f..%.1f" % (t["u0"], t["u1"], t["v0"], t["v1"]))


if __name__ == "__main__":
    main()
