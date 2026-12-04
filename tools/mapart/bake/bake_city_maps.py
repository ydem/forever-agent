#!/usr/bin/env python3
"""Bake the capitals' interiors into map/city/<uiMap>.png + map/city.json.

Source: AzerothGPS CityGrid.lua (the add-on's walk grids). Each entry is
`{cont, cell, x0, y0, w, h, cells}`; `cells` is w*h characters, x-major
(`index = xi*h + yi`), digit 0 = no floor, 1..7 = height band. One pixel per
cell here, 2 px after the scale, so the image sits exactly on its world rect
and the page can place it with the map's own projection.

The page draws a city image over the atlas tiles once the view is inside its
rect and below CITY_YPP yards per pixel, which is what gives Ironforge and
Undercity a floor plan instead of the surface terrain.
"""
import json
import os
import re
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "data", "addon", "CityGrid.lua")
OUT = os.path.join(ROOT, "map", "city")
META = os.path.join(ROOT, "map", "city.json")

CITY_IDS = {"Stormwind City": 1453, "Orgrimmar": 1454, "Ironforge": 1455,
            "Thunder Bluff": 1456, "Darnassus": 1457, "Undercity": 1458}

# height band -> colour, dark stone to lit gold
BANDS = [(0, 0, 0, 0),
         (38, 40, 46, 255), (52, 55, 62, 255), (68, 71, 79, 255), (86, 88, 96, 255),
         (108, 108, 112, 255), (136, 131, 120, 255), (172, 158, 128, 255),
         (214, 190, 138, 255)]
SCALE = 2


def parse(path):
    src = open(path, encoding="utf-8", errors="replace").read()
    out = {}
    for name, uid in CITY_IDS.items():
        i = src.index('ns.CityGridData["%s"]' % name)
        seg = src[i:i + 400000]
        hdr = seg[:seg.index("cells")]
        nums = {k: float(v) for k, v in re.findall(r"(\w+)\s*=\s*(-?[\d.]+)", hdr)}
        cells = re.search(r'cells\s*=\s*"([^"]*)"', seg).group(1)
        w, h = int(nums["w"]), int(nums["h"])
        if len(cells) != w * h:
            sys.exit("%s: %d cells, expected %d" % (name, len(cells), w * h))
        out[uid] = dict(name=name, cont=int(nums["cont"]), cell=nums["cell"],
                        x0=nums["x0"], y0=nums["y0"], w=w, h=h, cells=cells)
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    cities = parse(SRC)
    list_out = []
    for uid, c in sorted(cities.items()):
        w, h, cell = c["w"], c["h"], c["cell"]
        idx = np.frombuffer(c["cells"].encode("ascii"), np.uint8).reshape(w, h)
        band = (idx - ord("0")).clip(0, 8)          # 0 = no floor
        img = np.zeros((h, w, 4), np.uint8)          # image x = yi (col), y = xi (row)
        for b in range(1, 9):
            mask = band == b
            if mask.any():
                img[mask.T] = BANDS[b]
        img = np.repeat(np.repeat(img, SCALE, axis=0), SCALE, axis=1)
        path = os.path.join(OUT, "%d.png" % uid)
        Image.fromarray(img, "RGBA").save(path)
        x1, y1 = c["x0"] + w * cell, c["y0"] + h * cell
        entry = dict(id=uid, name=c["name"], map=c["cont"], file="/map/city/%d.png" % uid,
                     xN=x1, xS=c["x0"], y0=c["y0"], y1=y1,          # world rect
                     cell=cell, px=(w * SCALE, h * SCALE),
                     floor=int((band > 0).sum()), cells=w * h)
        list_out.append(entry)
        print("%-14s %4dx%-4d cells %6d floors %6d -> %s" %
              (c["name"], w, h, w * h, entry["floor"], os.path.basename(path)))
    json.dump({"source": "AzerothGPS CityGrid.lua walk grids, band = height",
               "scale": SCALE, "list": list_out},
              open(META, "w"), indent=1)
    print("wrote %s (%d cities)" % (META, len(list_out)))


if __name__ == "__main__":
    main()
