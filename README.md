# HexMapCreate

This is an AI Agent skill (built in Google Antigravity) that allows someone with Blender and the Blosm add-on to provide the agent with one or more `.gpx` track files, and outputs aligned, multi-color 3D-printable hexagonal terrain STL files (`Terrain.stl`, `Green.stl`, `Water.stl`, `Track.stl`) — no manual web map bounding-box selection, Blender viewport clicking, or mesh cleanup required.

## What's Included

- `SKILL.md` — Agent skill instructions (with built-in setup preflight for AI coding agents)
- `assets/Boolean Hex Frame.stl` — bundled `170.43 × 147.59 mm` hexagonal boolean cutter
- `scripts/hex_map_cli.py` — pure Python 3.10+ stdlib CLI (`doctor`, `bounds`, `fetch-osm`, `build`, `reframe`)
- `scripts/blender_doctor_check.py` — Blender + Blosm preflight check
- `scripts/blender_stage1_import.py` — SRTM elevation, multi-GPX projection, and local OSM + `*_extra.osm` import
- `scripts/blender_stage2_crop_export.py` — framing, watertight base extrusion, hex crop, overlays, and STL export
- `scripts/blender_stage3_verify.py` — STL manifoldness check + top & 3/4 Cycles preview renders

## One-Time Prerequisites

1. **Blender `4.2+`** (`5.1+` recommended): Download from [blender.org](https://www.blender.org/download/).
2. **Free Blosm Add-on for Blender:**
   - Download the free release `.zip` from [github.com/vvoovv/blosm](https://github.com/vvoovv/blosm).
   - Open Blender -> **Edit -> Preferences -> Add-ons** -> top-right menu -> **Install from Disk...** -> pick the downloaded `.zip`.
   - Check the box next to **Blosm** to enable it, then click **Save Preferences**.
   - *(You don't need to configure Blosm's data directory manually — the CLI supplies `~/.cache/hex-map-create/blosm` automatically at runtime.)*
3. **Python `3.10+`** (or [`uv`](https://docs.astral.sh/uv/)): No `pip install` dependencies required.

Verify your setup anytime:

```powershell
uv run scripts/hex_map_cli.py doctor --output doctor_report.json
# Or with plain python:
python scripts/hex_map_cli.py doctor --output doctor_report.json
```

## Install as an AI Agent Skill

Copy or clone this folder into your agent's skills directory:

- **Antigravity (global):** `~/.gemini/config/skills/hex-map-create`
- **Claude Code (global):** `~/.claude/skills/hex-map-create`
- **Codex (global):** `~/.agents/skills/hex-map-create`
- **Workspace-local:** `.agents/skills/hex-map-create` (or `.claude/skills/hex-map-create`)

Then just give your agent a `.gpx` file and ask it to build a hex map!

## CLI Usage

### Build a map from one or more GPX files

```powershell
uv run scripts/hex_map_cli.py build `
  --gpx "path/to/My Hike.gpx" `
  --out-dir "output/My Hike" `
  --output "output/My Hike/build_report.json"
```

Multi-track hikes are supported by repeating `--gpx`:

```powershell
uv run scripts/hex_map_cli.py build `
  --gpx "day1.gpx" --gpx "day2.gpx" `
  --out-dir "output/Backcountry Trip" `
  --output "output/Backcountry Trip/build_report.json"
```

### Quick adjustments without re-downloading terrain/OSM (`reframe`)

Every build saves a `<Name>_raw_blosm.blend` checkpoint. Tweak zoom, pan, base thickness, or trail diameter in ~15 seconds:

```powershell
uv run scripts/hex_map_cli.py reframe `
  --raw-blend "output/My Hike/MyHike_raw_blosm.blend" `
  --out-dir "output/My Hike" `
  --fill-ratio 0.80 --pan-x 5 --pan-y -3 --min-height 6.0 --track-diameter 1.4 `
  --output "output/My Hike/reframe_report.json"
```

Useful flags:
- `--fill-ratio <float>` (default `0.73`) — how much of the inner hex the GPX track fills
- `--scale <float>` — explicit uniform scale override instead of auto-fit
- `--pan-x <mm>` / `--pan-y <mm>` — shift the map inside the hex
- `--min-height <mm>` (default `5.0`) — minimum solid base thickness below the lowest point
- `--track-diameter <mm>` (default `1.2`) — trail tube thickness
- `--crop-track` — trim the trail tube at the hex edge if zoomed in past the endpoints
- `--blender <path>` (or env var `BLENDER_EXE`) — custom Blender executable path

## Importing into Bambu Studio

1. Drag in or open `Terrain.stl`.
2. Right-click `Terrain` -> **Add Part -> Load...** and select `Green.stl`, `Water.stl` (if generated), and `Track.stl`.
3. Assign filament colors to each part in the **Objects** tab and slice.
