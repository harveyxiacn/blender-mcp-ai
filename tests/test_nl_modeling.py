"""Tests for the natural-language modeling parser, tools and addon handler."""

from __future__ import annotations

import ast
import pathlib
from unittest.mock import AsyncMock, MagicMock

import pytest

from blender_mcp.nl_parser import ASSET_ALIASES, list_vocabulary, parse_description
from blender_mcp.tools.nl_modeling import NLBuildInput, NLPlanInput, register_nl_modeling_tools
from blender_mcp.tools_config import CORE_MODULES, MODULE_REGISTRY

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_HANDLER_PATH = _REPO_ROOT / "addon" / "blender_mcp_addon" / "handlers" / "nl_modeling.py"


def _objects(plan: dict) -> dict[str, dict]:
    return {obj["asset"]: obj for obj in plan["objects"]}


def _literal_assignment(path: pathlib.Path, name: str) -> object:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            return ast.literal_eval(node.value)
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id == name:
                return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {path}")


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
# Parser
# ---------------------------------------------------------------------------


class TestStyleDetection:
    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            ("a low poly tree", "LOW_POLY"),
            ("低多边形树", "LOW_POLY"),
            ("a pixel art robot", "PIXEL"),
            ("a toon car", "TOON"),
            ("an anime character", "TOON"),
            ("a photorealistic table", "PBR_REALISTIC"),
            ("a cinematic house", "AAA"),
        ],
    )
    def test_style(self, description: str, expected: str) -> None:
        assert parse_description(description)["style"] == expected

    def test_style_override(self) -> None:
        plan = parse_description("a tree", style="toon")
        assert plan["style"] == "TOON"


class TestObjectParsing:
    def test_english_counts_colors_materials(self) -> None:
        plan = parse_description("three big red wooden chairs")
        chair = _objects(plan)["chair"]
        assert chair["count"] == 3
        assert chair["color"] == "red"
        assert chair["material"] == "wood"
        assert chair["scale"] == [1.45, 1.45, 1.45]

    def test_chinese_counts(self) -> None:
        plan = parse_description("三棵低多边形树和一辆红色汽车")
        objects = _objects(plan)
        assert objects["tree"]["count"] == 3
        assert objects["car"]["count"] == 1
        assert objects["car"]["color"] == "red"
        assert plan["style"] == "LOW_POLY"

    def test_plural_aliases(self) -> None:
        plan = parse_description("a table with four chairs")
        objects = _objects(plan)
        assert objects["chair"]["count"] == 4

    def test_chinese_compound_asset_aliases(self) -> None:
        plan = parse_description("三把大号红色木椅")
        chair = _objects(plan)["chair"]
        assert chair["count"] == 3
        assert chair["color"] == "red"
        assert chair["material"] == "wood"
        assert chair["scale"] == [1.45, 1.45, 1.45]

    def test_large_chinese_number(self) -> None:
        plan = parse_description("二十块石头")
        assert _objects(plan)["rock"]["count"] == 20

    def test_unknown_asset_falls_back_to_generic(self) -> None:
        plan = parse_description("a red dragon")
        dragon = _objects(plan)["generic"]
        assert dragon["label"] == "dragon"
        assert dragon["color"] == "red"
        assert plan["warnings"]


class TestRelations:
    def test_cup_on_table(self) -> None:
        plan = parse_description("a cup on the table")
        objects = _objects(plan)
        assert objects["mug"]["placement"] == "on_top"
        assert objects["mug"]["anchor"] == "table"

    def test_chinese_locative(self) -> None:
        plan = parse_description("桌子上有一本书")
        objects = _objects(plan)
        assert objects["book"]["placement"] == "on_top"
        assert objects["book"]["anchor"] == "table"

    def test_trailing_on_top_moves_siblings(self) -> None:
        plan = parse_description("a wooden table with a cup and a book on top")
        objects = _objects(plan)
        assert objects["mug"]["placement"] == "on_top"
        assert objects["book"]["placement"] == "on_top"
        assert objects["mug"]["anchor"] == "table"

    def test_anchor_attributes_do_not_leak(self) -> None:
        plan = parse_description("木桌上放着一个杯子和一本书")
        objects = _objects(plan)
        assert objects["table"]["material"] == "wood"
        assert objects["mug"]["material"] is None

    def test_next_to(self) -> None:
        plan = parse_description("a robot next to a treasure chest")
        objects = _objects(plan)
        assert objects["robot"]["placement"] == "next_to"
        assert objects["robot"]["anchor"] == "chest"

    def test_ground_phrase_is_not_an_anchor(self) -> None:
        plan = parse_description("a treasure chest on the grass")
        objects = _objects(plan)
        assert objects["chest"]["placement"] == "ground"
        assert plan["scene"]["ground"] is True

    def test_chinese_locative_with_count_is_not_duplicated(self) -> None:
        plan = parse_description("一张木桌，上面有一个杯子和一本书，旁边有两把椅子")
        chairs = [obj for obj in plan["objects"] if obj["asset"] == "chair"]
        assert len(chairs) == 1
        assert chairs[0]["count"] == 2
        assert chairs[0]["placement"] == "next_to"
        assert chairs[0]["anchor"] == "table"

    def test_leading_locative_does_not_anchor_to_itself(self) -> None:
        plan = parse_description("旁边有两把椅子")
        chairs = [obj for obj in plan["objects"] if obj["asset"] == "chair"]
        assert len(chairs) == 1
        assert chairs[0]["placement"] == "ground"
        assert chairs[0]["anchor"] is None


class TestLayoutsAndScene:
    def test_circle_layout(self) -> None:
        plan = parse_description("two pine trees in a circle")
        assert _objects(plan)["pine_tree"]["layout"] == "circle"

    def test_scatter_layout(self) -> None:
        plan = parse_description("five scattered rocks")
        assert _objects(plan)["rock"]["layout"] == "scatter"

    def test_scene_keywords(self) -> None:
        plan = parse_description("a robot scene with lights and a camera")
        assert plan["scene"]["ground"] is True
        assert plan["scene"]["lighting"] is True
        assert plan["scene"]["camera"] is True

    def test_auto_scene(self) -> None:
        plan = parse_description("a tree", auto_scene=True)
        assert plan["scene"]["ground"] is True
        assert plan["scene"]["lighting"] is True
        assert plan["scene"]["camera"] is True

    def test_empty_description_warns(self) -> None:
        plan = parse_description("")
        assert plan["objects"] == []
        assert plan["warnings"]


class TestVocabulary:
    def test_vocabulary_contains_expected_sections(self) -> None:
        vocab = list_vocabulary()
        for key in ("assets", "styles", "colors", "materials", "layouts", "relations"):
            assert key in vocab
        assert "tree" in vocab["assets"]
        assert "LOW_POLY" in vocab["styles"]


# ---------------------------------------------------------------------------
# Addon handler consistency
# ---------------------------------------------------------------------------


class TestHandler:
    def test_handler_file_exists(self) -> None:
        assert _HANDLER_PATH.exists()

    def test_handler_has_build_action(self) -> None:
        tree = ast.parse(_HANDLER_PATH.read_text(encoding="utf-8"))
        functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        assert "handle_build" in functions

    def test_every_parser_asset_has_a_recipe(self) -> None:
        recipes = _literal_assignment(_HANDLER_PATH, "ASSET_RECIPES")
        assert isinstance(recipes, dict)
        missing = set(ASSET_ALIASES) - set(recipes)
        assert not missing, f"Parser assets without addon recipe: {sorted(missing)}"

    def test_recipe_shapes_are_supported(self) -> None:
        recipes = _literal_assignment(_HANDLER_PATH, "ASSET_RECIPES")
        valid = {"cube", "uvsphere", "icosphere", "cone", "cylinder", "torus"}
        for asset, recipe in recipes.items():
            for part in recipe["parts"]:
                assert part.get("shape", "cube") in valid, f"{asset}: {part}"


# ---------------------------------------------------------------------------
# MCP tools
# ---------------------------------------------------------------------------


class TestTools:
    def test_module_registry(self) -> None:
        assert MODULE_REGISTRY["nl_modeling"] == "register_nl_modeling_tools"
        assert "nl_modeling" in CORE_MODULES

    def test_registers_expected_tool_names(self) -> None:
        mcp = _FakeMCP()
        register_nl_modeling_tools(mcp, MagicMock())
        assert set(mcp.tools) == {
            "blender_nl_build",
            "blender_nl_plan",
            "blender_nl_build_plan",
            "blender_nl_library",
        }

    @pytest.mark.asyncio
    async def test_plan_does_not_touch_blender(self) -> None:
        mcp = _FakeMCP()
        server = MagicMock()
        register_nl_modeling_tools(mcp, server)
        result = await mcp.tools["blender_nl_plan"](NLPlanInput(description="two trees"))
        assert result["success"] is True
        assert result["data"]["object_count"] == 1
        assert result["data"]["plan"]["objects"][0]["count"] == 2
        server.send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_build_forwards_plan_to_addon(self) -> None:
        mcp = _FakeMCP()
        server = MagicMock()
        server.send_command = AsyncMock(return_value={"success": True, "data": {}})
        register_nl_modeling_tools(mcp, server)

        result = await mcp.tools["blender_nl_build"](
            NLBuildInput(description="three red chairs", auto_scene=True)
        )

        assert result["success"] is True
        server.send_command.assert_awaited_once()
        category, action, params = server.send_command.await_args.args
        assert (category, action) == ("nl_modeling", "build")
        assert params["plan"]["objects"][0]["count"] == 3
        assert params["plan"]["scene"]["ground"] is True
        assert result["data"]["summary"].startswith("Style:")

    @pytest.mark.asyncio
    async def test_build_rejects_empty_plan(self) -> None:
        mcp = _FakeMCP()
        server = MagicMock()
        register_nl_modeling_tools(mcp, server)
        result = await mcp.tools["blender_nl_build"](NLBuildInput(description="???"))
        assert result["success"] is False
        assert result["error"]["code"] == "NO_OBJECTS_PARSED"
        server.send_command.assert_not_called()


# ---------------------------------------------------------------------------
# Domain entities, consumed spans and diagnostics regressions
# ---------------------------------------------------------------------------


class TestDomainAssetsAndModifiers:
    def test_chinese_table_tennis_player_is_not_sphere(self) -> None:
        plan = parse_description("乒乓球运动员")
        assets = [obj["asset"] for obj in plan["objects"]]
        assert assets == ["sport_character"]
        assert "sphere" not in assets
        assert plan["diagnostics"]["unresolved"] == []
        assert plan["diagnostics"]["recognized"] == ["sport_character"]

    def test_full_chinese_athlete_sentence_has_attributes_and_no_extra_spheres(self) -> None:
        plan = parse_description(
            "一个穿红色球衣、黑色短裤的乒乓球运动员，右手握球拍，旁边有一张乒乓球桌"
        )
        assets = [obj["asset"] for obj in plan["objects"]]
        assert assets.count("sport_character") == 1
        assert "table_tennis_table" in assets
        assert "sphere" not in assets
        assert "table" not in assets
        assert len(plan["objects"]) == 2

        player = next(obj for obj in plan["objects"] if obj["asset"] == "sport_character")
        attributes = player["attributes"]
        clothing = attributes["clothing"]
        assert any(entry["item"] == "jersey" and entry.get("color") == "red" for entry in clothing)
        assert any(
            entry["item"] == "shorts" and entry.get("color") == "black" for entry in clothing
        )
        equipment = attributes["equipment"]
        assert any(entry["item"] == "paddle" for entry in equipment)

        diagnostics = plan["diagnostics"]
        assert "sport_character" in diagnostics["recognized"]
        assert "table_tennis_table" in diagnostics["recognized"]
        assert diagnostics["unresolved"] == []
        assert diagnostics["confidence"] >= 0.8
        assert diagnostics["warnings"] == []

    def test_english_table_tennis_player_holds_paddle_not_table(self) -> None:
        plan = parse_description("a realistic table tennis player holding a paddle")
        assets = [obj["asset"] for obj in plan["objects"]]
        assert assets == ["sport_character"]
        assert "table" not in assets
        assert plan["style"] in {"SEMI_REALISTIC", "PBR_REALISTIC"}

        player = plan["objects"][0]
        equipment = player["attributes"]["equipment"]
        assert any(entry["item"] == "paddle" for entry in equipment)
        assert plan["diagnostics"]["unresolved"] == []
        assert "sport_character" in plan["diagnostics"]["recognized"]

    def test_single_char_primitives_do_not_fire_inside_compounds(self) -> None:
        for description in ("球衣", "球拍", "乒乓球拍", "乒乓球桌"):
            plan = parse_description(description)
            assets = {obj["asset"] for obj in plan["objects"]}
            assert "sphere" not in assets, description

    def test_pending_modifiers_attach_to_next_character(self) -> None:
        plan = parse_description("红色球衣的乒乓球运动员")
        player = next(obj for obj in plan["objects"] if obj["asset"] == "sport_character")
        assert any(
            entry["item"] == "jersey" and entry.get("color") == "red"
            for entry in player["attributes"]["clothing"]
        )
        assert plan["diagnostics"]["unresolved"] == []


class TestDiagnostics:
    def test_unresolved_terms_are_reported_not_silently_dropped(self) -> None:
        plan = parse_description("a red dragon")
        diagnostics = plan["diagnostics"]
        assert "dragon" in diagnostics["unresolved"]
        assert any("dragon" in warning for warning in plan["warnings"])
        assert any("dragon" in warning for warning in diagnostics["warnings"])
        assert 0.0 <= diagnostics["confidence"] < 0.8

    def test_diagnostics_shape_is_always_present(self) -> None:
        plan = parse_description("")
        diagnostics = plan["diagnostics"]
        assert set(diagnostics) == {"recognized", "unresolved", "confidence", "warnings"}
        assert diagnostics["confidence"] == 0.0
        assert isinstance(diagnostics["unresolved"], list)

    def test_domain_assets_are_listed_in_vocabulary(self) -> None:
        vocab = list_vocabulary()
        for asset in (
            "sport_character",
            "table_tennis_table",
            "table_tennis_paddle",
            "table_tennis_ball",
        ):
            assert asset in vocab["assets"]
