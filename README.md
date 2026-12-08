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

Pick any of the three methods below to add `hex-map-create` to your AI coding agent.

### Option 1: Ask your AI agent to install it

Open a chat in Google Antigravity, Claude Code, Codex, or Gemini CLI and ask:

> Install the skill from `https://github.com/scottwdavis/HexMapCreate` into my global skills folder as `hex-map-create`, then run its `doctor` check to verify my Blender and Blosm setup.

### Option 2: Install with `git clone`

Clone directly into your agent's global skills folder (available in every workspace):

**Windows (PowerShell):**

```powershell
# Google Antigravity
git clone https://github.com/scottwdavis/HexMapCreate.git "$HOME\.gemini\config\skills\hex-map-create"

# Claude Code
git clone https://github.com/scottwdavis/HexMapCreate.git "$HOME\.claude\skills\hex-map-create"

# Codex
git clone https://github.com/scottwdavis/HexMapCreate.git "$HOME\.agents\skills\hex-map-create"

# Gemini CLI
git clone https://github.com/scottwdavis/HexMapCreate.git "$HOME\.gemini\skills\hex-map-create"
```

**macOS / Linux:**

```bash
# Google Antigravity
git clone https://github.com/scottwdavis/HexMapCreate.git ~/.gemini/config/skills/hex-map-create

# Claude Code
git clone https://github.com/scottwdavis/HexMapCreate.git ~/.claude/skills/hex-map-create

# Codex
git clone https://github.com/scottwdavis/HexMapCreate.git ~/.agents/skills/hex-map-create

# Gemini CLI
git clone https://github.com/scottwdavis/HexMapCreate.git ~/.gemini/skills/hex-map-create
```

*(To install for a single project workspace instead of globally, clone into `<project>/.agents/skills/hex-map-create` or `<project>/.claude/skills/hex-map-create`.)*

### Option 3: Download ZIP (no `git` required)

1. On [github.com/scottwdavis/HexMapCreate](https://github.com/scottwdavis/HexMapCreate), click **Code -> Download ZIP**.
2. Extract the archive and rename the extracted `HexMapCreate-main` folder to **`hex-map-create`**.
3. Move `hex-map-create` into your agent's skills directory (for Antigravity on Windows: `%USERPROFILE%\.gemini\config\skills\hex-map-create`; on macOS/Linux: `~/.gemini/config/skills/hex-map-create`).
4. Make sure `SKILL.md`, `assets/`, and `scripts/` sit directly inside `hex-map-create/` (not nested inside an extra `HexMapCreate-main/` folder).

### Using the skill in your AI agent

1. **Start a new conversation** so your agent discovers `hex-map-create`.
2. **First time on a computer:** Ask *"Check that my machine is set up for `hex-map-create`"* — the agent runs `doctor` and tells you if Blender or the Blosm add-on still needs to be installed or enabled.
3. **Create a map:** Attach or point to your `.gpx` file and say:
   > Use `hex-map-create` on `path/to/MyHike.gpx` and save the results to `path/to/MyHike`.
4. **Adjust framing or trail width:** Ask for changes like *"zoom out a bit"*, *"increase base height to 7 mm"*, or *"make the trail 1.5 mm thick"* — the agent uses `reframe` on the saved `*_raw_blosm.blend` checkpoint in ~15 seconds without re-downloading terrain or map data.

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
