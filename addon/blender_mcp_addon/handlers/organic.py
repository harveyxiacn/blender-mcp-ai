"""
Organic modeling geometry kernel.

Provides high-quality organic primitives built directly with ``bmesh`` and
Blender's data API (no operator calls), compatible with Blender 5.0 / 5.2:

* ``handle_loft``           - continuous multi-section loft (torso, limbs, shoes, bottles)
* ``handle_lathe``          - revolved 2D profile (heads, cups, lamps, vases, handles)
* ``handle_sweep``          - radius-varying sweep along a 3D path (hair, limbs, piping)
* ``handle_skin_body``      - node-graph body using Skin + Subdivision modifiers
* ``handle_hair_clumps``    - scalp cap plus layered curved, tapered hair clumps
* ``handle_fitted_garment`` - body-fitted cloth shell with clearance, thickness and weights
* ``handle_finish_pass``    - adaptive bevel, smooth shading, weighted normals, grounding

All handlers accept a plain ``params`` dict and return
``{"success": True, "data": ...}`` or ``{"success": False, "error": ...}``.
"""

from __future__ import annotations

import math
import random
from typing import Any

import bmesh
import bpy
from mathutils import Matrix, Vector

from .node_utils import find_principled_bsdf

# ============================================================================
# Shared helpers
# ============================================================================


def _fail(code: str, message: str, suggestion: str | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if suggestion:
        error["suggestion"] = suggestion
    return {"success": False, "error": error}


def _ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"success": True, "data": data}


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _safe_int(
    value: Any,
    default: int,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        result = int(default)
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def _vec3(value: Any, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> Vector:
    if value is not None:
        try:
            return Vector((float(value[0]), float(value[1]), float(value[2])))
        except (TypeError, ValueError, IndexError):
            pass
    return Vector(default)


def _update_view_layer() -> None:
    try:
        view_layer = bpy.context.view_layer
        if view_layer is not None:
            view_layer.update()
    except Exception:
        pass


def _ensure_collection(name: Any = "Organic") -> Any:
    collection_name = str(name or "Organic").strip() or "Organic"
    collection = bpy.data.collections.get(collection_name)
    scene = getattr(bpy.context, "scene", None)
    if collection is None:
        collection = bpy.data.collections.new(collection_name)
    if scene is not None:
        try:
            if collection.name not in {child.name for child in scene.collection.children}:
                scene.collection.children.link(collection)
        except Exception:
            pass
    return collection


def _collection_from_params(params: dict[str, Any]) -> Any:
    return _ensure_collection(params.get("collection", "Organic"))


def _unique_object_name(base: Any) -> str:
    name = str(base or "Organic").replace(" ", "_").strip() or "Organic"
    if name not in bpy.data.objects:
        return name
    index = 2
    while f"{name}_{index}" in bpy.data.objects:
        index += 1
    return f"{name}_{index}"


def _parse_color(value: Any, default: list[float]) -> list[float]:
    fallback = [float(default[0]), float(default[1]), float(default[2])]
    if value is None:
        return fallback
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) == 6:
            try:
                return [int(text[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
            except ValueError:
                return fallback
        return fallback
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            channels = [float(value[0]), float(value[1]), float(value[2])]
        except (TypeError, ValueError):
            return fallback
        if max(channels) > 1.0:
            channels = [max(0.0, min(1.0, channel / 255.0)) for channel in channels]
        return [max(0.0, min(1.0, channel)) for channel in channels]
    return fallback


def _set_bsdf_input(bsdf: Any, names: tuple[str, ...], value: Any) -> None:
    for name in names:
        try:
            socket = bsdf.inputs.get(name)
        except Exception:
            socket = None
        if socket is not None:
            try:
                socket.default_value = value
                return
            except Exception:
                continue


def _make_material(
    name: str,
    color: list[float],
    roughness: float = 0.5,
    metallic: float = 0.0,
) -> Any:
    material = bpy.data.materials.new(name=name)
    material.use_nodes = True
    try:
        if material.node_tree is not None:
            bsdf = find_principled_bsdf(material.node_tree.nodes)
            if bsdf is not None:
                _set_bsdf_input(bsdf, ("Base Color",), (color[0], color[1], color[2], 1.0))
                _set_bsdf_input(bsdf, ("Roughness",), float(roughness))
                _set_bsdf_input(bsdf, ("Metallic",), float(metallic))
    except Exception:
        pass
    try:
        material.diffuse_color = (color[0], color[1], color[2], 1.0)
    except Exception:
        pass
    return material


def _material_for(
    params: dict[str, Any],
    name: str,
    default_color: list[float],
    default_roughness: float = 0.5,
    default_metallic: float = 0.0,
) -> tuple[Any, list[float]]:
    color = _parse_color(params.get("color"), default_color)
    material_name = str(params.get("material_name") or f"{name}_Mat")
    roughness = _safe_float(params.get("roughness"), default_roughness)
    metallic = _safe_float(params.get("metallic"), default_metallic)
    material = _make_material(material_name, color, roughness=roughness, metallic=metallic)
    return material, color


def _set_mesh_smooth(mesh: Any, smooth: bool = True) -> None:
    if mesh is None or not mesh.polygons:
        return
    try:
        mesh.polygons.foreach_set("use_smooth", [bool(smooth)] * len(mesh.polygons))
    except Exception:
        for polygon in mesh.polygons:
            try:
                polygon.use_smooth = smooth
            except Exception:
                pass
    try:
        mesh.update()
    except Exception:
        pass


def _recalc_bmesh_normals(bm: Any) -> None:
    try:
        faces = list(bm.faces)
        if faces:
            bmesh.ops.recalc_face_normals(bm, faces=faces)
    except Exception:
        pass


def _recalc_mesh_normals(mesh: Any) -> bool:
    if mesh is None or not mesh.polygons:
        return False
    try:
        # Preserve shape keys: bmesh round-trips are not shape-key aware.
        if getattr(mesh, "shape_keys", None) is not None:
            return False
        bm = bmesh.new()
        bm.from_mesh(mesh)
        _recalc_bmesh_normals(bm)
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()
        return True
    except Exception:
        try:
            bm.free()
        except Exception:
            pass
        return False


def _mesh_from_bmesh(
    name: str,
    bm: Any,
    collection: Any,
    *,
    smooth: bool = False,
    material: Any = None,
) -> Any:
    _recalc_bmesh_normals(bm)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    try:
        mesh.validate()
    except Exception:
        pass
    mesh.update()
    if smooth:
        _set_mesh_smooth(mesh, True)
    obj = bpy.data.objects.new(name, mesh)
    if material is not None:
        mesh.materials.append(material)
    collection.objects.link(obj)
    return obj


def _subsurf_modifier(obj: Any, levels: int, name: str = "Subdivision") -> None:
    if levels <= 0:
        return
    modifier = obj.modifiers.new(name=name, type="SUBSURF")
    modifier.levels = levels
    modifier.render_levels = levels


def _apply_all_modifiers(obj: Any) -> None:
    if obj is None or not obj.modifiers:
        return
    try:
        _update_view_layer()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(depsgraph)
        new_mesh = bpy.data.meshes.new_from_object(eval_obj, depsgraph=depsgraph)
        old_mesh = obj.data
        obj.data = new_mesh
        for modifier in list(obj.modifiers):
            obj.modifiers.remove(modifier)
        if old_mesh is not None and old_mesh.users == 0:
            try:
                bpy.data.meshes.remove(old_mesh)
            except Exception:
                pass
    except Exception:
        pass


def _evaluated_mesh_min_z(obj: Any, world: bool = True) -> float | None:
    if obj is None:
        return None
    try:
        _update_view_layer()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        if mesh is None or len(mesh.vertices) == 0:
            try:
                eval_obj.to_mesh_clear()
            except Exception:
                pass
            return None
        matrix = eval_obj.matrix_world.copy() if world else Matrix.Identity(4)
        min_z = min((matrix @ vertex.co).z for vertex in mesh.vertices)
        try:
            eval_obj.to_mesh_clear()
        except Exception:
            pass
        return float(min_z)
    except Exception:
        return None


def _mesh_bounds(mesh: Any) -> tuple[Vector, Vector]:
    if mesh is None or len(mesh.vertices) == 0:
        return Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.0))
    xs = [float(vertex.co.x) for vertex in mesh.vertices]
    ys = [float(vertex.co.y) for vertex in mesh.vertices]
    zs = [float(vertex.co.z) for vertex in mesh.vertices]
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def _mesh_min_dimension(mesh: Any) -> float:
    if mesh is None or len(mesh.vertices) == 0:
        return 0.0
    low, high = _mesh_bounds(mesh)
    dims = [abs(high.x - low.x), abs(high.y - low.y), abs(high.z - low.z)]
    positive = [value for value in dims if value > 1e-9]
    return min(positive) if positive else 0.0


# ============================================================================
# Geometry kernel (bmesh)
# ============================================================================


def _rounded_rect_xy(
    angle: float, rx: float, ry: float, corner_ratio: float = 0.3
) -> tuple[float, float]:
    rx = max(rx, 1e-6)
    ry = max(ry, 1e-6)
    ratio = min(max(corner_ratio, 0.01), 0.99)
    radius = min(rx, ry) * ratio
    inner_x = max(rx - radius, 0.0)
    inner_y = max(ry - radius, 0.0)
    dx = math.cos(angle)
    dy = math.sin(angle)
    low = 0.0
    high = max(rx, ry) * 1.5
    for _ in range(28):
        mid = (low + high) * 0.5
        px = abs(mid * dx)
        py = abs(mid * dy)
        qx = max(px - inner_x, 0.0)
        qy = max(py - inner_y, 0.0)
        if qx * qx + qy * qy <= radius * radius:
            low = mid
        else:
            high = mid
    distance = (low + high) * 0.5
    return distance * dx, distance * dy


def _profile_xy(
    profile: str,
    angle: float,
    rx: float,
    ry: float,
    exponent: float | None = None,
    corner_ratio: float = 0.3,
) -> tuple[float, float]:
    normalized = str(profile or "ellipse").strip().lower()
    if normalized in {"rounded_rect", "roundedrect", "rect", "rectangle"}:
        return _rounded_rect_xy(angle, rx, ry, corner_ratio)
    if normalized == "superellipse":
        power = exponent if exponent is not None and exponent > 0 else 4.0
        cos_value = math.cos(angle)
        sin_value = math.sin(angle)
        exponent_scale = 2.0 / power
        x = rx * math.copysign(abs(cos_value) ** exponent_scale, cos_value)
        y = ry * math.copysign(abs(sin_value) ** exponent_scale, sin_value)
        return x, y
    return rx * math.cos(angle), ry * math.sin(angle)


def _safe_face(bm: Any, vertices: tuple[Any, ...] | list[Any]) -> Any:
    unique: list[Any] = []
    for vertex in vertices:
        if vertex not in unique:
            unique.append(vertex)
    if len(unique) < 3:
        return None
    try:
        return bm.faces.new(unique)
    except ValueError:
        return None


def _bridge_rings(bm: Any, rings: list[Any]) -> None:
    for index in range(len(rings) - 1):
        first = rings[index]
        second = rings[index + 1]
        first_is_ring = isinstance(first, list)
        second_is_ring = isinstance(second, list)
        if first_is_ring and second_is_ring:
            count = min(len(first), len(second))
            for i in range(count):
                j = (i + 1) % count
                _safe_face(bm, (first[i], first[j], second[j], second[i]))
        elif first_is_ring and not second_is_ring:
            count = len(first)
            for i in range(count):
                _safe_face(bm, (first[i], first[(i + 1) % count], second))
        elif not first_is_ring and second_is_ring:
            count = len(second)
            for i in range(count):
                _safe_face(bm, (first, second[i], second[(i + 1) % count]))


def _cap_rings(bm: Any, rings: list[Any]) -> None:
    if not rings:
        return
    first = rings[0]
    last = rings[-1]
    if isinstance(first, list) and len(first) >= 3:
        _safe_face(bm, list(reversed(first)))
    if isinstance(last, list) and len(last) >= 3:
        _safe_face(bm, list(last))


def _add_loft_to_bmesh(
    bm: Any,
    sections: list[dict[str, Any]],
    segments: int,
    cap_ends: bool,
) -> None:
    rings: list[Any] = []
    for section in sections:
        center: Vector = section["center"]
        rx = float(section["rx"])
        ry = float(section["ry"])
        if rx <= 1e-7 and ry <= 1e-7:
            rings.append(bm.verts.new(center))
            continue
        rotation = float(section.get("rot_z", 0.0))
        cos_rotation = math.cos(rotation)
        sin_rotation = math.sin(rotation)
        ring: list[Any] = []
        for i in range(segments):
            angle = math.tau * i / segments
            x, y = _profile_xy(
                str(section.get("profile", "ellipse")),
                angle,
                rx,
                ry,
                section.get("exponent"),
                _safe_float(section.get("corner_ratio"), 0.3),
            )
            rotated_x = x * cos_rotation - y * sin_rotation
            rotated_y = x * sin_rotation + y * cos_rotation
            ring.append(
                bm.verts.new(
                    (
                        center.x + rotated_x,
                        center.y + rotated_y,
                        center.z,
                    )
                )
            )
        rings.append(ring)
    _bridge_rings(bm, rings)
    if cap_ends:
        _cap_rings(bm, rings)


def _compute_frames(path: list[Vector]) -> list[tuple[Vector, Vector, Vector]]:
    count = len(path)
    tangents: list[Vector] = []
    for index in range(count):
        if index == 0:
            tangent = path[1] - path[0]
        elif index == count - 1:
            tangent = path[-1] - path[-2]
        else:
            tangent = path[index + 1] - path[index - 1]
        if tangent.length < 1e-9:
            tangent = Vector((0.0, 0.0, 1.0))
        tangents.append(tangent.normalized())

    first_tangent = tangents[0]
    reference = Vector((0.0, 0.0, 1.0))
    if abs(first_tangent.dot(reference)) > 0.95:
        reference = Vector((0.0, 1.0, 0.0))
    normal = reference - first_tangent * reference.dot(first_tangent)
    if normal.length < 1e-6:
        reference = Vector((1.0, 0.0, 0.0))
        normal = reference - first_tangent * reference.dot(first_tangent)
    normal = normal.normalized() if normal.length > 1e-9 else Vector((1.0, 0.0, 0.0))

    frames: list[tuple[Vector, Vector, Vector]] = []
    for index, tangent in enumerate(tangents):
        if index > 0:
            previous_tangent = tangents[index - 1]
            try:
                rotation = previous_tangent.rotation_difference(tangent)
                normal = rotation @ normal
            except Exception:
                pass
            normal = normal - tangent * normal.dot(tangent)
            if normal.length < 1e-6:
                reference = Vector((0.0, 0.0, 1.0))
                if abs(tangent.dot(reference)) > 0.95:
                    reference = Vector((1.0, 0.0, 0.0))
                normal = reference - tangent * reference.dot(tangent)
            normal = normal.normalized() if normal.length > 1e-9 else Vector((1.0, 0.0, 0.0))
        binormal = tangent.cross(normal)
        if binormal.length < 1e-6:
            binormal = Vector((1.0, 0.0, 0.0))
        binormal.normalize()
        frames.append((normal.copy(), binormal.copy(), tangent.copy()))
    return frames


def _add_sweep_to_bmesh(
    bm: Any,
    path: list[Vector],
    radii: list[float],
    *,
    profile: str = "circle",
    aspect: float = 1.0,
    segments: int = 12,
    cap_ends: bool = True,
    ribbon_thickness_ratio: float = 0.12,
) -> None:
    if len(path) < 2:
        return
    frames = _compute_frames(path)
    profile_name = str(profile or "circle").strip().lower()
    if profile_name not in {"circle", "ellipse", "ribbon"}:
        profile_name = "circle"
    safe_segments = max(3, int(segments))
    safe_aspect = max(float(aspect), 0.01)
    rings: list[Any] = []
    for index, center in enumerate(path):
        radius = max(float(radii[index]), 0.0) if index < len(radii) else 0.0
        if radius <= 1e-7:
            rings.append(bm.verts.new(center))
            continue
        normal, binormal, _tangent = frames[index]
        if profile_name == "ribbon":
            half_width = radius
            half_thickness = max(radius * safe_aspect * ribbon_thickness_ratio, 0.0003)
            ring = [
                bm.verts.new(center + normal * half_width + binormal * half_thickness),
                bm.verts.new(center - normal * half_width + binormal * half_thickness),
                bm.verts.new(center - normal * half_width - binormal * half_thickness),
                bm.verts.new(center + normal * half_width - binormal * half_thickness),
            ]
            rings.append(ring)
            continue
        rx = radius
        ry = radius * safe_aspect
        ring = []
        for i in range(safe_segments):
            angle = math.tau * i / safe_segments
            point = center + normal * (rx * math.cos(angle)) + binormal * (ry * math.sin(angle))
            ring.append(bm.verts.new(point))
        rings.append(ring)
    _bridge_rings(bm, rings)
    if cap_ends:
        _cap_rings(bm, rings)


# ============================================================================
# Action: loft
# ============================================================================


def handle_loft(params: dict[str, Any]) -> dict[str, Any]:
    """Loft a continuous surface through a list of elliptical/rect cross sections."""
    raw_sections = params.get("sections")
    if not isinstance(raw_sections, list) or len(raw_sections) < 2:
        return _fail(
            "INVALID_SECTIONS",
            "'sections' must be a list of at least two section objects.",
            'Example: [{"z": 0.0, "rx": 0.12, "ry": 0.09}, {"z": 0.3, "rx": 0.16, "ry": 0.11}]',
        )
    sections: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_sections):
        if not isinstance(raw, dict):
            return _fail(
                "INVALID_SECTIONS",
                f"Sections[{index}] must be an object with center/z, rx and ry.",
            )
        if "center" in raw and raw.get("center") is not None:
            center = _vec3(raw.get("center"))
        elif "z" in raw and raw.get("z") is not None:
            center = Vector(
                (
                    _safe_float(raw.get("x"), 0.0),
                    _safe_float(raw.get("y"), 0.0),
                    _safe_float(raw.get("z"), 0.0),
                )
            )
        else:
            return _fail(
                "INVALID_SECTIONS",
                f"Sections[{index}] needs either 'center' [x, y, z] or 'z'.",
            )
        if "rx" not in raw and "ry" not in raw:
            return _fail(
                "INVALID_SECTIONS",
                f"Sections[{index}] needs 'rx' and/or 'ry'.",
            )
        if "rx" in raw and raw.get("rx") is not None:
            rx = _safe_float(raw.get("rx"), 0.0)
        else:
            rx = _safe_float(raw.get("ry"), 0.0)
        if "ry" in raw and raw.get("ry") is not None:
            ry = _safe_float(raw.get("ry"), rx)
        else:
            ry = rx
        if rx < 0.0 or ry < 0.0:
            return _fail(
                "INVALID_SECTIONS",
                f"Sections[{index}] has a negative radius.",
                "Use rx >= 0 and ry >= 0; use 0 for an apex point.",
            )
        profile = str(raw.get("profile") or "ellipse").strip().lower()
        if profile not in {"ellipse", "rounded_rect", "superellipse"}:
            return _fail(
                "INVALID_PROFILE",
                f"Unsupported loft profile '{profile}' at section {index}.",
                "Use 'ellipse', 'rounded_rect' or 'superellipse'.",
            )
        exponent = None
        if raw.get("exponent") is not None:
            exponent = _safe_float(raw.get("exponent"), 4.0)
        corner_ratio = _safe_float(raw.get("corner_ratio"), 0.3)
        rot_degrees = _safe_float(raw.get("rot_z"), 0.0)
        sections.append(
            {
                "center": center,
                "rx": rx,
                "ry": ry,
                "rot_z": math.radians(rot_degrees),
                "profile": profile,
                "exponent": exponent,
                "corner_ratio": corner_ratio,
            }
        )

    segments = _safe_int(params.get("segments"), 24, 3, 256)
    cap_ends = bool(params.get("cap_ends", True))
    smooth = bool(params.get("smooth", True))
    subsurf_levels = _safe_int(params.get("subsurf_levels"), 1, 0, 4)
    collection = _collection_from_params(params)
    base_name = str(params.get("name") or "OrganicLoft")
    object_name = _unique_object_name(base_name)
    material, color = _material_for(
        params,
        object_name,
        [0.72, 0.60, 0.50],
        default_roughness=0.5,
    )

    try:
        bm = bmesh.new()
        _add_loft_to_bmesh(bm, sections, segments, cap_ends)
        obj = _mesh_from_bmesh(
            object_name,
            bm,
            collection,
            smooth=smooth,
            material=material,
        )
    except Exception as exc:
        return _fail("LOFT_FAILED", f"Failed to build loft mesh: {exc}")

    location = params.get("location")
    if location is not None:
        obj.location = _vec3(location)
    _subsurf_modifier(obj, subsurf_levels)
    obj["organic_tool"] = "loft"
    _update_view_layer()

    return _ok(
        {
            "object_name": obj.name,
            "object": obj.name,
            "collection": collection.name,
            "vertex_count": len(obj.data.vertices),
            "face_count": len(obj.data.polygons),
            "section_count": len(sections),
            "segments": segments,
            "cap_ends": cap_ends,
            "smooth": smooth,
            "subsurf_levels": subsurf_levels,
            "modifiers": [modifier.name for modifier in obj.modifiers],
            "material": material.name,
            "color": color,
        }
    )


# ============================================================================
# Action: lathe
# ============================================================================


def handle_lathe(params: dict[str, Any]) -> dict[str, Any]:
    """Revolve a 2D [radius, z] profile around the Z axis."""
    raw_profile = params.get("profile")
    if not isinstance(raw_profile, list) or len(raw_profile) < 2:
        return _fail(
            "INVALID_PROFILE",
            "'profile' must be a list of at least two [r, z] points.",
            "Example: [[0.0, 0.0], [0.1, 0.02], [0.12, 0.12], [0.0, 0.2]]",
        )
    points: list[tuple[float, float]] = []
    for index, raw_point in enumerate(raw_profile):
        if isinstance(raw_point, dict):
            radius = _safe_float(raw_point.get("r", raw_point.get("radius")), 0.0)
            z_value = _safe_float(raw_point.get("z"), 0.0)
        elif isinstance(raw_point, (list, tuple)) and len(raw_point) >= 2:
            radius = _safe_float(raw_point[0], 0.0)
            z_value = _safe_float(raw_point[1], 0.0)
        else:
            return _fail(
                "INVALID_PROFILE",
                f"Profile point {index} must be [r, z] or {{'r': r, 'z': z}}.",
            )
        if radius < 0.0:
            return _fail(
                "INVALID_PROFILE",
                f"Profile point {index} has a negative radius.",
                "Use r >= 0; r = 0 creates a pole/apex.",
            )
        if not math.isfinite(radius) or not math.isfinite(z_value):
            return _fail(
                "INVALID_PROFILE",
                f"Profile point {index} contains a non-finite value.",
            )
        if points:
            last_radius, last_z = points[-1]
            if abs(radius - last_radius) <= 1e-7 and abs(z_value - last_z) <= 1e-7:
                continue
        points.append((radius, z_value))

    if len(points) < 2:
        return _fail("INVALID_PROFILE", "Profile collapses to fewer than two distinct points.")

    closed = False
    if len(points) >= 4:
        first_radius, first_z = points[0]
        last_radius, last_z = points[-1]
        if abs(first_radius - last_radius) <= 1e-6 and abs(first_z - last_z) <= 1e-6:
            closed = True
            points = points[:-1]
    if len(points) < 2:
        return _fail("INVALID_PROFILE", "Profile collapses to fewer than two distinct points.")

    segments = _safe_int(params.get("segments"), 32, 3, 256)
    cap_ends = bool(params.get("cap_ends", True))
    smooth = bool(params.get("smooth", True))
    subsurf_levels = _safe_int(params.get("subsurf_levels"), 0, 0, 4)
    collection = _collection_from_params(params)
    base_name = str(params.get("name") or "OrganicLathe")
    object_name = _unique_object_name(base_name)
    material, color = _material_for(
        params,
        object_name,
        [0.72, 0.62, 0.52],
        default_roughness=0.42,
    )

    try:
        bm = bmesh.new()
        rings: list[Any] = []
        for radius, z_value in points:
            if radius <= 1e-7:
                rings.append(bm.verts.new((0.0, 0.0, z_value)))
                continue
            ring: list[Any] = []
            for i in range(segments):
                angle = math.tau * i / segments
                ring.append(
                    bm.verts.new(
                        (
                            radius * math.cos(angle),
                            radius * math.sin(angle),
                            z_value,
                        )
                    )
                )
            rings.append(ring)
        _bridge_rings(bm, rings)
        if closed:
            _bridge_rings(bm, [rings[-1], rings[0]])
        elif cap_ends:
            _cap_rings(bm, rings)
        obj = _mesh_from_bmesh(
            object_name,
            bm,
            collection,
            smooth=smooth,
            material=material,
        )
    except Exception as exc:
        return _fail("LATHE_FAILED", f"Failed to build lathe mesh: {exc}")

    location = params.get("location")
    if location is not None:
        obj.location = _vec3(location)
    _subsurf_modifier(obj, subsurf_levels)
    obj["organic_tool"] = "lathe"
    _update_view_layer()

    return _ok(
        {
            "object_name": obj.name,
            "object": obj.name,
            "collection": collection.name,
            "vertex_count": len(obj.data.vertices),
            "face_count": len(obj.data.polygons),
            "profile_point_count": len(points),
            "segments": segments,
            "closed": closed,
            "cap_ends": cap_ends if not closed else False,
            "smooth": smooth,
            "subsurf_levels": subsurf_levels,
            "modifiers": [modifier.name for modifier in obj.modifiers],
            "material": material.name,
            "color": color,
        }
    )


# ============================================================================
# Action: sweep
# ============================================================================


def handle_sweep(params: dict[str, Any]) -> dict[str, Any]:
    """Sweep a circle, ellipse or flat ribbon with varying radii along a 3D path."""
    raw_path = params.get("path")
    if not isinstance(raw_path, list) or len(raw_path) < 2:
        return _fail(
            "INVALID_PATH",
            "'path' must be a list of at least two [x, y, z] points.",
            "Example: [[0, 0, 0], [0.05, 0, 0.1], [0, 0.04, 0.2]]",
        )
    path: list[Vector] = []
    for index, raw_point in enumerate(raw_path):
        if not isinstance(raw_point, (list, tuple, Vector)) or len(raw_point) < 3:
            return _fail(
                "INVALID_PATH",
                f"Path point {index} must be [x, y, z].",
            )
        path.append(_vec3(raw_point))
    for index in range(len(path) - 1):
        if (path[index + 1] - path[index]).length <= 1e-9:
            return _fail(
                "INVALID_PATH",
                f"Path points {index} and {index + 1} coincide.",
                "Remove duplicate consecutive path points.",
            )

    raw_radii = params.get("radii")
    radii: list[float] = []
    if raw_radii is None:
        constant_radius = _safe_float(params.get("radius"), 0.05)
        if constant_radius <= 0.0:
            return _fail("INVALID_RADII", "'radius' must be greater than 0.")
        radii = [constant_radius] * len(path)
    else:
        if not isinstance(raw_radii, (list, tuple)) or not raw_radii:
            return _fail(
                "INVALID_RADII",
                "'radii' must be a non-empty list of numbers (one per path point).",
            )
        for value in raw_radii:
            radius = _safe_float(value, -1.0)
            if radius < 0.0:
                return _fail(
                    "INVALID_RADII",
                    "All values in 'radii' must be >= 0.",
                    "Use 0 at the tip for a pointed, tapered end.",
                )
            radii.append(radius)
        if len(radii) < len(path):
            radii.extend([radii[-1]] * (len(path) - len(radii)))
        elif len(radii) > len(path):
            radii = radii[: len(path)]

    profile = str(params.get("profile") or "circle").strip().lower()
    if profile not in {"circle", "ellipse", "ribbon"}:
        return _fail(
            "INVALID_PROFILE",
            f"Unsupported sweep profile '{profile}'.",
            "Use 'circle', 'ellipse' or 'ribbon'.",
        )
    aspect = _safe_float(params.get("aspect"), 1.0)
    if aspect <= 0.0:
        return _fail("INVALID_ASPECT", "'aspect' must be greater than 0.")
    segments = _safe_int(params.get("segments"), 12, 3, 128)
    cap_ends = bool(params.get("cap_ends", True))
    smooth = bool(params.get("smooth", True))
    subsurf_levels = _safe_int(params.get("subsurf_levels"), 0, 0, 4)
    collection = _collection_from_params(params)
    base_name = str(params.get("name") or "OrganicSweep")
    object_name = _unique_object_name(base_name)
    material, color = _material_for(
        params,
        object_name,
        [0.60, 0.50, 0.42],
        default_roughness=0.5,
    )

    try:
        bm = bmesh.new()
        _add_sweep_to_bmesh(
            bm,
            path,
            radii,
            profile=profile,
            aspect=aspect,
            segments=segments,
            cap_ends=cap_ends,
        )
        obj = _mesh_from_bmesh(
            object_name,
            bm,
            collection,
            smooth=smooth,
            material=material,
        )
    except Exception as exc:
        return _fail("SWEEP_FAILED", f"Failed to build sweep mesh: {exc}")

    location = params.get("location")
    if location is not None:
        obj.location = _vec3(location)
    _subsurf_modifier(obj, subsurf_levels)
    obj["organic_tool"] = "sweep"
    _update_view_layer()

    return _ok(
        {
            "object_name": obj.name,
            "object": obj.name,
            "collection": collection.name,
            "vertex_count": len(obj.data.vertices),
            "face_count": len(obj.data.polygons),
            "path_point_count": len(path),
            "radii_count": len(radii),
            "profile": profile,
            "aspect": aspect,
            "segments": segments,
            "cap_ends": cap_ends,
            "smooth": smooth,
            "subsurf_levels": subsurf_levels,
            "modifiers": [modifier.name for modifier in obj.modifiers],
            "material": material.name,
            "color": color,
        }
    )


# ============================================================================
# Action: skin_body
# ============================================================================


def _evaluated_counts(obj: Any) -> tuple[int, int]:
    try:
        _update_view_layer()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        if mesh is None:
            result = (0, 0)
        else:
            result = (len(mesh.vertices), len(mesh.polygons))
        try:
            eval_obj.to_mesh_clear()
        except Exception:
            pass
        return result
    except Exception:
        try:
            return (len(obj.data.vertices), len(obj.data.polygons))
        except Exception:
            return (0, 0)


def _assign_skin_radii(
    mesh: Any, node_records: list[dict[str, Any]], root_indices: list[int]
) -> None:
    try:
        if not hasattr(mesh, "skin_vertices"):
            return
        layers = mesh.skin_vertices
        if len(layers) == 0:
            try:
                layers.new(name="Skin")
            except Exception:
                pass
        if len(layers) == 0:
            return
        data = layers[0].data
        for index, record in enumerate(node_records):
            if index >= len(data):
                break
            item = data[index]
            try:
                item.radius = (float(record["rx"]), float(record["ry"]))
            except Exception:
                try:
                    item.radius[0] = float(record["rx"])
                    item.radius[1] = float(record["ry"])
                except Exception:
                    pass
        for root_index in root_indices:
            if root_index < len(data):
                try:
                    data[root_index].use_root = True
                except Exception:
                    pass
    except Exception:
        pass


def _align_mesh_local_min_z(obj: Any, max_passes: int = 2) -> float | None:
    """Shift the base mesh in local Z so the evaluated surface rests on z=0."""
    last_min: float | None = None
    for _ in range(max_passes):
        min_z = _evaluated_mesh_min_z(obj, world=False)
        last_min = min_z
        if min_z is None or abs(min_z) <= 1e-7:
            break
        try:
            obj.data.transform(Matrix.Translation((0.0, 0.0, -min_z)))
            obj.data.update()
        except Exception:
            break
    return last_min


def handle_skin_body(params: dict[str, Any]) -> dict[str, Any]:
    """Build a continuous organic body from a node graph using Skin + Subdivision."""
    raw_nodes = params.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        return _fail(
            "INVALID_NODES",
            "'nodes' must be a non-empty list of {id, pos, radius, parent?} objects.",
            'Example: [{"id": "pelvis", "pos": [0, 0, 1.0], "radius": 0.14}, '
            '{"id": "chest", "pos": [0, 0, 1.4], "radius": 0.17, "parent": "pelvis"}]',
        )

    node_records: list[dict[str, Any]] = []
    id_to_index: dict[str, int] = {}
    for index, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            return _fail("INVALID_NODES", f"Node {index} must be an object.")
        node_id = str(raw.get("id", raw.get("name", index)))
        if node_id in id_to_index:
            return _fail(
                "INVALID_NODES",
                f"Duplicate node id '{node_id}'.",
                "Give every node a unique 'id'.",
            )
        raw_position = raw.get("pos", raw.get("position", raw.get("location")))
        if raw_position is None:
            if any(key in raw for key in ("x", "y", "z")):
                position = Vector(
                    (
                        _safe_float(raw.get("x"), 0.0),
                        _safe_float(raw.get("y"), 0.0),
                        _safe_float(raw.get("z"), 0.0),
                    )
                )
            else:
                return _fail(
                    "INVALID_NODES",
                    f"Node {index} ('{node_id}') is missing 'pos' [x, y, z].",
                )
        else:
            position = _vec3(raw_position)
        radius_raw = raw.get("radius", 0.05)
        if isinstance(radius_raw, (list, tuple)):
            rx = _safe_float(radius_raw[0], 0.05) if len(radius_raw) > 0 else 0.05
            ry = _safe_float(radius_raw[1], rx) if len(radius_raw) > 1 else rx
        else:
            rx = _safe_float(radius_raw, 0.05)
            ry = rx
        rx = max(rx, 1e-4)
        ry = max(ry, 1e-4)
        parent_raw = raw.get("parent")
        if parent_raw is None or str(parent_raw).strip() == "":
            parent_id = None
        else:
            parent_id = str(parent_raw)
        id_to_index[node_id] = len(node_records)
        node_records.append(
            {
                "id": node_id,
                "pos": position,
                "rx": rx,
                "ry": ry,
                "parent_id": parent_id,
            }
        )

    source_node_count = len(node_records)
    mirror_x = bool(params.get("mirror_x", True))
    if mirror_x:
        tolerance = 1e-5

        def find_index_at(target: Vector) -> int | None:
            for candidate_index, candidate in enumerate(node_records):
                if (candidate["pos"] - target).length <= tolerance:
                    return candidate_index
            return None

        created_mirrors: dict[int, int] = {}
        for original_index in range(source_node_count):
            record = node_records[original_index]
            position = record["pos"]
            if abs(position.x) <= tolerance:
                continue
            mirror_position = Vector((-position.x, position.y, position.z))
            if find_index_at(mirror_position) is not None:
                continue
            mirror_id = f"{record['id']}_mirror"
            suffix = 2
            while any(existing["id"] == mirror_id for existing in node_records):
                mirror_id = f"{record['id']}_mirror{suffix}"
                suffix += 1
            node_records.append(
                {
                    "id": mirror_id,
                    "pos": mirror_position,
                    "rx": record["rx"],
                    "ry": record["ry"],
                    "parent_id": None,
                }
            )
            id_to_index[mirror_id] = len(node_records) - 1
            created_mirrors[original_index] = len(node_records) - 1

        for original_index, mirror_index in created_mirrors.items():
            parent_id = node_records[original_index]["parent_id"]
            if parent_id is None:
                continue
            parent_index = id_to_index.get(str(parent_id))
            if parent_index is None:
                continue
            parent_position = node_records[parent_index]["pos"]
            if abs(parent_position.x) <= tolerance:
                mirrored_parent_index: int | None = parent_index
            else:
                mirrored_parent_index = find_index_at(
                    Vector((-parent_position.x, parent_position.y, parent_position.z))
                )
            if mirrored_parent_index is not None and mirrored_parent_index != mirror_index:
                node_records[mirror_index]["parent_id"] = node_records[mirrored_parent_index]["id"]

    id_to_index = {record["id"]: index for index, record in enumerate(node_records)}
    edges: list[tuple[int, int]] = []
    edge_set: set[tuple[int, int]] = set()
    root_indices: list[int] = []
    for index, record in enumerate(node_records):
        parent_id = record.get("parent_id")
        if parent_id is None or parent_id == record["id"]:
            root_indices.append(index)
            continue
        parent_index = id_to_index.get(str(parent_id))
        if parent_index is None:
            try:
                possible_index = int(str(parent_id))
            except (TypeError, ValueError):
                possible_index = -1
            if 0 <= possible_index < len(node_records):
                parent_index = possible_index
        if parent_index is None or parent_index == index:
            root_indices.append(index)
            continue
        edge = (parent_index, index) if parent_index < index else (index, parent_index)
        if edge not in edge_set:
            edge_set.add(edge)
            edges.append(edge)
    if not root_indices:
        root_indices = [0]

    collection = _collection_from_params(params)
    base_name = str(params.get("name") or "OrganicBody")
    object_name = _unique_object_name(base_name)
    material, color = _material_for(
        params,
        object_name,
        [0.78, 0.62, 0.52],
        default_roughness=0.55,
    )

    try:
        mesh = bpy.data.meshes.new(object_name)
        vertices = [(record["pos"].x, record["pos"].y, record["pos"].z) for record in node_records]
        mesh.from_pydata(vertices, edges, [])
        mesh.update()
        obj = bpy.data.objects.new(object_name, mesh)
        collection.objects.link(obj)
        mesh.materials.append(material)

        skin_modifier = obj.modifiers.new(name="Skin", type="SKIN")
        try:
            skin_modifier.use_smooth_shade = True
        except Exception:
            pass
        try:
            branch_smoothing = _safe_float(params.get("branch_smoothing"), 0.0)
            skin_modifier.branch_smoothing = max(0.0, min(1.0, branch_smoothing))
        except Exception:
            pass
        mesh.update()
        _assign_skin_radii(mesh, node_records, root_indices)

        subdivision_levels = _safe_int(
            params.get("subdivision_levels", params.get("subsurf_levels", 2)),
            2,
            0,
            4,
        )
        _subsurf_modifier(obj, subdivision_levels)
    except Exception as exc:
        return _fail("SKIN_BODY_FAILED", f"Failed to build skin body: {exc}")

    _align_mesh_local_min_z(obj, max_passes=2)
    apply_modifiers = bool(params.get("apply_modifiers", False))
    if apply_modifiers:
        _apply_all_modifiers(obj)
        if not obj.data.materials:
            obj.data.materials.append(material)
        _set_mesh_smooth(obj.data, True)
        _align_mesh_local_min_z(obj, max_passes=1)

    location = params.get("location")
    if location is not None:
        location_vector = _vec3(location)
        obj.location = (location_vector.x, location_vector.y, 0.0)
    obj["organic_tool"] = "skin_body"
    _update_view_layer()

    vertex_count, face_count = _evaluated_counts(obj)
    min_z_world = _evaluated_mesh_min_z(obj, world=True)
    return _ok(
        {
            "object_name": obj.name,
            "object": obj.name,
            "collection": collection.name,
            "source_node_count": source_node_count,
            "node_count": len(node_records),
            "mirrored_node_count": len(node_records) - source_node_count,
            "edge_count": len(edges),
            "vertex_count": vertex_count,
            "face_count": face_count,
            "modifiers": [modifier.name for modifier in obj.modifiers],
            "subdivision_levels": subdivision_levels,
            "apply_modifiers": apply_modifiers,
            "aligned_to_ground": True,
            "min_z": round(float(min_z_world), 6) if min_z_world is not None else None,
            "material": material.name,
            "color": color,
        }
    )


# ============================================================================
# Action: hair_clumps
# ============================================================================


_HAIR_STYLE_CONFIG: dict[str, dict[str, Any]] = {
    "short": {
        "cap_front": math.radians(52.0),
        "cap_side": math.radians(86.0),
        "cap_back": math.radians(108.0),
        "base_radius": (0.050, 0.078),
        "weights": {"bangs": 0.34, "sides": 0.26, "top": 0.22, "back": 0.18},
        "region_length": {
            "bangs": (0.42, 0.72),
            "sides": (0.55, 0.90),
            "top": (0.60, 0.95),
            "back": (0.80, 1.15),
        },
        "out_start": 0.95,
        "out_end": 0.35,
        "down_start": 0.30,
        "down_end": 0.88,
        "curl": 0.35,
        "curl_freq": 1.8,
        "curl_inward": 0.0,
    },
    "spiky_stylized": {
        "cap_front": math.radians(48.0),
        "cap_side": math.radians(84.0),
        "cap_back": math.radians(104.0),
        "base_radius": (0.078, 0.118),
        "weights": {"bangs": 0.16, "sides": 0.18, "top": 0.44, "back": 0.22},
        "region_length": {
            "bangs": (0.45, 0.75),
            "sides": (0.65, 1.00),
            "top": (1.05, 1.50),
            "back": (0.90, 1.35),
        },
        "out_start": 1.25,
        "out_end": 0.85,
        "down_start": 0.08,
        "down_end": 0.50,
        "curl": 0.25,
        "curl_freq": 1.4,
        "curl_inward": -0.10,
    },
    "bob": {
        "cap_front": math.radians(60.0),
        "cap_side": math.radians(94.0),
        "cap_back": math.radians(122.0),
        "base_radius": (0.11, 0.16),
        "weights": {"bangs": 0.28, "sides": 0.30, "top": 0.14, "back": 0.28},
        "region_length": {
            "bangs": (0.65, 1.05),
            "sides": (1.45, 1.90),
            "top": (1.10, 1.55),
            "back": (1.65, 2.15),
        },
        "out_start": 0.65,
        "out_end": 0.10,
        "down_start": 0.38,
        "down_end": 0.95,
        "curl": 0.25,
        "curl_freq": 1.5,
        "curl_inward": 0.32,
    },
    "long": {
        "cap_front": math.radians(60.0),
        "cap_side": math.radians(98.0),
        "cap_back": math.radians(126.0),
        "base_radius": (0.10, 0.15),
        "weights": {"bangs": 0.24, "sides": 0.24, "top": 0.12, "back": 0.40},
        "region_length": {
            "bangs": (0.65, 1.05),
            "sides": (1.90, 2.75),
            "top": (1.90, 2.85),
            "back": (2.90, 4.10),
        },
        "out_start": 0.58,
        "out_end": 0.08,
        "down_start": 0.35,
        "down_end": 0.98,
        "curl": 0.22,
        "curl_freq": 1.4,
        "curl_inward": 0.10,
    },
    "ponytail": {
        "cap_front": math.radians(62.0),
        "cap_side": math.radians(96.0),
        "cap_back": math.radians(124.0),
        "base_radius": (0.11, 0.16),
        "weights": {"bangs": 0.35, "sides": 0.25, "top": 0.15, "back": 0.25},
        "region_length": {
            "bangs": (0.65, 1.05),
            "sides": (1.25, 1.80),
            "top": (0.80, 1.20),
            "back": (1.20, 1.65),
        },
        "out_start": 0.50,
        "out_end": 0.08,
        "down_start": 0.40,
        "down_end": 0.96,
        "curl": 0.20,
        "curl_freq": 1.3,
        "curl_inward": 0.18,
    },
}


def _build_scalp_cap_bmesh(
    center: Vector,
    radii: Vector,
    config: dict[str, Any],
    *,
    cap_factor: float = 1.08,
    phi_segments: int = 36,
    theta_rings: int = 12,
) -> Any:
    bm = bmesh.new()
    rx = radii.x * cap_factor
    ry = radii.y * cap_factor
    rz = radii.z * cap_factor
    front_limit = float(config["cap_front"])
    side_limit = float(config["cap_side"])
    back_limit = float(config["cap_back"])

    top_vertex = bm.verts.new((center.x, center.y, center.z + rz))
    rings: list[list[Any]] = []
    for ring_index in range(1, theta_rings + 1):
        ring: list[Any] = []
        for segment_index in range(phi_segments):
            phi = math.tau * segment_index / phi_segments
            sin_phi = math.sin(phi)
            if sin_phi < 0.0:
                weight = abs(sin_phi) ** 1.5
                theta_limit = side_limit + (front_limit - side_limit) * weight
            else:
                weight = sin_phi**1.5
                theta_limit = side_limit + (back_limit - side_limit) * weight
            theta = theta_limit * (ring_index / theta_rings)
            sin_theta = math.sin(theta)
            local_x = sin_theta * math.cos(phi)
            local_y = sin_theta * math.sin(phi)
            local_z = math.cos(theta)
            ring.append(
                bm.verts.new(
                    (
                        center.x + local_x * rx,
                        center.y + local_y * ry,
                        center.z + local_z * rz,
                    )
                )
            )
        rings.append(ring)

    first_ring = rings[0]
    for segment_index in range(phi_segments):
        next_index = (segment_index + 1) % phi_segments
        _safe_face(bm, (top_vertex, first_ring[segment_index], first_ring[next_index]))
    for ring_index in range(len(rings) - 1):
        inner_ring = rings[ring_index]
        outer_ring = rings[ring_index + 1]
        for segment_index in range(phi_segments):
            next_index = (segment_index + 1) % phi_segments
            _safe_face(
                bm,
                (
                    inner_ring[segment_index],
                    outer_ring[segment_index],
                    outer_ring[next_index],
                    inner_ring[next_index],
                ),
            )
    return bm


def _sample_hair_strand(
    center: Vector,
    radii: Vector,
    r_average: float,
    region: str,
    layer: int,
    style: str,
    config: dict[str, Any],
    rng: random.Random,
) -> tuple[list[Vector], list[float], float]:
    if region == "bangs":
        phi = -math.pi / 2.0 + rng.uniform(-1.0, 1.0)
        theta = rng.uniform(0.70, 1.22)
    elif region == "sides":
        side = rng.choice((-1.0, 1.0))
        phi = (0.0 if side > 0.0 else math.pi) + rng.uniform(-0.62, 0.62)
        theta = rng.uniform(0.70, 1.42)
    elif region == "back":
        phi = math.pi / 2.0 + rng.uniform(-1.05, 1.05)
        theta = rng.uniform(0.55, 1.55)
    else:
        if style in {"bob", "long"}:
            phi = math.pi / 2.0 + rng.uniform(-1.35, 1.35)
            theta = rng.uniform(0.12, 0.55)
        else:
            phi = rng.uniform(0.0, math.tau)
            theta = rng.uniform(0.12, 0.66)

    sin_theta = math.sin(theta)
    cos_theta = math.cos(theta)
    local_direction = Vector(
        (
            sin_theta * math.cos(phi),
            sin_theta * math.sin(phi),
            cos_theta,
        )
    )
    ellipsoid_point = Vector(
        (
            local_direction.x * radii.x,
            local_direction.y * radii.y,
            local_direction.z * radii.z,
        )
    )
    root_factor = 1.018 + 0.018 * layer
    root = center + ellipsoid_point * root_factor

    gradient = Vector(
        (
            local_direction.x / max(radii.x, 1e-6),
            local_direction.y / max(radii.y, 1e-6),
            local_direction.z / max(radii.z, 1e-6),
        )
    )
    normal = gradient.normalized() if gradient.length > 1e-9 else Vector((0.0, 0.0, 1.0))
    normal_vector = normal
    if style == "spiky_stylized" and region == "top":
        normal = (normal + Vector((0.0, 0.0, 0.25))).normalized()

    down_world = Vector((0.0, 0.0, -1.0))
    tangent_horizontal = normal_vector.cross(Vector((0.0, 0.0, 1.0)))
    if tangent_horizontal.length < 1e-6:
        tangent_horizontal = Vector((1.0, 0.0, 0.0))
    else:
        tangent_horizontal.normalize()
    secondary_tangent = normal_vector.cross(tangent_horizontal)
    if secondary_tangent.length > 1e-6:
        secondary_tangent.normalize()
    else:
        secondary_tangent = Vector((0.0, 1.0, 0.0))

    length_range = config["region_length"][region]
    layer_length = (0.90, 1.0, 1.04)[layer]
    length = r_average * rng.uniform(length_range[0], length_range[1]) * layer_length

    layer_radius = (0.90, 1.0, 1.08)[layer]
    region_radius = {"bangs": 0.88, "sides": 0.95, "top": 1.08, "back": 1.0}[region]
    base_radius = (
        r_average
        * rng.uniform(config["base_radius"][0], config["base_radius"][1])
        * layer_radius
        * region_radius
    )
    aspect = rng.uniform(0.62, 0.95)

    layer_lift = 0.78 + 0.14 * layer
    out_start = float(config["out_start"]) * layer_lift
    out_end = float(config["out_end"]) * (0.85 + 0.10 * layer)
    down_start = float(config["down_start"])
    down_end = float(config["down_end"])
    if region == "bangs":
        out_start *= 0.60
        out_end *= 0.45
        down_start = max(down_start, 0.25)
    elif region == "top" and style in {"short", "spiky_stylized"}:
        out_start *= 1.04
    if style in {"bob", "long"} and region in {"sides", "back", "top"}:
        down_start = min(down_start, 0.38)

    curl_strength = float(config["curl"]) * rng.uniform(0.55, 1.15)
    swirl = rng.choice((-1.0, 1.0))
    phase = rng.uniform(0.0, math.tau)
    bend = rng.uniform(-1.0, 1.0)

    point_count = 8
    segment_length = length / (point_count - 1)
    path: list[Vector] = [root.copy()]
    position = root.copy()
    direction = Vector((0.0, 0.0, -1.0))
    for step in range(1, point_count):
        t = step / (point_count - 1)
        desired = normal * (out_start * (1.0 - t) + out_end * t) + down_world * (
            down_start * (1.0 - t) + down_end * t
        )
        curl_wave = math.sin(t * math.pi * float(config["curl_freq"]) + phase)
        desired += tangent_horizontal * (swirl * curl_strength * (0.25 + 0.75 * t) * curl_wave)
        desired += secondary_tangent * (
            bend * curl_strength * 0.25 * math.sin(t * math.pi * 1.3 + phase)
        )
        curl_inward = float(config["curl_inward"])
        if abs(curl_inward) > 1e-6:
            inward = Vector((-local_direction.x, -local_direction.y, 0.0))
            if inward.length > 1e-6:
                inward.normalize()
                desired += inward * (curl_inward * (t**2))
        if desired.length < 1e-6:
            desired = down_world.copy()
        desired.normalize()
        if step == 1:
            direction = desired.copy()
        else:
            direction = (direction * 0.45 + desired * 0.55).normalized()
        position = position + direction * segment_length
        if t > 0.08:
            relative = position - center
            ellipsoid_distance = math.sqrt(
                (relative.x / max(radii.x, 1e-6)) ** 2
                + (relative.y / max(radii.y, 1e-6)) ** 2
                + (relative.z / max(radii.z, 1e-6)) ** 2
            )
            min_factor = 1.008 + 0.012 * layer
            if 1e-9 < ellipsoid_distance < min_factor:
                radial = Vector(
                    (
                        relative.x / max(radii.x * radii.x, 1e-9),
                        relative.y / max(radii.y * radii.y, 1e-9),
                        relative.z / max(radii.z * radii.z, 1e-9),
                    )
                )
                if radial.length > 1e-9:
                    radial.normalize()
                    push_distance = (min_factor - ellipsoid_distance) * r_average
                    position = position + radial * push_distance
        path.append(position.copy())

    strand_radii: list[float] = []
    for index in range(point_count):
        t = index / (point_count - 1)
        if index == point_count - 1:
            strand_radii.append(0.0)
            continue
        taper = max(0.04, (1.0 - t) ** 1.15)
        strand_radii.append(max(base_radius * taper, 0.0002))
    return path, strand_radii, aspect


def handle_hair_clumps(params: dict[str, Any]) -> dict[str, Any]:
    """Build a scalp cap plus layered curved, tapered hair clumps around a head."""
    style = str(params.get("style") or "short").strip().lower()
    if style not in _HAIR_STYLE_CONFIG:
        return _fail(
            "INVALID_STYLE",
            f"Unsupported hair style '{style}'.",
            "Use 'short', 'spiky_stylized', 'bob', 'long' or 'ponytail'.",
        )
    config = _HAIR_STYLE_CONFIG[style]

    raw_radius = params.get("head_radius", 0.11)
    if isinstance(raw_radius, (list, tuple)):
        if len(raw_radius) >= 3:
            try:
                radii = Vector((float(raw_radius[0]), float(raw_radius[1]), float(raw_radius[2])))
            except (TypeError, ValueError):
                return _fail("INVALID_HEAD_RADIUS", "'head_radius' list must contain numbers.")
        elif len(raw_radius) == 2:
            try:
                rx = float(raw_radius[0])
                ry = float(raw_radius[1])
                radii = Vector((rx, ry, (rx + ry) * 0.5))
            except (TypeError, ValueError):
                return _fail("INVALID_HEAD_RADIUS", "'head_radius' list must contain numbers.")
        elif len(raw_radius) == 1:
            scalar = _safe_float(raw_radius[0], 0.11)
            radii = Vector((scalar, scalar, scalar))
        else:
            return _fail("INVALID_HEAD_RADIUS", "'head_radius' cannot be empty.")
    else:
        scalar = _safe_float(raw_radius, 0.11)
        radii = Vector((scalar, scalar, scalar))
    if radii.x <= 0.0 or radii.y <= 0.0 or radii.z <= 0.0:
        return _fail("INVALID_HEAD_RADIUS", "'head_radius' must be greater than 0.")

    center = _vec3(params.get("head_center"), (0.0, 0.0, 1.6))
    r_average = (radii.x + radii.y + radii.z) / 3.0
    strand_count = _safe_int(params.get("strand_count"), 60, 0, 600)
    strand_segments = _safe_int(params.get("strand_segments"), 6, 4, 12)
    seed = _safe_int(params.get("seed"), 0)
    rng = random.Random(seed)
    scalp_thickness = max(0.0, _safe_float(params.get("scalp_thickness"), 0.0015))

    collection = _collection_from_params(params)
    base_name = str(params.get("name") or "Hair")
    scalp_name = _unique_object_name(f"{base_name}_ScalpCap")
    strands_name = _unique_object_name(f"{base_name}_Strands")
    material, color = _material_for(
        params,
        base_name,
        [0.055, 0.040, 0.032],
        default_roughness=0.45,
    )

    try:
        cap_bm = _build_scalp_cap_bmesh(center, radii, config)
        scalp_obj = _mesh_from_bmesh(
            scalp_name,
            cap_bm,
            collection,
            smooth=True,
            material=material,
        )
        if scalp_thickness > 0.0:
            solidify = scalp_obj.modifiers.new(name="Solidify", type="SOLIDIFY")
            solidify.thickness = scalp_thickness
            try:
                solidify.offset = 1.0
            except Exception:
                pass
    except Exception as exc:
        return _fail("HAIR_CAP_FAILED", f"Failed to build scalp cap: {exc}")

    regions = ("bangs", "sides", "top", "back")
    region_list: list[str] = []
    if strand_count > 0:
        weights = config["weights"]
        raw_counts = {region: strand_count * float(weights[region]) for region in regions}
        counts = {region: int(raw_counts[region]) for region in regions}
        remainder = strand_count - sum(counts.values())
        order = sorted(regions, key=lambda item: raw_counts[item] - counts[item], reverse=True)
        for index in range(remainder):
            counts[order[index % len(order)]] += 1
        if strand_count >= len(regions):
            for region in regions:
                if counts[region] == 0:
                    donor = max(regions, key=lambda item: counts[item])
                    if counts[donor] > 1:
                        counts[donor] -= 1
                        counts[region] = 1
        for region in regions:
            region_list.extend([region] * counts[region])
        rng.shuffle(region_list)

    strands_obj = None
    actual_strand_count = 0
    strand_vertex_count = 0
    if strand_count > 0:
        try:
            strands_bm = bmesh.new()
            for index, region in enumerate(region_list):
                layer = index % 3
                path, strand_radii, aspect = _sample_hair_strand(
                    center,
                    radii,
                    r_average,
                    region,
                    layer,
                    style,
                    config,
                    rng,
                )
                _add_sweep_to_bmesh(
                    strands_bm,
                    path,
                    strand_radii,
                    profile="circle",
                    aspect=aspect,
                    segments=strand_segments,
                    cap_ends=True,
                )
                actual_strand_count += 1
            if style == "ponytail":
                # Add high tied ponytail bundle + cascading curved tail locks at back-top of crown
                tie_pos = Vector((center.x, center.y + radii.y * 0.72, center.z + radii.z * 0.88))
                tie_mat = Matrix.Translation(tie_pos) @ Matrix.Rotation(math.radians(-35.0), 4, "X")
                tie_bm = bmesh.new()
                bmesh.ops.create_cone(
                    tie_bm,
                    cap_ends=True,
                    cap_tris=False,
                    segments=16,
                    radius1=r_average * 0.28,
                    radius2=r_average * 0.24,
                    depth=r_average * 0.16,
                    matrix=tie_mat,
                )
                for f in tie_bm.faces:
                    f.smooth = True
                tie_mesh = bpy.data.meshes.new(_unique_object_name(f"{base_name}_HairTie"))
                tie_bm.to_mesh(tie_mesh)
                tie_bm.free()
                tie_mat_shader = _make_material(
                    f"{base_name}_HairTieMat", [0.62, 0.12, 0.12], roughness=0.45
                )
                tie_mesh.materials.append(tie_mat_shader)
                tie_obj = bpy.data.objects.new(tie_mesh.name, tie_mesh)
                collection.objects.link(tie_obj)
                tail_count = max(14, strand_count // 2)
                for ti in range(tail_count):
                    ang = math.tau * ti / tail_count
                    spread = 0.04 + 0.14 * (ti % 3) / 2.0
                    tail_len = r_average * rng.uniform(5.2, 7.6)
                    tail_pts: list[Vector] = []
                    tail_rads: list[float] = []
                    steps = 10
                    for k in range(steps):
                        t = k / (steps - 1)
                        arch_z = math.sin(
                            min(1.0, t * 2.2) * math.pi * 0.5
                        ) * r_average * 1.15 - tail_len * (t**1.35)
                        arch_y = (
                            r_average * (0.35 + 2.4 * (t**0.75))
                            + spread * r_average * math.sin(ang) * t * 4.0
                        )
                        arch_x = (
                            spread * r_average * math.cos(ang) * (0.3 + 4.8 * t)
                            + math.sin(t * math.pi * 1.6 + ang) * r_average * 0.22
                        )
                        tail_pts.append(
                            Vector((tie_pos.x + arch_x, tie_pos.y + arch_y, tie_pos.z + arch_z))
                        )
                        tail_rads.append(
                            0.0
                            if k == steps - 1
                            else max(0.002, r_average * 0.18 * ((1.0 - t) ** 0.75))
                        )
                    _add_sweep_to_bmesh(
                        strands_bm,
                        tail_pts,
                        tail_rads,
                        profile="ellipse",
                        aspect=0.72,
                        segments=strand_segments,
                        cap_ends=True,
                    )
                    actual_strand_count += 1
            strands_obj = _mesh_from_bmesh(
                strands_name,
                strands_bm,
                collection,
                smooth=True,
                material=material,
            )
            strand_vertex_count = len(strands_obj.data.vertices)
        except Exception as exc:
            if strands_obj is not None:
                try:
                    mesh_data = strands_obj.data
                    bpy.data.objects.remove(strands_obj, do_unlink=True)
                    if mesh_data is not None and mesh_data.users == 0:
                        bpy.data.meshes.remove(mesh_data)
                except Exception:
                    pass
            return _fail("HAIR_STRANDS_FAILED", f"Failed to build hair strands: {exc}")

    location = params.get("location")
    if location is not None:
        location_vector = _vec3(location)
        scalp_obj.location = location_vector
        if strands_obj is not None:
            strands_obj.location = location_vector
    scalp_obj["organic_tool"] = "hair_clumps"
    scalp_obj["hair_style"] = style
    if strands_obj is not None:
        strands_obj["organic_tool"] = "hair_clumps"
        strands_obj["hair_style"] = style
    _update_view_layer()

    cap_vertex_count, cap_face_count = _evaluated_counts(scalp_obj)
    data: dict[str, Any] = {
        "object_name": strands_obj.name if strands_obj is not None else scalp_obj.name,
        "scalp_object": scalp_obj.name,
        "strands_object": strands_obj.name if strands_obj is not None else None,
        "scalp_object_name": scalp_obj.name,
        "strands_object_name": strands_obj.name if strands_obj is not None else None,
        "object_names": [
            name
            for name in (scalp_obj.name, strands_obj.name if strands_obj is not None else None)
            if name
        ],
        "collection": collection.name,
        "style": style,
        "strand_count": actual_strand_count,
        "layer_count": 3,
        "strand_segments": strand_segments,
        "scalp_vertex_count": cap_vertex_count,
        "scalp_face_count": cap_face_count,
        "strand_vertex_count": strand_vertex_count,
        "material": material.name,
        "color": color,
        "head_center": [center.x, center.y, center.z],
        "head_radius": [radii.x, radii.y, radii.z],
        "scalp_thickness": scalp_thickness,
        "seed": seed,
    }
    return _ok(data)


# ============================================================================
# Action: fitted_garment
# ============================================================================


def handle_fitted_garment(params: dict[str, Any]) -> dict[str, Any]:
    """Extract a fitted garment shell from a body mesh with clearance and thickness."""
    body_name = str(params.get("body_object") or params.get("body") or "").strip()
    if not body_name:
        return _fail(
            "MISSING_BODY_OBJECT",
            "'body_object' is required.",
            "Pass the name of a dense body or clothing base mesh.",
        )
    body = bpy.data.objects.get(body_name)
    if body is None or body.type != "MESH" or body.data is None:
        return _fail(
            "OBJECT_NOT_FOUND",
            f"Body mesh object not found: {body_name}",
            "Call blender_object_list to find valid mesh names.",
        )
    base_mesh = body.data
    if len(base_mesh.vertices) == 0:
        return _fail("EMPTY_BODY_MESH", f"Body object '{body_name}' has no geometry.")
    temporary_mesh = None
    mesh = base_mesh

    def cleanup_temp() -> None:
        if temporary_mesh is not None:
            try:
                if temporary_mesh.users == 0:
                    bpy.data.meshes.remove(temporary_mesh)
            except Exception:
                pass

    if len(base_mesh.polygons) == 0:
        # Body objects such as an unapplied organic skin_body store only verts/edges.
        # Evaluate modifiers into a temporary mesh so the garment can still fit them.
        if not body.modifiers:
            return _fail("EMPTY_BODY_MESH", f"Body object '{body_name}' has no faces.")
        try:
            _update_view_layer()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            eval_obj = body.evaluated_get(depsgraph)
            temporary_mesh = bpy.data.meshes.new_from_object(eval_obj, depsgraph=depsgraph)
        except Exception as exc:
            return _fail(
                "BODY_EVALUATION_FAILED",
                f"Failed to evaluate body modifiers for '{body_name}': {exc}",
                "Apply the body modifiers before fitting, or pass a mesh with polygons.",
            )
        if (
            temporary_mesh is None
            or len(temporary_mesh.vertices) == 0
            or len(temporary_mesh.polygons) == 0
        ):
            cleanup_temp()
            return _fail(
                "EMPTY_BODY_MESH",
                f"Evaluated body '{body_name}' produced no faces.",
            )
        mesh = temporary_mesh

    z_min_ratio = _safe_float(params.get("z_min_ratio"), 0.0)
    z_max_ratio = _safe_float(params.get("z_max_ratio"), 1.0)
    z_min_ratio = max(0.0, min(1.0, z_min_ratio))
    z_max_ratio = max(0.0, min(1.0, z_max_ratio))
    if z_min_ratio > z_max_ratio:
        z_min_ratio, z_max_ratio = z_max_ratio, z_min_ratio
    weight_threshold = _safe_float(params.get("weight_threshold"), 0.5)
    clearance = max(0.0, _safe_float(params.get("clearance"), 0.005))
    thickness = max(0.0, _safe_float(params.get("thickness"), 0.0025))
    subsurf_levels = _safe_int(
        params.get("subsurf_levels", params.get("subdivision_levels", 1)),
        1,
        0,
        4,
    )
    copy_weights = bool(params.get("copy_weights", True))
    outward = bool(params.get("outward", True))
    group_name = str(params.get("vertex_group") or params.get("vertex_group_name") or "").strip()

    weights_by_vertex: dict[int, float] = {}
    if group_name:
        group = body.vertex_groups.get(group_name)
        if group is None:
            cleanup_temp()
            return _fail(
                "VERTEX_GROUP_NOT_FOUND",
                f"Vertex group '{group_name}' was not found on '{body_name}'.",
                "Use an existing vertex group name or omit 'vertex_group' to select by Z ratio.",
            )
        group_index = group.index
        for vertex in mesh.vertices:
            weight = 0.0
            for element in vertex.groups:
                if element.group == group_index:
                    weight = float(element.weight)
                    break
            weights_by_vertex[vertex.index] = weight

    world_z: list[float] = []
    matrix_world = body.matrix_world.copy()
    for vertex in mesh.vertices:
        world_z.append((matrix_world @ vertex.co).z)
    z_min = min(world_z)
    z_max = max(world_z)
    z_span = z_max - z_min

    try:
        mesh.update()
    except Exception:
        pass
    normals: list[Vector] = [Vector((0.0, 0.0, 0.0)) for _ in mesh.vertices]
    for polygon in mesh.polygons:
        try:
            polygon_normal = polygon.normal.copy()
        except Exception:
            polygon_normal = Vector((0.0, 0.0, 0.0))
        if polygon_normal.length <= 1e-12:
            vertices = list(polygon.vertices)
            if len(vertices) >= 3:
                p0 = mesh.vertices[vertices[0]].co
                p1 = mesh.vertices[vertices[1]].co
                p2 = mesh.vertices[vertices[2]].co
                polygon_normal = (p1 - p0).cross(p2 - p0)
        if polygon_normal.length <= 1e-12:
            continue
        for vertex_index in polygon.vertices:
            normals[vertex_index] += polygon_normal
    for normal in normals:
        if normal.length > 1e-9:
            normal.normalize()

    selected_polygons: list[int] = []
    selection_mode = "vertex_group" if group_name else "z_ratio"
    for polygon in mesh.polygons:
        vertices = list(polygon.vertices)
        if not vertices:
            continue
        if group_name:
            average_weight = sum(weights_by_vertex.get(vi, 0.0) for vi in vertices) / len(vertices)
            if average_weight + 1e-9 < weight_threshold:
                continue
        else:
            center_z = sum(world_z[vi] for vi in vertices) / len(vertices)
            ratio = 0.5 if z_span <= 1e-9 else (center_z - z_min) / z_span
            if ratio < z_min_ratio - 1e-6 or ratio > z_max_ratio + 1e-6:
                continue
        selected_polygons.append(polygon.index)

    if not selected_polygons:
        cleanup_temp()
        return _fail(
            "NO_FACES_SELECTED",
            "No body faces matched the garment selection region.",
            "Adjust 'z_min_ratio'/'z_max_ratio', or use a vertex group with 'weight_threshold'.",
        )

    new_vertices: list[tuple[float, float, float]] = []
    new_faces: list[tuple[int, ...]] = []
    index_map: dict[int, int] = {}
    used_indices: list[int] = []
    offset_sign = 1.0 if outward else -1.0
    for polygon_index in selected_polygons:
        polygon = mesh.polygons[polygon_index]
        face: list[int] = []
        for old_index in polygon.vertices:
            if old_index in index_map:
                new_index = index_map[old_index]
            else:
                old_vertex = mesh.vertices[old_index]
                normal = normals[old_index]
                if normal.length <= 1e-9:
                    normal = Vector((0.0, 0.0, 1.0))
                offset_vector = normal * (clearance * offset_sign)
                coordinate = old_vertex.co + offset_vector
                new_index = len(new_vertices)
                index_map[old_index] = new_index
                new_vertices.append((float(coordinate.x), float(coordinate.y), float(coordinate.z)))
                used_indices.append(old_index)
            face.append(new_index)
        if len(set(face)) >= 3:
            new_faces.append(tuple(face))

    if not new_faces:
        cleanup_temp()
        return _fail(
            "NO_FACES_SELECTED",
            "Selected body faces collapsed into degenerate geometry.",
            "Check that the body mesh is valid, or lower 'clearance'.",
        )

    collection = _collection_from_params(params)
    base_name = str(params.get("name") or f"{body.name}_Garment")
    object_name = _unique_object_name(base_name)
    material, color = _material_for(
        params,
        object_name,
        [0.66, 0.67, 0.72],
        default_roughness=0.72,
    )

    try:
        garment_mesh = bpy.data.meshes.new(object_name)
        garment_mesh.from_pydata(new_vertices, [], new_faces)
        garment_mesh.validate()
        garment_mesh.update()
        _set_mesh_smooth(garment_mesh, True)
        garment = bpy.data.objects.new(object_name, garment_mesh)
        collection.objects.link(garment)
        garment.matrix_world = matrix_world
        garment_mesh.materials.append(material)
    except Exception as exc:
        cleanup_temp()
        return _fail("GARMENT_BUILD_FAILED", f"Failed to build garment mesh: {exc}")

    if thickness > 0.0:
        solidify = garment.modifiers.new(name="Solidify", type="SOLIDIFY")
        solidify.thickness = thickness
        for attribute, value in (
            ("offset", 1.0),
            ("use_even_offset", True),
            ("use_rim", True),
            ("use_quality_normals", True),
        ):
            if hasattr(solidify, attribute):
                try:
                    setattr(solidify, attribute, value)
                except Exception:
                    pass
    _subsurf_modifier(garment, subsurf_levels)

    copied_groups = 0
    if copy_weights:
        group_entries: dict[int, list[tuple[int, float]]] = {}
        for old_index in used_indices:
            new_index = index_map[old_index]
            vertex = mesh.vertices[old_index]
            for element in vertex.groups:
                weight = float(element.weight)
                if weight <= 0.0:
                    continue
                group_entries.setdefault(element.group, []).append((new_index, weight))
        for group_index, entries in group_entries.items():
            if group_index < 0 or group_index >= len(body.vertex_groups):
                continue
            source_group = body.vertex_groups[group_index]
            try:
                new_group = garment.vertex_groups.new(name=source_group.name)
            except Exception:
                continue
            copied_groups += 1
            for new_index, weight in entries:
                try:
                    new_group.add([new_index], weight, "REPLACE")
                except Exception:
                    pass

    copied_armatures = 0
    if copy_weights:
        for modifier in body.modifiers:
            if modifier.type != "ARMATURE":
                continue
            armature_object = getattr(modifier, "object", None)
            if armature_object is None:
                continue
            try:
                new_modifier = garment.modifiers.new(
                    name=modifier.name or "Armature",
                    type="ARMATURE",
                )
                new_modifier.object = armature_object
                if hasattr(new_modifier, "use_vertex_groups"):
                    new_modifier.use_vertex_groups = bool(
                        getattr(modifier, "use_vertex_groups", True)
                    )
                if hasattr(new_modifier, "use_bone_envelopes"):
                    new_modifier.use_bone_envelopes = bool(
                        getattr(modifier, "use_bone_envelopes", False)
                    )
                copied_armatures += 1
            except Exception:
                pass

    garment["organic_tool"] = "fitted_garment"
    garment["garment_body"] = body.name
    _update_view_layer()

    response = _ok(
        {
            "object_name": garment.name,
            "object": garment.name,
            "body_object": body.name,
            "collection": collection.name,
            "selection_mode": selection_mode,
            "vertex_group": group_name or None,
            "z_min_ratio": z_min_ratio,
            "z_max_ratio": z_max_ratio,
            "selected_face_count": len(selected_polygons),
            "vertex_count": len(garment_mesh.vertices),
            "face_count": len(garment_mesh.polygons),
            "clearance": clearance,
            "thickness": thickness,
            "subsurf_levels": subsurf_levels,
            "copy_weights": copy_weights,
            "copied_vertex_groups": copied_groups,
            "copied_armature_modifiers": copied_armatures,
            "modifiers": [modifier.name for modifier in garment.modifiers],
            "material": material.name,
            "color": color,
        }
    )
    cleanup_temp()
    return response


# ============================================================================
# Action: finish_pass
# ============================================================================


def _get_or_add_modifier(obj: Any, name: str, modifier_type: str) -> Any:
    existing = obj.modifiers.get(name)
    if existing is not None and existing.type == modifier_type:
        return existing
    return obj.modifiers.new(name=name, type=modifier_type)


def _configure_bevel_modifier(
    modifier: Any, width: float, segments: int, angle_degrees: float
) -> None:
    modifier.width = width
    modifier.segments = segments
    try:
        modifier.limit_method = "ANGLE"
    except Exception:
        pass
    try:
        modifier.angle_limit = math.radians(angle_degrees)
    except Exception:
        pass
    for attribute in ("use_clamp_overlap", "clamp_overlap"):
        if hasattr(modifier, attribute):
            try:
                setattr(modifier, attribute, True)
            except Exception:
                pass
    try:
        modifier.affect = "EDGES"
    except Exception:
        pass
    try:
        modifier.offset_type = "OFFSET"
    except Exception:
        pass


def _configure_weighted_normal_modifier(modifier: Any) -> None:
    for attribute, value in (
        ("keep_sharp", True),
        ("weight", 50),
        ("use_face_influence", False),
        ("thresh", 0.01),
    ):
        if hasattr(modifier, attribute):
            try:
                setattr(modifier, attribute, value)
            except Exception:
                pass
    if hasattr(modifier, "mode"):
        for candidate in ("FACE_AREA_WITH_ANGLE", "FACE_AREA", "CORNER_ANGLE"):
            try:
                modifier.mode = candidate
                break
            except Exception:
                continue


def handle_finish_pass(params: dict[str, Any]) -> dict[str, Any]:
    """Apply adaptive bevel, smooth shading, weighted normals and optional grounding."""
    target_names: list[str] = []
    raw_names = params.get("object_names")
    if isinstance(raw_names, str) and raw_names.strip():
        target_names = [raw_names.strip()]
    elif isinstance(raw_names, (list, tuple)):
        target_names = [str(item).strip() for item in raw_names if str(item).strip()]
    if not target_names:
        single = params.get("object_name", params.get("name", params.get("object")))
        if single is not None and str(single).strip():
            target_names = [str(single).strip()]
    if not target_names:
        raw_objects = params.get("objects")
        if isinstance(raw_objects, str) and raw_objects.strip():
            target_names = [raw_objects.strip()]
        elif isinstance(raw_objects, (list, tuple)):
            target_names = [str(item).strip() for item in raw_objects if str(item).strip()]
    if not target_names:
        try:
            active = bpy.context.view_layer.objects.active
        except Exception:
            active = None
        if active is not None and getattr(active, "name", ""):
            target_names = [active.name]

    unique_names: list[str] = []
    for name in target_names:
        if name and name not in unique_names:
            unique_names.append(name)
    if not unique_names:
        return _fail(
            "NO_TARGET_OBJECTS",
            "No target object was specified and there is no active object.",
            "Pass 'object_name' or 'object_names'.",
        )

    resolved: list[Any] = []
    missing: list[str] = []
    non_mesh: list[str] = []
    for name in unique_names:
        obj = bpy.data.objects.get(name)
        if obj is None:
            missing.append(name)
        elif obj.type != "MESH":
            non_mesh.append(name)
        else:
            resolved.append(obj)
    if not resolved:
        if non_mesh and not missing:
            return _fail(
                "UNSUPPORTED_OBJECT_TYPE",
                f"Object(s) are not mesh objects: {', '.join(non_mesh)}",
                "finish_pass only operates on mesh objects.",
            )
        return _fail(
            "OBJECT_NOT_FOUND",
            f"Mesh object(s) not found: {', '.join(missing or unique_names)}",
            "Call blender_object_list to find mesh object names.",
        )

    require_ground = bool(params.get("ground", False))
    apply_modifiers = bool(params.get("apply_modifiers", False))
    raw_width = params.get("bevel_width")
    bevel_fraction = _safe_float(params.get("bevel_fraction"), 0.02)
    bevel_segments = _safe_int(params.get("bevel_segments"), 2, 1, 8)
    bevel_angle = _safe_float(params.get("bevel_angle_degrees"), 30.0)
    weighted_normal_enabled = bool(params.get("weighted_normal", True))

    results: list[dict[str, Any]] = []
    warnings: list[str] = []
    if missing:
        warnings.append(f"Missing object(s) skipped: {', '.join(missing)}")
    if non_mesh:
        warnings.append(f"Non-mesh object(s) skipped: {', '.join(non_mesh)}")

    for obj in resolved:
        mesh = obj.data
        if mesh is None:
            continue
        normals_recalculated = _recalc_mesh_normals(mesh)
        _set_mesh_smooth(mesh, True)

        min_dim = _mesh_min_dimension(mesh)
        if raw_width is not None:
            requested_width = _safe_float(raw_width, 0.0)
        else:
            requested_width = min_dim * bevel_fraction
        if requested_width < 0.0:
            requested_width = 0.0
        max_width = min_dim * 0.45
        bevel_width = 0.0
        bevel_limited = False
        if min_dim > 0.0 and requested_width > 0.0:
            bevel_width = min(requested_width, max_width)
            bevel_limited = requested_width > max_width + 1e-12
            if bevel_width < 1e-6:
                bevel_width = 0.0

        if bevel_width > 0.0:
            try:
                bevel = _get_or_add_modifier(obj, "FinishBevel", "BEVEL")
                _configure_bevel_modifier(bevel, bevel_width, bevel_segments, bevel_angle)
            except Exception as exc:
                bevel_width = 0.0
                warning = f"Bevel modifier skipped on '{obj.name}': {exc}"
                warnings.append(warning)

        weighted_normal_added = False
        weighted_normal_warning: str | None = None
        if weighted_normal_enabled:
            try:
                weighted_normal = _get_or_add_modifier(
                    obj,
                    "FinishWeightedNormal",
                    "WEIGHTED_NORMAL",
                )
                _configure_weighted_normal_modifier(weighted_normal)
                weighted_normal_added = True
            except Exception as exc:
                weighted_normal_warning = (
                    f"Weighted Normal modifier unavailable on '{obj.name}': {exc}"
                )
                warnings.append(weighted_normal_warning)

        if apply_modifiers:
            _apply_all_modifiers(obj)
            if obj.data is not None:
                _set_mesh_smooth(obj.data, True)

        ground_offset = 0.0
        if require_ground:
            min_z = _evaluated_mesh_min_z(obj, world=True)
            if min_z is None:
                low, _high = _mesh_bounds(obj.data)
                min_z = (obj.matrix_world @ low).z
            if abs(min_z) > 1e-9:
                ground_offset = -float(min_z)
                matrix = obj.matrix_world.copy()
                matrix.translation.z += ground_offset
                obj.matrix_world = matrix
                _update_view_layer()

        obj["organic_tool"] = "finish_pass"
        info: dict[str, Any] = {
            "object_name": obj.name,
            "bevel_width": bevel_width,
            "bevel_limit": max_width,
            "bevel_limited": bevel_limited,
            "bevel_segments": bevel_segments if bevel_width > 0.0 else 0,
            "bevel_applied": bevel_width > 0.0,
            "smooth": True,
            "normals_recalculated": normals_recalculated,
            "weighted_normal": weighted_normal_added,
            "weighted_normal_applied": bool(apply_modifiers and weighted_normal_added),
            "ground_offset": round(ground_offset, 6),
            "grounded": require_ground,
            "apply_modifiers": apply_modifiers,
            "modifiers": [modifier.name for modifier in obj.modifiers],
        }
        if weighted_normal_warning:
            info["weighted_normal_warning"] = weighted_normal_warning
        results.append(info)

    _update_view_layer()
    data: dict[str, Any] = {
        "object_name": results[0]["object_name"] if results else None,
        "object_names": [item["object_name"] for item in results],
        "updated_count": len(results),
        "objects": results,
        "warnings": warnings,
        "missing_objects": missing,
        "non_mesh_objects": non_mesh,
    }
    return _ok(data)


# ============================================================================
# High-craft stylized character & garment builders (added from visual benchmark)
# ============================================================================


def handle_stylized_head(params: dict[str, Any]) -> dict[str, Any]:
    """Build a sculpted stylized/anime head with jawline, inset layered eyes,
    brows, nose bridge, ears, and optional tactical/ninja face mask.
    """
    base_name = str(params.get("name") or "StylizedHead")
    center = _vec3(params.get("center"), (0.0, 0.0, 1.60))
    scale = max(0.05, _safe_float(params.get("scale"), 1.0))
    skin_color = _parse_color(params.get("skin_color"), [0.89, 0.72, 0.62])
    eye_color = _parse_color(params.get("eye_color"), [0.18, 0.12, 0.10])
    brow_color = _parse_color(params.get("brow_color"), [0.06, 0.05, 0.05])
    face_mask = bool(params.get("face_mask", False))
    mask_color = _parse_color(params.get("mask_color"), [0.06, 0.06, 0.07])
    collection = _collection_from_params(params)

    # 1. Sculpted head loft with anime/stylized chin taper, cheeks, forehead & cranium
    bm = bmesh.new()
    s = scale
    head_rings_spec = [
        (0.000, -0.022, -0.118, 0.020, 0.026),  # chin tip
        (0.000, -0.018, -0.095, 0.050, 0.062),  # lower jaw
        (0.000, -0.012, -0.058, 0.072, 0.084),  # cheeks/mouth
        (0.000, -0.008, -0.015, 0.082, 0.094),  # cheekbones/nose
        (0.000, -0.004, 0.028, 0.084, 0.098),  # eye line/temples
        (0.000, 0.002, 0.072, 0.082, 0.096),  # forehead
        (0.000, 0.008, 0.108, 0.068, 0.082),  # upper crown
        (0.000, 0.010, 0.128, 0.036, 0.044),  # crown top
    ]
    segs = 28
    rings: list[list[Any]] = []
    for ox, oy, oz, rx, ry in head_rings_spec:
        ring: list[Any] = []
        for i in range(segs):
            ang = math.tau * i / segs
            cx = math.cos(ang)
            sy = math.sin(ang)
            # Subtle nose ridge protrusion on front (-Y) at nose/eye level
            nose_bump = 0.0
            if -0.035 <= oz <= 0.015 and sy < -0.85:
                nose_bump = -0.010 * s * ((-sy - 0.85) / 0.15) * (1.0 - abs(oz + 0.012) / 0.035)
            # Subtle eye-socket recess
            socket_in = 0.0
            if 0.005 <= oz <= 0.042 and sy < -0.65 and 0.20 <= abs(cx) <= 0.65:
                socket_in = 0.006 * s
            px = center.x + (ox + rx * cx) * s
            py = center.y + (oy + ry * sy) * s + nose_bump + socket_in
            pz = center.z + oz * s
            ring.append(bm.verts.new((px, py, pz)))
        rings.append(ring)

    _bridge_rings(bm, rings)
    v_bot = bm.verts.new((center.x, center.y - 0.022 * s, center.z - 0.124 * s))
    v_top = bm.verts.new((center.x, center.y + 0.010 * s, center.z + 0.135 * s))
    for i in range(segs):
        j = (i + 1) % segs
        _safe_face(bm, (rings[0][j], rings[0][i], v_bot))
        _safe_face(bm, (rings[-1][i], rings[-1][j], v_top))

    # Ears
    for side in (-1.0, 1.0):
        emat = Matrix.Translation(
            Vector((center.x + side * 0.084 * s, center.y + 0.004 * s, center.z + 0.008 * s))
        ) @ Matrix.Diagonal(Vector((0.012 * s, 0.018 * s, 0.030 * s, 1.0)))
        bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=8, radius=1.0, matrix=emat)

    head_name = _unique_object_name(base_name)
    head_mesh = bpy.data.meshes.new(head_name)
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(head_mesh)
    bm.free()
    head_mesh.validate()
    head_mesh.update()

    skin_mat = _make_material(f"{head_name}_Skin", skin_color, roughness=0.42, metallic=0.0)
    head_mesh.materials.append(skin_mat)
    head_obj = bpy.data.objects.new(head_name, head_mesh)
    collection.objects.link(head_obj)
    sub = head_obj.modifiers.new("Subdivision", "SUBSURF")
    sub.levels = 2
    sub.render_levels = 2

    created = [head_obj.name]

    # 2. Layered inset eyes (sclera + iris + highlight) + curved eyebrows
    eye_bm = bmesh.new()
    sclera_mat = _make_material(f"{head_name}_Sclera", [0.96, 0.96, 0.97], roughness=0.12)
    iris_mat = _make_material(f"{head_name}_Iris", eye_color, roughness=0.08)
    brow_mat = _make_material(f"{head_name}_Brow", brow_color, roughness=0.55)

    for side in (-1.0, 1.0):
        ex = center.x + side * 0.031 * s
        ey = center.y - 0.084 * s
        ez = center.z + 0.018 * s
        # Sclera
        before = set(eye_bm.faces)
        bmesh.ops.create_uvsphere(
            eye_bm,
            u_segments=16,
            v_segments=12,
            radius=1.0,
            matrix=Matrix.Translation((ex, ey, ez))
            @ Matrix.Diagonal((0.014 * s, 0.008 * s, 0.012 * s, 1.0)),
        )
        for f in eye_bm.faces:
            if f not in before:
                f.material_index = 0
                f.smooth = True
        # Iris
        before = set(eye_bm.faces)
        bmesh.ops.create_uvsphere(
            eye_bm,
            u_segments=14,
            v_segments=10,
            radius=1.0,
            matrix=Matrix.Translation((ex, ey - 0.005 * s, ez))
            @ Matrix.Diagonal((0.0085 * s, 0.005 * s, 0.0095 * s, 1.0)),
        )
        for f in eye_bm.faces:
            if f not in before:
                f.material_index = 1
                f.smooth = True
        # Upper lash/brow arc
        before = set(eye_bm.faces)
        bmesh.ops.create_cube(
            eye_bm,
            size=1.0,
            matrix=Matrix.Translation((ex, ey - 0.006 * s, ez + 0.014 * s))
            @ Matrix.Rotation(math.radians(side * -8.0), 4, "Y")
            @ Matrix.Diagonal((0.028 * s, 0.006 * s, 0.004 * s, 1.0)),
        )
        for f in eye_bm.faces:
            if f not in before:
                f.material_index = 2
                f.smooth = True

    eyes_name = _unique_object_name(f"{base_name}_Eyes")
    eyes_mesh = bpy.data.meshes.new(eyes_name)
    eye_bm.to_mesh(eyes_mesh)
    eye_bm.free()
    eyes_mesh.materials.append(sclera_mat)
    eyes_mesh.materials.append(iris_mat)
    eyes_mesh.materials.append(brow_mat)
    eyes_obj = bpy.data.objects.new(eyes_name, eyes_mesh)
    collection.objects.link(eyes_obj)
    eyes_obj.parent = head_obj
    created.append(eyes_obj.name)

    # 3. Optional tactical/ninja lower face mask
    if face_mask:
        mbm = bmesh.new()
        m_rings_spec = [
            (-0.026, -0.118, 0.032, 0.038),  # chin cover
            (-0.022, -0.088, 0.064, 0.072),  # mouth cover
            (-0.016, -0.048, 0.078, 0.088),  # cheek wrap
            (-0.014, -0.014, 0.076, 0.088),  # nose bridge edge
        ]
        m_rings: list[list[Any]] = []
        for oy, oz, rx, ry in m_rings_spec:
            ring = []
            for i in range(18):
                # Front 210 deg arc wrapping nose/mouth/cheeks
                ang = math.radians(-195.0 + (210.0 * i / 17.0))
                px = center.x + (rx * 1.05 * math.cos(ang)) * s
                py = center.y + (oy + ry * 1.06 * math.sin(ang)) * s
                # Pointed nose bridge peak on top ring
                peak = 0.014 * s * max(0.0, -math.sin(ang)) if oz > -0.02 else 0.0
                pz = center.z + oz * s + peak
                ring.append(mbm.verts.new((px, py, pz)))
            m_rings.append(ring)
        for ri in range(len(m_rings) - 1):
            for i in range(len(m_rings[ri]) - 1):
                _safe_face(
                    mbm,
                    (
                        m_rings[ri][i],
                        m_rings[ri][i + 1],
                        m_rings[ri + 1][i + 1],
                        m_rings[ri + 1][i],
                    ),
                )
        for f in mbm.faces:
            f.smooth = True
        mask_name = _unique_object_name(f"{base_name}_Mask")
        mask_mesh = bpy.data.meshes.new(mask_name)
        mbm.to_mesh(mask_mesh)
        mbm.free()
        mask_mat = _make_material(f"{mask_name}_Mat", mask_color, roughness=0.78)
        mask_mesh.materials.append(mask_mat)
        mask_obj = bpy.data.objects.new(mask_name, mask_mesh)
        collection.objects.link(mask_obj)
        solid = mask_obj.modifiers.new("Solidify", "SOLIDIFY")
        solid.thickness = 0.003 * s
        solid.offset = 1.0
        sub_m = mask_obj.modifiers.new("Subdivision", "SUBSURF")
        sub_m.levels = 1
        sub_m.render_levels = 2
        mask_obj.parent = head_obj
        created.append(mask_obj.name)

    _update_view_layer()
    return _ok({"object_name": head_obj.name, "created_objects": created})


def handle_drape(params: dict[str, Any]) -> dict[str, Any]:
    """Build a flowing draped cloth shell (cape, cloak, pleated skirt, waist sash)
    with natural wave folds, thickness, and subdivision smoothing.
    """
    base_name = str(params.get("name") or "Drape")
    drape_type = str(params.get("drape_type") or "cape").strip().lower()
    top_center = _vec3(params.get("top_center"), (0.0, 0.05, 1.38))
    top_radius = max(0.02, _safe_float(params.get("top_radius"), 0.16))
    bottom_radius = max(0.03, _safe_float(params.get("bottom_radius"), 0.34))
    length = max(0.05, _safe_float(params.get("length"), 0.95))
    arc_deg = max(
        30.0,
        min(
            360.0,
            _safe_float(params.get("arc_deg"), 170.0 if drape_type in {"cape", "cloak"} else 360.0),
        ),
    )
    center_angle_deg = _safe_float(params.get("center_angle_deg"), 90.0)  # +Y = back
    fold_count = _safe_int(params.get("fold_count"), 7, 0, 32)
    fold_depth = max(0.0, _safe_float(params.get("fold_depth"), 0.022))
    sway_y = _safe_float(params.get("sway_y"), 0.12 if drape_type in {"cape", "cloak"} else 0.02)
    thickness = max(0.001, _safe_float(params.get("thickness"), 0.004))
    color = _parse_color(params.get("color"), [0.76, 0.77, 0.80])
    roughness = _safe_float(params.get("roughness"), 0.72)
    collection = _collection_from_params(params)

    u_segs = _safe_int(params.get("u_segments"), 32, 8, 96)
    v_segs = _safe_int(params.get("v_segments"), 14, 4, 48)
    closed = arc_deg >= 359.5

    bm = bmesh.new()
    grid: list[list[Any]] = []
    start_rad = math.radians(center_angle_deg - arc_deg * 0.5)
    span_rad = math.radians(arc_deg)

    for vi in range(v_segs + 1):
        t = vi / v_segs
        r_base = top_radius * (1.0 - t) + bottom_radius * t
        z = top_center.z - length * t
        back_drift = sway_y * (t**1.45)
        row: list[Any] = []
        u_count = u_segs if closed else u_segs + 1
        for ui in range(u_count):
            u = ui / u_segs
            ang = start_rad + span_rad * u
            fold = fold_depth * (t**0.85) * math.sin(u * math.tau * fold_count)
            r = r_base + fold
            px = top_center.x + r * math.cos(ang)
            py = top_center.y + r * math.sin(ang) + back_drift
            row.append(bm.verts.new((px, py, z)))
        grid.append(row)

    for vi in range(v_segs):
        u_max = u_segs if closed else u_segs
        for ui in range(u_max):
            un = (ui + 1) % u_segs if closed else ui + 1
            _safe_face(bm, (grid[vi][ui], grid[vi][un], grid[vi + 1][un], grid[vi + 1][ui]))

    for f in bm.faces:
        f.smooth = True

    obj_name = _unique_object_name(base_name)
    mesh = bpy.data.meshes.new(obj_name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()

    mat = _make_material(f"{obj_name}_Mat", color, roughness=roughness, metallic=0.05)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(obj_name, mesh)
    collection.objects.link(obj)

    solid = obj.modifiers.new("Solidify", "SOLIDIFY")
    solid.thickness = thickness
    solid.offset = 0.0
    sub = obj.modifiers.new("Subdivision", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 2
    _update_view_layer()
    return _ok({"object_name": obj.name, "drape_type": drape_type})


def handle_armor_piece(params: dict[str, Any]) -> dict[str, Any]:
    """Build a sculpted metallic/leather armor component: pauldron, bracer, greave, knee_guard, or boot."""
    base_name = str(params.get("name") or "ArmorPiece")
    piece_type = str(params.get("piece_type") or "pauldron").strip().lower()
    location = _vec3(params.get("location"), (0.0, 0.0, 1.0))
    scale = max(0.05, _safe_float(params.get("scale"), 1.0))
    side = str(params.get("side") or "R").upper()
    sx = -1.0 if side == "L" else 1.0
    color = _parse_color(params.get("color"), [0.24, 0.26, 0.30])
    metallic = _safe_float(params.get("metallic"), 0.82)
    roughness = _safe_float(params.get("roughness"), 0.28)
    collection = _collection_from_params(params)

    bm = bmesh.new()
    s = scale

    if piece_type == "pauldron":
        # Layered curved shoulder armor dome
        for tier, (z_off, r_xy, z_h) in enumerate([(0.025, 0.092, 0.055), (-0.015, 0.105, 0.048)]):
            u_n, v_n = 16, 8
            grid = []
            for vi in range(v_n + 1):
                vt = vi / v_n
                theta = math.radians(15.0 + 78.0 * vt)
                row = []
                for ui in range(u_n + 1):
                    ut = ui / u_n
                    phi = math.radians(-75.0 + 150.0 * ut)
                    px = sx * (r_xy * math.sin(theta) * math.cos(phi) + 0.015 * tier) * s
                    py = (r_xy * 0.85 * math.sin(theta) * math.sin(phi)) * s
                    pz = (z_off + z_h * math.cos(theta)) * s
                    row.append(bm.verts.new((location.x + px, location.y + py, location.z + pz)))
                grid.append(row)
            for vi in range(v_n):
                for ui in range(u_n):
                    _safe_face(
                        bm, (grid[vi][ui], grid[vi][ui + 1], grid[vi + 1][ui + 1], grid[vi + 1][ui])
                    )
    elif piece_type in {"greave", "bracer"}:
        # Tapered contoured shin/forearm armor shell
        h = 0.36 * s if piece_type == "greave" else 0.22 * s
        r_bot = 0.044 * s if piece_type == "greave" else 0.032 * s
        r_top = 0.062 * s if piece_type == "greave" else 0.044 * s
        segs = 20
        rings = []
        for k, (zt, rf) in enumerate(
            [(0.0, r_bot), (0.35, r_bot * 1.08), (0.75, r_top * 1.04), (1.0, r_top)]
        ):
            ring = []
            for i in range(segs):
                ang = math.tau * i / segs
                # Pointed front crest on greave top
                crest = (
                    (0.028 * s * max(0.0, -math.sin(ang)))
                    if (k == 3 and piece_type == "greave")
                    else 0.0
                )
                ring.append(
                    bm.verts.new(
                        (
                            location.x + rf * math.cos(ang),
                            location.y + rf * 1.08 * math.sin(ang),
                            location.z + zt * h + crest,
                        )
                    )
                )
            rings.append(ring)
        _bridge_rings(bm, rings)
    elif piece_type == "boot":
        # Sculpted heeled combat boot
        segs = 18
        sections = [
            ((0.0, -0.025 * s, 0.005 * s), 0.042 * s, 0.095 * s),
            ((0.0, -0.020 * s, 0.040 * s), 0.045 * s, 0.092 * s),
            ((0.0, 0.002 * s, 0.095 * s), 0.042 * s, 0.052 * s),
            ((0.0, 0.005 * s, 0.200 * s), 0.048 * s, 0.054 * s),
            ((0.0, 0.005 * s, 0.260 * s), 0.054 * s, 0.058 * s),
        ]
        rings = []
        for (ox, oy, oz), rx, ry in sections:
            ring = []
            for i in range(segs):
                ang = math.tau * i / segs
                ring.append(
                    bm.verts.new(
                        (
                            location.x + ox + rx * math.cos(ang),
                            location.y + oy + ry * math.sin(ang),
                            location.z + oz,
                        )
                    )
                )
            rings.append(ring)
        _bridge_rings(bm, rings)
        v_bot = bm.verts.new((location.x, location.y - 0.025 * s, location.z))
        for i in range(segs):
            j = (i + 1) % segs
            _safe_face(bm, (rings[0][j], rings[0][i], v_bot))
    else:
        # Sculpted knee guard dome
        bmesh.ops.create_uvsphere(
            bm,
            u_segments=16,
            v_segments=10,
            radius=1.0,
            matrix=Matrix.Translation(location)
            @ Matrix.Diagonal((0.052 * s, 0.036 * s, 0.062 * s, 1.0)),
        )

    for f in bm.faces:
        f.smooth = True

    obj_name = _unique_object_name(base_name)
    mesh = bpy.data.meshes.new(obj_name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()

    mat = _make_material(f"{obj_name}_Mat", color, roughness=roughness, metallic=metallic)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(obj_name, mesh)
    collection.objects.link(obj)

    solid = obj.modifiers.new("Solidify", "SOLIDIFY")
    solid.thickness = 0.004 * s
    solid.offset = 1.0
    sub = obj.modifiers.new("Subdivision", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 2
    _update_view_layer()
    return _ok({"object_name": obj.name, "piece_type": piece_type})
