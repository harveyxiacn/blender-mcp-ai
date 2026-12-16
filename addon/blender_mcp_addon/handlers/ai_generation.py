"""
AI-assisted modeling handler

Handles AI texture generation, material creation, and related commands.

Image generation is only performed when a real provider is configured:

* ``provider="local"`` + ``local_url`` -> Automatic1111/Forge compatible
  ``POST {local_url}/sdapi/v1/txt2img``
* ``provider in ("openai", "openai_compatible")`` + ``api_key`` (+ optional
  ``base_url``) -> ``POST {base_url}/images/generations``

Without a configured provider the generation commands return
``PROVIDER_NOT_CONFIGURED`` instead of fabricating blank images.
"""

import base64
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

import bpy

from .compat import set_bsdf_input
from .node_utils import find_principled_bsdf as get_principled_bsdf

# AI configuration storage
AI_CONFIG = {
    "provider": "stability",
    "api_key": None,
    "local_url": "http://127.0.0.1:7860",
    "base_url": "https://api.openai.com/v1",
    "rembg_url": None,
    "model": "sdxl-1.0",
}

_HTTP_TIMEOUT = 180


def _provider_error(feature: str) -> dict[str, Any]:
    return {
        "success": False,
        "error": {
            "code": "PROVIDER_NOT_CONFIGURED",
            "message": (
                f"{feature} requires a configured image-generation provider. "
                "Call blender_ai_config with provider='local' + local_url "
                "(Automatic1111/Forge API) or provider='openai_compatible' + api_key "
                "(+ base_url). No placeholder image was created."
            ),
        },
    }


def _provider_ready() -> bool:
    provider = AI_CONFIG.get("provider")
    if provider == "local":
        return bool(AI_CONFIG.get("local_url"))
    if provider in ("openai", "openai_compatible"):
        return bool(AI_CONFIG.get("api_key"))
    return False


def _http_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _generate_png_bytes(prompt: str, width: int, height: int, negative: str = "") -> bytes:
    """Call the configured provider and return raw image bytes (raises on failure)."""
    provider = AI_CONFIG["provider"]
    if provider == "local":
        url = AI_CONFIG["local_url"].rstrip("/") + "/sdapi/v1/txt2img"
        data = _http_json(
            url,
            {
                "prompt": prompt,
                "negative_prompt": negative,
                "width": width,
                "height": height,
                "steps": 25,
            },
        )
        images = data.get("images") or []
        if not images:
            raise RuntimeError("Local service returned no images")
        return base64.b64decode(images[0])

    base = (AI_CONFIG.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    data = _http_json(
        base + "/images/generations",
        {
            "model": AI_CONFIG.get("model") or "gpt-image-1",
            "prompt": prompt,
            "size": f"{width}x{height}",
            "n": 1,
            "response_format": "b64_json",
        },
        {"Authorization": f"Bearer {AI_CONFIG['api_key']}"},
    )
    items = data.get("data") or []
    if not items:
        raise RuntimeError("Provider returned no images")
    item = items[0]
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=_HTTP_TIMEOUT) as resp:  # noqa: S310
            return resp.read()
    raise RuntimeError("Provider response has neither b64_json nor url")


def _generate_image(prompt: str, width: int, height: int, negative: str = ""):
    """Generate, save, load and validate an image. Returns (bpy image, path)."""
    raw = _generate_png_bytes(prompt, width, height, negative)
    if not raw or len(raw) < 64:
        raise RuntimeError("Provider returned empty image data")
    path = os.path.join(tempfile.gettempdir(), f"ai_gen_{int(time.time() * 1000)}.png")
    with open(path, "wb") as fh:
        fh.write(raw)
    img = bpy.data.images.load(path)
    if img.size[0] <= 0 or img.size[1] <= 0:
        bpy.data.images.remove(img)
        raise RuntimeError("Generated file is not a valid image")
    return img, path


def handle_config(params: dict[str, Any]) -> dict[str, Any]:
    """Configure AI service"""
    global AI_CONFIG

    try:
        for key in ("provider", "api_key", "local_url", "base_url", "rembg_url", "model"):
            if params.get(key):
                AI_CONFIG[key] = params[key]

        return {
            "success": True,
            "data": {
                "provider": AI_CONFIG["provider"],
                "model": AI_CONFIG["model"],
                "local_url": AI_CONFIG["local_url"] if AI_CONFIG["provider"] == "local" else None,
                "api_key_set": bool(AI_CONFIG["api_key"]),
                "ready": _provider_ready(),
            },
        }

    except Exception as e:
        return {"success": False, "error": {"code": "CONFIG_ERROR", "message": str(e)}}


def handle_texture_generate(params: dict[str, Any]) -> dict[str, Any]:
    """AI texture generation (real provider required)"""
    prompt = params.get("prompt")
    negative = params.get("negative_prompt") or ""
    width = params.get("width") or 1024
    height = params.get("height") or 1024
    seamless = params.get("seamless", True)
    apply_to = params.get("apply_to") or ""

    if not prompt:
        return {
            "success": False,
            "error": {"code": "MISSING_PROMPT", "message": "'prompt' is required"},
        }
    if not _provider_ready():
        return _provider_error("texture_generate")

    try:
        full_prompt = prompt
        if seamless:
            full_prompt += ", seamless texture, tileable, pattern"

        img, path = _generate_image(full_prompt, width, height, negative)
        img.name = f"AI_{prompt[:20]}"

        applied = False
        if apply_to:
            obj = bpy.data.objects.get(apply_to)
            if obj and obj.type == "MESH":
                mat = bpy.data.materials.new(name=f"AI_Material_{prompt[:15]}")
                mat.use_nodes = True
                nodes = mat.node_tree.nodes
                links = mat.node_tree.links
                nodes.clear()

                output = nodes.new("ShaderNodeOutputMaterial")
                output.location = (300, 0)
                bsdf = nodes.new("ShaderNodeBsdfPrincipled")
                bsdf.location = (0, 0)
                tex_node = nodes.new("ShaderNodeTexImage")
                tex_node.location = (-300, 0)
                tex_node.image = img

                links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
                links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

                if obj.data.materials:
                    obj.data.materials[0] = mat
                else:
                    obj.data.materials.append(mat)
                applied = True

        return {
            "success": True,
            "data": {
                "image_name": img.name,
                "path": path,
                "prompt": full_prompt,
                "size": [img.size[0], img.size[1]],
                "applied_to": apply_to if applied else "",
            },
        }

    except Exception as e:
        return {"success": False, "error": {"code": "TEXTURE_GEN_ERROR", "message": str(e)}}


def handle_concept_art(params: dict[str, Any]) -> dict[str, Any]:
    """Generate concept art (real provider required)"""
    prompt = params.get("prompt")
    style = params.get("style") or "realistic"
    aspect_ratio = params.get("aspect_ratio") or "16:9"

    if not prompt:
        return {
            "success": False,
            "error": {"code": "MISSING_PROMPT", "message": "'prompt' is required"},
        }
    if not _provider_ready():
        return _provider_error("concept_art")

    try:
        ratio_map = {
            "16:9": (1920, 1080),
            "1:1": (1024, 1024),
            "4:3": (1024, 768),
            "9:16": (1080, 1920),
        }
        width, height = ratio_map.get(aspect_ratio, (1920, 1080))

        style_prompts = {
            "realistic": "photorealistic, detailed, high quality",
            "anime": "anime style, cel shaded, vibrant colors",
            "cartoon": "cartoon style, bold lines, stylized",
            "sketch": "pencil sketch, line art, concept art drawing",
        }
        full_prompt = f"{prompt}, {style_prompts.get(style, '')}"

        img, path = _generate_image(full_prompt, width, height)
        img.name = f"Concept_{prompt[:20]}"

        return {
            "success": True,
            "data": {
                "image_name": img.name,
                "path": path,
                "prompt": full_prompt,
                "style": style,
                "size": [img.size[0], img.size[1]],
            },
        }

    except Exception as e:
        return {"success": False, "error": {"code": "CONCEPT_ART_ERROR", "message": str(e)}}


def handle_material_from_text(params: dict[str, Any]) -> dict[str, Any]:
    """Generate material from text description"""
    description = params.get("description")
    object_name = params.get("object_name", "")
    params.get("generate_textures", True)

    obj = bpy.data.objects.get(object_name)
    if not obj:
        return {
            "success": False,
            "error": {"code": "OBJECT_NOT_FOUND", "message": f"Object not found: {object_name}"},
        }

    try:
        # Parse material description
        desc_lower = description.lower()

        # Create material
        mat = bpy.data.materials.new(name=f"AI_{description[:20]}")
        mat.use_nodes = True
        nodes = mat.node_tree.nodes

        # Get Principled BSDF
        bsdf = get_principled_bsdf(nodes)
        if not bsdf:
            bsdf = nodes.new("ShaderNodeBsdfPrincipled")

        # Set parameters based on description
        # Metals
        if any(word in desc_lower for word in ["metal", "steel", "iron", "chrome", "aluminum"]):
            bsdf.inputs["Metallic"].default_value = 1.0
            bsdf.inputs["Roughness"].default_value = 0.3

            if "rust" in desc_lower:
                bsdf.inputs["Base Color"].default_value = (0.4, 0.2, 0.1, 1.0)
                bsdf.inputs["Roughness"].default_value = 0.8
            elif "gold" in desc_lower:
                bsdf.inputs["Base Color"].default_value = (1.0, 0.766, 0.336, 1.0)
            elif "silver" in desc_lower:
                bsdf.inputs["Base Color"].default_value = (0.972, 0.960, 0.915, 1.0)
            elif "copper" in desc_lower:
                bsdf.inputs["Base Color"].default_value = (0.955, 0.637, 0.538, 1.0)
            else:
                bsdf.inputs["Base Color"].default_value = (0.8, 0.8, 0.8, 1.0)

        # Wood
        elif any(word in desc_lower for word in ["wood", "wooden", "oak", "pine"]):
            bsdf.inputs["Metallic"].default_value = 0.0
            bsdf.inputs["Roughness"].default_value = 0.7
            bsdf.inputs["Base Color"].default_value = (0.4, 0.25, 0.13, 1.0)

        # Stone
        elif any(word in desc_lower for word in ["stone", "marble", "granite", "concrete"]):
            bsdf.inputs["Metallic"].default_value = 0.0
            if "marble" in desc_lower:
                bsdf.inputs["Roughness"].default_value = 0.2
                bsdf.inputs["Base Color"].default_value = (0.95, 0.95, 0.95, 1.0)
            else:
                bsdf.inputs["Roughness"].default_value = 0.8
                bsdf.inputs["Base Color"].default_value = (0.5, 0.5, 0.5, 1.0)

        # Glass
        elif any(word in desc_lower for word in ["glass", "transparent", "crystal"]):
            bsdf.inputs["Metallic"].default_value = 0.0
            bsdf.inputs["Roughness"].default_value = 0.0
            set_bsdf_input(bsdf, "Transmission", 1.0)
            bsdf.inputs["IOR"].default_value = 1.45

        # Fabric
        elif any(word in desc_lower for word in ["fabric", "cloth", "velvet", "silk"]):
            bsdf.inputs["Metallic"].default_value = 0.0
            bsdf.inputs["Roughness"].default_value = 0.8
            bsdf.inputs["Sheen Weight"].default_value = 0.5

        # Leather
        elif any(word in desc_lower for word in ["leather"]):
            bsdf.inputs["Metallic"].default_value = 0.0
            bsdf.inputs["Roughness"].default_value = 0.6
            bsdf.inputs["Base Color"].default_value = (0.3, 0.2, 0.15, 1.0)

        # Plastic
        elif any(word in desc_lower for word in ["plastic"]):
            bsdf.inputs["Metallic"].default_value = 0.0
            bsdf.inputs["Roughness"].default_value = 0.3
            set_bsdf_input(bsdf, "Specular", 0.5)

        # Apply material
        if obj.type == "MESH":
            if obj.data.materials:
                obj.data.materials[0] = mat
            else:
                obj.data.materials.append(mat)

        return {
            "success": True,
            "data": {
                "material_name": mat.name,
                "description": description,
                "applied_to": object_name,
            },
        }

    except Exception as e:
        return {"success": False, "error": {"code": "MATERIAL_FROM_TEXT_ERROR", "message": str(e)}}


def handle_upscale(params: dict[str, Any]) -> dict[str, Any]:
    """Upscale an image using Blender's resampling (NOT AI super-resolution)."""
    image_path = params.get("image_path")
    scale = params.get("scale") or 2

    try:
        if not image_path or not os.path.exists(image_path):
            return {
                "success": False,
                "error": {"code": "IMAGE_NOT_FOUND", "message": f"Image not found: {image_path}"},
            }

        img = bpy.data.images.load(image_path)
        original_size = [img.size[0], img.size[1]]

        new_width = max(1, int(original_size[0] * scale))
        new_height = max(1, int(original_size[1] * scale))

        # Plain resampling; real AI upscaling needs an external provider.
        img.scale(new_width, new_height)

        base, _ext = os.path.splitext(image_path)
        output_path = f"{base}_x{scale}.png"
        img.filepath_raw = output_path
        img.file_format = "PNG"
        img.save()

        # Verify the written file really has the requested pixel size
        check = bpy.data.images.load(output_path, check_existing=False)
        actual = [check.size[0], check.size[1]]
        bpy.data.images.remove(check)
        if actual != [new_width, new_height]:
            return {
                "success": False,
                "error": {
                    "code": "UPSCALE_VERIFY_FAILED",
                    "message": f"Output size {actual} != expected {[new_width, new_height]}",
                },
            }

        return {
            "success": True,
            "data": {
                "input": image_path,
                "output": output_path,
                "original_size": original_size,
                "new_size": actual,
                "scale": scale,
                "method": "RESAMPLE",
                "note": "Resampled with Blender img.scale(); not AI super-resolution.",
            },
        }

    except Exception as e:
        return {"success": False, "error": {"code": "UPSCALE_ERROR", "message": str(e)}}


def handle_remove_background(params: dict[str, Any]) -> dict[str, Any]:
    """Background removal via a configured rembg-compatible HTTP service."""
    image_path = params.get("image_path")
    output_path = params.get("output_path")

    if not image_path or not os.path.exists(image_path):
        return {
            "success": False,
            "error": {"code": "IMAGE_NOT_FOUND", "message": f"Image not found: {image_path}"},
        }
    rembg_url = AI_CONFIG.get("rembg_url")
    if not rembg_url:
        return _provider_error("remove_background (set rembg_url via blender_ai_config)")

    try:
        if not output_path:
            base, _ext = os.path.splitext(image_path)
            output_path = f"{base}_nobg.png"

        with open(image_path, "rb") as fh:
            body = fh.read()
        req = urllib.request.Request(
            rembg_url,
            data=body,
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:  # noqa: S310
            out = resp.read()
        if not out or len(out) < 64:
            raise RuntimeError("Service returned empty image data")
        with open(output_path, "wb") as fh:
            fh.write(out)

        img = bpy.data.images.load(output_path)
        if img.size[0] <= 0 or img.size[1] <= 0:
            bpy.data.images.remove(img)
            raise RuntimeError("Output is not a valid image")

        return {
            "success": True,
            "data": {
                "input": image_path,
                "output": output_path,
                "image_name": img.name,
                "size": [img.size[0], img.size[1]],
            },
        }

    except Exception as e:
        return {"success": False, "error": {"code": "REMOVE_BG_ERROR", "message": str(e)}}


def handle_image_to_reference(params: dict[str, Any]) -> dict[str, Any]:
    """Generate image (real provider required) and set as reference"""
    prompt = params.get("prompt")
    as_background = params.get("as_background", False)

    if not prompt:
        return {
            "success": False,
            "error": {"code": "MISSING_PROMPT", "message": "'prompt' is required"},
        }
    if not _provider_ready():
        return _provider_error("image_to_reference")

    try:
        img, path = _generate_image(prompt, 1024, 1024)
        img.name = f"Reference_{prompt[:20]}"

        if as_background:
            world = bpy.context.scene.world
            if not world:
                world = bpy.data.worlds.new("World")
                bpy.context.scene.world = world

            world.use_nodes = True
            nodes = world.node_tree.nodes
            links = world.node_tree.links

            env_tex = nodes.new("ShaderNodeTexEnvironment")
            env_tex.image = img

            bg = nodes.get("Background")
            if bg:
                links.new(env_tex.outputs["Color"], bg.inputs["Color"])
        else:
            bpy.ops.object.empty_add(type="IMAGE", location=(0, -5, 0))
            empty = bpy.context.active_object
            empty.name = f"Reference_{prompt[:15]}"
            empty.data = img
            empty.empty_display_size = 5

        return {
            "success": True,
            "data": {
                "image_name": img.name,
                "path": path,
                "prompt": prompt,
                "as_background": as_background,
            },
        }

    except Exception as e:
        return {"success": False, "error": {"code": "REFERENCE_ERROR", "message": str(e)}}
