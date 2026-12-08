"""Blender headless preflight check: verifies Blender version, STL ops, Boolean solvers, and Blosm."""

import argparse
import json
import os
import sys

import addon_utils
import bpy


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    version = list(bpy.app.version)
    version_ok = tuple(version) >= (4, 2, 0)

    stl_ops_ok = hasattr(bpy.ops.wm, "stl_import") and hasattr(bpy.ops.wm, "stl_export")

    tmp_mesh = bpy.data.meshes.new("_doctor_tmp_mesh")
    tmp_obj = bpy.data.objects.new("_doctor_tmp_obj", tmp_mesh)
    mod = tmp_obj.modifiers.new(name="_b", type="BOOLEAN")
    boolean_solvers = [item.identifier for item in mod.bl_rna.properties["solver"].enum_items]
    bpy.data.objects.remove(tmp_obj)
    bpy.data.meshes.remove(tmp_mesh)

    blosm_modules = [
        m for m in addon_utils.modules()
        if m.__name__ == "blosm" or m.__name__.endswith(".blosm")
    ]
    blosm_installed = len(blosm_modules) > 0
    blosm_version = None
    if blosm_modules:
        bl_info = getattr(blosm_modules[0], "bl_info", {}) or {}
        if "version" in bl_info:
            blosm_version = list(bl_info["version"])

    enabled_keys = [
        k for k in bpy.context.preferences.addons.keys()
        if k == "blosm" or k.endswith(".blosm")
    ]
    blosm_enabled = bool(enabled_keys) and hasattr(bpy.context.scene, "blosm")

    report = {
        "blender_version": version,
        "blender_version_str": bpy.app.version_string,
        "blender_version_ok": version_ok,
        "stl_ops_ok": stl_ops_ok,
        "boolean_solvers": boolean_solvers,
        "blosm_installed": blosm_installed,
        "blosm_enabled": blosm_enabled,
        "blosm_addon_keys": enabled_keys,
        "blosm_version": blosm_version,
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)


if __name__ == "__main__":
    main()
