"""Prompt master tools.

Generate, enhance and organise art-direction prompts for image generators,
seamless texture tools, text-to-3D services and Blender renders — then turn a
prompt into a natural-language modeling brief the NL builder can execute.
"""

from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from blender_mcp.nl_parser import parse_description, summarize_plan
from blender_mcp.prompt_engine import (
    enhance_prompt,
    generate_prompt,
    normalize_style_key,
    prompt_library,
    style_to_blender_style,
)

if TYPE_CHECKING:
    from blender_mcp.server import BlenderMCPServer


class PromptGenerateInput(BaseModel):
    """Input for prompt generation."""

    subject: str = Field(
        ...,
        min_length=1,
        description=(
            "What the prompt is about, e.g. 'a weathered treasure chest', "
            "'低多边形松树', 'a neon cyberpunk street vendor'."
        ),
    )
    target: str = Field(
        default="image",
        description=(
            "Output target: image, texture, 3d_model, render, animation or blender_brief."
        ),
    )
    style: str | None = Field(
        default=None,
        description=(
            "Style preset or alias: concept_art, photorealistic, cinematic, anime, toon, "
            "low_poly, pixel_art, sci_fi, cyberpunk, fantasy, dark_fantasy, claymation, "
            "watercolor, isometric, product, 3d_render, hand_painted, stylized."
        ),
    )
    details: str | None = Field(
        default=None, description="Extra free-form details to include verbatim."
    )
    material: str | None = Field(
        default=None,
        description=(
            "Material preset or alias: wood, metal, gold, stone, fabric, glass, skin, "
            "leather, emissive, ceramic, plastic."
        ),
    )
    lighting: str | None = Field(
        default=None,
        description=(
            "Lighting preset or alias: studio, golden_hour, dramatic, neon, overcast, "
            "moonlight, candle, flat, rim."
        ),
    )
    composition: str | None = Field(
        default=None,
        description=(
            "Composition preset or alias: three_quarter, front, side, top_down, close_up, "
            "wide, low_angle, isometric, portrait, diorama."
        ),
    )
    background: str | None = Field(
        default=None,
        description=(
            "Background preset or alias: neutral, white, black, transparent, environment, "
            "gradient."
        ),
    )
    palette: str | None = Field(
        default=None,
        description=(
            "Palette preset or alias: warm, cool, vibrant, muted, monochrome, pastel, "
            "high_contrast, earthy, neon."
        ),
    )
    negative: str | None = Field(default=None, description="Additional negative prompt terms.")
    variations: int = Field(
        default=1, ge=1, le=8, description="Number of prompt variants to return."
    )
    seed: int | None = Field(default=None, description="Seed for deterministic variants.")


class PromptEnhanceInput(BaseModel):
    """Input for prompt enhancement."""

    prompt: str = Field(..., min_length=1, description="The rough prompt to improve.")
    target: str = Field(default="image", description="Output target (image/texture/3d_model/...).")
    style: str | None = Field(default=None, description="Optional style override.")
    lighting: str | None = Field(default=None, description="Optional lighting override.")
    composition: str | None = Field(default=None, description="Optional composition override.")
    details: str | None = Field(default=None, description="Extra details to append.")
    negative: str | None = Field(default=None, description="Additional negative terms.")


class ModelingBriefInput(BaseModel):
    """Input for converting a prompt into a Blender modeling brief."""

    subject: str = Field(..., min_length=1, description="What to build.")
    style: str = Field(
        default="low_poly", description="Style preset or alias (low_poly, toon, anime, ...)."
    )
    details: str | None = Field(default=None, description="Extra details for the brief.")
    material: str | None = Field(default=None, description="Primary material hint.")
    auto_build: bool = Field(
        default=False,
        description="Also execute the generated plan in Blender (same as blender_nl_build).",
    )
    collection: str = Field(
        default="NL_Build", description="Target collection when auto_build=True."
    )


def _annotations(title: str, *, read_only: bool = True, idempotent: bool = True) -> dict[str, Any]:
    return {
        "title": title,
        "readOnlyHint": read_only,
        "destructiveHint": False,
        "idempotentHint": idempotent,
        "openWorldHint": False,
    }


_STYLE_GUIDANCE: dict[str, str] = {
    "LOW_POLY": "8-16 segment primitives, faceted silhouettes, flat shading, bold color blocks",
    "PIXEL": "very low segment counts, blocky forms, nearest-neighbor texture filtering",
    "TOON": "smooth simplified forms, clean silhouette, bold shading bands, optional outline",
    "STYLIZED": "exaggerated proportions, graphic shapes, strong value grouping",
    "HAND_PAINTED": "smooth forms with hand-painted texture treatment and warm color harmony",
    "SEMI_REALISTIC": "real-world scale with simplified but believable proportions",
    "PBR_REALISTIC": "real-world scale, 24-64 segment primitives, physically based materials",
    "AAA": "production topology, high segment counts, layered materials and wear",
}


def register_prompt_master_tools(mcp: FastMCP, server: "BlenderMCPServer") -> None:
    """Register prompt-generation tools."""

    @mcp.tool(
        name="blender_prompt_generate",
        annotations=_annotations("Prompt Master — Generate"),
    )
    async def blender_prompt_generate(params: PromptGenerateInput) -> dict[str, Any]:
        """Generate an optimized prompt plus matching negative prompt.

        Compose art-direction prompts for image generators, seamless textures,
        text-to-3D services, Blender renders or animation. The result includes a
        structured breakdown and suggested Blender tools for the next step.
        """
        try:
            result = generate_prompt(
                params.subject,
                target=params.target,
                style=params.style,
                details=params.details,
                material=params.material,
                lighting=params.lighting,
                composition=params.composition,
                background=params.background,
                palette=params.palette,
                negative=params.negative,
                variations=params.variations,
                seed=params.seed,
            )
        except ValueError as exc:
            return {"success": False, "error": {"code": "INVALID_INPUT", "message": str(exc)}}
        return {"success": True, "data": result}

    @mcp.tool(
        name="blender_prompt_enhance",
        annotations=_annotations("Prompt Master — Enhance"),
    )
    async def blender_prompt_enhance(params: PromptEnhanceInput) -> dict[str, Any]:
        """Enhance a rough prompt with style, lighting, composition and target tags.

        Use this when a prompt already exists but produces flat, generic or
        inconsistent results.
        """
        try:
            result = enhance_prompt(
                params.prompt,
                target=params.target,
                style=params.style,
                lighting=params.lighting,
                composition=params.composition,
                details=params.details,
                negative=params.negative,
            )
        except ValueError as exc:
            return {"success": False, "error": {"code": "INVALID_INPUT", "message": str(exc)}}
        return {"success": True, "data": result}

    @mcp.tool(
        name="blender_prompt_library",
        annotations=_annotations("Prompt Master — Library"),
    )
    async def blender_prompt_library() -> dict[str, Any]:
        """List every prompt target, style, lighting, composition, material and palette."""
        return {"success": True, "data": prompt_library()}

    @mcp.tool(
        name="blender_prompt_to_modeling_brief",
        annotations=_annotations(
            "Prompt Master — Modeling Brief", read_only=False, idempotent=False
        ),
    )
    async def blender_prompt_to_modeling_brief(params: ModelingBriefInput) -> dict[str, Any]:
        """Turn a visual idea into a Blender modeling brief and NL build plan.

        The brief contains shape language, proportions, material direction and
        acceptance checks. Set ``auto_build=True`` to execute the plan in the
        current scene (equivalent to calling ``blender_nl_build``).
        """
        style_key = normalize_style_key(params.style)
        blender_style = style_to_blender_style(style_key)
        prompt_data = generate_prompt(
            params.subject,
            target="blender_brief",
            style=style_key,
            details=params.details,
            material=params.material,
        )

        nl_description = params.subject
        if params.material and params.material.lower() not in nl_description.lower():
            nl_description += f", {params.material}"
        if params.details:
            nl_description += f", {params.details}"
        plan = parse_description(nl_description, style=blender_style)

        brief = {
            "subject": params.subject,
            "style": style_key,
            "blender_style": blender_style,
            "proportions_and_forms": _STYLE_GUIDANCE.get(
                blender_style, _STYLE_GUIDANCE["STYLIZED"]
            ),
            "material_direction": prompt_data["structure"].get("material"),
            "detail_checklist": prompt_data["structure"].get("target_tags", []),
            "avoid": prompt_data["negative_prompt"],
            "acceptance_checks": [
                "Silhouette reads clearly at thumbnail size.",
                "Object sits on the ground plane with a stable floor-contact origin.",
                "Material slots are named and use sensible metallic/roughness values.",
                "No non-manifold geometry or loose vertices in the final asset.",
                "Transforms are applied before export.",
            ],
            "narrative_brief": prompt_data["prompt"],
        }

        payload: dict[str, Any] = {
            "modeling_brief": brief,
            "nl_description": nl_description,
            "plan": plan,
            "summary": summarize_plan(plan),
            "warnings": plan["warnings"],
            "suggested_tools": [
                "blender_nl_build_plan",
                "blender_snapshot_viewport",
                "blender_quality_audit_full",
            ],
        }

        if params.auto_build:
            if not plan["objects"]:
                build_result: dict[str, Any] = {
                    "success": False,
                    "error": {
                        "code": "NO_OBJECTS_PARSED",
                        "message": "The brief could not be mapped to a supported asset.",
                    },
                }
                payload["build_result"] = build_result
                return {
                    "success": False,
                    "error": build_result["error"],
                    "data": payload,
                }
            build_result = await server.send_command(
                "nl_modeling",
                "build",
                {
                    "plan": plan,
                    "collection": params.collection,
                    "create_scene": True,
                    "clear_defaults": False,
                    "seed": plan["seed"],
                },
            )
            payload["build_result"] = build_result
            if not build_result.get("success", False):
                return {
                    "success": False,
                    "error": build_result.get(
                        "error",
                        {
                            "code": "AUTO_BUILD_FAILED",
                            "message": "Auto-build failed while executing the modeling brief.",
                        },
                    ),
                    "data": payload,
                }

        return {"success": True, "data": payload}
