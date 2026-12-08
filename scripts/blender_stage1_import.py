"""Blender Stage 1: Import SRTM Terrain, GPX track(s), and local OSM layers via Blosm."""

import argparse
import json
import os
import sys

import bpy
import mathutils


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpx", action="append", required=True)
    parser.add_argument("--bounds-json", required=True)
    parser.add_argument("--osm-file", required=True)
    parser.add_argument("--blosm-data-dir", required=True)
    parser.add_argument("--raw-blend", required=True)
    parser.add_argument("--report", required=True)
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    with open(args.bounds_json, "r", encoding="utf-8") as fh:
        bounds = json.load(fh)
    padded = bounds["padded"]

    blosm_key = next(
        (k for k in bpy.context.preferences.addons.keys() if k == "blosm" or k.endswith(".blosm")),
        None,
    )
    if not blosm_key or not hasattr(bpy.context.scene, "blosm"):
        raise RuntimeError(
            "Blosm add-on is not enabled in Blender. Run `doctor` and enable Blosm in "
            "Edit -> Preferences -> Add-ons."
        )

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)

    unit_settings = bpy.context.scene.unit_settings
    unit_settings.system = "METRIC"
    unit_settings.length_unit = "MILLIMETERS"
    unit_settings.scale_length = 0.001

    os.makedirs(args.blosm_data_dir, exist_ok=True)
    prefs = bpy.context.preferences.addons[blosm_key].preferences
    prefs.dataDir = args.blosm_data_dir

    bl = bpy.context.scene.blosm
    bl.minLat = float(padded["min_lat"])
    bl.maxLat = float(padded["max_lat"])
    bl.minLon = float(padded["min_lon"])
    bl.maxLon = float(padded["max_lon"])

    # 1. Import Terrain
    bl.dataType = "terrain"
    bl.relativeToInitialImport = False
    res_terrain = bpy.ops.blosm.import_data()
    assert "FINISHED" in res_terrain, f"Terrain import failed: {res_terrain}"
    assert "Terrain" in bpy.data.objects, "Terrain object missing after Blosm terrain import"

    # 2. Import one or more GPX tracks projected onto Terrain
    for gpx_path in args.gpx:
        bl.dataType = "gpx"
        bl.gpxFilepath = gpx_path
        bl.terrainObject = "Terrain"
        bl.gpxProjectOnTerrain = True
        bl.relativeToInitialImport = True
        bl.gpxImportType = "curve"
        res_gpx = bpy.ops.blosm.import_data()
        assert "FINISHED" in res_gpx, f"GPX import failed for {gpx_path}: {res_gpx}"

    # 3. Import local OSM file (Blosm automatically loads matching *_extra.osm if present)
    bl.dataType = "osm"
    bl.osmSource = "file"
    bl.osmFilepath = args.osm_file
    bl.mode = "3Dsimple"
    bl.terrainObject = "Terrain"
    bl.buildings = False
    bl.highways = False
    bl.railways = False
    bl.water = True
    bl.forests = True
    bl.vegetation = True
    bl.singleObject = True
    bl.relativeToInitialImport = True
    bl.loadMissingMembers = True
    res_osm = bpy.ops.blosm.import_data()
    assert "FINISHED" in res_osm, f"OSM import failed: {res_osm}"

    inventory = []
    for obj in bpy.data.objects:
        bb = [obj.matrix_world @ mathutils.Vector(v) for v in obj.bound_box]
        item = {
            "name": obj.name,
            "type": obj.type,
            "min": [round(min(p[i] for p in bb), 3) for i in range(3)],
            "max": [round(max(p[i] for p in bb), 3) for i in range(3)],
            "dims": [round(float(d), 3) for d in obj.dimensions],
            "modifiers": [m.type for m in obj.modifiers],
        }
        if obj.type == "MESH":
            item["verts"] = len(obj.data.vertices)
            item["polys"] = len(obj.data.polygons)
        elif obj.type == "CURVE":
            item["splines"] = len(obj.data.splines)
        inventory.append(item)

    os.makedirs(os.path.dirname(os.path.abspath(args.raw_blend)), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=args.raw_blend)

    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump({"raw_blend": args.raw_blend, "objects": inventory}, fh, indent=2)


if __name__ == "__main__":
    main()
