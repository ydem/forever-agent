# Map bake — evaluation snapshot

These are the working scripts that produced the `map/` folder consumed by
`tools/mapart/export_mapart.py --map-dir`. They are a snapshot for trying the
map today, not the final Go port.

## Requirements

- Python 3.10+
- `pip install -r requirements.txt` (Pillow, numpy)
- the game client, installed as CASC (the folder holding `.build.info`,
  product `wowf`; for 1.60.1 the product row is `wowf`)
- the server's extracted DB2 folder (`.../server/data/dbc/enUS`, WDC5)
- AzerothGPS installed in the client (`Interface/AddOns/AzerothGPS`).
  It is read-only input: never commit its Lua or BLP files, and never commit
  client art.
- a CASC FileDataID extractor. `cascx.cpp` here is ours; build it against
  CascLib and put the exe at `../casc/bin/cascx.exe`, or use the
  `forever-agent casc-cat` fallback below.

## Expected layout

The scripts resolve everything relative to their parent folder, so the drop
expects this tree:

```
tools/mapart/
  bake/                 these scripts
  data/addon/           copy of three AzerothGPS files (see below)
  casc/bin/cascx.exe    optional, if you use our extractor
  casc/minimap/         BLP cache written by bake_maps.py
  casc/out/             BLP cache written by bake_zone.py
  map/                  the bake output (the --map-dir)
```

Copy these three files from the add-on into `tools/mapart/data/addon/`:

```
Interface/AddOns/AzerothGPS/Data/Minimap.lua
Interface/AddOns/AzerothGPS/Data/Zones.lua
Interface/AddOns/AzerothGPS/CityGrid.lua
```

`bake_atlas.py` reads the add-on install directly (`Atlas/Data/BakedZones.lua`
and `Atlas/Media/Textures/MapZones/`); the three copies above cover the other
steps. They are add-on data, not ours to redistribute.

## Edit these constants

| File | Constant | Meaning |
|---|---|---|
| `bake_maps.py` | `STORE`, `PRODUCT` | CASC install folder; `wowf` |
| `bake_maps.py` | `CASCX` | path to the FileDataID extractor |
| `bake_atlas.py` | `ADDON` | your AzerothGPS install folder |
| `bake_zone.py` | `DBC`, `STORE`, `PRODUCT`, `CASCX` | DB2 folder and CASC extractor |
| `bake_zones.py` | `DBC` | DB2 folder |

Paths are currently written for our local install; change them in place.

## Run order

From the repo root:

```bash
cd tools/mapart/bake
python bake_maps.py          # minimap/, world_<id>.png, maps.json
python bake_atlas.py         # atlas/, atlas.json
python bake_atlas_fill.py    # atlas_fill_<id>.png (needs the two above)
python bake_city_maps.py     # city/, city.json
python bake_zone.py 947      # zone/947_full.png (world parchment)
python bake_zones.py         # zones.json
python bake_zone_shapes.py   # zone_shapes.json
```

Then build the dashboard folder:

```bash
cd ../../..
python tools/mapart/export_mapart.py --map-dir tools/mapart/map --out <art-folder> --maps 0,1
```

The exporter's `--check` verifies an existing folder.

## If you do not have cascx.exe

`bake_maps.py` and `bake_zone.py` write the FileDataID list first and only then
call the extractor. If the extractor is missing, run the step once, fill the
cache with the repo's own `casc-cat`, then run it again:

```bash
CLIENT="D:/Games/World of Warcraft"
while read f; do
  [ -f "tools/mapart/casc/minimap/$f.blp" ] || \
    ./bin/forever-agent.exe casc-cat --install "$CLIENT" --product wowf \
      --fdid "$f" --out "tools/mapart/casc/minimap/$f.blp"
done < tools/mapart/casc/minimap/fdids.txt
```

Use the same loop with `tools/mapart/casc/out/fdids.txt` ->
`tools/mapart/casc/out/<fdid>.blp` for `bake_zone.py`. The second run sees the
cache and skips the subprocess.

## Notes and known gaps

- `bake_maps.py` in this drop already writes the `world` block (`FRAME947[map]`
  + `land_crop(world_<id>.png)`) on a fresh bake. That is the fix agreed for the
  PR; the original script only preserved it from an old `maps.json`.
- `bake_zone.py 947` is the only zone bake the exporter needs (`zone/947_full.png`
  becomes `world_atlas.png`). `1414` is optional and not used by the exporter.
- `bake_zones.py` and `bake_maps.py` refuse to overwrite an existing output
  without `--force`; start on a fresh folder or pass `--force` deliberately.
- `bake_zone_shapes.py` reads `map/mobs*.json` for the sea trim if present.
  Without them the bake still runs, but coastal cells with spawns are not
  protected.
- `bake_zone_shapes.py --check` reports per-zone ring/raster agreement.
- No client art and no AzerothGPS file belongs in the repo or the PR.
