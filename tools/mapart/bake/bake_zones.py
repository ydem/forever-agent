#!/usr/bin/env python3
"""Bake zone names + world rectangles for the dashboard map (no art).

Sources (client DB2, enUS):
  UiMap.db2           ID, Name (localized string), ParentUiMapID
  UiMapAssignment.db2 UiMapID, MapID, AreaID, Region = [min.xyz, max.xyz] in yards

Output: map/zones.json
  {source, convention, zones:[{map, id, name, parent, area, xN, xS, y0, y1,
                               w, h, w_yd, h_yd, depth}]}

x grows north, y grows west (same frame the minimap bake and app4.html use:
xN = max(x), xS = min(x), y0 = min(y) = east edge, y1 = max(y) = west edge).

The client's Region box IS the rectangle: bake_zone.py already relies on it for
Elwynn (UiMapAssignment 46739 gives 3470.83 x 2314.58 yd at the 1002:668 aspect).

Run:  python bake_zones.py [--force]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HEADLESS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HEADLESS.parent / "scripts"))
import dbc_import as D          # noqa: E402

DBC = Path(r"D:/Games/WOW_Forever/server/data/dbc/enUS")
OUT = HEADLESS / "map" / "zones.json"

# Same schemas bake_zone.py uses (ported from DB2Metadata.h).
META_MAP = {"file": "UiMap", "index_field": 1, "parent_field": 2, "fields": [
    ("FT_STRING", 1, True), ("FT_INT", 1, False), ("FT_INT", 1, True), ("FT_INT", 1, True),
    ("FT_BYTE", 1, False), ("FT_BYTE", 1, False), ("FT_INT", 1, True), ("FT_INT", 1, False),
    ("FT_INT", 1, True), ("FT_BYTE", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True),
    ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_BYTE", 1, True)]}
META_ASSIGN = {"file": "UiMapAssignment", "index_field": 3, "parent_field": -1, "fields": [
    ("FT_FLOAT", 2, True), ("FT_FLOAT", 2, True), ("FT_FLOAT", 6, True)] + [("FT_INT", 1, True)] * 8}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="overwrite an existing zones.json")
    args = ap.parse_args(argv)
    if OUT.exists() and not args.force:
        print("refusing to overwrite %s (use --force)" % OUT, file=sys.stderr)
        return 2

    uimap = D.DB2File(str(DBC / "UiMap.db2"), META_MAP)
    meta = {}
    for i in range(uimap.nrecords):
        rid = uimap.record_id(i)
        meta[rid] = (uimap.get_string(i, 0), uimap.get_value(i, 2))

    assign = D.DB2File(str(DBC / "UiMapAssignment.db2"), META_ASSIGN)
    zones, seen = [], set()
    for i in range(assign.nrecords):
        uimap_id = assign.get_value(i, 4)
        if uimap_id in seen:            # first assignment wins, as in bake_zone
            continue
        seen.add(uimap_id)
        map_id = assign.get_value(i, 6)
        area_id = assign.get_value(i, 7)
        x0, y0 = assign.get_value(i, 2, 0), assign.get_value(i, 2, 1)
        x1, y1 = assign.get_value(i, 2, 3), assign.get_value(i, 2, 4)
        name, parent = meta.get(uimap_id, ("", -1))
        if not name or not x0 and not x1:
            continue
        z = {"map": map_id, "id": uimap_id, "name": name, "parent": parent,
             "area": area_id,
             "xN": max(x0, x1), "xS": min(x0, x1),
             "y0": min(y0, y1), "y1": max(y0, y1)}
        z["w_yd"] = round(z["xN"] - z["xS"], 2)
        z["h_yd"] = round(z["y1"] - z["y0"], 2)
        zones.append(z)

    # depth: walk ParentUiMapID to the root so a label can prefer the deepest zone
    by_id = {z["id"]: z for z in zones}
    for z in zones:
        d, cur = 0, z["parent"]
        while cur in by_id and d < 8:
            d += 1
            cur = by_id[cur]["parent"]
        z["depth"] = d

    zones.sort(key=lambda z: (z["map"], z["depth"], -(z["w_yd"] * z["h_yd"])))
    meta_out = {"source": "UiMap + UiMapAssignment (client DB2, enUS)",
                "convention": {"x": "north-positive", "y": "west-positive",
                               "rect": "xN=max(x), xS=min(x), y0=min(y)=east, y1=max(y)=west"},
                "zones": zones}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(meta_out, ensure_ascii=False), encoding="utf-8")

    per_map = {}
    for z in zones:
        per_map[z["map"]] = per_map.get(z["map"], 0) + 1
    print("wrote", OUT, "zones", len(zones), "per map", dict(sorted(per_map.items())))
    for z in zones[:8]:
        print("  map %-3s depth %d %-28s %8.0f x %7.0f yd  id %d" %
              (z["map"], z["depth"], z["name"], z["w_yd"], z["h_yd"], z["id"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
