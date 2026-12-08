"""Blender Stage 3: Verify exported STLs in a clean scene and render top & 3/4 previews."""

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
    parser.add_argument("--preview-dir", required=True)
    parser.add_argument("--samples", type=int, default=24)
    parser.add_argument("--res", type=int, default=1024)
    parser.add_argument("--report", required=True)
    return parser.parse_args(argv)


def aim_camera(cam_obj, loc: tuple[float, float, float], target: tuple[float, float, float]) -> None:
    cam_obj.location = loc
    direction = mathutils.Vector(target) - mathutils.Vector(loc)
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def main() -> None:
    args = parse_args()
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)

    stl_specs = [
        ("Terrain.stl", (0.76, 0.74, 0.70, 1.0), 0.75),
        ("Green.stl", (0.18, 0.48, 0.22, 1.0), 0.70),
        ("Water.stl", (0.14, 0.42, 0.78, 1.0), 0.30),
        ("Track.stl", (0.92, 0.28, 0.12, 1.0), 0.40),
    ]

    checks: dict[str, dict] = {}
    imported = []
    for fname, rgba, rough in stl_specs:
        fpath = os.path.join(args.out_dir, fname)
        if not os.path.isfile(fpath):
            continue
        bpy.ops.wm.stl_import(filepath=fpath)
        obj = bpy.context.active_object
        obj.name = fname[:-4]

        pts = [obj.matrix_world @ v.co for v in obj.data.vertices]
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        nm_edges = sum(1 for e in bm.edges if not e.is_manifold)
        bnd_edges = sum(1 for e in bm.edges if e.is_boundary)
        vol = bm.calc_volume()
        bm.free()

        checks[fname] = {
            "bytes": os.path.getsize(fpath),
            "verts": len(obj.data.vertices),
            "faces": len(obj.data.polygons),
            "dims": [round(float(d), 3) for d in obj.dimensions],
            "min": [round(min(p[i] for p in pts), 3) for i in range(3)] if pts else None,
            "max": [round(max(p[i] for p in pts), 3) for i in range(3)] if pts else None,
            "non_manifold_edges": nm_edges,
            "boundary_edges": bnd_edges,
            "volume": round(float(vol), 2),
        }

        mat = bpy.data.materials.new(name=f"Mat_{obj.name}")
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = rgba
            bsdf.inputs["Roughness"].default_value = rough
        obj.data.materials.append(mat)
        imported.append(obj)

    assert imported, f"No exported STLs found in {args.out_dir}"
    terrain = bpy.data.objects.get("Terrain") or imported[0]
    t_pts = [terrain.matrix_world @ v.co for v in terrain.data.vertices]
    cx = 0.5 * (min(p.x for p in t_pts) + max(p.x for p in t_pts))
    cy = 0.5 * (min(p.y for p in t_pts) + max(p.y for p in t_pts))
    z_min = min(p.z for p in t_pts)
    z_max = max(p.z for p in t_pts)
    cz = 0.5 * (z_min + z_max)

    world = bpy.data.worlds.new("PreviewWorld")
    bpy.context.scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.94, 0.94, 0.95, 1.0)
        bg.inputs["Strength"].default_value = 0.65

    for lname, energy, rot_deg in (("KeySun", 2.8, (42, 12, -35)), ("FillSun", 1.1, (55, -20, 145))):
        ldata = bpy.data.lights.new(name=lname, type="SUN")
        ldata.energy = energy
        ldata.angle = math.radians(4.0)
        lobj = bpy.data.objects.new(name=lname, object_data=ldata)
        bpy.context.collection.objects.link(lobj)
        lobj.rotation_euler = tuple(math.radians(a) for a in rot_deg)

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = int(args.samples)
    scene.cycles.use_denoising = True
    scene.render.resolution_x = int(args.res)
    scene.render.resolution_y = int(args.res)
    scene.render.image_settings.file_format = "PNG"

    os.makedirs(args.preview_dir, exist_ok=True)
    top_png = os.path.join(args.preview_dir, "preview_top.png")
    threeq_png = os.path.join(args.preview_dir, "preview_3q.png")

    cam_top_data = bpy.data.cameras.new("CamTop")
    cam_top_data.type = "ORTHO"
    cam_top_data.ortho_scale = 195.0
    cam_top_data.clip_end = 2000.0
    cam_top = bpy.data.objects.new("CamTop", cam_top_data)
    bpy.context.collection.objects.link(cam_top)
    aim_camera(cam_top, (cx, cy, z_max + 250.0), (cx, cy, cz))
    scene.camera = cam_top
    scene.render.filepath = top_png
    bpy.ops.render.render(write_still=True)

    cam_3q_data = bpy.data.cameras.new("Cam3Q")
    cam_3q_data.type = "PERSP"
    cam_3q_data.lens = 50.0
    cam_3q_data.clip_end = 2000.0
    cam_3q = bpy.data.objects.new("Cam3Q", cam_3q_data)
    bpy.context.collection.objects.link(cam_3q)
    aim_camera(cam_3q, (cx + 140.0, cy - 185.0, cz + 145.0), (cx, cy, cz))
    scene.camera = cam_3q
    scene.render.filepath = threeq_png
    bpy.ops.render.render(write_still=True)

    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "stls": checks,
                "previews": {"top": top_png, "three_quarter": threeq_png},
            },
            fh,
            indent=2,
        )


if __name__ == "__main__":
    main()
