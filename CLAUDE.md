# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An AI agent skill (`SKILL.md`) plus a Python CLI that turns GPX tracks into aligned, multi-color 3D-printable hex terrain STLs (`Terrain`, `Green`, `Water`, `Track`) by driving headless Blender and the free Blosm add-on. People install it by cloning this repo into their agent's skills folder, so the repo layout is the shipped product: `SKILL.md`, `assets/` and `scripts/` must stay at the root, and installed copies are separate clones that do not pick up edits made here.

`SKILL.md` instructs agents using the tool; `README.md` is for people. Both repeat CLI flags and defaults, so update them together when `hex_map_cli.py` changes.

## Commands

There is no build step, linter or test suite. Use `uv run` or plain `python` (3.10+). Every subcommand requires `--output` (a JSON report path).

```powershell
# Check Blender 4.2+, Blosm, the cutter STL and the cache folder (exit 1 if anything is missing)
uv run scripts/hex_map_cli.py doctor --output doctor_report.json

# Full pipeline; repeat --gpx for multi-day hikes
uv run scripts/hex_map_cli.py build --gpx "Trail.gpx" --out-dir "out/My Trail" --output "out/My Trail/build_report.json"

# Stages 2 and 3 only, from a saved checkpoint (about 15 s, no downloads)
uv run scripts/hex_map_cli.py reframe --raw-blend "out/My Trail/MyTrail_raw_blosm.blend" --out-dir "out/My Trail" --fill-ratio 0.80 --output "out/My Trail/reframe_report.json"

# Single steps that do not need Blender
uv run scripts/hex_map_cli.py bounds --gpx "Trail.gpx" --output bounds.json
uv run scripts/hex_map_cli.py fetch-osm --bounds-json bounds.json --name MyTrail --output osm.json
```

To check a change to stage 2 or 3, run `reframe` on an existing `*_raw_blosm.blend`, preferably into a new `--out-dir` because it overwrites STLs and the final `.blend`. A stage 1 change needs a full `build`; pass `--osm-file` to skip the main OSM download.

A good result has, in the report under `stage3.stls["Terrain.stl"]`: `non_manifold_edges` 0, `boundary_edges` 0, `min[2]` 0.0 and `dims[:2]` near `[170.427, 147.594]`. Also look at `stage2.warnings` and both images in `_previews/` (`preview_top.png`, `preview_3q.png`); a straight-edged blank area in the forest layer means OSM data is missing.

## Architecture

`scripts/hex_map_cli.py` runs in normal Python and uses only the standard library; keep it dependency-free. The `blender_*.py` scripts run inside Blender's Python (`bpy`, `bmesh`, `mathutils`) and cannot be run or imported outside it. The CLI launches each as `blender --background [file.blend] --python <script> -- <args>`, and each returns its results by writing a JSON `--report` that the CLI merges into the final report. A new tuning flag therefore has to be added in three places: `_add_tuning_args`, the argument list in `_run_stage2_and_stage3`, and the stage script's own `parse_args`.

1. **CLI:** computes padded bounds (2x the track, at least 12 x 12 km), downloads OSM data through Overpass mirrors, then fetches missing members of forest and water relations into `<name>_extra.osm`. Blosm finds that file by name, so keep the suffix.
2. **Stage 1 (import):** Blosm imports SRTM terrain, projects the GPX tracks onto it and loads the local OSM file. Saves the uncropped `<Name>_raw_blosm.blend` checkpoint.
3. **Stage 2 (crop and export):** opens the checkpoint, scales and centers on the track, crops to the hex, builds the base and exports the STLs. Most geometry work is here.
4. **Stage 3 (verify):** re-imports the exported STLs into a clean scene, measures them and renders previews.

### Stage 2 constraints

The order of operations is deliberate:

- Crop the 2D terrain surface before enabling Blosm's `Terrain Base` modifier. Cropping an already extruded solid leaves non-manifold slivers in the STL.
- The generated floor is disconnected until `remove_doubles(0.001)` welds it. The script then asserts that the terrain is watertight.
- Forest, water and track are parented to the terrain so they share its scale, pan and Z shift. All STLs must keep one coordinate origin, because they are loaded as parts of one object in the slicer.
- The hex cutter's center is `(-6.2387, 10.8058)`, not the origin, and it is rotated 30 degrees on import. Use the computed `cx`, `cy`.
- Applying scale shrinks curve point radii, so `bevel_depth` is divided by the mean radius to get the requested track diameter.
- Boolean solver names differ between Blender 4.x (`FAST`) and 5.x (`FLOAT`, `MANIFOLD`). `boolean_crop` probes what is available and falls through to the next solver when a result is outside the hex or has no faces.
- Layers are found by object name (`Terrain`, or names containing `forest`, `vegetation` or `water`) and modifier inputs by socket name (`Create Floor`, `Min Height`). These come from Blosm, so an add-on update can break them.

## Gotchas

- `_run_blender` does not pass `--python-exit-code`, so Blender can exit 0 after a Python exception. The CLI then fails with a missing `stageN_report.json`. The real traceback is in `blender_stageN.log` in the `hexmap_*` folder under the system temp directory.
- Stage 2 skips `Green.stl` or `Water.stl` when the layer is empty, but does not delete one left by an earlier run. Stage 3 checks whatever is in the output folder, so a stale file looks valid.
- `--crop-track` only has an effect when the track leaves the hex.
- All OSM requests must go through `fetch_url`, which enforces 1 request per second across processes with a lock file and stops on HTTP 429.
- Downloaded OSM files go to `~/.cache/hex-map-create/blosm/osm` (override with `HEX_MAP_BLOSM_DIR`). Repeat builds download a new numbered copy instead of reusing the old one.
