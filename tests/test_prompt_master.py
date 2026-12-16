"""Tests for the prompt-master engine and MCP tools."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from blender_mcp.prompt_engine import (
    enhance_prompt,
    generate_prompt,
    normalize_style_key,
    normalize_target_key,
    prompt_library,
    style_to_blender_style,
)
from blender_mcp.tools.prompt_master import (
    ModelingBriefInput,
    PromptEnhanceInput,
    PromptGenerateInput,
    register_prompt_master_tools,
)
from blender_mcp.tools_config import CORE_MODULES, MODULE_REGISTRY


class _FakeMCP:
    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def tool(self, *args: object, **kwargs: object):
        name = kwargs.get("name")

        def decorator(func):
            self.tools[str(name or func.__name__)] = func
            return func

        return decorator


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class TestGeneratePrompt:
    def test_image_prompt_has_subject_style_and_negative(self) -> None:
        result = generate_prompt(
            "a weathered treasure chest",
            target="image",
            style="low_poly",
            material="wood",
        )
        assert "weathered treasure chest" in result["prompt"]
        assert "low poly" in result["prompt"]
        assert "wood grain" in result["prompt"]
        assert result["negative_prompt"]
        assert result["target"] == "image"
        assert result["style"] == "low_poly"

    def test_texture_target_adds_seamless_language(self) -> None:
        result = generate_prompt("mossy stone wall", target="texture", style="photorealistic")
        assert "seamless tileable" in result["prompt"]
        assert "top-down" in result["prompt"]
        assert "no shadows" in result["prompt"]

    def test_3d_model_target(self) -> None:
        result = generate_prompt("a robot", target="3d_model", style="sci_fi")
        assert result["prompt"].startswith("3D model of")
        assert "clean topology" in result["prompt"]

    def test_target_alias(self) -> None:
        assert normalize_target_key("3D") == "3d_model"
        assert normalize_target_key("meshy") == "3d_model"
        assert normalize_target_key("seamless") == "texture"

    def test_style_alias_chinese(self) -> None:
        assert normalize_style_key("低多边形") == "low_poly"
        assert normalize_style_key("赛博朋克") == "cyberpunk"

    def test_unknown_style_is_preserved(self) -> None:
        result = generate_prompt("a tree", style="my-custom-look")
        assert "my-custom-look" in result["prompt"]

    def test_variants_are_deterministic(self) -> None:
        first = generate_prompt("a tree", style="low_poly", variations=3, seed=7)
        second = generate_prompt("a tree", style="low_poly", variations=3, seed=7)
        assert len(first["variants"]) == 3
        assert [v["prompt"] for v in first["variants"]] == [v["prompt"] for v in second["variants"]]
        assert first["negative_prompt"] == second["negative_prompt"]

    def test_negative_prompt_deduplicates(self) -> None:
        result = generate_prompt("a tree", negative="blurry, custom term")
        assert result["negative_prompt"].count("blurry") == 1
        assert "custom term" in result["negative_prompt"]

    def test_empty_subject_raises(self) -> None:
        with pytest.raises(ValueError):
            generate_prompt("   ")

    def test_blender_brief_target_is_prose(self) -> None:
        result = generate_prompt("a cozy cottage", target="blender_brief", style="low_poly")
        assert result["prompt"].startswith("Create a cozy cottage in Blender")
        assert "Acceptance checks" in result["prompt"]


class TestEnhancePrompt:
    def test_enhance_adds_structure(self) -> None:
        result = enhance_prompt("a robot in a forest", target="render", style="cinematic")
        assert result["enhanced"].startswith("a robot in a forest")
        assert "cinematic" in result["enhanced"]
        assert "lighting" in result["enhanced"].lower()
        assert result["changes"]

    def test_enhance_detects_style_from_prompt(self) -> None:
        result = enhance_prompt("a low poly tree", target="image")
        assert result["style"] == "low_poly"

    def test_enhance_negative_prompt(self) -> None:
        result = enhance_prompt("a tree", negative="custom-bad")
        assert "custom-bad" in result["negative_prompt"]


class TestLibrary:
    def test_library_sections(self) -> None:
        library = prompt_library()
        for key in (
            "targets",
            "styles",
            "lighting",
            "composition",
            "materials",
            "backgrounds",
            "palettes",
        ):
            assert key in library
        assert "low_poly" in library["styles"]
        assert library["styles"]["low_poly"]["nl_style"] == "LOW_POLY"

    def test_style_to_blender_style(self) -> None:
        assert style_to_blender_style("anime") == "TOON"
        assert style_to_blender_style("pixel_art") == "PIXEL"
        assert style_to_blender_style("photorealistic") == "PBR_REALISTIC"


# ---------------------------------------------------------------------------
# MCP tools
# ---------------------------------------------------------------------------


class TestTools:
    def test_module_registry(self) -> None:
        assert MODULE_REGISTRY["prompt_master"] == "register_prompt_master_tools"
        assert "prompt_master" in CORE_MODULES

    def test_registers_expected_tool_names(self) -> None:
        mcp = _FakeMCP()
        register_prompt_master_tools(mcp, MagicMock())
        assert set(mcp.tools) == {
            "blender_prompt_generate",
            "blender_prompt_enhance",
            "blender_prompt_library",
            "blender_prompt_to_modeling_brief",
        }

    @pytest.mark.asyncio
    async def test_generate_tool(self) -> None:
        mcp = _FakeMCP()
        register_prompt_master_tools(mcp, MagicMock())
        result = await mcp.tools["blender_prompt_generate"](
            PromptGenerateInput(subject="a robot", style="sci_fi", variations=2)
        )
        assert result["success"] is True
        assert len(result["data"]["variants"]) == 2
        assert result["data"]["negative_prompt"]

    @pytest.mark.asyncio
    async def test_enhance_tool(self) -> None:
        mcp = _FakeMCP()
        register_prompt_master_tools(mcp, MagicMock())
        result = await mcp.tools["blender_prompt_enhance"](
            PromptEnhanceInput(prompt="a tree", style="low_poly")
        )
        assert result["success"] is True
        assert result["data"]["enhanced"]

    @pytest.mark.asyncio
    async def test_modeling_brief_tool(self) -> None:
        mcp = _FakeMCP()
        server = MagicMock()
        register_prompt_master_tools(mcp, server)
        result = await mcp.tools["blender_prompt_to_modeling_brief"](
            ModelingBriefInput(subject="a treasure chest", style="low_poly")
        )
        assert result["success"] is True
        assert result["data"]["modeling_brief"]["blender_style"] == "LOW_POLY"
        assert result["data"]["plan"]["objects"][0]["asset"] == "chest"
        server.send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_modeling_brief_auto_build(self) -> None:
        mcp = _FakeMCP()
        server = MagicMock()
        server.send_command = AsyncMock(return_value={"success": True, "data": {}})
        register_prompt_master_tools(mcp, server)
        result = await mcp.tools["blender_prompt_to_modeling_brief"](
            ModelingBriefInput(subject="a treasure chest", style="low_poly", auto_build=True)
        )
        assert result["success"] is True
        server.send_command.assert_awaited_once()
        category, action, _params = server.send_command.await_args.args
        assert (category, action) == ("nl_modeling", "build")
