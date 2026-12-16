"""
Snapshot handler - Viewport capture and render preview.

Runs inside Blender with full bpy access.
"""

from __future__ import annotations

import os
import tempfile
import time
from typing import Any

import bpy


def _default_path(prefix: str = "blender_snapshot") -> str:
    """Generate a timestamped temp file path."""
    ts = time.strftime("%Y%m%d_%H%M%S")
    return os.path.join(tempfile.gettempdir(), f"{prefix}_{ts}.png")


def handle_viewport(params: dict[str, Any]) -> dict[str, Any]:
    """Capture the active 3D viewport to a PNG file."""
    width = params.get("width", 800)
    height = params.get("height", 600)
    output_path = params.get("output_path") or _default_path("blender_viewport")

    try:
        # Find a 3D viewport area
        target_area = None
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    target_area = area
                    break
            if target_area:
                break

        if not target_area:
            return {
                "success": False,
                "error": {
                    "code": "NO_VIEWPORT",
                    "message": "No 3D viewport found. Ensure a 3D View area is open in Blender.",
                },
            }

        # Use offscreen rendering via gpu module for headless-safe capture
        import gpu
        from gpu_extras.presets import draw_texture_2d

        space = target_area.spaces[0]

        # Temporarily override region dimensions are not directly settable,
        # so we use the viewport render approach via bpy.ops with context override.
        region = None
        for r in target_area.regions:
            if r.type == "WINDOW":
                region = r
                break

        if not region:
            return {
                "success": False,
                "error": {
                    "code": "NO_REGION",
                    "message": "No WINDOW region found in 3D viewport.",
                },
            }

        # Use render-based viewport capture for reliability
        scene = bpy.context.scene
        old_res_x = scene.render.resolution_x
        old_res_y = scene.render.resolution_y
        old_pct = scene.render.resolution_percentage
        old_path = scene.render.filepath
        old_format = scene.render.image_settings.file_format

        try:
            scene.render.resolution_x = width
            scene.render.resolution_y = height
            scene.render.resolution_percentage = 100
            scene.render.filepath = output_path
            scene.render.image_settings.file_format = "PNG"

            # Use OpenGL render (viewport render)
            override = bpy.context.copy()
            override["area"] = target_area
            override["region"] = region
            override["space_data"] = space

            # Try with_context approach (Blender 3.2+)
            if hasattr(bpy.context, "temp_override"):
                with bpy.context.temp_override(**override):
                    bpy.ops.render.opengl(write_still=True)
            else:
                bpy.ops.render.opengl(override, write_still=True)

            return {
                "success": True,
                "data": {
                    "path": output_path,
                    "width": width,
                    "height": height,
                },
            }
        finally:
            scene.render.resolution_x = old_res_x
            scene.render.resolution_y = old_res_y
            scene.render.resolution_percentage = old_pct
            scene.render.filepath = old_path
            scene.render.image_settings.file_format = old_format

    except Exception as e:
        return {
            "success": False,
            "error": {"code": "SNAPSHOT_ERROR", "message": str(e)},
        }


def handle_render_preview(params: dict[str, Any]) -> dict[str, Any]:
    """Quick render at reduced resolution."""
    width = params.get("width", 512)
    samples = params.get("samples", 16)
    output_path = params.get("output_path") or _default_path("blender_render_preview")

    try:
        scene = bpy.context.scene

        # Save current settings
        old_res_x = scene.render.resolution_x
        old_res_y = scene.render.resolution_y
        old_pct = scene.render.resolution_percentage
        old_path = scene.render.filepath
        old_format = scene.render.image_settings.file_format

        # Save engine-specific sample settings
        old_samples = None
        engine = scene.render.engine
        if engine == "CYCLES":
            old_samples = scene.cycles.samples
            scene.cycles.samples = samples
        elif engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
            if hasattr(scene.eevee, "taa_render_samples"):
                old_samples = scene.eevee.taa_render_samples
                scene.eevee.taa_render_samples = samples

        # Calculate height maintaining aspect ratio
        if old_res_x > 0:
            aspect = old_res_y / old_res_x
            height = int(width * aspect)
        else:
            height = width

        try:
            scene.render.resolution_x = width
            scene.render.resolution_y = height
            scene.render.resolution_percentage = 100
            scene.render.filepath = output_path
            scene.render.image_settings.file_format = "PNG"

            bpy.ops.render.render(write_still=True)

            return {
                "success": True,
                "data": {
                    "path": output_path,
                    "width": width,
                    "height": height,
                    "samples": samples,
                    "engine": engine,
                },
            }
        finally:
            scene.render.resolution_x = old_res_x
            scene.render.resolution_y = old_res_y
            scene.render.resolution_percentage = old_pct
            scene.render.filepath = old_path
            scene.render.image_settings.file_format = old_format

            if engine == "CYCLES" and old_samples is not None:
                scene.cycles.samples = old_samples
            elif engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
                if old_samples is not None and hasattr(scene.eevee, "taa_render_samples"):
                    scene.eevee.taa_render_samples = old_samples

    except Exception as e:
        return {
            "success": False,
            "error": {"code": "RENDER_PREVIEW_ERROR", "message": str(e)},
        }


_MULTIVIEW_ANGLES = {
    # name: (azimuth_deg around Z (0 = looking from -Y toward +Y), elevation_deg)
    "front": (0.0, 0.0),
    "side": (90.0, 0.0),
    "back": (180.0, 0.0),
    "iso45": (45.0, 30.0),
}


def _scene_bounds(scene):
    """Return (center, radius) of all visible mesh/curve objects in the scene."""
    from mathutils import Vector

    pts = []
    for obj in scene.objects:
        if obj.type not in {"MESH", "CURVE", "SURF", "META", "FONT"}:
            continue
        if obj.hide_get() or obj.hide_render:
            continue
        for corner in obj.bound_box:
            pts.append(obj.matrix_world @ Vector(corner))
    if not pts:
        return Vector((0.0, 0.0, 0.0)), 2.0
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    center = (lo + hi) / 2.0
    radius = max((hi - lo).length / 2.0, 0.1)
    return center, radius


def handle_multiview(params: dict[str, Any]) -> dict[str, Any]:
    """Render the scene from front / side / back / 45-degree views for visual self-checks.

    Uses a temporary camera and the fast Workbench engine; the scene camera,
    engine, resolution and file path are restored afterwards.
    """
    import math

    from mathutils import Vector

    width = int(params.get("width") or 512)
    height = int(params.get("height") or 512)
    views = params.get("views") or list(_MULTIVIEW_ANGLES)
    output_dir = params.get("output_dir") or os.path.join(
        tempfile.gettempdir(), "blender_multiview_" + time.strftime("%Y%m%d_%H%M%S")
    )
    unknown = [v for v in views if v not in _MULTIVIEW_ANGLES]
    if unknown:
        return {
            "success": False,
            "error": {
                "code": "INVALID_VIEW",
                "message": f"Unknown views: {unknown}. Valid: {list(_MULTIVIEW_ANGLES)}",
            },
        }

    scene = bpy.context.scene
    render = scene.render
    saved = {
        "camera": scene.camera,
        "engine": render.engine,
        "res_x": render.resolution_x,
        "res_y": render.resolution_y,
        "pct": render.resolution_percentage,
        "path": render.filepath,
        "fmt": render.image_settings.file_format,
    }
    cam_data = cam_obj = None
    files: list[dict[str, Any]] = []
    try:
        os.makedirs(output_dir, exist_ok=True)
        center, radius = _scene_bounds(scene)

        cam_data = bpy.data.cameras.new("_mcp_multiview_cam")
        cam_obj = bpy.data.objects.new("_mcp_multiview_cam", cam_data)
        scene.collection.objects.link(cam_obj)
        cam_data.lens = 50.0
        aspect = max(width, height)
        # distance so the bounding sphere fits the (narrower) field of view
        fov = 2.0 * math.atan((cam_data.sensor_width / 2.0) / cam_data.lens)
        distance = radius / math.sin(fov / 2.0) * 1.15
        _ = aspect

        scene.camera = cam_obj
        render.resolution_x = width
        render.resolution_y = height
        render.resolution_percentage = 100
        render.image_settings.file_format = "PNG"
        try:
            render.engine = "BLENDER_WORKBENCH"
        except Exception:
            pass

        for name in views:
            az, el = _MULTIVIEW_ANGLES[name]
            a, e = math.radians(az), math.radians(el)
            offset = Vector(
                (
                    math.sin(a) * math.cos(e) * distance,
                    -math.cos(a) * math.cos(e) * distance,
                    math.sin(e) * distance,
                )
            )
            cam_obj.location = center + offset
            direction = center - cam_obj.location
            cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
            path = os.path.join(output_dir, f"{name}.png")
            render.filepath = path
            bpy.ops.render.render(write_still=True)
            files.append(
                {"view": name, "path": path, "exists": os.path.exists(path)}
            )
    except Exception as e:
        return {"success": False, "error": {"code": "MULTIVIEW_ERROR", "message": str(e)}}
    finally:
        scene.camera = saved["camera"]
        render.engine = saved["engine"]
        render.resolution_x = saved["res_x"]
        render.resolution_y = saved["res_y"]
        render.resolution_percentage = saved["pct"]
        render.filepath = saved["path"]
        render.image_settings.file_format = saved["fmt"]
        if cam_obj is not None:
            bpy.data.objects.remove(cam_obj, do_unlink=True)
        if cam_data is not None:
            bpy.data.cameras.remove(cam_data)

    ok = bool(files) and all(f["exists"] for f in files)
    if not ok:
        return {
            "success": False,
            "error": {"code": "MULTIVIEW_ERROR", "message": "Some views were not written"},
            "data": {"files": files},
        }
    return {
        "success": True,
        "data": {"output_dir": output_dir, "width": width, "height": height, "files": files},
    }
