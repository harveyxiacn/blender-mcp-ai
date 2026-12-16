"""Prompt generation engine for the prompt-master tools.

The engine is a deterministic, dependency-free library of art-direction
profiles.  It does not call any model provider; it composes high-signal prompts
for image generators, texture generators, text-to-3D services and Blender
render workflows, and it produces matching negative prompts.

All tables are deliberately data-driven so the vocabulary can grow without
touching the composition logic.
"""

from __future__ import annotations

import random
import re
from typing import Any

# ============================================================================
# Target profiles
# ============================================================================

TARGET_PROFILES: dict[str, dict[str, Any]] = {
    "image": {
        "label": "Image generation",
        "description": "General image prompt for Midjourney, Stable Diffusion, Flux or DALL-E.",
        "tags": [
            "highly detailed",
            "sharp focus",
            "professional artwork",
            "trending on artstation",
        ],
        "negative": [
            "blurry",
            "low quality",
            "worst quality",
            "deformed",
            "distorted proportions",
            "extra limbs",
            "missing limbs",
            "duplicate subject",
            "cropped",
            "out of frame",
        ],
        "suggested_tools": [
            "blender_ai_concept_art",
            "blender_reference_pack_setup",
            "blender_ai_image_to_reference",
        ],
        "tips": [
            "Use the negative prompt; it removes the most common diffusion artifacts.",
            "For characters, add a view (front/side/three-quarter) and a lens to stabilize composition.",
        ],
    },
    "texture": {
        "label": "Seamless texture",
        "description": "Tileable PBR material sample for texture generation or Substance workflows.",
        "tags": [
            "seamless tileable texture",
            "PBR material",
            "top-down flat view",
            "evenly lit",
            "no shadows",
            "no perspective",
            "4k",
            "high detail",
        ],
        "negative": [
            "perspective",
            "object",
            "shadow",
            "vignette",
            "background clutter",
            "visible seams",
            "visible borders",
            "text",
            "watermark",
        ],
        "suggested_tools": [
            "blender_ai_texture_generate",
            "blender_procedural_material",
            "blender_material_wear",
        ],
        "tips": [
            "Seamless textures tile best when the prompt says 'top-down flat view, evenly lit'.",
            "Generate albedo first, then use the same prompt for roughness/normal variants.",
        ],
    },
    "3d_model": {
        "label": "Text-to-3D model",
        "description": "Prompt for Meshy, Tripo, Rodin or similar text-to-3D services.",
        "tags": [
            "3D model",
            "centered at origin",
            "clean topology",
            "game-ready asset",
            "single object",
            "front and three-quarter view",
            "neutral gray background",
            "no texture background",
        ],
        "negative": [
            "2D illustration",
            "flat image",
            "perspective distortion",
            "background scene",
            "multiple objects",
            "text",
            "watermark",
            "blurry",
        ],
        "suggested_tools": [
            "blender_nl_build",
            "blender_nl_plan",
            "blender_snapshot_viewport",
            "blender_export_gltf",
        ],
        "tips": [
            "Text-to-3D services respond better to shape words than to mood words.",
            "Keep one subject per prompt; generate props separately and assemble in Blender.",
        ],
    },
    "render": {
        "label": "Blender render",
        "description": "Art direction prompt for a Blender still render.",
        "tags": [
            "Blender render",
            "physically based materials",
            "ray traced reflections",
            "high sample count",
            "cinematic color grading",
            "sharp focus",
        ],
        "negative": [
            "overexposed",
            "underexposed",
            "noise",
            "fireflies",
            "banding",
            "low samples",
            "flat lighting",
            "text",
            "watermark",
        ],
        "suggested_tools": [
            "blender_nl_build",
            "blender_quick_product_shot",
            "blender_snapshot_render_preview",
        ],
        "tips": [
            "Use blender_snapshot_render_preview for a quick look before the final render.",
            "Match the render engine to the style: EEVEE for stylized/toon, Cycles for PBR/AAA.",
        ],
    },
    "animation": {
        "label": "Animation / motion",
        "description": "Motion prompt for animation or video generation.",
        "tags": [
            "smooth motion",
            "consistent character identity",
            "stable camera",
            "24 fps",
            "natural easing",
            "seamless loop",
        ],
        "negative": [
            "stuttering",
            "jitter",
            "morphing artifacts",
            "flicker",
            "identity drift",
            "warped limbs",
            "text",
            "watermark",
        ],
        "suggested_tools": [
            "blender_animation_preset_apply",
            "blender_snapshot_render_preview",
        ],
        "tips": [
            "Describe the start pose, the end pose and the motion arc, not just the subject.",
            "For loops, repeat the first and last pose in the prompt.",
        ],
    },
    "blender_brief": {
        "label": "Blender modeling brief",
        "description": "Actionable modeling brief for an AI agent or a human artist.",
        "tags": [
            "single asset",
            "clean quad topology",
            "real-world scale",
            "named material slots",
            "separate detail objects",
            "production-ready",
        ],
        "negative": [
            "vague description",
            "missing proportions",
            "missing materials",
            "unclear silhouette",
            "non-manifold geometry",
        ],
        "suggested_tools": [
            "blender_nl_build",
            "blender_nl_library",
            "blender_quality_audit_full",
        ],
        "tips": [
            "Run blender_nl_plan first, then build, then inspect with blender_snapshot_viewport.",
            "Use the acceptance checks as a self-review checklist before export.",
        ],
    },
}

TARGET_ALIASES: dict[str, str] = {
    "image": "image",
    "img": "image",
    "picture": "image",
    "concept": "image",
    "concept_art": "image",
    "concept art": "image",
    "texture": "texture",
    "material": "texture",
    "pbr": "texture",
    "seamless": "texture",
    "3d": "3d_model",
    "3d_model": "3d_model",
    "3d model": "3d_model",
    "model": "3d_model",
    "text-to-3d": "3d_model",
    "meshy": "3d_model",
    "tripo": "3d_model",
    "rodin": "3d_model",
    "render": "render",
    "blender": "render",
    "still": "render",
    "animation": "animation",
    "motion": "animation",
    "video": "animation",
    "brief": "blender_brief",
    "blender_brief": "blender_brief",
    "modeling_brief": "blender_brief",
}

# ============================================================================
# Style profiles
# ============================================================================

STYLE_PROFILES: dict[str, dict[str, Any]] = {
    "concept_art": {
        "label": "Concept art",
        "aliases": ["concept art", "concept", "illustration", "digital painting"],
        "descriptors": [
            "professional concept art",
            "strong shape language",
            "readable silhouette",
            "deliberate value grouping",
        ],
        "palette": "painterly color script with clear focal contrast",
        "quality": ["artstation trending", "highly detailed"],
        "negative": ["photograph", "flat colors"],
        "nl_style": "STYLIZED",
    },
    "photorealistic": {
        "label": "Photorealistic",
        "aliases": ["photorealistic", "photo real", "photoreal", "realistic", "写实", "真实感"],
        "descriptors": [
            "photorealistic",
            "physically based materials",
            "accurate proportions",
            "natural surface imperfections",
            "true-to-life detail",
        ],
        "palette": "natural color response, realistic white balance",
        "quality": ["8k", "ultra detailed", "sharp focus"],
        "negative": ["cartoon", "stylized", "painterly", "plastic skin"],
        "nl_style": "PBR_REALISTIC",
    },
    "cinematic": {
        "label": "Cinematic",
        "aliases": ["cinematic", "film still", "movie", "电影级", "电影感"],
        "descriptors": [
            "cinematic composition",
            "film still",
            "anamorphic lens",
            "dramatic lighting",
            "color graded",
        ],
        "palette": "teal and orange cinematic grade with rich shadows",
        "quality": ["35mm film grain", "high dynamic range", "director's cut"],
        "negative": ["flat lighting", "amateur snapshot"],
        "nl_style": "SEMI_REALISTIC",
    },
    "anime": {
        "label": "Anime",
        "aliases": ["anime", "manga", "japanese animation", "二次元", "动漫"],
        "descriptors": [
            "anime style",
            "cel-shaded",
            "clean line art",
            "expressive eyes",
            "vibrant saturated colors",
        ],
        "palette": "bright anime palette with crisp cel shadows",
        "quality": ["key visual", "studio quality", "highly detailed line art"],
        "negative": ["photorealistic", "3d render", "western cartoon"],
        "nl_style": "TOON",
    },
    "toon": {
        "label": "Toon / cartoon",
        "aliases": ["toon", "cartoon", "cel shaded", "cel-shaded", "卡通", "赛璐璐"],
        "descriptors": [
            "toon shaded",
            "bold outlines",
            "flat color blocks",
            "simplified forms",
            "graphic silhouette",
        ],
        "palette": "limited saturated palette with strong value separation",
        "quality": ["stylized 3D", "game-ready"],
        "negative": ["photorealistic", "noisy texture", "high-frequency detail"],
        "nl_style": "TOON",
    },
    "low_poly": {
        "label": "Low poly",
        "aliases": ["low poly", "lowpoly", "low-poly", "低多边形", "低模"],
        "descriptors": [
            "low poly",
            "faceted geometry",
            "flat-shaded polygons",
            "simplified forms",
            "clean silhouette",
        ],
        "palette": "bold saturated palette with strong value contrast",
        "quality": ["game-ready asset", "stylized 3D"],
        "negative": ["photorealistic", "high-frequency detail", "noisy surface"],
        "nl_style": "LOW_POLY",
    },
    "pixel_art": {
        "label": "Pixel art / voxel",
        "aliases": ["pixel art", "pixel", "8-bit", "16-bit", "voxel", "像素"],
        "descriptors": [
            "pixel art",
            "crisp pixels",
            "limited palette",
            "dithered shading",
            "readable at small scale",
        ],
        "palette": "16-color palette with deliberate dithering",
        "quality": ["sprite sheet quality", "retro game asset"],
        "negative": ["anti-aliasing", "blurry", "high resolution photo"],
        "nl_style": "PIXEL",
    },
    "sci_fi": {
        "label": "Sci-fi",
        "aliases": ["sci-fi", "scifi", "science fiction", "科幻"],
        "descriptors": [
            "sci-fi design",
            "hard-surface detailing",
            "panel lines",
            "industrial materials",
            "emissive accents",
        ],
        "palette": "cool grays with cyan and orange emissive accents",
        "quality": ["production design", "highly detailed greebles"],
        "negative": ["medieval", "organic fantasy"],
        "nl_style": "SEMI_REALISTIC",
    },
    "cyberpunk": {
        "label": "Cyberpunk",
        "aliases": ["cyberpunk", "赛博朋克"],
        "descriptors": [
            "cyberpunk",
            "neon signage",
            "rain-slick surfaces",
            "dense urban detail",
            "reflective chrome",
        ],
        "palette": "high-contrast magenta and cyan neon over deep blue shadows",
        "quality": ["cinematic", "volumetric fog"],
        "negative": ["daylight", "rustic", "pastoral"],
        "nl_style": "STYLIZED",
    },
    "fantasy": {
        "label": "Fantasy",
        "aliases": ["fantasy", "fantasy art", "奇幻", "魔幻"],
        "descriptors": [
            "fantasy art",
            "ornate handcrafted detailing",
            "weathered materials",
            "mythic atmosphere",
            "painterly finish",
        ],
        "palette": "earthy base palette with jewel-toned accents",
        "quality": ["epic scale", "highly detailed"],
        "negative": ["modern", "sci-fi", "industrial"],
        "nl_style": "STYLIZED",
    },
    "dark_fantasy": {
        "label": "Dark fantasy",
        "aliases": ["dark fantasy", "gothic", "grimdark", "黑暗奇幻", "哥特"],
        "descriptors": [
            "dark fantasy",
            "gothic detailing",
            "desaturated shadows",
            "ritualistic ornament",
            "ominous atmosphere",
        ],
        "palette": "desaturated grays and blacks with blood-red accents",
        "quality": ["moody", "highly detailed"],
        "negative": ["cheerful", "pastel", "sunny"],
        "nl_style": "SEMI_REALISTIC",
    },
    "claymation": {
        "label": "Claymation",
        "aliases": ["claymation", "clay", "stop motion", "plasticine", "黏土", "定格"],
        "descriptors": [
            "claymation",
            "soft clay texture",
            "visible fingerprints",
            "matte finish",
            "miniature set",
        ],
        "palette": "warm pastel plasticine palette",
        "quality": ["handmade", "practical miniature"],
        "negative": ["photorealistic", "metal", "sharp edges"],
        "nl_style": "STYLIZED",
    },
    "watercolor": {
        "label": "Watercolor",
        "aliases": ["watercolor", "water colour", "aquarelle", "水彩"],
        "descriptors": [
            "watercolor illustration",
            "soft washes",
            "paper texture",
            "loose brush strokes",
            "bleeding pigment",
        ],
        "palette": "translucent layered washes",
        "quality": ["hand-painted", "delicate detail"],
        "negative": ["3d render", "hard edges", "digital vector"],
        "nl_style": "HAND_PAINTED",
    },
    "isometric": {
        "label": "Isometric diorama",
        "aliases": ["isometric", "diorama", "orthographic", "等距", "微缩"],
        "descriptors": [
            "isometric view",
            "orthographic projection",
            "toy-like diorama",
            "clean geometry",
            "self-contained scene",
        ],
        "palette": "bright toy-like palette with crisp ambient occlusion",
        "quality": ["game asset", "miniature world"],
        "negative": ["perspective distortion", "photorealistic"],
        "nl_style": "LOW_POLY",
    },
    "product": {
        "label": "Product shot",
        "aliases": ["product", "product photography", "packshot", "产品"],
        "descriptors": [
            "product photography",
            "studio backdrop",
            "precise materials",
            "soft reflections",
            "commercial finish",
        ],
        "palette": "clean neutral backdrop with true material color",
        "quality": ["advertising quality", "ultra sharp"],
        "negative": ["cluttered background", "harsh shadows", "cheap plastic"],
        "nl_style": "PBR_REALISTIC",
    },
    "3d_render": {
        "label": "3D render",
        "aliases": ["3d render", "octane", "blender render", "3d渲染"],
        "descriptors": [
            "3D render",
            "ray traced reflections",
            "subsurface scattering",
            "ambient occlusion",
            "high polygon count",
        ],
        "palette": "physically based color with controlled highlights",
        "quality": ["octane render", "8k", "ultra detailed"],
        "negative": ["flat illustration", "2d", "low poly"],
        "nl_style": "PBR_REALISTIC",
    },
    "hand_painted": {
        "label": "Hand painted",
        "aliases": ["hand painted", "hand-painted", "painterly", "手绘"],
        "descriptors": [
            "hand-painted textures",
            "visible painterly strokes",
            "stylized lighting",
            "warm color harmony",
        ],
        "palette": "warm painterly palette with soft transitions",
        "quality": ["stylized game asset", "handcrafted"],
        "negative": ["photorealistic", "procedural noise"],
        "nl_style": "HAND_PAINTED",
    },
    "stylized": {
        "label": "Stylized",
        "aliases": ["stylized", "stylised", "风格化"],
        "descriptors": [
            "stylized",
            "exaggerated proportions",
            "graphic shapes",
            "clean color blocking",
            "appealing silhouette",
        ],
        "palette": "saturated color blocking with clear value hierarchy",
        "quality": ["game-ready", "appealing shape design"],
        "negative": ["photorealistic", "uncanny"],
        "nl_style": "STYLIZED",
    },
}

# ============================================================================
# Lighting, composition, materials, backgrounds, palettes
# ============================================================================

LIGHTING_PROFILES: dict[str, dict[str, Any]] = {
    "studio": {
        "label": "Studio",
        "aliases": ["studio", "softbox", "product lighting", "棚拍", "影棚"],
        "descriptor": "soft three-point studio lighting with a large softbox key and subtle rim light",
    },
    "golden_hour": {
        "label": "Golden hour",
        "aliases": ["golden hour", "sunset", "sunrise", "黄昏", "日落"],
        "descriptor": "warm golden-hour sunlight with long shadows and atmospheric haze",
    },
    "dramatic": {
        "label": "Dramatic",
        "aliases": ["dramatic", "chiaroscuro", "moody", "戏剧性"],
        "descriptor": "dramatic chiaroscuro lighting with a strong key light and deep shadows",
    },
    "neon": {
        "label": "Neon",
        "aliases": ["neon", "霓虹", "赛博灯光"],
        "descriptor": "neon rim lighting with magenta and cyan practical lights and wet reflections",
    },
    "overcast": {
        "label": "Overcast",
        "aliases": ["overcast", "cloudy", "diffuse", "阴天"],
        "descriptor": "soft overcast daylight with diffuse shadows and muted contrast",
    },
    "moonlight": {
        "label": "Moonlight",
        "aliases": ["moonlight", "night", "moon", "月光", "夜晚"],
        "descriptor": "cool moonlight with blue ambient fill and high contrast",
    },
    "candle": {
        "label": "Candlelight",
        "aliases": ["candle", "firelight", "warm light", "烛光"],
        "descriptor": "warm candlelight with flickering orange highlights and deep falloff",
    },
    "flat": {
        "label": "Flat",
        "aliases": ["flat", "even lighting", "no shadows", "平光"],
        "descriptor": "even flat lighting with minimal shadows and clear silhouettes",
    },
    "rim": {
        "label": "Rim light",
        "aliases": ["rim light", "backlight", "轮廓光", "逆光"],
        "descriptor": "strong rim light separating the subject from the background",
    },
}

COMPOSITION_PROFILES: dict[str, dict[str, Any]] = {
    "three_quarter": {
        "label": "Three-quarter view",
        "aliases": ["three quarter", "3/4 view", "three-quarter", "四分之三"],
        "descriptor": "three-quarter front view, eye-level camera, 50mm lens",
    },
    "front": {
        "label": "Front view",
        "aliases": ["front view", "front", "正面"],
        "descriptor": "front view, centered composition, orthographic projection",
    },
    "side": {
        "label": "Side view",
        "aliases": ["side view", "profile", "侧面"],
        "descriptor": "side profile view, orthographic projection",
    },
    "top_down": {
        "label": "Top-down",
        "aliases": ["top down", "top-down", "flat lay", "俯视"],
        "descriptor": "top-down view, flat lay composition",
    },
    "close_up": {
        "label": "Close-up",
        "aliases": ["close up", "close-up", "detail shot", "特写"],
        "descriptor": "close-up detail shot, shallow depth of field, 85mm lens",
    },
    "wide": {
        "label": "Wide shot",
        "aliases": ["wide", "establishing", "全景"],
        "descriptor": "wide establishing shot, 24mm lens, strong foreground-background separation",
    },
    "low_angle": {
        "label": "Low angle",
        "aliases": ["low angle", "hero shot", "仰视"],
        "descriptor": "low-angle hero shot, 35mm lens, dramatic perspective",
    },
    "isometric": {
        "label": "Isometric",
        "aliases": ["isometric", "orthographic", "等距"],
        "descriptor": "isometric view, 30-degree elevation, orthographic projection",
    },
    "portrait": {
        "label": "Portrait",
        "aliases": ["portrait", "bust", "肖像"],
        "descriptor": "portrait framing, 85mm lens, shallow depth of field",
    },
    "diorama": {
        "label": "Diorama",
        "aliases": ["diorama", "miniature", "微缩"],
        "descriptor": "miniature diorama composition with a tilt-shift effect",
    },
}

MATERIAL_PROFILES: dict[str, dict[str, Any]] = {
    "wood": {
        "label": "Wood",
        "aliases": ["wood", "wooden", "木", "木质"],
        "descriptor": "natural wood grain with visible pores and warm tonal variation",
    },
    "metal": {
        "label": "Metal",
        "aliases": ["metal", "steel", "iron", "金属"],
        "descriptor": "brushed metal with anisotropic highlights and subtle scratches",
    },
    "gold": {
        "label": "Gold",
        "aliases": ["gold", "golden", "金"],
        "descriptor": "polished gold with warm specular highlights",
    },
    "stone": {
        "label": "Stone",
        "aliases": ["stone", "rock", "石"],
        "descriptor": "rough stone with chipped edges and mineral speckles",
    },
    "fabric": {
        "label": "Fabric",
        "aliases": ["fabric", "cloth", "textile", "布"],
        "descriptor": "woven fabric with visible fibers and soft folds",
    },
    "glass": {
        "label": "Glass",
        "aliases": ["glass", "transparent", "玻璃"],
        "descriptor": "clear glass with refractions, caustics and crisp reflections",
    },
    "skin": {
        "label": "Skin",
        "aliases": ["skin", "skin texture", "皮肤"],
        "descriptor": "realistic skin with subsurface scattering and fine pores",
    },
    "leather": {
        "label": "Leather",
        "aliases": ["leather", "皮革"],
        "descriptor": "worn leather with creases and edge wear",
    },
    "emissive": {
        "label": "Emissive",
        "aliases": ["emissive", "glowing", "neon", "发光", "霓虹"],
        "descriptor": "emissive surfaces with bloom and volumetric glow",
    },
    "ceramic": {
        "label": "Ceramic",
        "aliases": ["ceramic", "porcelain", "陶瓷"],
        "descriptor": "glazed ceramic with soft specular highlights",
    },
    "plastic": {
        "label": "Plastic",
        "aliases": ["plastic", "塑料"],
        "descriptor": "clean injection-molded plastic with subtle seams",
    },
}

BACKGROUND_PROFILES: dict[str, dict[str, Any]] = {
    "neutral": {
        "label": "Neutral gray",
        "aliases": ["neutral", "gray", "grey", "灰底"],
        "descriptor": "clean neutral gray background",
    },
    "white": {
        "label": "White",
        "aliases": ["white", "white background", "白底"],
        "descriptor": "seamless white background",
    },
    "black": {
        "label": "Black",
        "aliases": ["black", "black background", "黑底"],
        "descriptor": "seamless black background",
    },
    "transparent": {
        "label": "Transparent",
        "aliases": ["transparent", "alpha", "cutout", "透明"],
        "descriptor": "transparent background, alpha cutout",
    },
    "environment": {
        "label": "Environment",
        "aliases": ["environment", "scene", "background scene", "环境"],
        "descriptor": "detailed environment background with atmospheric depth",
    },
    "gradient": {
        "label": "Gradient",
        "aliases": ["gradient", "backdrop", "渐变"],
        "descriptor": "soft gradient backdrop with a subtle vignette",
    },
}

PALETTE_PROFILES: dict[str, dict[str, Any]] = {
    "warm": {
        "label": "Warm",
        "aliases": ["warm", "暖色"],
        "descriptor": "warm palette of amber, terracotta and cream",
    },
    "cool": {
        "label": "Cool",
        "aliases": ["cool", "冷色"],
        "descriptor": "cool palette of slate blue, teal and silver",
    },
    "vibrant": {
        "label": "Vibrant",
        "aliases": ["vibrant", "saturated", "鲜艳"],
        "descriptor": "vibrant saturated palette with punchy accents",
    },
    "muted": {
        "label": "Muted",
        "aliases": ["muted", "desaturated", "低饱和"],
        "descriptor": "muted desaturated palette with soft contrast",
    },
    "monochrome": {
        "label": "Monochrome",
        "aliases": ["monochrome", "grayscale", "单色"],
        "descriptor": "monochrome palette with a full value range",
    },
    "pastel": {
        "label": "Pastel",
        "aliases": ["pastel", "粉彩"],
        "descriptor": "soft pastel palette with gentle transitions",
    },
    "high_contrast": {
        "label": "High contrast",
        "aliases": ["high contrast", "dramatic color", "高对比"],
        "descriptor": "high-contrast palette with deep shadows and bright highlights",
    },
    "earthy": {
        "label": "Earthy",
        "aliases": ["earthy", "natural", "大地色"],
        "descriptor": "earthy palette of ochre, moss and umber",
    },
    "neon": {
        "label": "Neon",
        "aliases": ["neon", "fluorescent", "霓虹色"],
        "descriptor": "neon palette of magenta, cyan and acid green",
    },
}

UNIVERSAL_NEGATIVE = [
    "blurry",
    "low quality",
    "worst quality",
    "deformed",
    "distorted proportions",
    "extra limbs",
    "missing limbs",
    "duplicate",
    "cropped",
    "text",
    "watermark",
    "signature",
    "logo",
    "jpeg artifacts",
    "oversaturated",
]

_LIGHTING_ROTATION = [
    "studio",
    "golden_hour",
    "dramatic",
    "neon",
    "overcast",
    "rim",
    "moonlight",
    "candle",
]
_COMPOSITION_ROTATION = [
    "three_quarter",
    "front",
    "close_up",
    "wide",
    "low_angle",
    "top_down",
    "side",
    "isometric",
]

# Style/target-appropriate defaults so a cinematic prompt does not receive
# flat studio lighting and a texture is not framed as a three-quarter view.
_STYLE_DEFAULT_LIGHTING: dict[str, str] = {
    "cinematic": "dramatic",
    "dark_fantasy": "moonlight",
    "fantasy": "golden_hour",
    "cyberpunk": "neon",
    "sci_fi": "rim",
    "low_poly": "flat",
    "pixel_art": "flat",
    "isometric": "flat",
    "anime": "studio",
    "toon": "flat",
    "watercolor": "overcast",
    "claymation": "studio",
    "product": "studio",
    "photorealistic": "studio",
    "3d_render": "studio",
}
_STYLE_DEFAULT_COMPOSITION: dict[str, str] = {
    "isometric": "isometric",
    "product": "three_quarter",
    "pixel_art": "front",
    "low_poly": "three_quarter",
}
_TARGET_DEFAULT_COMPOSITION: dict[str, str] = {
    "texture": "top_down",
    "3d_model": "three_quarter",
    "render": "three_quarter",
    "animation": "wide",
    "blender_brief": "three_quarter",
    "image": "three_quarter",
}


def _default_lighting_for(style_key: str) -> str:
    return _STYLE_DEFAULT_LIGHTING.get(style_key, "studio")


def _default_composition_for(style_key: str, target_key: str) -> str:
    return _STYLE_DEFAULT_COMPOSITION.get(
        style_key, _TARGET_DEFAULT_COMPOSITION.get(target_key, "three_quarter")
    )


# ============================================================================
# Helpers
# ============================================================================


def _normalize_key(value: str) -> str:
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def _resolve_choice(
    value: str | None,
    aliases: dict[str, str],
    default: str,
) -> tuple[str, str | None]:
    """Resolve a user string to a canonical key.

    Returns ``(key, unused_text)``.  Unknown values are returned as unused text
    so callers can append them verbatim rather than silently dropping them.
    """
    if not value:
        return default, None
    key = _normalize_key(value)
    if key in aliases:
        return aliases[key], None
    return default, value.strip()


def _build_alias_map(profiles: dict[str, dict[str, Any]]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for key, profile in profiles.items():
        mapping[_normalize_key(key)] = key
        for alias in profile.get("aliases", []):
            mapping[_normalize_key(alias)] = key
    return mapping


_TARGET_MAP = _build_alias_map({key: {"aliases": [key]} for key in TARGET_PROFILES})
_TARGET_MAP.update({_normalize_key(alias): key for alias, key in TARGET_ALIASES.items()})
_STYLE_MAP = _build_alias_map(STYLE_PROFILES)
_LIGHTING_MAP = _build_alias_map(LIGHTING_PROFILES)
_COMPOSITION_MAP = _build_alias_map(COMPOSITION_PROFILES)
_MATERIAL_MAP = _build_alias_map(MATERIAL_PROFILES)
_BACKGROUND_MAP = _build_alias_map(BACKGROUND_PROFILES)
_PALETTE_MAP = _build_alias_map(PALETTE_PROFILES)


def _merge_negative(*groups: list[str] | None) -> str:
    seen: set[str] = set()
    merged: list[str] = []
    for group in groups:
        for raw_item in group or []:
            for item in str(raw_item).split(","):
                cleaned = item.strip()
                if not cleaned:
                    continue
                key = cleaned.lower()
                if key in seen:
                    continue
                seen.add(key)
                merged.append(cleaned)
    return ", ".join(merged)


def _join_parts(parts: list[str]) -> str:
    seen: set[str] = set()
    cleaned_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        for fragment in str(part).split(","):
            fragment = fragment.strip()
            if not fragment:
                continue
            key = fragment.lower()
            if key in seen:
                continue
            seen.add(key)
            cleaned_parts.append(fragment)
    return ", ".join(cleaned_parts)


def _contains_any(text: str, phrases: list[str]) -> bool:
    lowered = text.lower()
    return any(phrase.lower() in lowered for phrase in phrases)


def _detect_style_from_text(text: str) -> str | None:
    for key, profile in STYLE_PROFILES.items():
        aliases = [key, *profile.get("aliases", [])]
        if _contains_any(text, aliases):
            return key
    return None


def _target_subject(subject: str, target: str) -> str:
    cleaned = subject.strip().rstrip(".,;")
    lowered = cleaned.lower()
    if target == "texture" and "texture" not in lowered:
        return f"seamless tileable {cleaned} texture"
    if target == "3d_model" and "3d model" not in lowered:
        return f"3D model of {cleaned}"
    if target == "blender_brief" and "create" not in lowered:
        return f"Create {cleaned} in Blender"
    return cleaned


def _style_profile(style_key: str) -> dict[str, Any]:
    return STYLE_PROFILES.get(style_key, STYLE_PROFILES["concept_art"])


def _compose_prompt(
    subject: str,
    target: str,
    style_key: str,
    details: str | None,
    material_key: str,
    lighting_key: str,
    composition_key: str,
    background_key: str | None,
    palette_key: str | None,
    extra_style: str | None,
) -> tuple[str, dict[str, Any]]:
    target_profile = TARGET_PROFILES[target]
    style_profile = _style_profile(style_key)

    material_text = MATERIAL_PROFILES[material_key]["descriptor"] if material_key else ""
    lighting_text = LIGHTING_PROFILES[lighting_key]["descriptor"]
    composition_text = COMPOSITION_PROFILES[composition_key]["descriptor"]
    background_text = BACKGROUND_PROFILES[background_key]["descriptor"] if background_key else ""
    palette_text = PALETTE_PROFILES[palette_key]["descriptor"] if palette_key else ""
    if not palette_text:
        palette_text = str(style_profile.get("palette", ""))

    parts: list[str] = [_target_subject(subject, target)]
    if extra_style:
        parts.append(extra_style)
    parts.extend(style_profile["descriptors"])
    if details:
        parts.append(details)
    parts.extend(
        [
            material_text,
            palette_text,
            lighting_text,
            composition_text,
            background_text,
        ]
    )
    parts.extend(target_profile["tags"])
    parts.extend(style_profile.get("quality", []))

    structure = {
        "subject": subject,
        "target": target,
        "style": style_key,
        "style_label": style_profile["label"],
        "style_descriptors": list(style_profile["descriptors"]),
        "details": details,
        "material": material_text or None,
        "lighting": lighting_text,
        "composition": composition_text,
        "palette": palette_text or None,
        "background": background_text or None,
        "target_tags": list(target_profile["tags"]),
        "quality_tags": list(style_profile.get("quality", [])),
    }
    return _join_parts(parts), structure


def _brief_text(
    subject: str,
    style_key: str,
    details: str | None,
    material_key: str,
    lighting_key: str,
    composition_key: str,
    background_key: str | None,
    palette_key: str | None,
) -> str:
    """Build a prose modeling brief for the ``blender_brief`` target."""
    style_profile = _style_profile(style_key)
    material_text = (
        MATERIAL_PROFILES[material_key]["descriptor"] if material_key else "primary material"
    )
    lighting_text = LIGHTING_PROFILES[lighting_key]["descriptor"]
    composition_text = COMPOSITION_PROFILES[composition_key]["descriptor"]
    palette_text = PALETTE_PROFILES[palette_key]["descriptor"] if palette_key else ""
    if not palette_text:
        palette_text = str(style_profile.get("palette", ""))
    background_text = BACKGROUND_PROFILES[background_key]["descriptor"] if background_key else ""

    lines = [
        f"Create {subject} in Blender as a {style_profile['label']} asset.",
        f"Shape language: {'; '.join(style_profile['descriptors'])}.",
        f"Materials: {material_text}.",
    ]
    if details:
        lines.append(f"Required details: {details}.")
    if palette_text:
        lines.append(f"Palette: {palette_text}.")
    lines.extend(
        [
            f"Lighting: {lighting_text}.",
            f"Camera: {composition_text}.",
            "Topology: clean quad-dominant topology, applied transforms, real-world scale.",
            "Acceptance checks: silhouette reads at thumbnail size; material slots are named; "
            "no non-manifold geometry; object has a stable origin at the floor contact point.",
        ]
    )
    if background_text:
        lines.append(f"Presentation: {background_text}.")
    return " ".join(lines)


# ============================================================================
# Public API
# ============================================================================


def generate_prompt(
    subject: str,
    *,
    target: str = "image",
    style: str | None = None,
    details: str | None = None,
    material: str | None = None,
    lighting: str | None = None,
    composition: str | None = None,
    background: str | None = None,
    palette: str | None = None,
    negative: str | None = None,
    variations: int = 1,
    seed: int | None = None,
) -> dict[str, Any]:
    """Generate one or more art-direction prompts.

    Args:
        subject: What the prompt is about.
        target: ``image``, ``texture``, ``3d_model``, ``render``, ``animation``
            or ``blender_brief`` (aliases accepted).
        style: Style preset name or alias (``low_poly``, ``anime``, ...).
        details: Extra free-form details appended verbatim.
        material: Material preset name or alias.
        lighting: Lighting preset name or alias.
        composition: Composition preset name or alias.
        background: Background preset name or alias.
        palette: Palette preset name or alias.
        negative: Extra negative terms.
        variations: Number of prompt variants (1-8).
        seed: Seed for deterministic variant selection.

    Returns:
        A JSON-serialisable dict with ``prompt``, ``negative_prompt``,
        ``variants``, ``structure`` and tool suggestions.
    """
    subject = (subject or "").strip()
    if not subject:
        raise ValueError("subject must not be empty")

    target_key, target_unused = _resolve_choice(target, _TARGET_MAP, "image")
    style_key, style_unused = _resolve_choice(style, _STYLE_MAP, "concept_art")
    lighting_key, lighting_unused = _resolve_choice(
        lighting, _LIGHTING_MAP, _default_lighting_for(style_key)
    )
    composition_key, composition_unused = _resolve_choice(
        composition, _COMPOSITION_MAP, _default_composition_for(style_key, target_key)
    )
    material_key, material_unused = _resolve_choice(material, _MATERIAL_MAP, "wood")
    background_key, background_unused = _resolve_choice(background, _BACKGROUND_MAP, "neutral")
    palette_key, palette_unused = _resolve_choice(palette, _PALETTE_MAP, "warm")

    if material is None:
        material_key = ""
    if background is None:
        background_key = ""
    if palette is None:
        palette_key = ""

    extra_style = ", ".join(
        value
        for value in (
            style_unused,
            material_unused,
            lighting_unused,
            composition_unused,
            background_unused,
            palette_unused,
        )
        if value
    )

    target_profile = TARGET_PROFILES[target_key]
    style_profile = _style_profile(style_key)
    variations = max(1, min(8, int(variations or 1)))
    rng = random.Random(seed if seed is not None else 20260318)

    variant_specs: list[tuple[str, str, str]] = []
    variant_specs.append(("default", lighting_key, composition_key))
    for index in range(1, variations):
        variant_lighting = lighting_key
        variant_composition = composition_key
        if lighting is None:
            variant_lighting = (
                _LIGHTING_ROTATION[
                    (_LIGHTING_ROTATION.index(lighting_key) + index) % len(_LIGHTING_ROTATION)
                ]
                if lighting_key in _LIGHTING_ROTATION
                else rng.choice(_LIGHTING_ROTATION)
            )
        if composition is None:
            variant_composition = (
                _COMPOSITION_ROTATION[
                    (_COMPOSITION_ROTATION.index(composition_key) + index)
                    % len(_COMPOSITION_ROTATION)
                ]
                if composition_key in _COMPOSITION_ROTATION
                else rng.choice(_COMPOSITION_ROTATION)
            )
        variant_specs.append((f"variant_{index + 1}", variant_lighting, variant_composition))

    variants: list[dict[str, Any]] = []
    for label, variant_lighting, variant_composition in variant_specs:
        if target_key == "blender_brief":
            prompt_text = _brief_text(
                subject,
                style_key,
                details,
                material_key,
                variant_lighting,
                variant_composition,
                background_key,
                palette_key,
            )
        else:
            prompt_text, _ = _compose_prompt(
                subject,
                target_key,
                style_key,
                details,
                material_key,
                variant_lighting,
                variant_composition,
                background_key,
                palette_key,
                extra_style,
            )
        variants.append(
            {
                "label": label,
                "lighting": variant_lighting,
                "composition": variant_composition,
                "prompt": prompt_text,
            }
        )

    prompt, structure = _compose_prompt(
        subject,
        target_key,
        style_key,
        details,
        material_key,
        lighting_key,
        composition_key,
        background_key,
        palette_key,
        extra_style,
    )
    if target_key == "blender_brief":
        prompt = _brief_text(
            subject,
            style_key,
            details,
            material_key,
            lighting_key,
            composition_key,
            background_key,
            palette_key,
        )

    negative_prompt = _merge_negative(
        UNIVERSAL_NEGATIVE,
        target_profile.get("negative"),
        style_profile.get("negative"),
        [negative] if negative else None,
    )

    return {
        "target": target_key,
        "target_label": target_profile["label"],
        "style": style_key,
        "style_label": style_profile["label"],
        "subject": subject,
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "variants": variants,
        "structure": structure,
        "suggested_tools": list(target_profile.get("suggested_tools", [])),
        "tips": list(target_profile.get("tips", [])),
        "unused_terms": [
            value
            for value in (
                target_unused,
                style_unused,
                material_unused,
                lighting_unused,
                composition_unused,
                background_unused,
                palette_unused,
            )
            if value
        ],
    }


def enhance_prompt(
    prompt: str,
    *,
    target: str = "image",
    style: str | None = None,
    lighting: str | None = None,
    composition: str | None = None,
    details: str | None = None,
    negative: str | None = None,
) -> dict[str, Any]:
    """Add missing art-direction structure to an existing prompt."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("prompt must not be empty")

    target_key, _ = _resolve_choice(target, _TARGET_MAP, "image")
    detected_style = _detect_style_from_text(prompt)
    style_key, style_unused = _resolve_choice(style, _STYLE_MAP, detected_style or "concept_art")
    if style is None and detected_style:
        style_key = detected_style

    lighting_key, _ = _resolve_choice(lighting, _LIGHTING_MAP, _default_lighting_for(style_key))
    composition_key, _ = _resolve_choice(
        composition, _COMPOSITION_MAP, _default_composition_for(style_key, target_key)
    )

    target_profile = TARGET_PROFILES[target_key]
    style_profile = _style_profile(style_key)
    additions: list[str] = []
    changes: list[str] = []

    for descriptor in style_profile["descriptors"]:
        if descriptor.lower() not in prompt.lower():
            additions.append(descriptor)
            changes.append(f"added style descriptor: {descriptor}")

    if details:
        additions.append(details)
        changes.append("added supplied details")

    if lighting is None:
        additions.append(LIGHTING_PROFILES[lighting_key]["descriptor"])
        changes.append("added default lighting direction")
    else:
        additions.append(LIGHTING_PROFILES[lighting_key]["descriptor"])
        changes.append(f"set lighting: {lighting_key}")

    if composition is None:
        additions.append(COMPOSITION_PROFILES[composition_key]["descriptor"])
        changes.append("added default composition")
    else:
        additions.append(COMPOSITION_PROFILES[composition_key]["descriptor"])
        changes.append(f"set composition: {composition_key}")

    additions.extend(target_profile["tags"])
    additions.extend(style_profile.get("quality", []))
    if style_unused:
        additions.append(style_unused)

    enhanced = _join_parts([prompt, *additions])
    negative_prompt = _merge_negative(
        UNIVERSAL_NEGATIVE,
        target_profile.get("negative"),
        style_profile.get("negative"),
        [negative] if negative else None,
    )

    return {
        "original": prompt,
        "enhanced": enhanced,
        "target": target_key,
        "style": style_key,
        "negative_prompt": negative_prompt,
        "changes": changes,
        "suggested_tools": list(target_profile.get("suggested_tools", [])),
    }


def prompt_library() -> dict[str, Any]:
    """Return the full prompt vocabulary for discovery."""
    return {
        "targets": {
            key: {
                "label": profile["label"],
                "description": profile["description"],
                "negative": profile["negative"],
                "suggested_tools": profile["suggested_tools"],
            }
            for key, profile in TARGET_PROFILES.items()
        },
        "styles": {
            key: {
                "label": profile["label"],
                "aliases": profile["aliases"],
                "descriptors": profile["descriptors"],
                "nl_style": profile["nl_style"],
            }
            for key, profile in STYLE_PROFILES.items()
        },
        "lighting": {
            key: {"label": profile["label"], "aliases": profile["aliases"]}
            for key, profile in LIGHTING_PROFILES.items()
        },
        "composition": {
            key: {"label": profile["label"], "aliases": profile["aliases"]}
            for key, profile in COMPOSITION_PROFILES.items()
        },
        "materials": {
            key: {"label": profile["label"], "aliases": profile["aliases"]}
            for key, profile in MATERIAL_PROFILES.items()
        },
        "backgrounds": {
            key: {"label": profile["label"], "aliases": profile["aliases"]}
            for key, profile in BACKGROUND_PROFILES.items()
        },
        "palettes": {
            key: {"label": profile["label"], "aliases": profile["aliases"]}
            for key, profile in PALETTE_PROFILES.items()
        },
        "examples": [
            "blender_prompt_generate(subject='a weathered treasure chest', "
            "target='3d_model', style='low_poly', material='wood', variations=3)",
            "blender_prompt_generate(subject='mossy stone wall', target='texture', "
            "style='photorealistic', material='stone', palette='earthy')",
            "blender_prompt_enhance(prompt='a robot in a forest', target='render', "
            "style='cinematic', lighting='dramatic')",
            "blender_prompt_to_modeling_brief(subject='a cozy cottage', "
            "style='low_poly', auto_build=True)",
        ],
    }


def style_to_blender_style(style_key: str) -> str:
    """Map a prompt style key to the parser/addon style enum."""
    return str(_style_profile(style_key).get("nl_style", "STYLIZED"))


def normalize_style_key(style: str | None) -> str:
    """Resolve a style name/alias to a canonical style key."""
    key, _unused = _resolve_choice(style, _STYLE_MAP, "concept_art")
    return key


def normalize_target_key(target: str | None) -> str:
    """Resolve a target name/alias to a canonical target key."""
    key, _unused = _resolve_choice(target, _TARGET_MAP, "image")
    return key
