#!/usr/bin/env python3
"""Bake map/zone_shapes.json from the AzerothGPS 33-yd zone raster.

Source of truth for every zone shape is the add-on's own Router.ZoneAt table
(data/addon/Zones.lua): for each world map, a 1024x1024 grid of 33.3333-yard
cells, each holding one UiMap id (0 = no zone). Two cities, Ironforge (1455)
and Undercity (1458), have no raster cells; their walk grids in CityGrid.lua
give the footprint instead.

Output (map/zone_shapes.json):
  grid   : the run table, verbatim per row, so the page answers a hover with a
           single cell lookup (row -> runs -> uiMap). One zone per cell means
           two zones can never both claim the cursor.
  zones  : per map, per uiMap, closed rings in world yards [x, y]. Rings are
           the boundary of the zone's own cells (holes included), simplified
           with Douglas-Peucker only -- no smoothing pass, so no ring ever
           leaves its own cells by more than the tolerance.

Trace maths are the add-on's:
  row = floor((32 - x/533.3333)*16)   column = floor((32 - y/533.3333)*16)
so a cell (row, col) spans
  x in [T*(32-row/16)-T/16, T*(32-row/16)]
  y in [T*(32-col/16)-T/16, T*(32-col/16)],  T = 533.3333

Usage:  python scripts/bake_zone_shapes.py [--tol YD] [--check]

Sea trim
--------
The add-on's raster is the client's *area* table, so a coastal zone owns a
block of open sea (Westfall is 63 % water cells, Stranglethorn 58 %). Those
cells carry no land and no unit, and they are what made the highlight balloon
over the ocean. The bake drops them:

  sea      = the flat sea colour (16,26,32) or empty black in map/world_<id>.png,
             sampled per 33-yd cell (the base art the page actually draws)
  open sea = sea cells 8-connected to the map border (a lake stays enclosed)
  dropped  = zone cell that is open sea AND has no creature spawn

A cell with any member of map/mobs*.json in it is never dropped, so no
populated ground can be cut. Inland zones lose nothing; `--no-sea-trim` bakes
the raw raster again.

Detached islands
----------------
The raster also gives a zone any island its rectangle happens to cover (the
custom isle west of Stranglethorn is 235 STV cells). `drop_far_parts` keeps the
largest 8-connected blob of what survived the sea trim, plus any islet within
`gap` cells of it, so a zone stops claiming land it never owned. The hover
grid is untouched: it is still the add-on's table, verbatim.
"""
import argparse
import json
import os
import re
import sys
from array import array

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ZONES_LUA = os.path.join(ROOT, "data", "addon", "Zones.lua")
CITY_LUA = os.path.join(ROOT, "data", "addon", "CityGrid.lua")
OUT = os.path.join(ROOT, "map", "zone_shapes.json")
SIZES_FILE = os.path.join(ROOT, "map", "zones.json")

T = 533.3333            # world size of the 32x32 raster frame, yards
CELL = T / 16.0         # 33.3333 yd
GRID = 1024             # cells per axis (16 per zone-raster unit, 32 units)

# CityGrid: the two capitals the zone raster does not carry. cont + uiMap.
CITY_IDS = {"Ironforge": 1455, "Undercity": 1458}


# ----------------------------------------------------------------------------- parse
def parse_zones_lua(path):
    """{map: {row: [uiMap, run, uiMap, run, ...]}}"""
    maps, cur = {}, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"\s*ns\.Zones\[(\d+)\]\s*=\s*\{\s*chunk\s*=\s*([\d.]+)", line)
            if m:
                cur = int(m.group(1))
                maps[cur] = {}
                continue
            m = re.match(r"\s*\[(\d+)\]\s*=\s*\{([^}]*)\}", line)
            if m and cur is not None:
                vals = [int(x) for x in m.group(2).split(",") if x.strip()]
                if sum(vals[1::2]) != GRID:
                    raise SystemExit("row %s of map %d does not sum to %d" % (m.group(1), cur, GRID))
                maps[cur][int(m.group(1))] = vals
    return maps


def expand_rows(vals):
    """runs -> 1024 uiMap ids, left to right."""
    out = []
    for i in range(0, len(vals), 2):
        out.extend([vals[i]] * vals[i + 1])
    return out


def build_grid(rows):
    """1024x1024 array('H') of uiMap id, 0 = none."""
    g = array("H", [0]) * (GRID * GRID)
    for r, vals in rows.items():
        base = r * GRID
        g[base:base + GRID] = array("H", expand_rows(vals))
    return g


def cell_world(r, c):
    """World rect of cell (row, col): (xmin, xmax, ymin, ymax)."""
    xmax = T * (32.0 - r / 16.0)
    ymax = T * (32.0 - c / 16.0)
    return xmax - CELL, xmax, ymax - CELL, ymax


# ----------------------------------------------------------------------------- sea
SEA_RGB = np.array([16, 26, 32])          # the flat sea colour of map/world_<id>.png
MOBS = {0: "mobs.json", 1: "mobs_1.json", 2991: "mobs_2991.json"}
MAPS_JSON = os.path.join(ROOT, "map", "maps.json")


def load_sea(mid):
    """Share of each 33-yd cell that is open-sea art, 0..1, from the drawn base."""
    meta = json.load(open(MAPS_JSON))["maps"]
    m = next(q for q in meta if q["id"] == mid)
    W, H = m["art"]
    b = m["bounds"]
    img = np.asarray(Image.open(os.path.join(ROOT, "map", "world_%d.png" % mid)).convert("RGB")).astype(np.int16)
    flat = np.abs(img - SEA_RGB).max(2) <= 8
    void = img.max(2) <= 12
    is_sea = flat | void
    r = np.arange(GRID)
    R, C = np.meshgrid(r, r, indexing="ij")
    x = T * (32.0 - (R + 0.5) / 16.0)
    y = T * (32.0 - (C + 0.5) / 16.0)
    v = ((x - b["xN"]) / (b["xS"] - b["xN"]) * (H - 1)).round().astype(int).clip(0, H - 1)
    u = ((y - b["y1"]) / (b["y0"] - b["y1"]) * (W - 1)).round().astype(int).clip(0, W - 1)
    inside = ((x >= min(b["xN"], b["xS"])) & (x <= max(b["xN"], b["xS"])) &
              (y >= min(b["y0"], b["y1"])) & (y <= max(b["y0"], b["y1"])))
    acc = np.zeros((GRID, GRID), np.float32)
    for dv in (-1, 0, 1):
        for du in (-1, 0, 1):
            vv = (v + dv).clip(0, H - 1)
            uu = (u + du).clip(0, W - 1)
            acc += is_sea[vv, uu]
    frac = acc / 9.0
    frac[~inside] = 1.0                     # no art out there = sea
    return frac


def open_sea_mask(sea, thresh):
    """Sea cells reachable from the map border; lakes stay False."""
    wet = sea >= thresh
    seen = np.zeros_like(wet)
    stack = []
    for i in range(GRID):
        for r, c in ((i, 0), (i, GRID - 1), (0, i), (GRID - 1, i)):
            if wet[r, c] and not seen[r, c]:
                seen[r, c] = True
                stack.append((r, c))
    while stack:
        r, c = stack.pop()
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                rr, cc = r + dr, c + dc
                if 0 <= rr < GRID and 0 <= cc < GRID and wet[rr, cc] and not seen[rr, cc]:
                    seen[rr, cc] = True
                    stack.append((rr, cc))
    return seen


def spawn_cells(mid):
    """Cells holding at least one server spawn: never trimmed away."""
    out = np.zeros((GRID, GRID), bool)
    path = os.path.join(ROOT, "map", MOBS.get(mid, ""))
    if not os.path.exists(path):
        return out
    for row in json.load(open(path)):
        try:
            x, y = float(row[2]), float(row[3])
        except (TypeError, ValueError, IndexError):
            continue
        r = int((32 - x / T) * 16)
        c = int((32 - y / T) * 16)
        if 0 <= r < GRID and 0 <= c < GRID:
            out[r, c] = True
    return out


def drop_far_parts(cells, gap=2):
    """Keep the biggest blob plus any islet within `gap` cells of it."""
    have = set(cells); seen = set(); comps = []
    for st in cells:
        if st in seen: continue
        stack, comp = [st], []
        seen.add(st)
        while stack:
            v = stack.pop(); comp.append(v)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    n = (v[0] + dr, v[1] + dc)
                    if n in have and n not in seen:
                        seen.add(n); stack.append(n)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    if len(comps) <= 1:
        return cells
    halo = set()
    for (r, c) in comps[0]:
        for dr in range(-gap, gap + 1):
            for dc in range(-gap, gap + 1):
                halo.add((r + dr, c + dc))
    keep = set(comps[0])
    for comp in comps[1:]:
        if any(p in halo for p in comp):
            keep |= set(comp)
    return [p for p in cells if p in keep]


# ----------------------------------------------------------------------------- trace
def trace_cells(cells):
    """Boundary rings of a set of (r, c) cells.

    Every cell contributes the sides that touch a non-member. All sides are
    directed so the cell sits on the right of travel (index space: c right,
    r down); at a pinch vertex (two cells meeting at a corner) the sharpest
    right turn is taken, which keeps the two loops separate. Holes fall out as
    their own rings.
    """
    have = set(cells)
    nxt = {}

    def add(a, b):
        nxt.setdefault(a, []).append(b)

    for (r, c) in have:
        if (r - 1, c) not in have: add((r, c), (r, c + 1))          # north side
        if (r, c + 1) not in have: add((r, c + 1), (r + 1, c + 1))  # east side
        if (r + 1, c) not in have: add((r + 1, c + 1), (r + 1, c))  # south side
        if (r, c - 1) not in have: add((r + 1, c), (r, c))          # west side

    rings = []
    while nxt:
        start = next(iter(nxt))
        ring = [start]
        cur = start
        prev_dir = None
        while True:
            outs = nxt.get(cur)
            if not outs:
                break
            if len(outs) == 1:
                nv = outs.pop()
                if not outs:
                    del nxt[cur]
                dr, dc = nv[0] - cur[0], nv[1] - cur[1]
            else:
                # pinch: sharpest right turn, then straight, then left, then back
                if prev_dir is None:
                    dr, dc = 0, 0
                else:
                    dr, dc = prev_dir
                # right turn in (c, r) screen space: (dc, dr) -> (-dr, dc)
                want = [(-dc, dr), (dr, dc), (dc, -dr), (-dr, -dc)]
                pick = None
                for wdr, wdc in want:
                    cand = (cur[0] + wdr, cur[1] + wdc)
                    if cand in outs:
                        pick = (wdr, wdc, cand)
                        break
                if pick is None:
                    pick = None
                    for cand in outs:
                        pick = (cand[0] - cur[0], cand[1] - cur[1], cand)
                        break
                wdr, wdc, cand = pick
                outs.remove(cand)
                if not outs:
                    del nxt[cur]
                nv = cand
                dr, dc = wdr, wdc
            prev_dir = (dr, dc)
            ring.append(nv)
            cur = nv
            if cur == start:
                break
        if len(ring) >= 4:               # at least one enclosed cell
            rings.append(ring[:-1])      # last vertex repeats the first
    return rings


def ring_world(ring):
    """(r, c) lattice points -> world [x, y] yards."""
    pts = []
    for (r, c) in ring:
        pts.append([round(T * (32.0 - r / 16.0), 1),
                    round(T * (32.0 - c / 16.0), 1)])
    return pts


# ----------------------------------------------------------------------------- simplify
def _dp(pts, tol):
    """Iterative Douglas-Peucker on an open chain."""
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if seg2 == 0.0:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                u = ((px - ax) * dx + (py - ay) * dy) / seg2
                u = 0.0 if u < 0.0 else (1.0 if u > 1.0 else u)
                qx, qy = ax + u * dx, ay + u * dy
                d2 = (px - qx) ** 2 + (py - qy) ** 2
            if d2 > best:
                best, bi = d2, i
        if best > tol * tol:
            keep[bi] = True
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, k in zip(pts, keep) if k]


def simplify_ring(pts, tol):
    """Douglas-Peucker on a closed ring, split at its two farthest-apart points."""
    n = len(pts)
    if n < 5:
        return pts
    x0, y0 = pts[0]
    far, fd = 0, -1.0
    for i in range(1, n):
        d = (pts[i][0] - x0) ** 2 + (pts[i][1] - y0) ** 2
        if d > fd:
            fd, far = d, i
    a = _dp(pts[:far + 1], tol)
    b = _dp(pts[far:] + [pts[0]], tol)
    out = a + b[1:]
    if out[-1] == out[0]:
        out = out[:-1]
    return out if len(out) >= 3 else pts


def ring_area(pts):
    s = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        s += x0 * y1 - x1 * y0
    return s / 2.0


# ----------------------------------------------------------------------------- cities
def parse_city_lua(path, names):
    """{uiMap: (w, h, cell, x0, y0, mask)} for a city's walk grid."""
    src = open(path, encoding="utf-8", errors="replace").read()
    out = {}
    for name, uid in names.items():
        i = src.index('ns.CityGridData["%s"]' % name)
        seg = src[i:i + 400000]
        hdr = seg[:seg.index("cells")]
        nums = {k: float(v) for k, v in re.findall(r"(\w+)\s*=\s*(-?[\d.]+)", hdr)}
        cells = re.search(r'cells\s*=\s*"([^"]*)"', seg).group(1)
        w, h = int(nums["w"]), int(nums["h"])
        if len(cells) != w * h:
            raise SystemExit("%s: cells %d != w*h %d" % (name, len(cells), w * h))
        out[uid] = (w, h, nums["cell"], nums["x0"], nums["y0"], cells)
    return out


def city_cells(w, h, cells):
    """Nonzero cells of the walk grid. The bake stores x-major (index x*h + y)."""
    got = set()
    for xi in range(w):
        base = xi * h
        for yi in range(h):
            if cells[base + yi] != "0":
                got.add((xi, yi))
    return got


def morph_cells(cells, close_r, min_cells):
    """Close thin gaps, then drop specks.

    The walk grid is a floor mask: room walls and doorways leave one-cell
    slits and single-cell crumbs, which would trace as dozens of extra rings.
    A square closing of radius close_r welds the districts into one footprint;
    components under min_cells (crumbs, pillars) are dropped.
    """
    if close_r > 0:
        grown = set()
        for (x, y) in cells:
            for dx in range(-close_r, close_r + 1):
                for dy in range(-close_r, close_r + 1):
                    grown.add((x + dx, y + dy))
        shrunk = set()
        for (x, y) in grown:
            ok = True
            for dx in range(-close_r, close_r + 1):
                for dy in range(-close_r, close_r + 1):
                    if (x + dx, y + dy) not in grown:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                shrunk.add((x, y))
        cells = shrunk
    seen, keep = set(), set()
    for start in cells:
        if start in seen:
            continue
        seen.add(start)
        stack, comp = [start], []
        while stack:
            v = stack.pop()
            comp.append(v)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    n = (v[0] + dx, v[1] + dy)
                    if n in cells and n not in seen:
                        seen.add(n)
                        stack.append(n)
        if len(comp) >= min_cells:
            keep |= set(comp)
    return keep


def city_ring_world(ring, cell, x0, y0):
    """City lattice point (xi, yi) -> world yard corner."""
    return [[round(x0 + xi * cell, 1), round(y0 + yi * cell, 1)] for (xi, yi) in ring]


# ----------------------------------------------------------------------------- checks
def fill_iou(rings_world, cells_world):
    """Fraction of the zone's own cells whose centre is inside the rings (evenodd)."""
    if not rings_world:
        return 0.0
    lo_x = min(min(p[0] for p in r) for r in rings_world)
    hi_x = max(max(p[0] for p in r) for r in rings_world)
    lo_y = min(min(p[1] for p in r) for r in rings_world)
    hi_y = max(max(p[1] for p in r) for r in rings_world)
    hit = 0
    tot = 0
    for (x, y) in cells_world:
        if x < lo_x or x > hi_x or y < lo_y or y > hi_y:
            continue
        tot += 1
        inside = False
        for ring in rings_world:
            n = len(ring)
            for i in range(n):
                x0, y0 = ring[i]
                x1, y1 = ring[(i + 1) % n]
                if (y0 > y) != (y1 > y):
                    xi = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                    if xi > x:
                        inside = not inside
        if inside:
            hit += 1
    return hit / tot if tot else 0.0


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tol", type=float, default=18.0, help="Douglas-Peucker tolerance, yards")
    ap.add_argument("--city-close", type=int, default=3, help="closing radius on the walk grid, cells")
    ap.add_argument("--city-min-cells", type=int, default=40, help="drop walk-grid components under this")
    ap.add_argument("--city-tol", type=float, default=8.0, help="Douglas-Peucker tolerance for cities, yards")
    ap.add_argument("--check", action="store_true", help="report per-zone ring/raster agreement")
    ap.add_argument("--no-sea-trim", action="store_true", help="keep the raw area-table cells, sea included")
    ap.add_argument("--sea-thresh", type=float, default=0.5, help="share of a cell that must be sea art to drop it")
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()

    tables = parse_zones_lua(ZONES_LUA)
    cities = parse_city_lua(CITY_LUA, CITY_IDS)

    doc = {
        "source": "AzerothGPS Zones.lua cell raster (33.3333 yd) + CityGrid.lua for 1455/1458",
        "chunk": T,
        "grid": GRID,
        "tol": args.tol,
        "maps": {},
    }

    stats = []
    trimmed = 0
    parts_dropped = 0
    for mid in sorted(tables):
        rows = tables[mid]
        g = build_grid(rows)
        ids = sorted({v for v in g if v})
        sea = opensea = spawn = None
        if not args.no_sea_trim:
            sea = load_sea(mid)
            opensea = open_sea_mask(sea, args.sea_thresh)
            spawn = spawn_cells(mid)
            print("map %d: sea cells %.1f%% of the grid, %d spawn cells"
                  % (mid, 100.0 * (sea >= args.sea_thresh).mean(), int(spawn.sum())))
        zones = {}
        for uid in ids:
            cells = [(i // GRID, i % GRID) for i, v in enumerate(g) if v == uid]
            dropped = 0
            if opensea is not None:
                keep = []
                for rc in cells:
                    if opensea[rc] and sea[rc] >= args.sea_thresh and not spawn[rc]:
                        dropped += 1
                    else:
                        keep.append(rc)
                cells = keep
                trimmed += dropped
            before = len(cells)
            cells = drop_far_parts(cells)
            cut = before - len(cells)
            parts_dropped += cut
            rings = [ring_world(r) for r in trace_cells(cells)]
            rings = [simplify_ring(r, args.tol) for r in rings]
            rings = [r for r in rings if abs(ring_area(r)) >= 900.0]
            pts = 0
            for r in rings:
                pts += len(r)
            zones[str(uid)] = {"rings": rings, "cells": len(cells), "dropped": dropped,
                               "parts_dropped": cut, "points": pts}
            if args.check:
                iou = fill_iou(rings, [((cell_world(r, c)[0] + cell_world(r, c)[1]) / 2,
                                        (cell_world(r, c)[2] + cell_world(r, c)[3]) / 2)
                                       for (r, c) in cells])
                stats.append((mid, uid, len(cells), len(rings), pts, iou))
        doc["maps"][str(mid)] = {
            "rows": {str(r): v for r, v in sorted(rows.items())},
            "zones": zones,
        }

    # Cities: footprint rings, drawn and hovered like a raster zone.
    for uid, (w, h, cell, x0, y0, mask) in cities.items():
        raw = city_cells(w, h, mask)
        cells = morph_cells(raw, args.city_close, args.city_min_cells)
        rings = [city_ring_world(r, cell, x0, y0) for r in trace_cells(cells)]
        rings = [simplify_ring(r, args.city_tol) for r in rings]
        rings = [r for r in rings if abs(ring_area(r)) >= 30.0]
        doc["maps"].setdefault("0", {"rows": {}, "zones": {}})
        doc["maps"]["0"]["zones"][str(uid)] = {
            "rings": rings, "cells": len(raw), "points": sum(len(r) for r in rings),
            "city": True, "cell": cell,
        }
        if args.check:
            cs = [((x0 + (xi + 0.5) * cell), (y0 + (yi + 0.5) * cell)) for (xi, yi) in raw]
            stats.append((0, uid, len(raw), len(rings), sum(len(r) for r in rings),
                          fill_iou(rings, cs)))

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    doc["sea_trim"] = {"enabled": not args.no_sea_trim, "thresh": args.sea_thresh, "dropped": trimmed}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    size = os.path.getsize(args.out)
    print("wrote %s  %.1f KB  tol %.0f yd" % (args.out, size / 1024.0, args.tol))

    total_rings = sum(len(z["rings"]) for m in doc["maps"].values() for z in m["zones"].values())
    total_pts = sum(z["points"] for m in doc["maps"].values() for z in m["zones"].values())
    total_zones = sum(len(m["zones"]) for m in doc["maps"].values())
    print("zones %d  rings %d  points %d  sea cells dropped %d  island cells dropped %d"
          % (total_zones, total_rings, total_pts, trimmed, parts_dropped))

    if args.check and stats:
        print("%-3s %-5s %7s %5s %6s %6s" % ("map", "uimap", "cells", "rings", "points", "iou"))
        worst = sorted(stats, key=lambda s: s[5])[:10]
        for mid, uid, nc, nr, np_, iou in stats:
            print("%-3d %-5d %7d %5d %6d %6.3f" % (mid, uid, nc, nr, np_, iou))
        print("\nworst agreement:")
        for mid, uid, nc, nr, np_, iou in worst:
            print("  map %d uiMap %d cells %d rings %d iou %.3f" % (mid, uid, nc, nr, iou))
        bad = [s for s in stats if s[4] is not None and (
            (s[1] in (1455, 1458) and s[5] < 0.95) or
            (s[1] not in (1455, 1458) and s[5] < 0.995))]
        print("zones under the agreement floor: %d" % len(bad))
        return 0 if not bad else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
