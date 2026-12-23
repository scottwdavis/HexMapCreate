"""Blender Stage 2: Frame GPX in Hex, crop 2D Terrain, extrude/weld floor, solidify/bevel, export STLs."""

import argparse
import json
import math
import os
import sys

import bmesh
import bpy
import mathutils


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--final-blend", required=True)
    parser.add_argument("--hex-frame", required=True)
    parser.add_argument("--fill-ratio", type=float, default=0.73)
    parser.add_argument("--scale", type=float, default=None)
    parser.add_argument("--pan-x", type=float, default=0.0)
    parser.add_argument("--pan-y", type=float, default=0.0)
    parser.add_argument("--min-height", type=float, default=5.0)
    parser.add_argument("--track-diameter", type=float, default=1.2)
    parser.add_argument("--crop-track", action="store_true")
    parser.add_argument("--report", required=True)
    return parser.parse_args(argv)


def world_bbox(obj) -> tuple[float, float, float, float, float, float]:
    pts = [obj.matrix_world @ mathutils.Vector(v) for v in obj.bound_box]
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    zs = [p.z for p in pts]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def world_verts_bbox(obj) -> tuple[float, float, float, float, float, float] | None:
    if not obj.data.vertices:
        return None
    pts = [obj.matrix_world @ v.co for v in obj.data.vertices]
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    zs = [p.z for p in pts]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def select_only(objs, active=None) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    if not isinstance(objs, (list, tuple)):
        objs = [objs]
    valid = [o for o in objs if o is not None]
    for o in valid:
        o.select_set(True)
    if active is not None:
        bpy.context.view_layer.objects.active = active
    elif valid:
        bpy.context.view_layer.objects.active = valid[0]


def apply_all_modifiers(obj) -> None:
    if obj is None or not obj.modifiers:
        return
    select_only(obj, obj)
    for mod_name in [m.name for m in obj.modifiers]:
        bpy.ops.object.modifier_apply(modifier=mod_name)


def join_objects(objs: list, target_name: str):
    if not objs:
        return None
    if len(objs) == 1:
        objs[0].name = target_name
        return objs[0]
    select_only(objs, objs[0])
    bpy.ops.object.join()
    joined = bpy.context.active_object
    joined.name = target_name
    return joined


def main() -> None:
    args = parse_args()
    warnings: list[str] = []

    terrain_obj = bpy.data.objects.get("Terrain")
    assert terrain_obj is not None, "Terrain object missing from raw .blend"

    gpx_objs = [
        o for o in bpy.data.objects
        if o.type == "CURVE" and "bevel" not in o.name.lower()
    ]
    assert gpx_objs, "No GPX curve objects found in raw .blend"

    forest_objs = [
        o for o in bpy.data.objects
        if o.type == "MESH" and ("forest" in o.name.lower() or "vegetation" in o.name.lower())
    ]
    water_objs = [
        o for o in bpy.data.objects
        if o.type == "MESH" and "water" in o.name.lower()
    ]

    forest_obj = join_objects(forest_objs, "map.osm_forest")
    water_obj = join_objects(water_objs, "map.osm_water")

    # Apply existing Blosm modifiers on overlays & each GPX curve before joining/scaling
    apply_all_modifiers(forest_obj)
    apply_all_modifiers(water_obj)
    for g in gpx_objs:
        apply_all_modifiers(g)

    gpx_obj = join_objects(gpx_objs, gpx_objs[0].name if len(gpx_objs) == 1 else "Track_Curve")

    # Parent layers to Terrain keeping world transforms
    for child in (forest_obj, water_obj, gpx_obj):
        if child is not None:
            mw = child.matrix_world.copy()
            child.parent = terrain_obj
            child.matrix_parent_inverse = terrain_obj.matrix_world.inverted()
            child.matrix_world = mw
    bpy.context.view_layer.update()

    # Import & orient Boolean Hex Frame.stl
    bpy.ops.wm.stl_import(filepath=args.hex_frame)
    hex_obj = bpy.context.active_object
    hex_obj.name = "Boolean Hex Frame"
    hex_obj.rotation_euler[2] = math.radians(30.0)
    select_only(hex_obj, hex_obj)
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
    bpy.context.view_layer.update()

    hex_pts = [hex_obj.matrix_world @ v.co for v in hex_obj.data.vertices]
    cx = sum(p.x for p in hex_pts) / len(hex_pts)
    cy = sum(p.y for p in hex_pts) / len(hex_pts)
    radii = sorted(set(round(math.hypot(p.x - cx, p.y - cy), 3) for p in hex_pts))
    mid_r = 0.5 * (min(radii) + max(radii))
    inner_pts = [p for p in hex_pts if math.hypot(p.x - cx, p.y - cy) < mid_r]
    hex_min_x, hex_max_x = min(p.x for p in inner_pts), max(p.x for p in inner_pts)
    hex_min_y, hex_max_y = min(p.y for p in inner_pts), max(p.y for p in inner_pts)
    hex_w = hex_max_x - hex_min_x
    hex_h = hex_max_y - hex_min_y

    # Frame & scale Terrain + children
    gminx, gmaxx, gminy, gmaxy, _, _ = world_bbox(gpx_obj)
    gpx_w = max(gmaxx - gminx, 1e-3)
    gpx_h = max(gmaxy - gminy, 1e-3)

    if args.scale is not None:
        s = float(args.scale)
    else:
        s = min((hex_h * args.fill_ratio) / gpx_h, (hex_w * args.fill_ratio) / gpx_w)

    def _apply_scale_and_pan(scale_val: float) -> tuple[float, ...]:
        terrain_obj.scale = (scale_val, scale_val, scale_val)
        bpy.context.view_layer.update()
        gx1, gx2, gy1, gy2, _, _ = world_bbox(gpx_obj)
        gx_cur = 0.5 * (gx1 + gx2)
        gy_cur = 0.5 * (gy1 + gy2)
        terrain_obj.location.x += (cx + args.pan_x - gx_cur)
        terrain_obj.location.y += (cy + args.pan_y - gy_cur)
        bpy.context.view_layer.update()
        tx1, tx2, ty1, ty2, _, _ = world_bbox(terrain_obj)
        return (hex_min_x - tx1, tx2 - hex_max_x, hex_min_y - ty1, ty2 - hex_max_y)

    margins = _apply_scale_and_pan(s)
    if min(margins) < 15.0:
        if args.scale is not None:
            if min(margins) < 0.0:
                raise RuntimeError(
                    f"Explicit --scale {s:.6f} leaves Terrain smaller than hex frame (margins={margins}). "
                    "Increase --scale or widen OSM/terrain bounds."
                )
            warnings.append(f"Explicit --scale {s:.6f} gives tight terrain margin {min(margins):.2f} mm (<15 mm).")
        else:
            tx1, tx2, ty1, ty2, _, _ = world_bbox(terrain_obj)
            req = []
            if hex_min_x - tx1 < 15.0:
                req.append((cx - (hex_min_x - 15.0)) / max(cx - tx1, 1e-3))
            if tx2 - hex_max_x < 15.0:
                req.append(((hex_max_x + 15.0) - cx) / max(tx2 - cx, 1e-3))
            if hex_min_y - ty1 < 15.0:
                req.append((cy - (hex_min_y - 15.0)) / max(cy - ty1, 1e-3))
            if ty2 - hex_max_y < 15.0:
                req.append(((hex_max_y + 15.0) - cy) / max(ty2 - cy, 1e-3))
            s *= max(req)
            margins = _apply_scale_and_pan(s)

    # Apply Scale individually on all objects
    for obj in (terrain_obj, forest_obj, water_obj, gpx_obj):
        if obj is not None:
            select_only(obj, obj)
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            bpy.context.view_layer.update()

    # Prepare Boolean Hex Frame cutter BEFORE Terrain Base extrusion & Z shift
    all_boxes = [world_bbox(o) for o in (terrain_obj, forest_obj, water_obj, gpx_obj) if o is not None]
    max_xy = max(max(abs(b[0] - cx), abs(b[1] - cx), abs(b[2] - cy), abs(b[3] - cy)) for b in all_boxes)
    min_z = min(b[4] for b in all_boxes)
    max_z = max(b[5] for b in all_boxes)
    target_outer_r = max(max_xy * 2.0, 600.0)

    bm_hex = bmesh.new()
    bm_hex.from_mesh(hex_obj.data)
    z_mid_hex = sum(v.co.z for v in bm_hex.verts) / len(bm_hex.verts)
    for v in bm_hex.verts:
        dx = v.co.x - cx
        dy = v.co.y - cy
        r = math.hypot(dx, dy)
        if r > mid_r and r > 1e-6:
            sr = target_outer_r / r
            v.co.x = cx + dx * sr
            v.co.y = cy + dy * sr
        v.co.z = (max_z + 50.0) if v.co.z > z_mid_hex else (min_z - 30.0)
    bmesh.ops.recalc_face_normals(bm_hex, faces=bm_hex.faces)
    bm_hex.to_mesh(hex_obj.data)
    bm_hex.free()
    hex_obj.data.update()
    hex_obj.hide_viewport = True
    hex_obj.hide_render = True

    def boolean_crop(obj, label: str, allow_empty: bool, preferred_solvers: tuple[str, ...]) -> tuple[bool, str | None]:
        if obj is None:
            return False, None
        pre_mesh = obj.data.copy()
        # Probe available solvers on this Blender version (handles 4.x FAST vs 5.x FLOAT/MANIFOLD)
        probe_mod = obj.modifiers.new(name="_SolverProbe", type="BOOLEAN")
        avail = {item.identifier for item in probe_mod.bl_rna.properties["solver"].enum_items}
        obj.modifiers.remove(probe_mod)
        solvers = [sv for sv in preferred_solvers if sv in avail]
        if not solvers:
            solvers = list(avail)

        for solver in solvers:
            select_only(obj, obj)
            mod = obj.modifiers.new(name="BooleanHexCrop", type="BOOLEAN")
            mod.operation = "DIFFERENCE"
            mod.object = hex_obj
            mod.solver = solver
            bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=0)
            bpy.ops.object.modifier_apply(modifier=mod.name)
            bpy.context.view_layer.update()

            bb = world_verts_bbox(obj)
            has_faces = len(obj.data.polygons) > 0
            if bb is None or not has_faces:
                if bb is None and allow_empty:
                    bpy.data.meshes.remove(pre_mesh)
                    return False, solver
            else:
                minx, maxx, miny, maxy, _, _ = bb
                inside = (
                    minx >= hex_min_x - 1.5 and maxx <= hex_max_x + 1.5
                    and miny >= hex_min_y - 1.5 and maxy <= hex_max_y + 1.5
                )
                if inside:
                    bpy.data.meshes.remove(pre_mesh)
                    return True, solver

            old_mesh = obj.data
            obj.data = pre_mesh.copy()
            bpy.data.meshes.remove(old_mesh)

        bpy.data.meshes.remove(pre_mesh)
        raise RuntimeError(f"Boolean crop failed for {label} across solvers {solvers}")

    # 1. Crop 2D Terrain surface BEFORE Terrain Base extrusion for watertight STL round-trip
    terrain_mod = next((m for m in terrain_obj.modifiers if m.type == "NODES" and m.node_group), None)
    assert terrain_mod is not None, "Terrain Base Geometry Nodes modifier not found!"
    terrain_mod.show_viewport = False
    _, terrain_solver = boolean_crop(
        terrain_obj, "TerrainSurface", allow_empty=False, preferred_solvers=("FLOAT", "FAST", "EXACT")
    )

    # 2. Re-enable, configure, apply, and weld Terrain Base on the cropped hex surface
    terrain_mod.show_viewport = True
    socket_map = {
        item.name: item.identifier
        for item in terrain_mod.node_group.interface.items_tree
        if item.item_type == "SOCKET"
    }
    terrain_mod[socket_map["Create Floor"]] = True
    terrain_mod[socket_map["Min Height"]] = float(args.min_height)
    terrain_obj.update_tag()
    bpy.context.view_layer.update()

    select_only(terrain_obj, terrain_obj)
    bpy.ops.object.modifier_apply(modifier=terrain_mod.name)
    bpy.context.view_layer.update()

    bm_t = bmesh.new()
    bm_t.from_mesh(terrain_obj.data)
    bmesh.ops.remove_doubles(bm_t, verts=bm_t.verts, dist=0.001)
    bmesh.ops.recalc_face_normals(bm_t, faces=bm_t.faces)
    bnd_t = sum(1 for e in bm_t.edges if e.is_boundary)
    nm_t = sum(1 for e in bm_t.edges if not e.is_manifold)
    vol_t = bm_t.calc_volume()
    bm_t.to_mesh(terrain_obj.data)
    bm_t.free()
    terrain_obj.data.update()
    assert bnd_t == 0 and nm_t == 0 and vol_t > 50000.0, (
        f"Cropped + welded Terrain not watertight: bnd={bnd_t}, nm={nm_t}, vol={vol_t}"
    )

    # Shift Terrain (+ children) in Z so flat hex bottom rests cleanly at Z = 0.0
    tminz_after = world_bbox(terrain_obj)[4]
    terrain_obj.location.z -= tminz_after
    bpy.context.view_layer.update()

    # 3. Crop Forest & Water overlays with the hex cutter
    has_forest, forest_solver = boolean_crop(
        forest_obj, "Forest", allow_empty=True, preferred_solvers=("FLOAT", "FAST", "EXACT", "MANIFOLD")
    )
    has_water, water_solver = boolean_crop(
        water_obj, "Water", allow_empty=True, preferred_solvers=("FLOAT", "FAST", "EXACT", "MANIFOLD")
    )

    if not has_forest:
        warnings.append("No OSM forest/vegetation geometry fell inside the hex boundary; Green.stl omitted.")
    if not has_water:
        warnings.append("No OSM water geometry fell inside the hex boundary; Water.stl omitted.")

    # Solidify Forest & Water
    for obj, enabled in ((forest_obj, has_forest), (water_obj, has_water)):
        if obj is not None and enabled:
            sol = obj.modifiers.new(name="Solidify", type="SOLIDIFY")
            sol.thickness = 1.0
            sol.offset = -0.5

    # Bevel GPX track curve
    gpx_obj.data.bevel_mode = "ROUND"
    gpx_obj.data.bevel_resolution = 6
    gpx_obj.data.use_fill_caps = True
    radii_pts = [p.radius for sp in gpx_obj.data.splines for p in sp.points]
    if not radii_pts:
        radii_pts = [p.radius for sp in gpx_obj.data.splines for p in sp.bezier_points]
    mean_r = sum(radii_pts) / len(radii_pts) if radii_pts else 1.0
    target_radius = 0.5 * float(args.track_diameter)
    gpx_obj.data.bevel_depth = target_radius / mean_r

    gbb = world_bbox(gpx_obj)
    track_outside = (
        gbb[0] < hex_min_x or gbb[1] > hex_max_x or gbb[2] < hex_min_y or gbb[3] > hex_max_y
    )

    os.makedirs(args.out_dir, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=args.final_blend)

    exported_files: dict[str, str] = {}

    def export_stl(obj, filename: str) -> None:
        out_path = os.path.join(args.out_dir, filename)
        select_only(obj, obj)
        bpy.ops.wm.stl_export(
            filepath=out_path,
            export_selected_objects=True,
            apply_modifiers=True,
            global_scale=1.0,
        )
        exported_files[filename] = out_path

    export_stl(terrain_obj, "Terrain.stl")
    if has_forest and forest_obj is not None:
        export_stl(forest_obj, "Green.stl")
    if has_water and water_obj is not None:
        export_stl(water_obj, "Water.stl")

    if track_outside and args.crop_track:
        track_dup = gpx_obj.copy()
        track_dup.data = gpx_obj.data.copy()
        bpy.context.collection.objects.link(track_dup)
        select_only(track_dup, track_dup)
        bpy.ops.object.convert(target="MESH")
        ok_tr, _ = boolean_crop(
            track_dup, "Track", allow_empty=True, preferred_solvers=("FLOAT", "FAST", "EXACT", "MANIFOLD")
        )
        if ok_tr:
            export_stl(track_dup, "Track.stl")
        else:
            warnings.append("Track had 0 vertices inside hex after --crop-track; Track.stl omitted.")
        mesh_data = track_dup.data
        bpy.data.objects.remove(track_dup, do_unlink=True)
        bpy.data.meshes.remove(mesh_data)
    else:
        if track_outside:
            warnings.append(
                f"GPX track extends outside inner hex {tuple(round(v,2) for v in gbb[:4])}; pass --crop-track to trim."
            )
        export_stl(gpx_obj, "Track.stl")

    report = {
        "scale": round(s, 6),
        "pan_mm": [args.pan_x, args.pan_y],
        "min_height_mm": args.min_height,
        "track_diameter_mm": args.track_diameter,
        "terrain_margins_mm": [round(m, 2) for m in margins],
        "solvers": {"terrain": terrain_solver, "forest": forest_solver, "water": water_solver},
        "track_outside_hex": track_outside,
        "exported_stls": exported_files,
        "warnings": warnings,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)


if __name__ == "__main__":
    main()
