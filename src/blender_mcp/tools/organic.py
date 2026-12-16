"""Organic modeling tools built on a bmesh geometry kernel.

These tools are the preferred way to build organic characters, fitted clothing,
hairstyles, limbs, curved props and other smooth forms.  Prefer them over
stacking basic spheres, cubes and cylinders: they produce continuous, smooth,
production-ready topology with subdivision, bevels and fitted shells.

Tool mapping (category ``organic``):

* ``blender_organic_loft``           -> action ``loft``
* ``blender_organic_lathe``          -> action ``lathe``
* ``blender_organic_sweep``          -> action ``sweep``
* ``blender_organic_skin_body``      -> action ``skin_body``
* ``blender_organic_hair_clumps``    -> action ``hair_clumps``
* ``blender_organic_fitted_garment`` -> action ``fitted_garment``
* ``blender_organic_finish_pass``    -> action ``finish_pass``
"""

import inspect
from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from blender_mcp.server import BlenderMCPServer


class OrganicLoftInput(BaseModel):
    """Input for continuous multi-section lofting."""

    model_config = ConfigDict(str_strip_whitespace=True)

    sections: list[dict[str, Any]] = Field(
        ...,
        description=(
            "Ordered cross sections. Each section needs 'center' [x, y, z] or 'z' "
            "(plus optional x, y), 'rx' and 'ry', optional 'rot_z' in degrees, and "
            "optional 'profile': 'ellipse' (default), 'rounded_rect' or 'superellipse' "
            "with optional 'exponent' (default 4) or 'corner_ratio'."
        ),
    )
    name: str = Field(default="OrganicLoft", description="Name for the new object.")
    collection: str = Field(default="Organic", description="Target Blender collection.")
    segments: int = Field(default=24, ge=3, le=256, description="Radial segments per ring.")
    cap_ends: bool = Field(default=True, description="Close the first and last rings.")
    smooth: bool = Field(default=True, description="Enable smooth shading.")
    subsurf_levels: int = Field(
        default=1, ge=0, le=4, description="Subdivision Surface levels (0 disables)."
    )
    color: list[float] | str | None = Field(
        default=None, description="Optional RGB list (0-1) or hex color string."
    )
    material_name: str | None = Field(default=None, description="Optional material name.")
    roughness: float = Field(default=0.5, ge=0.0, le=1.0, description="Material roughness.")
    metallic: float = Field(default=0.0, ge=0.0, le=1.0, description="Material metallic.")
    location: list[float] | None = Field(
        default=None, description="Optional object location [x, y, z]."
    )


class OrganicLatheInput(BaseModel):
    """Input for revolving a 2D profile around the Z axis."""

    model_config = ConfigDict(str_strip_whitespace=True)

    profile: list[Any] = Field(
        ...,
        description=(
            "Ordered [radius, z] points (or {'r': radius, 'z': z} objects). "
            "A radius of 0 creates an apex/pole; repeat the first point at the end "
            "to create a closed profile loop."
        ),
    )
    name: str = Field(default="OrganicLathe", description="Name for the new object.")
    collection: str = Field(default="Organic", description="Target Blender collection.")
    segments: int = Field(default=32, ge=3, le=256, description="Radial segments.")
    cap_ends: bool = Field(default=True, description="Cap open profile ends.")
    smooth: bool = Field(default=True, description="Enable smooth shading.")
    subsurf_levels: int = Field(
        default=0, ge=0, le=4, description="Optional Subdivision Surface levels."
    )
    color: list[float] | str | None = Field(
        default=None, description="Optional RGB list (0-1) or hex color string."
    )
    material_name: str | None = Field(default=None, description="Optional material name.")
    roughness: float = Field(default=0.42, ge=0.0, le=1.0, description="Material roughness.")
    metallic: float = Field(default=0.0, ge=0.0, le=1.0, description="Material metallic.")
    location: list[float] | None = Field(
        default=None, description="Optional object location [x, y, z]."
    )


class OrganicSweepInput(BaseModel):
    """Input for sweeping a radius-varying profile along a 3D path."""

    model_config = ConfigDict(str_strip_whitespace=True)

    path: list[list[float]] = Field(
        ...,
        description="Ordered 3D path points [[x, y, z], ...] (at least two points).",
    )
    radii: list[float] | None = Field(
        default=None,
        description=(
            "Per-point sweep radii [r0, r1, ...]. Shorter lists are padded with the last "
            "value; use 0 at the tip for a point. If omitted, 'radius' is used."
        ),
    )
    radius: float = Field(
        default=0.05, gt=0.0, description="Constant fallback radius when 'radii' is omitted."
    )
    profile: str = Field(
        default="circle",
        description="Cross-section: 'circle', 'ellipse' (uses aspect) or 'ribbon' (flat band).",
    )
    aspect: float = Field(
        default=1.0,
        gt=0.0,
        description="Ellipse width/height ratio; for ribbons, thickness/width ratio.",
    )
    segments: int = Field(default=12, ge=3, le=128, description="Cross-section segments.")
    cap_ends: bool = Field(default=True, description="Cap both ends of the sweep.")
    smooth: bool = Field(default=True, description="Enable smooth shading.")
    subsurf_levels: int = Field(
        default=0, ge=0, le=4, description="Optional Subdivision Surface levels."
    )
    name: str = Field(default="OrganicSweep", description="Name for the new object.")
    collection: str = Field(default="Organic", description="Target Blender collection.")
    color: list[float] | str | None = Field(
        default=None, description="Optional RGB list (0-1) or hex color string."
    )
    material_name: str | None = Field(default=None, description="Optional material name.")
    roughness: float = Field(default=0.5, ge=0.0, le=1.0, description="Material roughness.")
    metallic: float = Field(default=0.0, ge=0.0, le=1.0, description="Material metallic.")
    location: list[float] | None = Field(
        default=None, description="Optional object location [x, y, z]."
    )


class OrganicSkinBodyInput(BaseModel):
    """Input for building a body from a node graph with Skin + Subdivision."""

    model_config = ConfigDict(str_strip_whitespace=True)

    nodes: list[dict[str, Any]] = Field(
        ...,
        description=(
            "Body node graph. Each node: {'id': str, 'pos': [x, y, z], "
            "'radius': scalar or [rx, ry], 'parent': optional parent id}. "
            "Parent links become skin edges; parentless nodes act as roots."
        ),
    )
    name: str = Field(default="OrganicBody", description="Name for the new object.")
    collection: str = Field(default="Organic", description="Target Blender collection.")
    mirror_x: bool = Field(
        default=True, description="Mirror off-center nodes and parent links across X."
    )
    subdivision_levels: int = Field(
        default=2, ge=0, le=4, description="Subdivision Surface levels after Skin."
    )
    apply_modifiers: bool = Field(
        default=False, description="Apply Skin and Subdivision modifiers to the mesh."
    )
    branch_smoothing: float = Field(
        default=0.0, ge=0.0, le=1.0, description="Skin modifier branch smoothing."
    )
    color: list[float] | str | None = Field(
        default=None, description="Optional RGB list (0-1) or hex color string."
    )
    material_name: str | None = Field(default=None, description="Optional material name.")
    roughness: float = Field(default=0.55, ge=0.0, le=1.0, description="Material roughness.")
    metallic: float = Field(default=0.0, ge=0.0, le=1.0, description="Material metallic.")
    location: list[float] | None = Field(
        default=None, description="Optional X/Y placement; feet are aligned to world z=0."
    )


class OrganicHairClumpsInput(BaseModel):
    """Input for building a fitted scalp cap plus layered hair clumps."""

    model_config = ConfigDict(str_strip_whitespace=True)

    head_center: list[float] = Field(
        default_factory=lambda: [0.0, 0.0, 1.6], description="Head center [x, y, z]."
    )
    head_radius: float | list[float] = Field(
        default=0.11,
        description=(
            "Head radius: scalar or [rx, ry, rz]. The scalp cap and strands wrap " "this ellipsoid."
        ),
    )
    style: str = Field(
        default="short",
        description="Hair style: 'short', 'spiky_stylized', 'bob' or 'long'.",
    )
    strand_count: int = Field(
        default=60, ge=0, le=600, description="Number of layered hair clumps."
    )
    strand_segments: int = Field(
        default=6, ge=4, le=12, description="Radial segments per hair clump."
    )
    scalp_thickness: float = Field(
        default=0.0015, ge=0.0, description="Solidify thickness for the scalp cap."
    )
    seed: int = Field(default=0, description="Random seed for reproducible clump layout.")
    name: str = Field(default="Hair", description="Base name for scalp and strand objects.")
    collection: str = Field(default="Organic", description="Target Blender collection.")
    color: list[float] | str | None = Field(
        default=None, description="Optional RGB list (0-1) or hex color string."
    )
    material_name: str | None = Field(default=None, description="Optional material name.")
    roughness: float = Field(default=0.45, ge=0.0, le=1.0, description="Material roughness.")
    metallic: float = Field(default=0.0, ge=0.0, le=1.0, description="Material metallic.")
    location: list[float] | None = Field(
        default=None, description="Optional object location offset [x, y, z]."
    )


class OrganicFittedGarmentInput(BaseModel):
    """Input for extracting a fitted garment shell from a body mesh."""

    model_config = ConfigDict(str_strip_whitespace=True)

    body_object: str = Field(..., description="Name of the body mesh object to fit to.")
    z_min_ratio: float = Field(
        default=0.0, ge=0.0, le=1.0, description="Lower height ratio (0=bottom, 1=top)."
    )
    z_max_ratio: float = Field(
        default=1.0, ge=0.0, le=1.0, description="Upper height ratio (0=bottom, 1=top)."
    )
    vertex_group: str | None = Field(
        default=None,
        description=(
            "Optional vertex group on the body used instead of Z ratios. Faces whose "
            "average weight exceeds 'weight_threshold' are kept."
        ),
    )
    vertex_group_name: str | None = Field(default=None, description="Alias for 'vertex_group'.")
    weight_threshold: float = Field(
        default=0.5, ge=0.0, le=1.0, description="Minimum average vertex-group weight."
    )
    clearance: float = Field(
        default=0.005, ge=0.0, description="Outward offset from the body surface (meters)."
    )
    thickness: float = Field(
        default=0.0025, ge=0.0, description="Solidify thickness of the garment (meters)."
    )
    subsurf_levels: int = Field(
        default=1, ge=0, le=4, description="Subdivision Surface levels for the garment."
    )
    copy_weights: bool = Field(
        default=True,
        description="Copy body vertex-group weights and Armature modifiers for rigging.",
    )
    outward: bool = Field(
        default=True, description="Offset outward from body normals (False creates an inner liner)."
    )
    name: str | None = Field(
        default=None, description="Optional garment object name (defaults to '<body>_Garment')."
    )
    collection: str = Field(default="Organic", description="Target Blender collection.")
    color: list[float] | str | None = Field(
        default=None, description="Optional RGB list (0-1) or hex color string."
    )
    material_name: str | None = Field(default=None, description="Optional material name.")
    roughness: float = Field(default=0.72, ge=0.0, le=1.0, description="Material roughness.")
    metallic: float = Field(default=0.0, ge=0.0, le=1.0, description="Material metallic.")


class OrganicFinishPassInput(BaseModel):
    """Input for a finishing pass on one or more mesh objects."""

    model_config = ConfigDict(str_strip_whitespace=True)

    object_name: str | None = Field(
        default=None, description="Target mesh object name; defaults to the active object."
    )
    object_names: list[str] | None = Field(
        default=None, description="Multiple target mesh object names."
    )
    bevel_width: float | None = Field(
        default=None,
        description=(
            "Bevel width in mesh units. If omitted, derived from the smallest bounding-box "
            "dimension times 'bevel_fraction' and clamped to 45% of that dimension."
        ),
    )
    bevel_fraction: float = Field(
        default=0.02, gt=0.0, description="Adaptive bevel width factor when width is omitted."
    )
    bevel_segments: int = Field(default=2, ge=1, le=8, description="Bevel segments.")
    bevel_angle_degrees: float = Field(
        default=30.0, ge=0.0, le=180.0, description="Minimum edge angle to bevel."
    )
    weighted_normal: bool = Field(
        default=True, description="Add a Weighted Normal modifier for clean shading."
    )
    ground: bool = Field(
        default=False, description="Move the object so its world-space lowest point sits at z=0."
    )
    apply_modifiers: bool = Field(
        default=False, description="Apply the finishing modifiers to the mesh."
    )


def _annotations(title: str) -> dict[str, Any]:
    return {
        "title": title,
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    }


def _payload(params: Any) -> dict[str, Any]:
    if isinstance(params, BaseModel):
        return params.model_dump(exclude_none=True)
    if isinstance(params, dict):
        return dict(params)
    return {}


def _is_async_callable(value: Any) -> bool:
    if value is None or not callable(value):
        return False
    if inspect.iscoroutinefunction(value):
        return True
    try:
        return inspect.iscoroutinefunction(type(value).__call__)
    except Exception:
        return False


async def _send_organic_command(
    server: "BlenderMCPServer", action: str, params: dict[str, Any]
) -> dict[str, Any]:
    """Dispatch an organic action to the addon via send_command/execute_command.

    The server exposes both methods; using whichever is async works with the real
    server as well as test doubles that mock only one of them.
    """
    candidates = []
    for name in ("send_command", "execute_command"):
        method = getattr(server, name, None)
        if callable(method):
            candidates.append(method)
    if not candidates:
        return {
            "success": False,
            "error": {
                "code": "COMMAND_DISPATCH_FAILED",
                "message": "Server exposes neither send_command nor execute_command.",
            },
        }
    async_candidates = [method for method in candidates if _is_async_callable(method)]
    ordered = async_candidates + [method for method in candidates if method not in async_candidates]
    last_error: Exception | None = None
    for method in ordered:
        try:
            result = method("organic", action, params)
        except Exception as exc:  # pragma: no cover - defensive dispatch
            last_error = exc
            continue
        if inspect.isawaitable(result):
            return await result
        if isinstance(result, dict):
            return result
        last_error = TypeError("Command handler returned a non-awaitable, non-dict result.")
    return {
        "success": False,
        "error": {
            "code": "COMMAND_DISPATCH_FAILED",
            "message": f"Failed to dispatch organic.{action}: {last_error}",
        },
    }


def register_organic_tools(mcp: FastMCP, server: "BlenderMCPServer") -> None:
    """Register organic modeling tools."""

    @mcp.tool(
        name="blender_organic_loft",
        annotations=_annotations("Organic Loft"),
    )
    async def blender_organic_loft(params: OrganicLoftInput) -> dict[str, Any]:
        """Loft a smooth continuous surface through stacked cross sections.

        Prefer this over stacking basic spheres/cubes/cylinders when building
        organic forms such as torsos, limbs, shoes, bottles, vases, tails or
        stylized props. Each section can be an ellipse, rounded rectangle or
        superellipse, with optional rotation and position.

        Example: a torso from ``{"z": 0.0, "rx": 0.14, "ry": 0.10}`` up to
        ``{"z": 0.6, "rx": 0.20, "ry": 0.13, "profile": "superellipse"}``.
        """
        return await _send_organic_command(server, "loft", _payload(params))

    @mcp.tool(
        name="blender_organic_lathe",
        annotations=_annotations("Organic Lathe"),
    )
    async def blender_organic_lathe(params: OrganicLatheInput) -> dict[str, Any]:
        """Revolve a 2D [radius, z] profile around the Z axis.

        Prefer this over stacking spheres/cylinders for smooth rotationally
        symmetric organic forms: heads, cups, bottles, lamps, vases, bowls,
        finials, handles and paddle handles. A profile ending/starting at
        radius 0 closes cleanly to a pole; repeat the first point to make a loop.

        Example: ``[[0, 0], [0.08, 0.01], [0.1, 0.1], [0.06, 0.24], [0, 0.28]]``.
        """
        return await _send_organic_command(server, "lathe", _payload(params))

    @mcp.tool(
        name="blender_organic_sweep",
        annotations=_annotations("Organic Sweep"),
    )
    async def blender_organic_sweep(params: OrganicSweepInput) -> dict[str, Any]:
        """Sweep a radius-varying circle, ellipse or ribbon along a 3D path.

        Prefer this over chaining primitive spheres/cylinders for curved organic
        shapes: flowing hair locks, tails, limbs, tentacles, hoses, cables,
        collars, hems and piping. Use 'ribbon' with 'aspect' for flat straps.

        Example: path ``[[0, 0, 0], [0.05, 0, 0.1], [0, 0.02, 0.25]]`` with
        radii ``[0.04, 0.03, 0.0]`` for a tapered curved lock.
        """
        return await _send_organic_command(server, "sweep", _payload(params))

    @mcp.tool(
        name="blender_organic_skin_body",
        annotations=_annotations("Organic Skin Body"),
    )
    async def blender_organic_skin_body(params: OrganicSkinBodyInput) -> dict[str, Any]:
        """Build a continuous organic body from a node graph (Skin + Subdivision).

        Prefer this over assembling disconnected spheres/cubes when building
        characters, creatures, mannequins, hands or organic rigs. Nodes carry
        position and radius; parent links create limbs/torso branches, and
        mirror_x mirrors off-center limbs. The result is manifold, smooth and
        auto-grounded with its feet at z=0.

        Example nodes: pelvis -> chest -> head, chest -> upper arms -> forearms
        -> hands, pelvis -> thighs -> shins -> feet; supply only one side when
        mirror_x is true.
        """
        return await _send_organic_command(server, "skin_body", _payload(params))

    @mcp.tool(
        name="blender_organic_hair_clumps",
        annotations=_annotations("Organic Hair Clumps"),
    )
    async def blender_organic_hair_clumps(params: OrganicHairClumpsInput) -> dict[str, Any]:
        """Build a scalp cap plus layered curved, tapered hair clumps on a head.

        Prefer this over placing basic cones/spheres around a head for hair.
        Generates a fitted scalp cap and multiple layers of naturally curving,
        tip-tapered hair clumps for styles: 'short', 'spiky_stylized', 'bob' or
        'long'. Deterministic with 'seed'.

        Example: head_center [0, 0, 1.6], head_radius 0.11, style 'short',
        strand_count 60.
        """
        return await _send_organic_command(server, "hair_clumps", _payload(params))

    @mcp.tool(
        name="blender_organic_fitted_garment",
        annotations=_annotations("Organic Fitted Garment"),
    )
    async def blender_organic_fitted_garment(
        params: OrganicFittedGarmentInput,
    ) -> dict[str, Any]:
        """Extract a fitted garment shell from an existing body mesh.

        Prefer this over modeling clothing from primitive cubes when dressing
        organic characters: copy a Z-height slice (z_min_ratio..z_max_ratio) or
        a vertex group from the body, push it outward by 'clearance', add
        Solidify thickness and Subsurf smoothing, and automatically copy body
        vertex-group weights plus Armature modifiers for rigging.

        Example: body_object 'Body', z_min_ratio 0.35, z_max_ratio 0.72,
        clearance 0.005, thickness 0.0025.
        """
        return await _send_organic_command(server, "fitted_garment", _payload(params))

    @mcp.tool(
        name="blender_organic_finish_pass",
        annotations=_annotations("Organic Finish Pass"),
    )
    async def blender_organic_finish_pass(params: OrganicFinishPassInput) -> dict[str, Any]:
        """Polish one or more meshes: adaptive bevel, smooth shading and normals.

        Applies an angle-limited Bevel with overlap clamping and a width safely
        capped against the smallest bounding-box dimension, recalculates face
        normals, enables smooth shading, adds a Blender 5.x-safe Weighted Normal
        modifier, and optionally grounds the object so its lowest point is z=0.
        Use this as the final step after lofting, sweeping, body building or
        garment fitting.

        Example: object_name 'OrganicBody', ground True.
        """
        return await _send_organic_command(server, "finish_pass", _payload(params))

    @mcp.tool(
        name="blender_organic_stylized_head",
        annotations=_annotations("Organic Stylized Head"),
    )
    async def blender_organic_stylized_head(
        name: str = "StylizedHead",
        center: list[float] | None = None,
        scale: float = 1.0,
        skin_color: list[float] | None = None,
        eye_color: list[float] | None = None,
        face_mask: bool = False,
        mask_color: list[float] | None = None,
        collection: str = "Organic",
    ) -> dict[str, Any]:
        """Build a sculpted stylized/anime head with jawline taper, nose bridge,
        layered inset eyes, eyebrows, ears, and optional tactical/ninja face mask.
        """
        payload = {
            "name": name,
            "center": center,
            "scale": scale,
            "skin_color": skin_color,
            "eye_color": eye_color,
            "face_mask": face_mask,
            "mask_color": mask_color,
            "collection": collection,
        }
        return await _send_organic_command(
            server, "stylized_head", {k: v for k, v in payload.items() if v is not None}
        )

    @mcp.tool(
        name="blender_organic_drape",
        annotations=_annotations("Organic Drape (Cape / Cloak / Skirt)"),
    )
    async def blender_organic_drape(
        name: str = "Drape",
        drape_type: str = "cape",
        top_center: list[float] | None = None,
        top_radius: float = 0.16,
        bottom_radius: float = 0.34,
        length: float = 0.95,
        arc_deg: float | None = None,
        center_angle_deg: float = 90.0,
        fold_count: int = 7,
        fold_depth: float = 0.022,
        sway_y: float = 0.12,
        thickness: float = 0.004,
        color: list[float] | None = None,
        roughness: float = 0.72,
        collection: str = "Organic",
    ) -> dict[str, Any]:
        """Build a flowing draped cloth shell (cape, cloak, pleated skirt, waist sash)
        with harmonic wave folds, Solidify thickness, and Subsurf smoothing.
        """
        payload = {
            "name": name,
            "drape_type": drape_type,
            "top_center": top_center,
            "top_radius": top_radius,
            "bottom_radius": bottom_radius,
            "length": length,
            "arc_deg": arc_deg,
            "center_angle_deg": center_angle_deg,
            "fold_count": fold_count,
            "fold_depth": fold_depth,
            "sway_y": sway_y,
            "thickness": thickness,
            "color": color,
            "roughness": roughness,
            "collection": collection,
        }
        return await _send_organic_command(
            server, "drape", {k: v for k, v in payload.items() if v is not None}
        )

    @mcp.tool(
        name="blender_organic_armor_piece",
        annotations=_annotations("Organic Armor Piece"),
    )
    async def blender_organic_armor_piece(
        name: str = "ArmorPiece",
        piece_type: str = "pauldron",
        location: list[float] | None = None,
        scale: float = 1.0,
        side: str = "R",
        color: list[float] | None = None,
        metallic: float = 0.82,
        roughness: float = 0.28,
        collection: str = "Organic",
    ) -> dict[str, Any]:
        """Build a sculpted metallic/leather armor component (pauldron, bracer,
        greave, knee_guard, or heeled boot) with Solidify thickness and Subsurf smoothing.
        """
        payload = {
            "name": name,
            "piece_type": piece_type,
            "location": location,
            "scale": scale,
            "side": side,
            "color": color,
            "metallic": metallic,
            "roughness": roughness,
            "collection": collection,
        }
        return await _send_organic_command(
            server, "armor_piece", {k: v for k, v in payload.items() if v is not None}
        )
