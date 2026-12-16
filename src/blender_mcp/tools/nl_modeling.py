"""Natural-language modeling tools.

Turn a short English or Chinese description into a structured Blender build
plan, review it, then execute it in one call.  The heavy lifting is split in
two: :mod:`blender_mcp.nl_parser` (server-side, deterministic) and the addon's
``nl_modeling`` handler (asset recipes + Blender geometry).
"""

from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from blender_mcp.nl_parser import list_vocabulary, parse_description, summarize_plan

if TYPE_CHECKING:
    from blender_mcp.server import BlenderMCPServer


class NLBuildInput(BaseModel):
    """Input for one-shot natural-language modeling."""

    description: str = Field(
        ...,
        min_length=1,
        description=(
            "Natural-language description, English or Chinese. "
            "Examples: 'three low-poly pine trees and a red car on a grass ground', "
            "'一张木桌，上面有一个杯子和一本书', '五个散落的岩石和一个蓝色水晶'."
        ),
    )
    collection: str = Field(
        default="NL_Build",
        description="Blender collection that receives the generated objects.",
    )
    style: str | None = Field(
        default=None,
        description=(
            "Optional style override: PIXEL, LOW_POLY, TOON, STYLIZED, HAND_PAINTED, "
            "SEMI_REALISTIC, PBR_REALISTIC or AAA."
        ),
    )
    auto_scene: bool = Field(
        default=False,
        description="Force a ground plane, three-point lighting and a camera.",
    )
    create_scene: bool = Field(
        default=True,
        description="Build the scene elements requested by the description (ground/lights/camera).",
    )
    clear_defaults: bool = Field(
        default=True,
        description="Remove Blender's default Cube/Camera/Light before building.",
    )
    seed: int | None = Field(
        default=None,
        description="Seed for scatter layouts and random rotations.",
    )


class NLPlanInput(BaseModel):
    """Input for planning without touching the scene."""

    description: str = Field(..., min_length=1, description="Natural-language description.")
    style: str | None = Field(default=None, description="Optional style override.")
    auto_scene: bool = Field(
        default=False, description="Include ground/lighting/camera in the plan."
    )
    seed: int | None = Field(default=None, description="Seed stored in the plan.")


class NLBuildPlanInput(BaseModel):
    """Input for executing an edited plan."""

    plan: dict[str, Any] = Field(
        ...,
        description=(
            "A build plan returned by blender_nl_plan. You may edit objects, counts, "
            "colors, layout or placement before executing."
        ),
    )
    collection: str = Field(default="NL_Build", description="Target collection.")
    create_scene: bool = Field(
        default=True, description="Build the ground/lights/camera described by the plan."
    )
    clear_defaults: bool = Field(
        default=True, description="Remove default Cube/Camera/Light first."
    )


def _annotations(title: str) -> dict[str, Any]:
    return {
        "title": title,
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    }


def register_nl_modeling_tools(mcp: FastMCP, server: "BlenderMCPServer") -> None:
    """Register natural-language modeling tools."""

    @mcp.tool(
        name="blender_nl_build",
        annotations=_annotations("Natural Language Build"),
    )
    async def blender_nl_build(params: NLBuildInput) -> dict[str, Any]:
        """Build a scene from a natural-language description.

        The description is parsed into a deterministic plan (objects, counts,
        colors, materials, layout, relations, scene setup) and executed inside
        Blender. Supports English and 简体中文.

        Examples:
            "three low-poly pine trees and a red car on a grass ground"
            "一张木桌，上面有一个杯子和一本书"
            "five scattered rocks and a glowing blue crystal"
        """
        plan = parse_description(
            params.description,
            style=params.style,
            auto_scene=params.auto_scene,
            seed=params.seed,
        )
        if not plan["objects"]:
            return {
                "success": False,
                "error": {
                    "code": "NO_OBJECTS_PARSED",
                    "message": "No supported object was found in the description.",
                    "suggestion": (
                        "Call blender_nl_library to see the supported vocabulary, or try "
                        "'two trees and a red car'."
                    ),
                },
                "data": {
                    "summary": summarize_plan(plan),
                    "warnings": plan["warnings"],
                    "plan": plan,
                },
            }

        result = await server.send_command(
            "nl_modeling",
            "build",
            {
                "plan": plan,
                "collection": params.collection,
                "create_scene": params.create_scene,
                "clear_defaults": params.clear_defaults,
                "seed": plan["seed"],
            },
        )
        if result.get("success"):
            data = result.setdefault("data", {})
            data["summary"] = summarize_plan(plan)
            data["plan"] = plan
        return result

    @mcp.tool(
        name="blender_nl_plan",
        annotations={
            "title": "Natural Language Plan",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def blender_nl_plan(params: NLPlanInput) -> dict[str, Any]:
        """Parse a description into a build plan without modifying the scene.

        Use this to review or edit the plan before calling
        ``blender_nl_build_plan``.
        """
        plan = parse_description(
            params.description,
            style=params.style,
            auto_scene=params.auto_scene,
            seed=params.seed,
        )
        return {
            "success": True,
            "data": {
                "plan": plan,
                "summary": summarize_plan(plan),
                "object_count": len(plan["objects"]),
                "warnings": plan["warnings"],
            },
        }

    @mcp.tool(
        name="blender_nl_build_plan",
        annotations=_annotations("Build From Plan"),
    )
    async def blender_nl_build_plan(params: NLBuildPlanInput) -> dict[str, Any]:
        """Execute a previously generated (and possibly edited) build plan."""
        plan = params.plan
        objects = plan.get("objects") if isinstance(plan, dict) else None
        if not isinstance(objects, list) or not objects:
            return {
                "success": False,
                "error": {
                    "code": "INVALID_PLAN",
                    "message": "plan.objects must be a non-empty list.",
                    "suggestion": "Generate a plan with blender_nl_plan first.",
                },
            }

        result = await server.send_command(
            "nl_modeling",
            "build",
            {
                "plan": plan,
                "collection": params.collection,
                "create_scene": params.create_scene,
                "clear_defaults": params.clear_defaults,
                "seed": plan.get("seed", 20260318),
            },
        )
        if result.get("success"):
            data = result.setdefault("data", {})
            data["summary"] = summarize_plan(plan)
        return result

    @mcp.tool(
        name="blender_nl_library",
        annotations={
            "title": "Natural Language Vocabulary",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def blender_nl_library() -> dict[str, Any]:
        """List the asset, style, color, material, layout and relation vocabulary.

        Call this when a description is not producing the expected objects, or
        when you want to discover what the natural-language builder supports.
        """
        return {"success": True, "data": list_vocabulary()}
