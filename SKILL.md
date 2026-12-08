---
name: hex-map-create
description: >-
  Generate 3D-printable hexagonal topographic hike trail maps from one or more
  GPX files using Blender 4.2+/5.x, the Blosm add-on, and the bundled Boolean
  Hex Frame.stl. Includes a `doctor` preflight check for Blender and Blosm,
  automatic GPX bounding-box padding, Overpass + OSM API v0.6 relation
  completion, watertight terrain base extrusion, hex cropping, forest/water
  overlays, beveled trail export, and preview rendering. Use whenever setting up
  or creating a 3D-printable hex trail map from GPX.
---

# Hex Map Create

## Overview

End-to-end portable workflow for turning one or more `.gpx` hike tracks into aligned, multi-color 3D-printable STLs (`Terrain.stl`, `Green.stl`, `Water.stl`, `Track.stl`) plus raw and final `.blend` files. All scripts use pure Python 3.10+ stdlib and bundle `assets/Boolean Hex Frame.stl` (`170.43 × 147.59 mm` inner hex), so the user only needs their `.gpx` file(s) plus Blender (`4.2+` / `5.x`) and the free Blosm add-on.

## Dependencies

- **Blender `4.2+` (Blender `5.1+` recommended):** Auto-detected across Windows, macOS, `PATH`, or `BLENDER_EXE`.
- **Blosm Blender add-on (free):** Must be installed and enabled in Blender (`Edit -> Preferences -> Add-ons`).
- **Python `3.10+` or `uv`:** Pure stdlib (`requirements`: none).
- **Bundled cutter asset:** `assets/Boolean Hex Frame.stl` (resolved relative to this skill folder).
- **Blosm data cache:** Defaults to `~/.cache/hex-map-create/blosm` (or `HEX_MAP_BLOSM_DIR`), configured in memory at runtime without overwriting user preferences.

## Workflow

Run commands from this skill's directory (or pass the full path to `scripts/hex_map_cli.py`), using `uv run` (preferred) or `python`.

### 1. Preflight Check (`doctor`) — Always Run First on a New Machine

Before running `build` for the first time (or if a user asks how to set this up), run `doctor`:

```powershell
uv run scripts/hex_map_cli.py doctor --output doctor_report.json
```

Inspect `doctor_report.json`:
- If `"all_ok": true`: proceed straight to Step 2.
- If `"all_ok": false`: read `"remediation"` and guide the user through completing setup, then re-run `doctor` until `"all_ok": true`:
  1. **Blender missing or `< 4.2`:** Ask the user to install Blender (`4.2+`, `5.1+` recommended) from `https://www.blender.org/download/` (or provide `--blender` / set `BLENDER_EXE` if installed in a custom path).
  2. **Blosm missing:** Direct the user to download the free **Blosm** release `.zip` from `https://github.com/vvoovv/blosm`, open Blender -> `Edit -> Preferences -> Add-ons` -> dropdown menu -> `Install from Disk...` -> select the `.zip` -> check the box to enable **Blosm** -> click **Save Preferences**. *(No manual Blosm data directory setup is required; the skill sets `~/.cache/hex-map-create/blosm` automatically at runtime.)*
  3. **Blosm installed but disabled:** Have the user open Blender -> `Edit -> Preferences -> Add-ons`, search `Blosm`, check its checkbox, and click **Save Preferences**.

### 2. Build the Hex Map (`build`)

Run the full automated pipeline (supports repeating `--gpx` for multi-file hikes):

```powershell
uv run scripts/hex_map_cli.py build `
  --gpx "path/to/Trail.gpx" `
  --out-dir "path/to/My Trail" `
  --output "path/to/My Trail/build_report.json"
```

What `build` runs automatically:
1. Computes tight + padded lat/lon bounds (`--pad-factor 2.0`, minimum `12 × 12 km`).
2. Downloads OSM data across Overpass mirrors and fetches missing forest/water relation members via OSM API v0.6 into `*_extra.osm` (preventing missing map-tile quadrants).
3. Runs headless Blender Stage 1 to import SRTM terrain, project all GPX tracks, and load local OSM layers, saving `<Name>_raw_blosm.blend`.
4. Runs headless Blender Stage 2 to scale & frame inside `assets/Boolean Hex Frame.stl`, crop the 2D `Terrain` surface first, extrude & weld `Terrain Base`, shift the flat bottom to `Z = 0`, crop & solidify `Green.stl` / `Water.stl`, bevel `Track.stl`, and save `<Name>.blend`.
5. Runs headless Blender Stage 3 to verify STL dimensions/manifoldness and render `preview_top.png` and `preview_3q.png`.

### 3. Visual Verification & Optional Tweaks (`reframe`)

Always inspect `build_report.json` plus BOTH rendered PNGs (`preview_top.png` and `preview_3q.png`):
- Confirm `Terrain.stl` shows `non_manifold_edges == 0`, `boundary_edges == 0`, `min[2] == 0.0`, and `dims[:2]` around `[170.427, 147.594]`.
- Visually confirm continuous alpine treeline/forest cover (no straight rectangular blank quadrants), solid base thickness, and centered trail continuity.
- To adjust zoom, framing, base thickness, or trail width in ~15 seconds without re-downloading terrain/OSM data, run `reframe` from `<Name>_raw_blosm.blend`:

```powershell
uv run scripts/hex_map_cli.py reframe `
  --raw-blend "path/to/My Trail/MyTrail_raw_blosm.blend" `
  --out-dir "path/to/My Trail" `
  --fill-ratio 0.80 --pan-x 5 --min-height 6.0 --track-diameter 1.4 `
  --output "path/to/My Trail/reframe_report.json"
```

### 4. Bambu Studio Multi-Color Assembly

1. Open `Terrain.stl` in Bambu Studio (or PrusaSlicer/OrcaSlicer).
2. Right-click the object -> **Add Part -> Load...** and load `Green.stl`, `Water.stl` (if generated), and `Track.stl` — all share the exact same coordinate origin.
3. Assign filament colors per part and slice.

## Framing & Tuning Defaults

- **Hex footprint:** `170.43 × 147.59 mm` (after rotating `Boolean Hex Frame.stl` `Z = +30°`). Note its centroid is `(-6.2387, 10.8058)`, not `(0, 0)`.
- **Auto-framing (`--fill-ratio 0.73`):** Scales the combined GPX footprint to ~73% of the inner hex height while ensuring Terrain extends at least `15 mm` outside all 4 sides of the inner hex before cutting.
- **Terrain base (`--min-height 5.0`):** Crops the 2D Terrain surface before enabling `Terrain Base` (`Create Floor = True`), forces evaluation with `update_tag()`, welds the disconnected bottom cap (`remove_doubles(0.001)`), and shifts the floor to `Z = 0.0`.
- **Overlays & track:** `Solidify` (`thickness = 1.0 mm`, `offset = -0.5`) on `Green.stl` and `Water.stl` (omitted cleanly if no water falls inside the hex); `Track.stl` uses round bevel (`--track-diameter 1.2`, `resolution = 6`, caps filled). Pass `--crop-track` if zooming tighter pushes the trail outside the hex border.

## Rate Limiting & OSM Reliability

- HTTP requests use a cross-process file lock (`hex_map_create_osm.lock` in system temp dir) with `time.monotonic()` pacing capped at **1 request/sec**, a custom `User-Agent`, retry with exponential backoff on 5xx/timeouts, explicit `RateLimitError` on HTTP 429, and response-body diagnostics on 4xx errors.
- Fetching missing relation ways from `api.openstreetmap.org/api/0.6/relation/{rid}/full` into `*_extra.osm` before running Blosm locally prevents Overpass `/api/interpreter` failures from dropping large forest multipolygons.

## Common Mistakes

- **Skipping `doctor` on a new machine:** Missing or disabled Blosm won't show up until Stage 1 fails. Run `doctor` first.
- **Skipping `*_extra.osm` relation fetch:** Dropping incomplete CanVec/OSM forest multipolygons creates straight 90° blank quadrants in `Green.stl`.
- **Extruding `Create Floor` before hex cropping:** Cutting an already-extruded solid produces large side-wall N-gons whose triangulation can leave non-manifold slivers on binary STL export; cropping the 2D Terrain surface first yields `0` non-manifold edges.
- **Forgetting `Apply Scale` compensation on curve bevel:** Applying scale shrinks spline control-point radii by `s`, so `bevel_depth` must divide by `mean_point_radius`.
