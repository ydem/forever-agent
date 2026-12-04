#!/usr/bin/env python3
"""Bake the game's own zone-map art (client CASC) into dashboard tiles.

Pipeline
  UiMapXMapArt.db2   UiMapID -> UiMapArtID        (parent lookup)
  UiMapArtTile.db2   art -> (row, col, FileDataID) (parent lookup)
  cascx.exe          FileDataID -> BLP (local CASC, product wowf)
  blp.py             BLP2 DXT1/DXT5 -> RGBA
  here               map/zone/<mapid>_<row>_<col>.png + map/zone.json

Each tile's rectangle is written in 0.png art px, the same frame atlas.json
uses, so app4.html repeats no projection.

World rectangles
  The client's own UiMapAssignment box IS the rectangle, because the art canvas
  is 1002x668 (C_Map.GetMapArtLayers default, and UiMapArtStyleLayer style 1),
  and every zone's assignment has exactly the 1002:668 aspect: Elwynn is
  3470.83 x 2314.58 yd. An earlier session registered Elwynn by SIFT against a
  1024x768 canvas and got 3543.05 x 2657.57 yd (ratio 1.33): that rect bakes the
  15% vertical stretch of the wrong canvas into the world placement.
  RECTS{} is only an override for a map whose art genuinely hangs off its box.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
HEADLESS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HEADLESS.parent / "scripts"))
import blp                      # noqa: E402
import dbc_import as D          # noqa: E402

DBC = Path(r"D:/Games/WOW_Forever/server/data/dbc/enUS")
CASCX = HEADLESS / "casc" / "bin" / "cascx.exe"
STORE = "D:/Games/World of Warcraft"
PRODUCT = "wowf"
BLP_CACHE = HEADLESS / "casc" / "out"
OUT = HEADLESS / "map" / "zone"

ART_W, ART_H = 1024, 768   # the 0.png world-art frame (atlas.json's frame)
ZW, ZH = 1002, 668         # the client's map-art canvas (C_Map.GetMapArtLayers, UiMapArtStyleLayer style 1)
WEST, EAST, NORTH, SOUTH = 16000.0, -19199.9, 7466.6, -18933.325

# world rect: y0/y1 west->east, xN/xS north->south (yards). The client's own
# UiMapAssignment box is the truth: 1429 is 3470.83 x 2314.58 yd, exactly 1002:668.
# A past session registered Elwynn at 3543.05 x 2657.57 (1.33 ratio) by matching a
# 1024x768 canvas -- that stretched the art 15% vertically. Never fit a rect by
# eye against a canvas of the wrong size.
RECTS = {}

META_X = {"file": "UiMapXMapArt", "index_field": -1, "parent_field": -1,
          "fields": [("FT_INT", 1, True), ("FT_INT", 1, True)]}
META_T = {"file": "UiMapArtTile", "index_field": -1, "parent_field": -1,
          "fields": [("FT_BYTE", 1, False), ("FT_BYTE", 1, False),
                     ("FT_BYTE", 1, False), ("FT_INT", 1, True)]}
# WorldMapOverlay: the client's DETAIL patches (roads, farms, towns, place names)
# painted on top of the base art. Layout proven against Goldshire: a 256x240 patch
# at (238,428) puts its GOLDSHIRE label ~20 art px from the world coordinate.
META_OV = {"file": "WorldMapOverlay", "index_field": 0, "parent_field": -1, "fields": [
    ("FT_INT", 1, False), ("FT_INT", 1, False), ("FT_SHORT", 1, False), ("FT_SHORT", 1, False),
    ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True),
    ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, False), ("FT_INT", 1, False),
    ("FT_INT", 1, True)]}
META_OVT = {"file": "WorldMapOverlayTile", "index_field": -1, "parent_field": -1,
            "fields": [("FT_BYTE", 1, False), ("FT_BYTE", 1, False),
                       ("FT_BYTE", 1, False), ("FT_INT", 1, True)]}
META_MAP = {"file": "UiMap", "index_field": 1, "parent_field": 2, "fields": [
    ("FT_STRING", 1, True), ("FT_INT", 1, False), ("FT_INT", 1, True), ("FT_INT", 1, True),
    ("FT_BYTE", 1, False), ("FT_BYTE", 1, False), ("FT_INT", 1, True), ("FT_INT", 1, False),
    ("FT_INT", 1, True), ("FT_BYTE", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True),
    ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_BYTE", 1, True)]}
META_ASSIGN = {"file": "UiMapAssignment", "index_field": 3, "parent_field": -1, "fields": [
    ("FT_FLOAT", 2, True), ("FT_FLOAT", 2, True), ("FT_FLOAT", 6, True)] + [("FT_INT", 1, True)] * 8}


def load_tables():
    xmap = D.DB2File(str(DBC / "UiMapXMapArt.db2"), META_X)
    art_of = {xmap.parent_id(i): xmap.get_value(i, 1) for i in range(xmap.nrecords)}

    tiles = D.DB2File(str(DBC / "UiMapArtTile.db2"), META_T)
    tiles_of = {}
    for i in range(tiles.nrecords):
        tiles_of.setdefault(tiles.parent_id(i), []).append(
            (tiles.get_value(i, 0), tiles.get_value(i, 1), tiles.get_value(i, 2),
             tiles.get_value(i, 3)))

    uimap = D.DB2File(str(DBC / "UiMap.db2"), META_MAP)
    names = {uimap.record_id(i): uimap.get_string(i, 0) for i in range(uimap.nrecords)}

    assign = D.DB2File(str(DBC / "UiMapAssignment.db2"), META_ASSIGN)
    boxes = {}
    for i in range(assign.nrecords):
        x0, y0 = assign.get_value(i, 2, 0), assign.get_value(i, 2, 1)
        x1, y1 = assign.get_value(i, 2, 3), assign.get_value(i, 2, 4)
        boxes.setdefault(assign.get_value(i, 4), {
            "y0": min(y0, y1), "y1": max(y0, y1),
            "xN": max(x0, x1), "xS": min(x0, x1),
            "src": "UiMapAssignment %d" % assign.record_id(i)})

    # detail overlays: WorldMapOverlay carries (w, h, offsetX, offsetY) in the same
    # 1024x768 art canvas as UiMapArtTile; its tiles are 256 px blocks.
    ovt = D.DB2File(str(DBC / "WorldMapOverlayTile.db2"), META_OVT)
    ov_tiles = {}
    for i in range(ovt.nrecords):
        ov_tiles.setdefault(ovt.parent_id(i), []).append(
            (ovt.get_value(i, 0), ovt.get_value(i, 1), ovt.get_value(i, 3)))
    ov = D.DB2File(str(DBC / "WorldMapOverlay.db2"), META_OV)
    overlays = {}
    for i in range(ov.nrecords):
        oid = ov.record_id(i)
        tiles = ov_tiles.get(oid)
        if not tiles:
            continue
        overlays.setdefault(ov.get_value(i, 1), []).append({
            "id": oid, "w": ov.get_value(i, 2), "h": ov.get_value(i, 3),
            "ox": ov.get_value(i, 4), "oy": ov.get_value(i, 5),
            "tiles": sorted(tiles)})
    return art_of, tiles_of, names, boxes, overlays


def ensure_blps(fdids):
    missing = [f for f in fdids if not (BLP_CACHE / ("%d.blp" % f)).exists()]
    if not missing:
        return
    BLP_CACHE.mkdir(parents=True, exist_ok=True)
    listfile = BLP_CACHE / "fdids.txt"
    listfile.write_text("\n".join(map(str, missing)))
    cmd = [str(CASCX), STORE, PRODUCT, str(BLP_CACHE), "@" + str(listfile)]
    print("  cascx: %d missing" % len(missing))
    r = subprocess.run(cmd, capture_output=True, text=True)
    bad = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
    if bad:
        raise SystemExit("extraction failed:\n" + "\n".join(bad[:10]))


def art_px(rect, px, py):
    """art px (source tile space, 1002x668) -> 0.png art px (1024x768 frame)."""
    y = rect["y0"] + (px / ZW) * (rect["y1"] - rect["y0"])
    x = rect["xN"] - (py / ZH) * (rect["xN"] - rect["xS"])
    return ((y - WEST) / (EAST - WEST) * ART_W,
            (x - NORTH) / (SOUTH - NORTH) * ART_H)


def bake(maps):
    art_of, tiles_of, names, boxes, overlays = load_tables()
    OUT.mkdir(parents=True, exist_ok=True)
    out_maps = []
    for mapid in maps:
        art = art_of.get(mapid)
        if art is None:
            raise SystemExit("map %d has no UiMapXMapArt row" % mapid)
        rows = tiles_of.get(art)
        if not rows:
            raise SystemExit("art %d has no tiles" % art)
        rect = RECTS.get(mapid) or boxes.get(mapid)
        if not rect:
            raise SystemExit("no world rect for map %d" % mapid)
        fdids = sorted(r[3] for r in rows)
        ensure_blps(fdids)
        tiles_out = []
        for (row, col, layer, fdid) in rows:
            img, w, h = blp.decode(str(BLP_CACHE / ("%d.blp" % fdid)))
            if (w, h) != (256, 256):
                raise SystemExit("tile %d is %dx%d, expected 256x256" % (fdid, w, h))
            name = "%d_%d_%d.png" % (mapid, row, col)
            Image.fromarray(img, "RGBA").save(OUT / name, optimize=True)
            # tiles past the canvas edge are clipped by the client -- clamp, never extend
            u0, v0 = art_px(rect, col * 256, row * 256)
            u1, v1 = art_px(rect, min((col + 1) * 256, ZW), min((row + 1) * 256, ZH))
            tiles_out.append({"file": name, "fdid": fdid,
                              "u0": round(min(u0, u1), 3), "u1": round(max(u0, u1), 3),
                              "v0": round(min(v0, v1), 3), "v1": round(max(v0, v1), 3)})
        ypp = abs(rect["y1"] - rect["y0"]) / ZW
        # The client paints WorldMapOverlay patches over the base art; compose them
        # now so the browser draws ONE image per map, already in 0.png art px.
        ovs = overlays.get(art, [])
        ov_fdids = sorted({t[2] for o in ovs for t in o["tiles"]})
        if ov_fdids:
            ensure_blps(ov_fdids)
        full = Image.new("RGBA", (ZW, ZH), (0, 0, 0, 0))
        for (row, col, layer, fdid) in rows:
            full.paste(Image.open(OUT / ("%d_%d_%d.png" % (mapid, row, col))).convert("RGBA"),
                       (col * 256, row * 256))
        for o in ovs:
            patch = Image.new("RGBA", (o["w"], o["h"]), (0, 0, 0, 0))
            for (row, col, fdid) in o["tiles"]:
                img, w, h = blp.decode(str(BLP_CACHE / ("%d.blp" % fdid)))
                im = Image.fromarray(img, "RGBA")
                x, y = col * 256, row * 256
                im = im.crop((0, 0, min(w, o["w"] - x), min(h, o["h"] - y)))
                if im.width > 0 and im.height > 0:
                    patch.alpha_composite(im, (x, y))
            ox, oy = o["ox"], o["oy"]
            if ox >= ZW or oy >= ZH:
                continue
            # a piece can hang past the art canvas: the client clips it, so do we
            patch = patch.crop((0, 0, min(o["w"], ZW - ox), min(o["h"], ZH - oy)))
            full.alpha_composite(patch, (ox, oy))
        full_name = "%d_full.png" % mapid
        full.save(OUT / full_name, optimize=True)
        out_maps.append({"map": mapid, "name": names.get(mapid, ""), "art": [ZW, ZH],
                         "world": rect, "ypp": round(ypp, 3),
                         "full": full_name, "overlays": len(ovs),
                         "tiles": sorted(tiles_out, key=lambda t: t["file"])})
        print("map %d %-20s art %d  tiles %d  ypp %.2f  (%s)"
              % (mapid, names.get(mapid, "?"), art, len(tiles_out), ypp, rect.get("src", "")))
    meta = {"source": "client CASC zone art (UiMapArtTile), product wowf",
            "art": [ART_W, ART_H], "maps": out_maps}
    (OUT.parent / "zone.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print("wrote", OUT.parent / "zone.json")


if __name__ == "__main__":
    maps = [int(a) for a in sys.argv[1:]] or [1429, 1453]
    bake(maps)
