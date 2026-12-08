# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Portable CLI orchestrator for creating 3D-printable Hex Hike Trail maps from GPX files."""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HEX_FRAME = str(SKILL_ROOT / "assets" / "Boolean Hex Frame.stl")
DEFAULT_BLOSM_DATA_DIR = os.environ.get("HEX_MAP_BLOSM_DIR") or str(
    Path.home() / ".cache" / "hex-map-create" / "blosm"
)
USER_AGENT = "HexMapCreate/1.0 (+local-3d-print-workflow)"
RATE_LIMIT_RPS = 1.0
MIN_INTERVAL_SEC = 1.0 / RATE_LIMIT_RPS
OVERPASS_SERVERS = [
    ("overpass-api.de", "https://overpass-api.de"),
    ("private.coffee", "https://overpass.private.coffee"),
    ("vk-maps", "https://maps.mail.ru/osm/tools/overpass"),
]

TARGET_NATURAL = {"wood", "water", "scrub", "heath", "grassland", "wetland"}
TARGET_LANDUSE = {"forest", "meadow", "grass", "reservoir", "basin"}


class RateLimitError(RuntimeError):
    """Raised when an upstream server returns HTTP 429 Too Many Requests."""


class CrossProcessRateLimiter:
    """File-locked rate limiter enforcing >= 1 request/sec across concurrent runs."""

    def __init__(self, min_interval: float = MIN_INTERVAL_SEC) -> None:
        self.min_interval = min_interval
        self.lock_path = os.path.join(tempfile.gettempdir(), "hex_map_create_osm.lock")
        self._last_mono: float | None = None

    def _lock_fd(self, fh) -> None:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                    return
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)

    def _unlock_fd(self, fh) -> None:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def wait(self) -> None:
        with open(self.lock_path, "a+b") as fh:
            self._lock_fd(fh)
            try:
                fh.seek(0)
                raw = fh.read().decode("utf-8", errors="ignore").strip()
                now_wall = time.time()
                now_mono = time.monotonic()
                wait_sec = 0.0

                if raw:
                    try:
                        last_wall = float(raw)
                        elapsed_wall = now_wall - last_wall
                        if 0.0 <= elapsed_wall < self.min_interval:
                            wait_sec = max(wait_sec, self.min_interval - elapsed_wall)
                    except ValueError:
                        pass

                if self._last_mono is not None:
                    elapsed_mono = now_mono - self._last_mono
                    if elapsed_mono < self.min_interval:
                        wait_sec = max(wait_sec, self.min_interval - elapsed_mono)

                if wait_sec > 0.0:
                    deadline = time.monotonic() + wait_sec
                    while True:
                        rem = deadline - time.monotonic()
                        if rem <= 0.0:
                            break
                        time.sleep(rem)

                self._last_mono = time.monotonic()
                fh.seek(0)
                fh.truncate()
                fh.write(f"{time.time():.6f}\n".encode("utf-8"))
                fh.flush()
            finally:
                self._unlock_fd(fh)


_RATE_LIMITER = CrossProcessRateLimiter()


def find_blender(explicit: str | None = None) -> str | None:
    """Locate Blender 4.2+ executable across Windows, macOS, Linux, or BLENDER_EXE."""
    if explicit:
        return os.path.abspath(explicit) if os.path.isfile(explicit) else None

    env_exe = os.environ.get("BLENDER_EXE")
    if env_exe and os.path.isfile(env_exe):
        return os.path.abspath(env_exe)

    if os.name == "nt":
        candidates: list[tuple[tuple[int, ...], str]] = []
        for root in (
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ):
            if not root:
                continue
            pattern = os.path.join(root, "Blender Foundation", "Blender *", "blender.exe")
            for match in glob.glob(pattern):
                if os.path.isfile(match):
                    folder = os.path.basename(os.path.dirname(match))
                    nums = tuple(int(n) for n in re.findall(r"\d+", folder))
                    candidates.append((nums, match))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            return candidates[0][1]

    if sys.platform == "darwin":
        for mac_path in (
            "/Applications/Blender.app/Contents/MacOS/Blender",
            str(Path.home() / "Applications" / "Blender.app" / "Contents" / "MacOS" / "Blender"),
        ):
            if os.path.isfile(mac_path):
                return mac_path

    which_blender = shutil.which("blender")
    if which_blender and os.path.isfile(which_blender):
        return which_blender

    return None


def fetch_url(url: str, timeout: int = 60, max_retries: int = 3) -> bytes:
    """Rate-limited HTTP GET with retries on transient 5xx/network errors."""
    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        _RATE_LIMITER.wait()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            body_snippet = ""
            try:
                body_snippet = err.read(500).decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            if err.code == 429:
                raise RateLimitError(
                    f"HTTP 429 rate limited for {url} (limit={RATE_LIMIT_RPS:.1f} req/s): {body_snippet}"
                ) from err
            if 500 <= err.code < 600 and attempt < max_retries:
                delay = 2 ** attempt
                print(
                    f"[retry {attempt}/{max_retries}] HTTP {err.code} from {url}; sleeping {delay}s",
                    file=sys.stderr,
                )
                last_err = err
                time.sleep(delay)
                continue
            raise RuntimeError(
                f"HTTP {err.code} for {url} (rate_limit={RATE_LIMIT_RPS:.1f} req/s): {body_snippet}"
            ) from err
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt < max_retries:
                delay = 2 ** attempt
                print(
                    f"[retry {attempt}/{max_retries}] {err} for {url}; sleeping {delay}s",
                    file=sys.stderr,
                )
                last_err = err
                time.sleep(delay)
                continue
            raise RuntimeError(f"Request failed for {url}: {err}") from err
    raise RuntimeError(f"Exhausted retries for {url}: {last_err}")


def compute_gpx_bounds(
    gpx_paths: list[str],
    pad_factor: float = 2.0,
    min_span_km: float = 12.0,
) -> dict:
    """Parse one or more GPX files and compute tight + padded Blosm bounds."""
    lats: list[float] = []
    lons: list[float] = []
    per_file: list[dict] = []

    for gpx_path in gpx_paths:
        if not os.path.isfile(gpx_path):
            raise FileNotFoundError(f"GPX file not found: {gpx_path}")
        tree = ET.parse(gpx_path)
        root = tree.getroot()
        f_lats: list[float] = []
        f_lons: list[float] = []
        for elem in root.iter():
            tag = elem.tag.rsplit("}", 1)[-1]
            if tag in ("trkpt", "rtept") and "lat" in elem.attrib and "lon" in elem.attrib:
                f_lats.append(float(elem.attrib["lat"]))
                f_lons.append(float(elem.attrib["lon"]))
        if not f_lats:
            raise ValueError(f"No trkpt/rtept coordinates found in GPX: {gpx_path}")
        lats.extend(f_lats)
        lons.extend(f_lons)
        per_file.append({
            "path": os.path.abspath(gpx_path),
            "points": len(f_lats),
            "min_lat": round(min(f_lats), 6),
            "max_lat": round(max(f_lats), 6),
            "min_lon": round(min(f_lons), 6),
            "max_lon": round(max(f_lons), 6),
        })

    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)
    mid_lat = 0.5 * (min_lat + max_lat)
    mid_lon = 0.5 * (min_lon + max_lon)
    km_per_deg_lat = 111.32
    km_per_deg_lon = 111.32 * max(math.cos(math.radians(mid_lat)), 0.01)

    raw_h_km = (max_lat - min_lat) * km_per_deg_lat
    raw_w_km = (max_lon - min_lon) * km_per_deg_lon
    pad_h_km = max(raw_h_km * pad_factor, min_span_km)
    pad_w_km = max(raw_w_km * pad_factor, min_span_km)

    half_dlat = 0.5 * (pad_h_km / km_per_deg_lat)
    half_dlon = 0.5 * (pad_w_km / km_per_deg_lon)

    return {
        "gpx_files": per_file,
        "total_points": len(lats),
        "center": {"lat": round(mid_lat, 6), "lon": round(mid_lon, 6)},
        "tight": {
            "min_lat": round(min_lat, 6),
            "max_lat": round(max_lat, 6),
            "min_lon": round(min_lon, 6),
            "max_lon": round(max_lon, 6),
            "width_km": round(raw_w_km, 3),
            "height_km": round(raw_h_km, 3),
        },
        "padded": {
            "min_lat": round(mid_lat - half_dlat, 4),
            "max_lat": round(mid_lat + half_dlat, 4),
            "min_lon": round(mid_lon - half_dlon, 4),
            "max_lon": round(mid_lon + half_dlon, 4),
            "width_km": round(pad_w_km, 3),
            "height_km": round(pad_h_km, 3),
            "pad_factor": pad_factor,
            "min_span_km": min_span_km,
        },
    }


def _next_osm_filepath(osm_dir: str, prefix: str) -> str:
    os.makedirs(osm_dir, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", prefix).strip("_") or "map"
    candidate = os.path.join(osm_dir, f"{safe}.osm")
    idx = 1
    while os.path.exists(candidate):
        candidate = os.path.join(osm_dir, f"{safe}_{idx}.osm")
        idx += 1
    return candidate


def download_osm_bbox(bounds: dict, osm_out_path: str) -> tuple[str, str]:
    """Download OSM XML for bounds across Overpass mirrors, rejecting HTML error payloads."""
    p = bounds["padded"]
    errors: list[str] = []
    for label, base_url in OVERPASS_SERVERS:
        url = f"{base_url}/api/map?bbox={p['min_lon']},{p['min_lat']},{p['max_lon']},{p['max_lat']}"
        try:
            payload = fetch_url(url, timeout=120, max_retries=2)
            head = payload[:256].lstrip()
            if b"<osm" not in head and (b"<html" in head.lower() or b"<!doctype" in head.lower()):
                raise RuntimeError(f"Mirror {label} returned HTML error payload instead of OSM XML")
            os.makedirs(os.path.dirname(osm_out_path), exist_ok=True)
            with open(osm_out_path, "wb") as fh:
                fh.write(payload)
            return osm_out_path, label
        except Exception as exc:
            errors.append(f"{label}: {exc}")
            print(f"[warn] Overpass {label} failed: {exc}", file=sys.stderr)
    raise RuntimeError("All Overpass mirrors failed:\n" + "\n".join(errors))


def fetch_missing_relation_members(osm_path: str, overwrite: bool = True) -> dict:
    """Populate <osm_path[:-4]>_extra.osm via OSM API v0.6 for incomplete forest/water relations."""
    if not osm_path.lower().endswith(".osm"):
        raise ValueError(f"Expected .osm file path, got: {osm_path}")
    extra_path = f"{osm_path[:-4]}_extra.osm"

    tree = ET.parse(osm_path)
    root = tree.getroot()
    existing_nodes = {n.attrib["id"] for n in root.findall("node")}
    existing_ways = {w.attrib["id"] for w in root.findall("way")}

    rel_ids: list[str] = []
    for rel in root.findall("relation"):
        tags = {t.attrib["k"]: t.attrib["v"] for t in rel.findall("tag")}
        is_target = (
            tags.get("natural") in TARGET_NATURAL
            or tags.get("landuse") in TARGET_LANDUSE
            or "waterway" in tags
            or "water" in tags
        )
        if not is_target:
            continue
        missing = [
            m.attrib["ref"]
            for m in rel.findall("member")
            if m.attrib.get("type") == "way" and m.attrib.get("ref") not in existing_ways
        ]
        if missing:
            rel_ids.append(rel.attrib["id"])

    if not overwrite and os.path.isfile(extra_path) and rel_ids:
        return {
            "osm_file": osm_path,
            "extra_osm_file": extra_path,
            "incomplete_relations_detected": rel_ids,
            "reused_existing_extra": True,
        }

    nodes_by_id: dict[str, ET.Element] = {}
    ways_by_id: dict[str, ET.Element] = {}
    per_rel: list[dict] = []

    for rid in rel_ids:
        url = f"https://api.openstreetmap.org/api/0.6/relation/{rid}/full"
        data = fetch_url(url, timeout=60, max_retries=3)
        r_root = ET.fromstring(data)
        added_n = 0
        added_w = 0
        for node in r_root.findall("node"):
            nid = node.attrib["id"]
            if nid not in existing_nodes and nid not in nodes_by_id:
                nodes_by_id[nid] = node
                added_n += 1
        for way in r_root.findall("way"):
            wid = way.attrib["id"]
            if wid not in existing_ways and wid not in ways_by_id:
                ways_by_id[wid] = way
                added_w += 1
        per_rel.append({"relation_id": rid, "added_nodes": added_n, "added_ways": added_w})

    if rel_ids:
        out_root = ET.Element("osm", {"version": "0.6", "generator": "HexMapCreate"})
        for node in nodes_by_id.values():
            out_root.append(node)
        for way in ways_by_id.values():
            out_root.append(way)
        ET.ElementTree(out_root).write(extra_path, encoding="utf-8", xml_declaration=True)
        extra_bytes = os.path.getsize(extra_path)
    else:
        extra_path = ""
        extra_bytes = 0

    return {
        "osm_file": osm_path,
        "extra_osm_file": extra_path,
        "incomplete_relations_fetched": per_rel,
        "extra_nodes": len(nodes_by_id),
        "extra_ways": len(ways_by_id),
        "extra_bytes": extra_bytes,
    }


def _write_json(path: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)


def _run_blender(
    blender_exe: str,
    script_path: str,
    script_args: list[str],
    blend_file: str | None = None,
    log_path: str | None = None,
) -> None:
    if not os.path.isfile(blender_exe):
        raise FileNotFoundError(f"Blender executable not found: {blender_exe}")
    cmd = [blender_exe, "--background"]
    if blend_file:
        cmd.append(blend_file)
    cmd.extend(["--python", script_path, "--", *script_args])
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if log_path:
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(combined)
    if proc.returncode != 0:
        tail = "\n".join(combined.strip().splitlines()[-40:])
        raise RuntimeError(
            f"Blender failed (exit {proc.returncode}) running {os.path.basename(script_path)}:\n{tail}"
        )


def _derive_name(name: str | None, out_dir: str) -> str:
    raw = name or os.path.basename(os.path.normpath(out_dir)) or "HexMap"
    clean = re.sub(r"[^A-Za-z0-9]+", "", raw)
    return clean or "HexMap"


def _resolve_blender_or_raise(explicit: str | None) -> str:
    exe = find_blender(explicit)
    if not exe:
        raise FileNotFoundError(
            "Blender 4.2+ executable not found. Run `doctor` for setup instructions, "
            "install Blender from https://www.blender.org/download/, or pass --blender / set BLENDER_EXE."
        )
    return exe


def cmd_doctor(args: argparse.Namespace) -> int:
    python_ok = sys.version_info >= (3, 10)
    uv_available = bool(shutil.which("uv"))
    hex_frame_path = os.path.abspath(args.hex_frame)
    hex_frame_ok = os.path.isfile(hex_frame_path) and os.path.getsize(hex_frame_path) > 0

    blosm_cache_dir = os.path.abspath(args.blosm_data_dir)
    blosm_cache_ok = False
    blosm_cache_err = None
    try:
        os.makedirs(blosm_cache_dir, exist_ok=True)
        probe = os.path.join(blosm_cache_dir, ".write_test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        blosm_cache_ok = True
    except Exception as exc:
        blosm_cache_err = str(exc)

    blender_path = find_blender(args.blender)
    blender_info: dict | None = None
    blender_error: str | None = None
    remediation: list[str] = []

    if not python_ok:
        remediation.append("Install Python 3.10+ (or `uv`) to run scripts/hex_map_cli.py.")
    if not hex_frame_ok:
        remediation.append(
            f"Missing bundled hex cutter STL at {hex_frame_path}. Ensure assets/Boolean Hex Frame.stl is present or pass --hex-frame."
        )
    if not blosm_cache_ok:
        remediation.append(
            f"Blosm cache directory is not writable ({blosm_cache_dir}): {blosm_cache_err}. Pass --blosm-data-dir or set HEX_MAP_BLOSM_DIR."
        )

    if blender_path:
        scripts_dir = os.path.dirname(os.path.abspath(__file__))
        check_script = os.path.join(scripts_dir, "blender_doctor_check.py")
        with tempfile.TemporaryDirectory(prefix="hexmap_doctor_") as tmp_dir:
            tmp_report = os.path.join(tmp_dir, "blender_check.json")
            try:
                _run_blender(
                    blender_path,
                    check_script,
                    ["--report", tmp_report],
                    log_path=os.path.join(tmp_dir, "doctor.log"),
                )
                with open(tmp_report, "r", encoding="utf-8") as fh:
                    blender_info = json.load(fh)
            except Exception as exc:
                blender_error = str(exc)
    else:
        remediation.append(
            "Install Blender (4.2+ or 5.1 recommended) from https://www.blender.org/download/, or pass --blender / set BLENDER_EXE if installed in a custom location."
        )

    if blender_error:
        remediation.append(f"Blender failed headless startup check: {blender_error}")
    elif blender_info:
        if not blender_info.get("blender_version_ok"):
            remediation.append(
                f"Found Blender {blender_info.get('blender_version_str')}, but Blender 4.2+ is required. Upgrade from https://www.blender.org/download/."
            )
        if not blender_info.get("stl_ops_ok"):
            remediation.append("Blender is missing wm.stl_import/wm.stl_export operators (requires Blender 4.2+).")
        if not blender_info.get("blosm_installed"):
            remediation.append(
                "Install the free Blosm add-on from https://github.com/vvoovv/blosm: download the release .zip, then in Blender open Edit -> Preferences -> Add-ons -> dropdown menu -> Install from Disk... -> choose the .zip, check the box to enable 'Blosm', and click Save Preferences."
            )
        elif not blender_info.get("blosm_enabled"):
            remediation.append(
                "Blosm is installed but disabled: in Blender open Edit -> Preferences -> Add-ons, search 'Blosm', check its checkbox to enable it, and click Save Preferences."
            )

    all_ok = bool(
        python_ok
        and hex_frame_ok
        and blosm_cache_ok
        and blender_path
        and blender_info
        and blender_info.get("blender_version_ok")
        and blender_info.get("stl_ops_ok")
        and blender_info.get("blosm_installed")
        and blender_info.get("blosm_enabled")
    )

    report = {
        "all_ok": all_ok,
        "python_version": sys.version.split()[0],
        "python_ok": python_ok,
        "uv_available": uv_available,
        "hex_frame_path": hex_frame_path,
        "hex_frame_ok": hex_frame_ok,
        "blosm_cache_dir": blosm_cache_dir,
        "blosm_cache_ok": blosm_cache_ok,
        "blender_path": blender_path,
        "blender_check": blender_info,
        "blender_error": blender_error,
        "remediation": remediation,
    }
    _write_json(args.output, report)
    if all_ok:
        print(f"All checks passed! Doctor report written to: {args.output}")
        return 0
    print(f"Setup incomplete ({len(remediation)} issue(s)). Doctor report written to: {args.output}")
    return 1


def cmd_bounds(args: argparse.Namespace) -> int:
    bounds = compute_gpx_bounds(args.gpx, pad_factor=args.pad_factor, min_span_km=args.min_span_km)
    _write_json(args.output, bounds)
    print(f"Success! Bounds written to: {args.output}")
    return 0


def cmd_fetch_osm(args: argparse.Namespace) -> int:
    if args.osm_file:
        if not os.path.isfile(args.osm_file):
            raise FileNotFoundError(f"OSM file not found: {args.osm_file}")
        osm_path = os.path.abspath(args.osm_file)
        mirror = "existing-file"
    else:
        if args.bounds_json:
            with open(args.bounds_json, "r", encoding="utf-8") as fh:
                bounds = json.load(fh)
        elif None not in (args.min_lat, args.max_lat, args.min_lon, args.max_lon):
            bounds = {
                "padded": {
                    "min_lat": args.min_lat,
                    "max_lat": args.max_lat,
                    "min_lon": args.min_lon,
                    "max_lon": args.max_lon,
                }
            }
        else:
            raise ValueError("Provide --osm-file, --bounds-json, or all four --min-lat/--max-lat/--min-lon/--max-lon")
        osm_dir = os.path.join(args.blosm_data_dir, "osm")
        osm_path = _next_osm_filepath(osm_dir, args.name)
        osm_path, mirror = download_osm_bbox(bounds, osm_path)

    extra_info = fetch_missing_relation_members(osm_path, overwrite=not args.reuse_extra)
    extra_info["source_mirror"] = mirror
    _write_json(args.output, extra_info)
    print(f"Success! OSM fetch summary written to: {args.output}")
    return 0


def _run_stage2_and_stage3(
    args: argparse.Namespace,
    blender_exe: str,
    raw_blend: str,
    out_dir: str,
    map_name: str,
    preview_dir: str,
    work_dir: str,
) -> dict:
    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    stage2_script = os.path.join(scripts_dir, "blender_stage2_crop_export.py")
    stage3_script = os.path.join(scripts_dir, "blender_stage3_verify.py")

    final_blend = os.path.join(out_dir, f"{map_name}.blend")
    stage2_report = os.path.join(work_dir, "stage2_report.json")
    stage3_report = os.path.join(work_dir, "stage3_report.json")

    stage2_args = [
        "--out-dir", out_dir,
        "--final-blend", final_blend,
        "--hex-frame", args.hex_frame,
        "--fill-ratio", str(args.fill_ratio),
        "--pan-x", str(args.pan_x),
        "--pan-y", str(args.pan_y),
        "--min-height", str(args.min_height),
        "--track-diameter", str(args.track_diameter),
        "--report", stage2_report,
    ]
    if args.scale is not None:
        stage2_args.extend(["--scale", str(args.scale)])
    if args.crop_track:
        stage2_args.append("--crop-track")

    _run_blender(
        blender_exe,
        stage2_script,
        stage2_args,
        blend_file=raw_blend,
        log_path=os.path.join(work_dir, "blender_stage2.log"),
    )

    stage3_args = [
        "--out-dir", out_dir,
        "--preview-dir", preview_dir,
        "--samples", str(args.samples),
        "--res", str(args.res),
        "--report", stage3_report,
    ]
    _run_blender(
        blender_exe,
        stage3_script,
        stage3_args,
        log_path=os.path.join(work_dir, "blender_stage3.log"),
    )

    with open(stage2_report, "r", encoding="utf-8") as fh:
        s2 = json.load(fh)
    with open(stage3_report, "r", encoding="utf-8") as fh:
        s3 = json.load(fh)
    return {"stage2": s2, "stage3": s3, "final_blend": final_blend}


def cmd_build(args: argparse.Namespace) -> int:
    blender_exe = _resolve_blender_or_raise(args.blender)
    if not os.path.isfile(args.hex_frame):
        raise FileNotFoundError(f"Hex frame STL not found: {args.hex_frame}")

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    map_name = _derive_name(args.name, out_dir)
    preview_dir = os.path.abspath(args.preview_dir) if args.preview_dir else os.path.join(out_dir, "_previews")
    os.makedirs(preview_dir, exist_ok=True)
    os.makedirs(args.blosm_data_dir, exist_ok=True)

    copied_gpx: list[str] = []
    for src in args.gpx:
        src_abs = os.path.abspath(src)
        dst = os.path.join(out_dir, os.path.basename(src_abs))
        if os.path.normcase(src_abs) != os.path.normcase(os.path.abspath(dst)):
            shutil.copy2(src_abs, dst)
        copied_gpx.append(dst)

    work_dir = tempfile.mkdtemp(prefix=f"hexmap_{map_name}_")
    bounds = compute_gpx_bounds(copied_gpx, pad_factor=args.pad_factor, min_span_km=args.min_span_km)
    bounds_json = os.path.join(work_dir, "bounds.json")
    _write_json(bounds_json, bounds)

    if args.osm_file:
        if not os.path.isfile(args.osm_file):
            raise FileNotFoundError(f"OSM file not found: {args.osm_file}")
        osm_path = os.path.abspath(args.osm_file)
        mirror = "existing-file"
    else:
        osm_path = _next_osm_filepath(os.path.join(args.blosm_data_dir, "osm"), map_name)
        osm_path, mirror = download_osm_bbox(bounds, osm_path)

    osm_info = fetch_missing_relation_members(osm_path, overwrite=True)
    osm_info["source_mirror"] = mirror

    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    stage1_script = os.path.join(scripts_dir, "blender_stage1_import.py")
    raw_blend = os.path.join(out_dir, f"{map_name}_raw_blosm.blend")
    stage1_report = os.path.join(work_dir, "stage1_report.json")

    stage1_args = [
        "--bounds-json", bounds_json,
        "--osm-file", osm_path,
        "--blosm-data-dir", args.blosm_data_dir,
        "--raw-blend", raw_blend,
        "--report", stage1_report,
    ]
    for gp in copied_gpx:
        stage1_args.extend(["--gpx", gp])

    _run_blender(
        blender_exe,
        stage1_script,
        stage1_args,
        log_path=os.path.join(work_dir, "blender_stage1.log"),
    )
    with open(stage1_report, "r", encoding="utf-8") as fh:
        s1 = json.load(fh)

    downstream = _run_stage2_and_stage3(args, blender_exe, raw_blend, out_dir, map_name, preview_dir, work_dir)
    result = {
        "mode": "build",
        "map_name": map_name,
        "out_dir": out_dir,
        "blender_exe": blender_exe,
        "gpx_files": copied_gpx,
        "raw_blend": raw_blend,
        "final_blend": downstream["final_blend"],
        "bounds": bounds,
        "osm": osm_info,
        "stage1": s1,
        "stage2": downstream["stage2"],
        "stage3": downstream["stage3"],
        "work_dir": work_dir,
    }
    _write_json(args.output, result)
    print(f"Success! Build report written to: {args.output}")
    return 0


def cmd_reframe(args: argparse.Namespace) -> int:
    blender_exe = _resolve_blender_or_raise(args.blender)
    if not os.path.isfile(args.hex_frame):
        raise FileNotFoundError(f"Hex frame STL not found: {args.hex_frame}")
    if not os.path.isfile(args.raw_blend):
        raise FileNotFoundError(f"Raw checkpoint .blend not found: {args.raw_blend}")
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    map_name = _derive_name(args.name, out_dir)
    preview_dir = os.path.abspath(args.preview_dir) if args.preview_dir else os.path.join(out_dir, "_previews")
    os.makedirs(preview_dir, exist_ok=True)

    work_dir = tempfile.mkdtemp(prefix=f"hexmap_reframe_{map_name}_")
    downstream = _run_stage2_and_stage3(
        args,
        blender_exe,
        os.path.abspath(args.raw_blend),
        out_dir,
        map_name,
        preview_dir,
        work_dir,
    )
    result = {
        "mode": "reframe",
        "map_name": map_name,
        "out_dir": out_dir,
        "blender_exe": blender_exe,
        "raw_blend": os.path.abspath(args.raw_blend),
        "final_blend": downstream["final_blend"],
        "stage2": downstream["stage2"],
        "stage3": downstream["stage3"],
        "work_dir": work_dir,
    }
    _write_json(args.output, result)
    print(f"Success! Reframe report written to: {args.output}")
    return 0


def _add_tuning_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--scale", type=float, default=None, help="Explicit uniform scale override for Terrain")
    parser.add_argument("--fill-ratio", type=float, default=0.73, help="Target fraction of inner hex filled by GPX bounds")
    parser.add_argument("--pan-x", type=float, default=0.0, help="Horizontal offset in mm relative to hex center")
    parser.add_argument("--pan-y", type=float, default=0.0, help="Vertical offset in mm relative to hex center")
    parser.add_argument("--min-height", type=float, default=5.0, help="Blosm Terrain Base Min Height floor (mm)")
    parser.add_argument("--track-diameter", type=float, default=1.2, help="Beveled GPX track tube diameter (mm)")
    parser.add_argument("--crop-track", action="store_true", help="Boolean-crop Track.stl to inner hex if track leaves hex")
    parser.add_argument("--blender", default=None, help="Explicit path to Blender 4.2+ executable (auto-detected if omitted)")
    parser.add_argument("--hex-frame", default=DEFAULT_HEX_FRAME, help="Path to Boolean Hex Frame.stl")
    parser.add_argument("--samples", type=int, default=24, help="Cycles preview render samples")
    parser.add_argument("--res", type=int, default=1024, help="Preview PNG resolution (square pixels)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Hex Hike Trails map pipeline CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Verify Blender, Blosm add-on, hex frame STL, and cache setup")
    p_doc.add_argument("--blender", default=None, help="Explicit path to Blender executable (auto-detected if omitted)")
    p_doc.add_argument("--hex-frame", default=DEFAULT_HEX_FRAME, help="Path to Boolean Hex Frame.stl")
    p_doc.add_argument("--blosm-data-dir", default=DEFAULT_BLOSM_DATA_DIR, help="Blosm cache directory")
    p_doc.add_argument("--output", required=True, help="Output JSON report path")
    p_doc.set_defaults(func=cmd_doctor)

    p_bounds = sub.add_parser("bounds", help="Compute tight and padded lat/lon bounds from GPX file(s)")
    p_bounds.add_argument("--gpx", action="append", required=True, help="Path to GPX file (repeatable)")
    p_bounds.add_argument("--pad-factor", type=float, default=2.0)
    p_bounds.add_argument("--min-span-km", type=float, default=12.0)
    p_bounds.add_argument("--output", required=True, help="Output JSON path")
    p_bounds.set_defaults(func=cmd_bounds)

    p_osm = sub.add_parser("fetch-osm", help="Download OSM bbox and complete incomplete forest/water relations")
    p_osm.add_argument("--bounds-json", help="Bounds JSON generated by `bounds`")
    p_osm.add_argument("--min-lat", type=float)
    p_osm.add_argument("--max-lat", type=float)
    p_osm.add_argument("--min-lon", type=float)
    p_osm.add_argument("--max-lon", type=float)
    p_osm.add_argument("--osm-file", help="Reuse an existing .osm file instead of downloading bbox")
    p_osm.add_argument("--blosm-data-dir", default=DEFAULT_BLOSM_DATA_DIR)
    p_osm.add_argument("--name", default="map")
    p_osm.add_argument("--reuse-extra", action="store_true", help="Reuse existing *_extra.osm if already on disk")
    p_osm.add_argument("--output", required=True, help="Output JSON path")
    p_osm.set_defaults(func=cmd_fetch_osm)

    p_build = sub.add_parser("build", help="Run full end-to-end GPX -> Blosm -> hex STLs + preview pipeline")
    p_build.add_argument("--gpx", action="append", required=True, help="Path to GPX file (repeatable)")
    p_build.add_argument("--out-dir", required=True, help="Destination trail folder")
    p_build.add_argument("--name", help="Base name for .blend files (defaults to sanitized folder name)")
    p_build.add_argument("--preview-dir", help="Where to save preview_top.png and preview_3q.png")
    p_build.add_argument("--pad-factor", type=float, default=2.0)
    p_build.add_argument("--min-span-km", type=float, default=12.0)
    p_build.add_argument("--osm-file", help="Optional pre-downloaded .osm file")
    p_build.add_argument("--blosm-data-dir", default=DEFAULT_BLOSM_DATA_DIR)
    p_build.add_argument("--output", required=True, help="Output JSON report path")
    _add_tuning_args(p_build)
    p_build.set_defaults(func=cmd_build)

    p_reframe = sub.add_parser("reframe", help="Re-frame, crop, and export STLs quickly from raw Blosm .blend")
    p_reframe.add_argument("--raw-blend", required=True, help="Path to *_raw_blosm.blend checkpoint")
    p_reframe.add_argument("--out-dir", required=True, help="Destination folder for STLs and final .blend")
    p_reframe.add_argument("--name", help="Base name for final .blend (defaults to sanitized folder name)")
    p_reframe.add_argument("--preview-dir", help="Where to save preview_top.png and preview_3q.png")
    p_reframe.add_argument("--output", required=True, help="Output JSON report path")
    _add_tuning_args(p_reframe)
    p_reframe.set_defaults(func=cmd_reframe)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
