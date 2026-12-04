#!/usr/bin/env python3
"""Fill the atlas tile holes with the base world art, per continent.

Why: AzerothGPS's MapZones tiles (map/atlas/*.png) carry real alpha holes over
parts of the map -- the Wetlands marsh between Menethil Harbor and Dun Algaz is
one -- because the in-game atlas draws another layer underneath there. On this
dashboard the hole let the coarse detail raster (or the parchment) show through
as a flat green/blue patch that is not the drawn atlas.

What this bakes: map/atlas_fill_<mapId>.png, one RGBA image in the SAME art
frame the page draws (map 0: 2048x1536, map 1: 2048x1365).
  - every tile of that continent is drawn into the frame exactly as the page
    draws it, giving a coverage mask;
  - a hole that is fully ENCLOSED by painted art (not reachable from the frame
    border) is repainted with the base world art (map/world_<id>.png), which is
    the same hand-drawn map at lower resolution and the same projection;
  - holes open to the sea stay transparent, so the black background of Atlas
    style is untouched outside the map.

Usage: python scripts/bake_atlas_fill.py [--feather PX]
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAP = os.path.join(ROOT, "map")


def bounds_of(mid):
    meta = json.load(open(os.path.join(MAP, "maps.json")))["maps"]
    m = next(q for q in meta if q["id"] == mid)
    return m["bounds"], tuple(m["art"])


def world_to_art(b, art, x, y):
    """The page's worldToArt, verbatim."""
    u = (y - b["y1"]) / (b["y0"] - b["y1"]) * art[0]
    v = (x - b["xN"]) / (b["xS"] - b["xN"]) * art[1]
    return u, v


def hole_mask(cover, radius):
    """Unknown px that a morphological closing of the painted mask bridges.

    A hole is a gap the drawn art surrounds: dilate the painted mask by
    `radius`, erode it back, and whatever lies inside the bridge but has no
    paint is a hole. Coastlines come back unchanged (dilate then erode), so the
    open sea is never filled. Worked at 1/4 resolution: 4 art px = 69 yd, well
    below anything this atlas resolves.
    """
    h, w = cover.shape
    f = 4
    sm = Image.fromarray((cover * 255).astype(np.uint8), "L").resize((w // f, h // f), Image.BOX)
    small = np.asarray(sm) > 127
    k = max(3, int(radius / f) * 2 + 1)
    m = Image.fromarray((small * 255).astype(np.uint8), "L")
    closed = m.filter(ImageFilter.MaxFilter(k)).filter(ImageFilter.MinFilter(k))
    bridged = np.asarray(closed) > 127
    hole_small = bridged & ~small
    hole = np.asarray(Image.fromarray((hole_small * 255).astype(np.uint8), "L")
                      .resize((w, h), Image.NEAREST)) > 0
    return hole & ~cover


def bake(mid, feather, radius):
    b, art = bounds_of(mid)
    W, H = art
    atlas = json.load(open(os.path.join(MAP, "atlas.json")))
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    drawn = 0
    for t in atlas["tiles"]:
        if t.get("map") != mid or not t.get("w"):
            continue
        w = t["w"]
        au, av = world_to_art(b, art, w["xN"], w["y0"])
        bu, bv = world_to_art(b, art, w["xS"], w["y1"])
        u0, u1 = min(au, bu), max(au, bu)
        v0, v1 = min(av, bv), max(av, bv)
        tw = max(1, int(round(u1 - u0)))
        th = max(1, int(round(v1 - v0)))
        tile = Image.open(os.path.join(MAP, "atlas", "%d_%d.png" % (t["i"], t["j"]))).convert("RGBA")
        tile = tile.resize((tw, th), Image.BILINEAR)
        canvas.alpha_composite(tile, (int(round(u0)), int(round(v0))))
        drawn += 1

    cover = np.asarray(canvas)[:, :, 3] >= 200
    holes = hole_mask(cover, radius)
    hole_px = int(holes.sum())

    base = Image.open(os.path.join(MAP, "world_%d.png" % mid)).convert("RGBA")
    if base.size != (W, H):
        base = base.resize((W, H), Image.LANCZOS)
    base_a = np.asarray(base)[:, :, :3].astype(np.int16)
    base_alpha = np.asarray(base)[:, :, 3]
    usable = (base_alpha > 8) & (base_a.max(2) > 14)

    fill = holes & usable
    mask = Image.fromarray((fill * 255).astype(np.uint8), "L")
    if feather > 0:
        mask = mask.filter(ImageFilter.GaussianBlur(feather))
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    out.putalpha(mask)
    path = os.path.join(MAP, "atlas_fill_%d.png" % mid)
    out.save(path)
    print("map %d: %d tiles, art %dx%d, enclosed hole %.2f%% (%d px), "
          "base covers %.1f%% of it -> %s (%.1f KB)"
          % (mid, drawn, W, H, 100.0 * hole_px / (W * H), hole_px,
             100.0 * float(fill.sum()) / max(1, hole_px), os.path.basename(path),
             os.path.getsize(path) / 1024.0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--feather", type=float, default=1.6, help="mask blur, art px")
    ap.add_argument("--radius", type=float, default=60.0, help="hole bridging radius, art px")
    args = ap.parse_args()
    for mid in (0, 1):
        bake(mid, args.feather, args.radius)
    return 0


if __name__ == "__main__":
    sys.exit(main())
