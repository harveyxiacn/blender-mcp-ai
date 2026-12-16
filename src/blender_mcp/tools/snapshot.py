"""
Blender MCP - Viewport Snapshot Tools

Capture viewport screenshots and render previews for multimodal AI analysis.
"""

from __future__ import annotations

import base64
import os
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from blender_mcp.server import BlenderMCPServer

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

MAX_INLINE_IMAGE_BYTES = 8 * 1024 * 1024


def _image_content(path: str | None) -> ImageContent | None:
    """Return an MCP ImageContent (base64 PNG) for *path* if readable and not huge."""
    if not path or not os.path.isfile(path):
        return None
    try:
        if os.path.getsize(path) > MAX_INLINE_IMAGE_BYTES:
            return None
        with open(path, "rb") as fh:
            data = base64.b64encode(fh.read()).decode("ascii")
    except OSError:
        return None
    return ImageContent(type="image", data=data, mimeType="image/png")


def _with_images(text: str, paths: list[str], want_image: bool) -> list[Any] | str:
    """Combine text with ImageContent blocks when images are available."""
    if not want_image:
        return text
    blocks: list[Any] = [TextContent(type="text", text=text)]
    for p in paths:
        img = _image_content(p)
        if img is not None:
            blocks.append(img)
    return blocks if len(blocks) > 1 else text


class SnapshotViewportInput(BaseModel):
    """Viewport snapshot input"""

    model_config = ConfigDict(str_strip_whitespace=True)

    width: int = Field(default=800, description="Image width in pixels", ge=64, le=3840)
    height: int = Field(default=600, description="Image height in pixels", ge=64, le=2160)
    output_path: str | None = Field(
        default=None, description="Output file path (auto-generated if omitted)"
    )
    return_image: bool = Field(
        default=True,
        description="Also return the PNG as an MCP image so multimodal models can see it",
    )


class SnapshotRenderPreviewInput(BaseModel):
    """Render preview input"""

    model_config = ConfigDict(str_strip_whitespace=True)

    width: int = Field(default=512, description="Preview render width", ge=64, le=1920)
    samples: int = Field(default=16, description="Render samples (lower=faster)", ge=1, le=128)
    output_path: str | None = Field(
        default=None, description="Output file path (auto-generated if omitted)"
    )
    return_image: bool = Field(
        default=True,
        description="Also return the PNG as an MCP image so multimodal models can see it",
    )


class SnapshotMultiviewInput(BaseModel):
    """Multi-view snapshot input"""

    model_config = ConfigDict(str_strip_whitespace=True)

    width: int = Field(default=512, description="Image width per view", ge=64, le=2048)
    height: int = Field(default=512, description="Image height per view", ge=64, le=2048)
    views: list[str] | None = Field(
        default=None,
        description="Subset of views: front, side, back, iso45 (default: all four)",
    )
    output_dir: str | None = Field(
        default=None, description="Directory for the PNGs (temp dir if omitted)"
    )
    return_image: bool = Field(
        default=True, description="Also return every view as an MCP image"
    )


def register_snapshot_tools(mcp: FastMCP, server: BlenderMCPServer) -> None:
    """Register snapshot tools"""

    @mcp.tool(
        name="blender_snapshot_viewport",
        annotations={
            "title": "Capture Viewport Snapshot",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def blender_snapshot_viewport(params: SnapshotViewportInput) -> Any:
        """Capture the 3D viewport as a PNG image. Returns the file path for multimodal AI analysis.

        Example: Capture an 800x600 screenshot of the current viewport to see the scene layout.
        """
        result = await server.execute_command(
            "snapshot",
            "viewport",
            {
                "width": params.width,
                "height": params.height,
                "output_path": params.output_path,
            },
        )

        if result.get("success"):
            data = result.get("data", {})
            path = data.get("path", "unknown")
            w = data.get("width", params.width)
            h = data.get("height", params.height)
            text = (
                f"Viewport snapshot saved: {path}\n"
                f"Resolution: {w}x{h}\n"
                f"Use this image path with a multimodal AI to analyze the scene visually."
            )
            return _with_images(text, [path], params.return_image)
        else:
            error = result.get("error", {})
            return f"Snapshot failed: {error.get('message', 'Unknown error')}"

    @mcp.tool(
        name="blender_snapshot_render_preview",
        annotations={
            "title": "Quick Render Preview",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def blender_snapshot_render_preview(params: SnapshotRenderPreviewInput) -> Any:
        """Quick render at reduced resolution for preview. Returns the file path.

        Example: Render a 512px wide preview with 16 samples to check lighting and materials.
        """
        result = await server.execute_command(
            "snapshot",
            "render_preview",
            {
                "width": params.width,
                "samples": params.samples,
                "output_path": params.output_path,
            },
        )

        if result.get("success"):
            data = result.get("data", {})
            path = data.get("path", "unknown")
            w = data.get("width", params.width)
            h = data.get("height", "auto")
            text = (
                f"Render preview saved: {path}\n"
                f"Resolution: {w}x{h}, Samples: {params.samples}\n"
                f"Use this image path to analyze materials, lighting, and composition."
            )
            return _with_images(text, [path], params.return_image)
        else:
            error = result.get("error", {})
            return f"Render preview failed: {error.get('message', 'Unknown error')}"

    @mcp.tool(
        name="blender_snapshot_multiview",
        annotations={
            "title": "Multi-view Snapshot (front/side/back/45deg)",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def blender_snapshot_multiview(params: SnapshotMultiviewInput) -> Any:
        """Render front, side, back and 45-degree views of the scene for visual self-checks.

        Returns the saved file paths and (by default) each view as an image.
        """
        result = await server.execute_command(
            "snapshot",
            "multiview",
            {
                "width": params.width,
                "height": params.height,
                "views": params.views,
                "output_dir": params.output_dir,
            },
        )

        if result.get("success"):
            data = result.get("data", {})
            files = data.get("files", [])
            lines = [f"- {f.get('view')}: {f.get('path')}" for f in files]
            text = (
                f"Multi-view snapshots saved to {data.get('output_dir')}:\n" + "\n".join(lines)
            )
            return _with_images(text, [f.get("path") for f in files], params.return_image)
        error = result.get("error", {})
        return f"Multi-view snapshot failed: {error.get('message', 'Unknown error')}"
