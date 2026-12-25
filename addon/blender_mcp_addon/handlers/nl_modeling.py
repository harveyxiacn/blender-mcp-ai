"""
Natural-language modeling handler.

Receives a JSON build plan produced by ``blender_mcp.nl_parser`` and turns it
into real Blender geometry.  The handler never calls an external service and
does not use ``bpy.ops`` for mesh creation, so it is safe to run from the addon
socket thread via Blender's timer callback.

Plan shape (produced server-side)::

    {
      "style": "LOW_POLY",
      "seed": 20260318,
      "objects": [
        {"asset": "tree", "count": 3, "color_rgb": [0.2, 0.5, 0.2],
         "material": "wood", "scale": [1, 1, 1], "layout": "row",
         "spacing": 3.5, "placement": "ground", "anchor": null},
        ...
      ],
      "scene": {"ground": true, "lighting": true, "camera": false}
    }

Every asset is assembled from a small primitive recipe.  This keeps the result
predictable and editable (each object is a single mesh with named material
slots) while still producing recognisable tables, trees, cars and characters.
"""

from __future__ import annotations

import math
import random
from typing import Any

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

from .compat import ensure_object_mode
from .node_utils import find_principled_bsdf

# ============================================================================
# Asset recipes
# ============================================================================
#
# Part keys:
#   shape     cube | uvsphere | icosphere | cone | cylinder | torus
#   loc       local offset (meters, asset origin at the ground contact point)
#   scale     local scale applied to the unit primitive
#   rot       local rotation in degrees (XYZ)
#   material  primary | secondary | accent | wood | metal | dark | foliage |
#             glass | stone | fabric | emissive | white | skin | screen
#   segments  optional segment override for spheres/cones/cylinders
#   rings     optional ring count for uvspheres
#   subdiv    optional subdivision count for icospheres
#
# All recipes are centred on X/Y and built so that y=0 is the "front" side
# (Blender's -Y is front, matching the project's Unity export convention).

ASSET_RECIPES: dict[str, dict[str, Any]] = {
    "cube": {
        "default_color": [0.55, 0.60, 0.68],
        "parts": [{"shape": "cube", "scale": [1, 1, 1]}],
    },
    "sphere": {
        "default_color": [0.55, 0.62, 0.75],
        "parts": [{"shape": "uvsphere", "scale": [1, 1, 1]}],
    },
    "cylinder": {
        "default_color": [0.58, 0.60, 0.64],
        "parts": [{"shape": "cylinder", "scale": [0.5, 0.5, 1.0]}],
    },
    "cone": {
        "default_color": [0.65, 0.58, 0.48],
        "parts": [{"shape": "cone", "scale": [0.6, 0.6, 1.0]}],
    },
    "torus": {
        "default_color": [0.70, 0.55, 0.35],
        "parts": [{"shape": "torus", "scale": [1, 1, 1]}],
    },
    "plane": {
        "default_color": [0.55, 0.60, 0.55],
        "parts": [{"shape": "cube", "scale": [2.0, 2.0, 0.02], "material": "primary"}],
    },
    "generic": {
        "default_color": [0.58, 0.62, 0.70],
        "parts": [{"shape": "cube", "scale": [1, 1, 1]}],
    },
    # ------------------------------------------------------------------
    # Furniture
    # ------------------------------------------------------------------
    "table": {
        "default_color": [0.48, 0.31, 0.17],
        "parts": [
            {"shape": "cube", "loc": [0, 0, 0.74], "scale": [0.95, 0.62, 0.07]},
            {
                "shape": "cube",
                "loc": [0.40, 0.24, 0.37],
                "scale": [0.07, 0.07, 0.74],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-0.40, 0.24, 0.37],
                "scale": [0.07, 0.07, 0.74],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.40, -0.24, 0.37],
                "scale": [0.07, 0.07, 0.74],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-0.40, -0.24, 0.37],
                "scale": [0.07, 0.07, 0.74],
                "material": "secondary",
            },
        ],
    },
    "chair": {
        "default_color": [0.52, 0.35, 0.20],
        "parts": [
            {"shape": "cube", "loc": [0, 0, 0.45], "scale": [0.45, 0.45, 0.07]},
            {
                "shape": "cube",
                "loc": [0, 0.19, 0.72],
                "scale": [0.45, 0.07, 0.50],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.18, 0.18, 0.22],
                "scale": [0.05, 0.05, 0.44],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-0.18, 0.18, 0.22],
                "scale": [0.05, 0.05, 0.44],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.18, -0.18, 0.22],
                "scale": [0.05, 0.05, 0.44],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-0.18, -0.18, 0.22],
                "scale": [0.05, 0.05, 0.44],
                "material": "secondary",
            },
        ],
    },
    "bench": {
        "default_color": [0.50, 0.33, 0.19],
        "parts": [
            {"shape": "cube", "loc": [0, 0, 0.45], "scale": [1.20, 0.42, 0.07]},
            {
                "shape": "cube",
                "loc": [0, 0.18, 0.70],
                "scale": [1.20, 0.06, 0.45],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.50, 0.15, 0.22],
                "scale": [0.07, 0.07, 0.44],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-0.50, 0.15, 0.22],
                "scale": [0.07, 0.07, 0.44],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.50, -0.15, 0.22],
                "scale": [0.07, 0.07, 0.44],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-0.50, -0.15, 0.22],
                "scale": [0.07, 0.07, 0.44],
                "material": "secondary",
            },
        ],
    },
    # ------------------------------------------------------------------
    # Nature
    # ------------------------------------------------------------------
    "tree": {
        "default_color": [0.20, 0.50, 0.22],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.38],
                "scale": [0.11, 0.11, 0.76],
                "material": "wood",
            },
            {
                "shape": "icosphere",
                "loc": [0, 0, 1.28],
                "scale": [0.82, 0.82, 0.92],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0.42, 0.10, 1.06],
                "scale": [0.50, 0.52, 0.55],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [-0.35, -0.12, 1.52],
                "scale": [0.46, 0.48, 0.52],
                "material": "primary",
            },
        ],
    },
    "pine_tree": {
        "default_color": [0.13, 0.38, 0.20],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.25],
                "scale": [0.09, 0.09, 0.50],
                "material": "wood",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 0.85],
                "scale": [1.00, 1.00, 1.00],
                "segments": 10,
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 1.48],
                "scale": [0.80, 0.80, 0.86],
                "segments": 10,
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 2.06],
                "scale": [0.55, 0.55, 0.72],
                "segments": 10,
                "material": "primary",
            },
        ],
    },
    "potted_plant": {
        "default_color": [0.22, 0.52, 0.24],
        "parts": [
            {
                "shape": "cone",
                "loc": [0, 0, 0.18],
                "scale": [0.30, 0.30, 0.36],
                "segments": 12,
                "material": "secondary",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.36],
                "scale": [0.28, 0.28, 0.05],
                "material": "dark",
            },
            {
                "shape": "icosphere",
                "loc": [0, 0, 0.68],
                "scale": [0.30, 0.30, 0.34],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0.20, 0.05, 0.58],
                "scale": [0.20, 0.20, 0.22],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [-0.18, -0.06, 0.60],
                "scale": [0.19, 0.19, 0.22],
                "material": "primary",
            },
        ],
    },
    "flower": {
        "default_color": [0.85, 0.30, 0.42],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.26],
                "scale": [0.025, 0.025, 0.52],
                "material": "foliage",
            },
            {
                "shape": "icosphere",
                "loc": [0.12, 0, 0.56],
                "scale": [0.11, 0.08, 0.07],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [-0.12, 0, 0.56],
                "scale": [0.11, 0.08, 0.07],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0, 0.12, 0.56],
                "scale": [0.08, 0.11, 0.07],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0, -0.12, 0.56],
                "scale": [0.08, 0.11, 0.07],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0, 0, 0.58],
                "scale": [0.08, 0.08, 0.06],
                "material": "accent",
            },
        ],
    },
    "rock": {
        "default_color": [0.48, 0.48, 0.46],
        "parts": [
            {
                "shape": "icosphere",
                "loc": [0, 0, 0.40],
                "scale": [0.62, 0.52, 0.42],
                "subdiv": 1,
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0.48, 0.08, 0.22],
                "scale": [0.30, 0.28, 0.23],
                "subdiv": 1,
                "material": "secondary",
            },
        ],
    },
    "mountain": {
        "default_color": [0.42, 0.44, 0.46],
        "parts": [
            {
                "shape": "cone",
                "loc": [0, 0, 1.10],
                "scale": [2.20, 2.20, 2.20],
                "segments": 8,
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 2.00],
                "scale": [0.72, 0.72, 0.62],
                "segments": 8,
                "material": "white",
            },
            {
                "shape": "cone",
                "loc": [1.50, 0.50, 0.55],
                "scale": [1.05, 1.05, 1.10],
                "segments": 8,
                "material": "secondary",
            },
        ],
    },
    "cloud": {
        "default_color": [0.92, 0.94, 0.97],
        "hover": 1.20,
        "parts": [
            {
                "shape": "icosphere",
                "loc": [0, 0, 0],
                "scale": [0.72, 0.55, 0.42],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0.62, 0.05, -0.06],
                "scale": [0.55, 0.48, 0.36],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [-0.58, -0.03, -0.08],
                "scale": [0.50, 0.45, 0.33],
                "material": "primary",
            },
        ],
    },
    "crystal": {
        "default_color": [0.35, 0.78, 0.92],
        "default_material": "emissive",
        "parts": [
            {
                "shape": "cone",
                "loc": [0, 0, 0.46],
                "scale": [0.26, 0.26, 0.92],
                "segments": 6,
                "rot": [0, 10, 0],
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [0.32, 0.10, 0.30],
                "scale": [0.16, 0.16, 0.60],
                "segments": 6,
                "rot": [0, -16, 12],
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [-0.26, -0.08, 0.25],
                "scale": [0.14, 0.14, 0.50],
                "segments": 6,
                "rot": [8, 14, -10],
                "material": "primary",
            },
        ],
    },
    "mushroom": {
        "default_color": [0.80, 0.22, 0.20],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.13],
                "scale": [0.08, 0.08, 0.26],
                "material": "white",
            },
            {
                "shape": "uvsphere",
                "loc": [0, 0, 0.30],
                "scale": [0.30, 0.30, 0.17],
                "material": "primary",
            },
            {
                "shape": "icosphere",
                "loc": [0.16, -0.08, 0.36],
                "scale": [0.05, 0.05, 0.03],
                "material": "white",
            },
            {
                "shape": "icosphere",
                "loc": [-0.12, 0.12, 0.37],
                "scale": [0.04, 0.04, 0.03],
                "material": "white",
            },
        ],
    },
    "campfire": {
        "default_color": [0.95, 0.45, 0.12],
        "default_material": "emissive",
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.10],
                "scale": [0.08, 0.08, 0.70],
                "rot": [0, 90, 30],
                "material": "wood",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.10],
                "scale": [0.08, 0.08, 0.70],
                "rot": [0, 90, -30],
                "material": "wood",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 0.40],
                "scale": [0.20, 0.20, 0.52],
                "segments": 8,
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 0.52],
                "scale": [0.12, 0.12, 0.34],
                "segments": 8,
                "material": "accent",
            },
        ],
    },
    "planet": {
        "default_color": [0.48, 0.56, 0.78],
        "hover": 1.00,
        "parts": [
            {
                "shape": "uvsphere",
                "loc": [0, 0, 0],
                "scale": [1.00, 1.00, 1.00],
                "material": "primary",
            },
            {
                "shape": "torus",
                "loc": [0, 0, 0],
                "scale": [1.65, 1.65, 0.55],
                "rot": [18, 12, 0],
                "material": "accent",
            },
        ],
    },
    # ------------------------------------------------------------------
    # Architecture / props
    # ------------------------------------------------------------------
    "house": {
        "default_color": [0.82, 0.76, 0.64],
        "parts": [
            {"shape": "cube", "loc": [0, 0, 0.50], "scale": [1.60, 1.40, 1.00]},
            {
                "shape": "cone",
                "loc": [0, 0, 1.38],
                "scale": [1.28, 1.28, 0.82],
                "segments": 4,
                "rot": [0, 0, 45],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0, -0.71, 0.28],
                "scale": [0.30, 0.04, 0.56],
                "material": "dark",
            },
            {
                "shape": "cube",
                "loc": [0.45, -0.71, 0.66],
                "scale": [0.26, 0.04, 0.26],
                "material": "screen",
            },
            {
                "shape": "cube",
                "loc": [-0.45, -0.71, 0.66],
                "scale": [0.26, 0.04, 0.26],
                "material": "screen",
            },
        ],
    },
    "tower": {
        "default_color": [0.58, 0.60, 0.66],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 1.10],
                "scale": [0.58, 0.58, 2.20],
                "segments": 12,
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 2.60],
                "scale": [0.74, 0.74, 0.82],
                "segments": 8,
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0, -0.55, 1.70],
                "scale": [0.22, 0.05, 0.30],
                "material": "screen",
            },
            {
                "shape": "cube",
                "loc": [0, -0.53, 1.00],
                "scale": [0.18, 0.05, 0.24],
                "material": "screen",
            },
        ],
    },
    "fence": {
        "default_color": [0.58, 0.45, 0.30],
        "parts": [
            {
                "shape": "cube",
                "loc": [-0.60, 0, 0.40],
                "scale": [0.08, 0.08, 0.80],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.40],
                "scale": [0.08, 0.08, 0.80],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0.60, 0, 0.40],
                "scale": [0.08, 0.08, 0.80],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.30],
                "scale": [1.40, 0.05, 0.08],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.62],
                "scale": [1.40, 0.05, 0.08],
                "material": "secondary",
            },
        ],
    },
    "arch": {
        "default_color": [0.62, 0.58, 0.52],
        "parts": [
            {
                "shape": "cube",
                "loc": [-0.75, 0, 0.65],
                "scale": [0.25, 0.30, 1.30],
                "material": "stone",
            },
            {
                "shape": "cube",
                "loc": [0.75, 0, 0.65],
                "scale": [0.25, 0.30, 1.30],
                "material": "stone",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 1.38],
                "scale": [1.75, 0.36, 0.28],
                "material": "stone",
            },
            {
                "shape": "torus",
                "loc": [0, 0, 1.05],
                "scale": [1.10, 1.10, 1.10],
                "rot": [90, 0, 0],
                "material": "emissive",
            },
        ],
    },
    "sword": {
        "default_color": [0.72, 0.74, 0.78],
        "default_material": "metal",
        "parts": [
            {
                "shape": "cube",
                "loc": [0, 0, 0.82],
                "scale": [0.09, 0.025, 0.95],
                "material": "primary",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 1.37],
                "scale": [0.09, 0.025, 0.18],
                "segments": 4,
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.32],
                "scale": [0.38, 0.06, 0.06],
                "material": "accent",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.17],
                "scale": [0.045, 0.045, 0.28],
                "material": "dark",
            },
            {
                "shape": "uvsphere",
                "loc": [0, 0, 0.02],
                "scale": [0.07, 0.07, 0.07],
                "material": "accent",
            },
        ],
    },
    "shield": {
        "default_color": [0.35, 0.42, 0.66],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.70],
                "scale": [0.55, 0.55, 0.07],
                "rot": [90, 0, 0],
                "material": "primary",
            },
            {
                "shape": "uvsphere",
                "loc": [0, -0.05, 0.70],
                "scale": [0.18, 0.10, 0.18],
                "material": "accent",
            },
            {
                "shape": "torus",
                "loc": [0, 0, 0.70],
                "scale": [1.02, 1.02, 0.30],
                "rot": [90, 0, 0],
                "material": "metal",
            },
        ],
    },
    "lamp": {
        "default_color": [0.88, 0.78, 0.52],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.03],
                "scale": [0.18, 0.18, 0.06],
                "material": "metal",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.40],
                "scale": [0.025, 0.025, 0.74],
                "material": "metal",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 0.83],
                "scale": [0.30, 0.30, 0.32],
                "segments": 12,
                "material": "primary",
            },
            {
                "shape": "uvsphere",
                "loc": [0, 0, 0.72],
                "scale": [0.07, 0.07, 0.07],
                "material": "emissive",
            },
        ],
    },
    "book": {
        "default_color": [0.32, 0.45, 0.68],
        "parts": [
            {
                "shape": "cube",
                "loc": [0, 0, 0.035],
                "scale": [0.40, 0.30, 0.07],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0, 0.01, 0.075],
                "scale": [0.37, 0.27, 0.06],
                "material": "white",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.112],
                "scale": [0.40, 0.30, 0.02],
                "material": "secondary",
            },
        ],
    },
    "mug": {
        "default_color": [0.86, 0.84, 0.78],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.075],
                "scale": [0.09, 0.09, 0.15],
                "segments": 16,
                "material": "primary",
            },
            {
                "shape": "torus",
                "loc": [0.10, 0, 0.085],
                "scale": [0.09, 0.09, 0.09],
                "rot": [90, 0, 0],
                "material": "primary",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.15],
                "scale": [0.08, 0.08, 0.006],
                "segments": 16,
                "material": "dark",
            },
        ],
    },
    "barrel": {
        "default_color": [0.55, 0.36, 0.20],
        "default_material": "wood",
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.40],
                "scale": [0.35, 0.35, 0.80],
                "segments": 16,
                "material": "primary",
            },
            {
                "shape": "torus",
                "loc": [0, 0, 0.14],
                "scale": [0.78, 0.78, 0.18],
                "material": "metal",
            },
            {
                "shape": "torus",
                "loc": [0, 0, 0.40],
                "scale": [0.80, 0.80, 0.18],
                "material": "metal",
            },
            {
                "shape": "torus",
                "loc": [0, 0, 0.66],
                "scale": [0.78, 0.78, 0.18],
                "material": "metal",
            },
        ],
    },
    "crate": {
        "default_color": [0.55, 0.40, 0.24],
        "default_material": "wood",
        "parts": [
            {
                "shape": "cube",
                "loc": [0, 0, 0.375],
                "scale": [0.75, 0.75, 0.75],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0, -0.38, 0.375],
                "scale": [0.78, 0.03, 0.12],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0, 0.38, 0.375],
                "scale": [0.78, 0.03, 0.12],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.38, 0, 0.375],
                "scale": [0.03, 0.78, 0.12],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-0.38, 0, 0.375],
                "scale": [0.03, 0.78, 0.12],
                "material": "secondary",
            },
        ],
    },
    "chest": {
        "default_color": [0.55, 0.34, 0.18],
        "default_material": "wood",
        "parts": [
            {
                "shape": "cube",
                "loc": [0, 0, 0.23],
                "scale": [0.86, 0.56, 0.46],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.56],
                "scale": [0.86, 0.56, 0.20],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.30, 0, 0.24],
                "scale": [0.06, 0.58, 0.48],
                "material": "accent",
            },
            {
                "shape": "cube",
                "loc": [-0.30, 0, 0.24],
                "scale": [0.06, 0.58, 0.48],
                "material": "accent",
            },
            {
                "shape": "cube",
                "loc": [0, -0.30, 0.44],
                "scale": [0.15, 0.05, 0.18],
                "material": "accent",
            },
        ],
    },
    # ------------------------------------------------------------------
    # Characters / vehicles
    # ------------------------------------------------------------------
    "car": {
        "default_color": [0.75, 0.12, 0.15],
        "parts": [
            {
                "shape": "cube",
                "loc": [0, 0, 0.42],
                "scale": [1.80, 0.82, 0.36],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [-0.10, 0, 0.76],
                "scale": [0.92, 0.72, 0.38],
                "material": "glass",
            },
            {
                "shape": "torus",
                "loc": [0.56, 0.38, 0.28],
                "scale": [0.85, 0.85, 0.85],
                "rot": [90, 0, 0],
                "material": "dark",
            },
            {
                "shape": "torus",
                "loc": [0.56, -0.38, 0.28],
                "scale": [0.85, 0.85, 0.85],
                "rot": [90, 0, 0],
                "material": "dark",
            },
            {
                "shape": "torus",
                "loc": [-0.56, 0.38, 0.28],
                "scale": [0.85, 0.85, 0.85],
                "rot": [90, 0, 0],
                "material": "dark",
            },
            {
                "shape": "torus",
                "loc": [-0.56, -0.38, 0.28],
                "scale": [0.85, 0.85, 0.85],
                "rot": [90, 0, 0],
                "material": "dark",
            },
            {
                "shape": "cube",
                "loc": [0.72, -0.42, 0.46],
                "scale": [0.16, 0.04, 0.10],
                "material": "emissive",
            },
            {
                "shape": "cube",
                "loc": [-0.72, -0.42, 0.46],
                "scale": [0.16, 0.04, 0.10],
                "material": "emissive",
            },
        ],
    },
    "robot": {
        "default_color": [0.62, 0.66, 0.72],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0.18, 0, 0.23],
                "scale": [0.12, 0.12, 0.46],
                "material": "secondary",
            },
            {
                "shape": "cylinder",
                "loc": [-0.18, 0, 0.23],
                "scale": [0.12, 0.12, 0.46],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.95],
                "scale": [0.62, 0.36, 0.66],
                "material": "primary",
            },
            {
                "shape": "cylinder",
                "loc": [0.42, 0, 1.00],
                "scale": [0.08, 0.08, 0.56],
                "material": "secondary",
            },
            {
                "shape": "cylinder",
                "loc": [-0.42, 0, 1.00],
                "scale": [0.08, 0.08, 0.56],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 1.52],
                "scale": [0.46, 0.40, 0.40],
                "material": "primary",
            },
            {
                "shape": "uvsphere",
                "loc": [0.12, -0.21, 1.55],
                "scale": [0.07, 0.07, 0.07],
                "material": "emissive",
            },
            {
                "shape": "uvsphere",
                "loc": [-0.12, -0.21, 1.55],
                "scale": [0.07, 0.07, 0.07],
                "material": "emissive",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 1.82],
                "scale": [0.02, 0.02, 0.20],
                "material": "metal",
            },
            {
                "shape": "uvsphere",
                "loc": [0, 0, 1.95],
                "scale": [0.05, 0.05, 0.05],
                "material": "accent",
            },
        ],
    },
    "character": {
        "default_color": [0.84, 0.66, 0.52],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0.13, 0, 0.28],
                "scale": [0.09, 0.09, 0.56],
                "material": "dark",
            },
            {
                "shape": "cylinder",
                "loc": [-0.13, 0, 0.28],
                "scale": [0.09, 0.09, 0.56],
                "material": "dark",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.83],
                "scale": [0.28, 0.20, 0.55],
                "material": "primary",
            },
            {
                "shape": "cylinder",
                "loc": [0.33, 0, 0.90],
                "scale": [0.06, 0.06, 0.52],
                "material": "primary",
            },
            {
                "shape": "cylinder",
                "loc": [-0.33, 0, 0.90],
                "scale": [0.06, 0.06, 0.52],
                "material": "primary",
            },
            {
                "shape": "uvsphere",
                "loc": [0, 0, 1.36],
                "scale": [0.27, 0.27, 0.29],
                "material": "skin",
            },
            {
                "shape": "uvsphere",
                "loc": [0, 0.02, 1.50],
                "scale": [0.28, 0.28, 0.16],
                "material": "dark",
            },
            {
                "shape": "uvsphere",
                "loc": [0.09, -0.25, 1.38],
                "scale": [0.035, 0.035, 0.035],
                "material": "dark",
            },
            {
                "shape": "uvsphere",
                "loc": [-0.09, -0.25, 1.38],
                "scale": [0.035, 0.035, 0.035],
                "material": "dark",
            },
        ],
    },
    # ------------------------------------------------------------------
    # Sports & Table Tennis
    # ------------------------------------------------------------------
    "table_tennis_table": {
        "default_color": [0.06, 0.26, 0.58],
        "parts": [
            {"shape": "cube", "loc": [0, 0, 0.745], "scale": [1.525, 2.74, 0.03]},
            {
                "shape": "cube",
                "loc": [0, 0, 0.761],
                "scale": [0.008, 2.72, 0.002],
                "material": "white",
            },
            {
                "shape": "cube",
                "loc": [0.752, 0, 0.761],
                "scale": [0.02, 2.74, 0.002],
                "material": "white",
            },
            {
                "shape": "cube",
                "loc": [-0.752, 0, 0.761],
                "scale": [0.02, 2.74, 0.002],
                "material": "white",
            },
            {
                "shape": "cube",
                "loc": [0, 1.36, 0.761],
                "scale": [1.525, 0.02, 0.002],
                "material": "white",
            },
            {
                "shape": "cube",
                "loc": [0, -1.36, 0.761],
                "scale": [1.525, 0.02, 0.002],
                "material": "white",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.836],
                "scale": [1.66, 0.006, 0.145],
                "material": "dark",
            },
            {
                "shape": "cube",
                "loc": [0, 0, 0.912],
                "scale": [1.66, 0.010, 0.014],
                "material": "white",
            },
            {
                "shape": "cylinder",
                "loc": [0.83, 0, 0.836],
                "scale": [0.014, 0.014, 0.17],
                "material": "metal",
            },
            {
                "shape": "cylinder",
                "loc": [-0.83, 0, 0.836],
                "scale": [0.014, 0.014, 0.17],
                "material": "metal",
            },
            {"shape": "cube", "loc": [0, 0, 0.71], "scale": [1.34, 2.40, 0.04], "material": "dark"},
            {
                "shape": "cylinder",
                "loc": [0.62, 1.05, 0.36],
                "scale": [0.028, 0.028, 0.72],
                "material": "metal",
            },
            {
                "shape": "cylinder",
                "loc": [-0.62, 1.05, 0.36],
                "scale": [0.028, 0.028, 0.72],
                "material": "metal",
            },
            {
                "shape": "cylinder",
                "loc": [0.62, -1.05, 0.36],
                "scale": [0.028, 0.028, 0.72],
                "material": "metal",
            },
            {
                "shape": "cylinder",
                "loc": [-0.62, -1.05, 0.36],
                "scale": [0.028, 0.028, 0.72],
                "material": "metal",
            },
        ],
    },
    "table_tennis_paddle": {
        "default_color": [0.82, 0.10, 0.10],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.18],
                "scale": [0.078, 0.082, 0.012],
                "rot": [90, 0, 0],
            },
            {
                "shape": "cylinder",
                "loc": [0, 0.007, 0.18],
                "scale": [0.076, 0.080, 0.003],
                "rot": [90, 0, 0],
                "material": "dark",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.055],
                "scale": [0.014, 0.011, 0.11],
                "material": "wood",
            },
        ],
    },
    "table_tennis_ball": {
        "default_color": [0.98, 0.78, 0.15],
        "parts": [
            {
                "shape": "uvsphere",
                "loc": [0, 0, 0.02],
                "scale": [0.02, 0.02, 0.02],
                "segments": 24,
                "rings": 16,
            },
        ],
    },
    "sport_character": {
        "default_color": [0.82, 0.12, 0.14],
        "parts": [],
    },
    # ------------------------------------------------------------------
    # Stylized Town & Village Assets
    # ------------------------------------------------------------------
    "lighthouse": {
        "default_color": [0.94, 0.94, 0.96],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.25],
                "scale": [0.92, 0.92, 0.50],
                "material": "stone",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.85],
                "scale": [0.76, 0.76, 0.72],
                "material": "white",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 1.55],
                "scale": [0.70, 0.70, 0.68],
                "material": "accent",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 2.22],
                "scale": [0.64, 0.64, 0.66],
                "material": "white",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 2.86],
                "scale": [0.58, 0.58, 0.62],
                "material": "accent",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 3.25],
                "scale": [0.74, 0.74, 0.14],
                "material": "dark",
            },
            {
                "shape": "cylinder",
                "loc": [0, 0, 3.58],
                "scale": [0.46, 0.46, 0.52],
                "material": "emissive",
            },
            {
                "shape": "cone",
                "loc": [0, 0, 4.15],
                "scale": [0.64, 0.64, 0.68],
                "material": "accent",
            },
        ],
    },
    "bridge": {
        "default_color": [0.58, 0.36, 0.18],
        "parts": [
            {"shape": "cube", "loc": [0, 0, 0.22], "scale": [2.2, 1.35, 0.12], "material": "wood"},
            {
                "shape": "cube",
                "loc": [-0.85, 0, 0.14],
                "scale": [0.52, 1.32, 0.10],
                "rot": [0, 14, 0],
                "material": "wood",
            },
            {
                "shape": "cube",
                "loc": [0.85, 0, 0.14],
                "scale": [0.52, 1.32, 0.10],
                "rot": [0, -14, 0],
                "material": "wood",
            },
            # Side railings & posts
            {
                "shape": "cube",
                "loc": [0, 0.62, 0.62],
                "scale": [2.4, 0.08, 0.08],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0, -0.62, 0.62],
                "scale": [2.4, 0.08, 0.08],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-1.05, 0.62, 0.42],
                "scale": [0.10, 0.10, 0.58],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.0, 0.62, 0.45],
                "scale": [0.10, 0.10, 0.54],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [1.05, 0.62, 0.42],
                "scale": [0.10, 0.10, 0.58],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [-1.05, -0.62, 0.42],
                "scale": [0.10, 0.10, 0.58],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [0.0, -0.62, 0.45],
                "scale": [0.10, 0.10, 0.54],
                "material": "secondary",
            },
            {
                "shape": "cube",
                "loc": [1.05, -0.62, 0.42],
                "scale": [0.10, 0.10, 0.58],
                "material": "secondary",
            },
        ],
    },
    "market_stall": {
        "default_color": [0.90, 0.24, 0.22],
        "parts": [
            {"shape": "cube", "loc": [0, 0, 0.45], "scale": [1.45, 0.85, 0.90], "material": "wood"},
            {
                "shape": "cube",
                "loc": [0, 0, 0.92],
                "scale": [1.55, 0.95, 0.08],
                "material": "white",
            },
            {
                "shape": "cylinder",
                "loc": [-0.66, 0.36, 1.38],
                "scale": [0.05, 0.05, 0.96],
                "material": "wood",
            },
            {
                "shape": "cylinder",
                "loc": [0.66, 0.36, 1.38],
                "scale": [0.05, 0.05, 0.96],
                "material": "wood",
            },
            {
                "shape": "cylinder",
                "loc": [-0.66, -0.36, 1.28],
                "scale": [0.05, 0.05, 0.76],
                "material": "wood",
            },
            {
                "shape": "cylinder",
                "loc": [0.66, -0.36, 1.28],
                "scale": [0.05, 0.05, 0.76],
                "material": "wood",
            },
            # Striped awning slats
            {
                "shape": "cube",
                "loc": [-0.55, 0, 1.82],
                "scale": [0.36, 1.08, 0.07],
                "rot": [12, 0, 0],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [-0.18, 0, 1.82],
                "scale": [0.36, 1.08, 0.07],
                "rot": [12, 0, 0],
                "material": "white",
            },
            {
                "shape": "cube",
                "loc": [0.18, 0, 1.82],
                "scale": [0.36, 1.08, 0.07],
                "rot": [12, 0, 0],
                "material": "primary",
            },
            {
                "shape": "cube",
                "loc": [0.55, 0, 1.82],
                "scale": [0.36, 1.08, 0.07],
                "rot": [12, 0, 0],
                "material": "white",
            },
        ],
    },
    "balloon_arch": {
        "default_color": [0.95, 0.32, 0.56],
        "parts": [
            {
                "shape": "uvsphere",
                "loc": [-1.20, 0, 0.25],
                "scale": [0.26, 0.26, 0.26],
                "material": "accent",
            },
            {
                "shape": "uvsphere",
                "loc": [-1.14, 0, 0.72],
                "scale": [0.26, 0.26, 0.26],
                "material": "foliage",
            },
            {
                "shape": "uvsphere",
                "loc": [-0.95, 0, 1.15],
                "scale": [0.26, 0.26, 0.26],
                "material": "primary",
            },
            {
                "shape": "uvsphere",
                "loc": [-0.62, 0, 1.50],
                "scale": [0.26, 0.26, 0.26],
                "material": "white",
            },
            {
                "shape": "uvsphere",
                "loc": [-0.20, 0, 1.72],
                "scale": [0.26, 0.26, 0.26],
                "material": "foliage",
            },
            {
                "shape": "uvsphere",
                "loc": [0.24, 0, 1.72],
                "scale": [0.26, 0.26, 0.26],
                "material": "screen",
            },
            {
                "shape": "uvsphere",
                "loc": [0.65, 0, 1.50],
                "scale": [0.26, 0.26, 0.26],
                "material": "primary",
            },
            {
                "shape": "uvsphere",
                "loc": [0.96, 0, 1.15],
                "scale": [0.26, 0.26, 0.26],
                "material": "accent",
            },
            {
                "shape": "uvsphere",
                "loc": [1.14, 0, 0.72],
                "scale": [0.26, 0.26, 0.26],
                "material": "screen",
            },
            {
                "shape": "uvsphere",
                "loc": [1.20, 0, 0.25],
                "scale": [0.26, 0.26, 0.26],
                "material": "foliage",
            },
        ],
    },
    "fruit_tree": {
        "default_color": [0.20, 0.66, 0.24],
        "parts": [
            {
                "shape": "cylinder",
                "loc": [0, 0, 0.55],
                "scale": [0.16, 0.16, 1.10],
                "material": "wood",
            },
            {
                "shape": "uvsphere",
                "loc": [0, 0, 1.55],
                "scale": [0.76, 0.76, 0.72],
                "material": "primary",
            },
            {
                "shape": "uvsphere",
                "loc": [0.45, -0.45, 1.55],
                "scale": [0.13, 0.13, 0.13],
                "material": "accent",
            },
            {
                "shape": "uvsphere",
                "loc": [-0.42, -0.48, 1.38],
                "scale": [0.13, 0.13, 0.13],
                "material": "accent",
            },
            {
                "shape": "uvsphere",
                "loc": [0.12, -0.62, 1.78],
                "scale": [0.13, 0.13, 0.13],
                "material": "accent",
            },
            {
                "shape": "uvsphere",
                "loc": [-0.30, 0.50, 1.62],
                "scale": [0.13, 0.13, 0.13],
                "material": "accent",
            },
        ],
    },
}

# Extra vertical offset so flying assets do not sit on the ground.
_HOVER_ASSETS = {"cloud": 1.20, "planet": 1.00}

# ============================================================================
# Materials
# ============================================================================

MATERIAL_PRESETS: dict[str, tuple[float, float]] = {
    # slot -> (metallic, roughness)
    "matte": (0.0, 0.55),
    "wood": (0.0, 0.72),
    "metal": (0.90, 0.28),
    "gold": (1.00, 0.22),
    "silver": (1.00, 0.18),
    "glass": (0.0, 0.05),
    "stone": (0.0, 0.82),
    "marble": (0.0, 0.35),
    "fabric": (0.0, 0.90),
    "plastic": (0.0, 0.35),
    "ceramic": (0.0, 0.22),
    "emissive": (0.0, 0.40),
    "dark": (0.10, 0.45),
    "foliage": (0.0, 0.72),
    "white": (0.0, 0.55),
    "skin": (0.0, 0.62),
    "screen": (0.0, 0.15),
}

SLOT_DEFAULT_COLORS: dict[str, list[float]] = {
    "primary": [0.60, 0.62, 0.66],
    "secondary": [0.42, 0.34, 0.26],
    "accent": [0.95, 0.68, 0.18],
    "wood": [0.42, 0.27, 0.15],
    "metal": [0.62, 0.64, 0.68],
    "dark": [0.055, 0.055, 0.06],
    "foliage": [0.17, 0.46, 0.20],
    "glass": [0.58, 0.76, 0.86],
    "stone": [0.45, 0.45, 0.43],
    "fabric": [0.50, 0.42, 0.38],
    "emissive": [1.0, 0.62, 0.20],
    "white": [0.92, 0.92, 0.90],
    "skin": [0.84, 0.66, 0.52],
    "screen": [0.05, 0.20, 0.35],
}

_EMISSIVE_SLOTS = {"emissive", "screen"}
_GLASS_SLOTS = {"glass"}
_PHYSICAL_SLOTS = {
    "wood",
    "metal",
    "gold",
    "silver",
    "glass",
    "stone",
    "marble",
    "fabric",
    "plastic",
    "ceramic",
}

_FLAT_STYLES = {"PIXEL", "LOW_POLY"}
_SMOOTH_STYLES = {"TOON", "STYLIZED", "HAND_PAINTED", "SEMI_REALISTIC", "PBR_REALISTIC", "AAA"}


def _scale_color(color: list[float], factor: float) -> list[float]:
    return [max(0.0, min(1.0, channel * factor)) for channel in color]


def _resolve_slot(
    slot: str, primary_rgb: list[float], material_key: str | None
) -> tuple[list[float], str]:
    if slot == "primary":
        return list(primary_rgb), material_key if material_key in MATERIAL_PRESETS else "matte"
    if slot == "secondary":
        preset = material_key if material_key in _PHYSICAL_SLOTS else "matte"
        return _scale_color(primary_rgb, 0.72), preset
    color = SLOT_DEFAULT_COLORS.get(slot, SLOT_DEFAULT_COLORS["primary"])
    preset = slot if slot in MATERIAL_PRESETS else "matte"
    return list(color), preset


def _find_input(node: Any, *names: str) -> Any:
    """Return the first existing node input among ``names`` (Blender 4/5 safe)."""
    for name in names:
        socket = node.inputs.get(name)
        if socket is not None:
            return socket
    return None


def _make_material(
    name: str,
    slot: str,
    primary_rgb: list[float],
    material_key: str | None,
    style: str,
) -> bpy.types.Material:
    color, preset_name = _resolve_slot(slot, primary_rgb, material_key)
    metallic, roughness = MATERIAL_PRESETS.get(preset_name, MATERIAL_PRESETS["matte"])

    if style in _FLAT_STYLES:
        roughness = min(1.0, roughness + 0.08)
    elif style in {"TOON", "STYLIZED"}:
        roughness = max(0.12, roughness - 0.08)

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = find_principled_bsdf(mat.node_tree.nodes)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["Roughness"].default_value = roughness

        if preset_name in _GLASS_SLOTS:
            transmission = _find_input(bsdf, "Transmission Weight", "Transmission")
            if transmission is not None:
                transmission.default_value = 0.92
            ior = _find_input(bsdf, "IOR")
            if ior is not None:
                ior.default_value = 1.45

        if preset_name in _EMISSIVE_SLOTS:
            emission_color = _find_input(bsdf, "Emission Color", "Emission")
            if emission_color is not None:
                emission_color.default_value = (*color, 1.0)
            emission_strength = _find_input(bsdf, "Emission Strength")
            if emission_strength is not None:
                emission_strength.default_value = 3.0 if slot == "emissive" else 1.2

    mat.diffuse_color = (*color, 1.0)
    return mat


# ============================================================================
# Mesh construction
# ============================================================================


def _style_segments(style: str) -> tuple[int, int, int]:
    """Return (sphere_u, sphere_v, cylinder_segments) for the style."""
    if style == "PIXEL":
        return 8, 6, 8
    if style == "LOW_POLY":
        return 12, 8, 10
    return 24, 16, 16


def _matrix(loc: list[float], rot_deg: list[float], scale: list[float]) -> Matrix:
    translation = Matrix.Translation(Vector((loc[0], loc[1], loc[2])))
    rotation = (
        Euler(
            (math.radians(rot_deg[0]), math.radians(rot_deg[1]), math.radians(rot_deg[2])),
            "XYZ",
        )
        .to_matrix()
        .to_4x4()
    )
    scaling = Matrix.Diagonal(Vector((scale[0], scale[1], scale[2], 1.0)))
    return translation @ rotation @ scaling


def _add_torus(
    bm: bmesh.types.BMesh,
    matrix: Matrix,
    major_radius: float = 0.5,
    minor_radius: float = 0.19,
    major_segments: int = 24,
    minor_segments: int = 10,
) -> list[bmesh.types.BMFace]:
    verts: list[bmesh.types.BMVert] = []
    for i in range(major_segments):
        u = math.tau * i / major_segments
        for j in range(minor_segments):
            v = math.tau * j / minor_segments
            x = (major_radius + minor_radius * math.cos(v)) * math.cos(u)
            y = (major_radius + minor_radius * math.cos(v)) * math.sin(u)
            z = minor_radius * math.sin(v)
            verts.append(bm.verts.new(matrix @ Vector((x, y, z))))

    faces: list[bmesh.types.BMFace] = []
    for i in range(major_segments):
        for j in range(minor_segments):
            a = verts[i * minor_segments + j]
            b = verts[((i + 1) % major_segments) * minor_segments + j]
            c = verts[((i + 1) % major_segments) * minor_segments + (j + 1) % minor_segments]
            d = verts[i * minor_segments + (j + 1) % minor_segments]
            try:
                faces.append(bm.faces.new((a, b, c, d)))
            except ValueError:
                # Duplicate face guard; should not happen with valid topology.
                continue
    return faces


def _add_part(
    bm: bmesh.types.BMesh,
    part: dict[str, Any],
    yaw: float,
    style: str,
) -> list[bmesh.types.BMFace]:
    shape = part.get("shape", "cube")
    loc = part.get("loc", [0.0, 0.0, 0.0])
    rot = part.get("rot", [0.0, 0.0, 0.0])
    scale = part.get("scale", [1.0, 1.0, 1.0])
    sphere_u, sphere_v, cylinder_segments = _style_segments(style)

    before = set(bm.faces)
    base = _matrix(loc, rot, scale)
    if yaw:
        base = Matrix.Rotation(math.radians(yaw), 4, "Z") @ base

    if shape == "cube":
        bmesh.ops.create_cube(bm, size=1.0, matrix=base)
    elif shape in {"uvsphere", "sphere"}:
        bmesh.ops.create_uvsphere(
            bm,
            u_segments=int(part.get("segments", sphere_u)),
            v_segments=int(part.get("rings", sphere_v)),
            radius=1.0,
            matrix=base,
        )
    elif shape == "icosphere":
        bmesh.ops.create_icosphere(
            bm,
            subdivisions=int(part.get("subdiv", 1 if style in _FLAT_STYLES else 2)),
            radius=1.0,
            matrix=base,
        )
    elif shape == "cone":
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=int(part.get("segments", cylinder_segments)),
            radius1=1.0,
            radius2=0.0,
            depth=1.0,
            matrix=base,
        )
    elif shape == "cylinder":
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=int(part.get("segments", cylinder_segments)),
            radius1=1.0,
            radius2=1.0,
            depth=1.0,
            matrix=base,
        )
    elif shape == "torus":
        return _add_torus(
            bm,
            base,
            major_segments=max(12, int(part.get("segments", cylinder_segments))),
        )
    else:
        bmesh.ops.create_cube(bm, size=1.0, matrix=base)

    return [face for face in bm.faces if face not in before]


def _add_loft_tube(
    bm: bmesh.types.BMesh,
    sections: list[tuple[tuple[float, float, float], float, float]],
    segments: int,
    transform: Matrix,
    material_index: int,
    smooth: bool,
) -> list[bmesh.types.BMFace]:
    """Create a smooth multi-section lofted organic quad tube in bmesh."""
    rings: list[list[bmesh.types.BMVert]] = []
    for (cx, cy, cz), rx, ry in sections:
        ring: list[bmesh.types.BMVert] = []
        for i in range(segments):
            ang = math.tau * i / segments
            pt = transform @ Vector((cx + rx * math.cos(ang), cy + ry * math.sin(ang), cz))
            ring.append(bm.verts.new(pt))
        rings.append(ring)

    faces: list[bmesh.types.BMFace] = []
    for r_i in range(len(rings) - 1):
        r0, r1 = rings[r_i], rings[r_i + 1]
        for i in range(segments):
            ni = (i + 1) % segments
            try:
                f = bm.faces.new((r0[i], r0[ni], r1[ni], r1[i]))
                f.material_index = material_index
                f.smooth = smooth
                faces.append(f)
            except ValueError:
                pass

    if rings:
        # Smooth end caps
        c0 = sections[0][0]
        r0_min = min(sections[0][1], sections[0][2])
        v_bot = bm.verts.new(transform @ Vector((c0[0], c0[1], c0[2] - r0_min * 0.15)))
        for i in range(segments):
            ni = (i + 1) % segments
            try:
                f = bm.faces.new((rings[0][ni], rings[0][i], v_bot))
                f.material_index = material_index
                f.smooth = smooth
                faces.append(f)
            except ValueError:
                pass

        c1 = sections[-1][0]
        r1_min = min(sections[-1][1], sections[-1][2])
        v_top = bm.verts.new(transform @ Vector((c1[0], c1[1], c1[2] + r1_min * 0.15)))
        for i in range(segments):
            ni = (i + 1) % segments
            try:
                f = bm.faces.new((rings[-1][i], rings[-1][ni], v_top))
                f.material_index = material_index
                f.smooth = smooth
                faces.append(f)
            except ValueError:
                pass

    return faces


def _build_organic_character_bmesh(
    bm: bmesh.types.BMesh,
    asset_transform: Matrix,
    style: str,
    is_sport: bool,
) -> list[str]:
    """Build a refined, smooth, lofted organic character in a single bmesh.

    Replaces crude 9-primitive disconnected cylinders with contoured lofted
    anatomy, inset eyes, fitted clothing bands, and proper proportions.
    """
    smooth = style not in _FLAT_STYLES
    segs = 20 if smooth else 12
    slot_names = ["primary", "secondary", "skin", "dark", "white", "accent"]
    # Indices: 0=primary (jersey/shirt), 1=secondary (shorts/pants), 2=skin, 3=dark (hair/eyes), 4=white (socks/shoes), 5=accent

    # Continuous torso + neck + head loft (z from 0.72 to 1.70)
    torso_sections = [
        ((0.0, 0.0, 0.72), 0.155, 0.108),  # pelvis
        ((0.0, 0.0, 0.84), 0.145, 0.100),  # waist
        ((0.0, 0.0, 1.00), 0.175, 0.118),  # chest
        ((0.0, 0.0, 1.15), 0.195, 0.110),  # shoulders
        ((0.0, 0.0, 1.21), 0.068, 0.064),  # neck base
        ((0.0, 0.0, 1.28), 0.060, 0.060),  # neck top
    ]
    _add_loft_tube(bm, torso_sections, segs, asset_transform, 0, smooth)

    # Head (smooth anatomical oval with jaw taper)
    head_sections = [
        ((0.0, -0.008, 1.285), 0.088, 0.095),  # chin/jaw
        ((0.0, -0.012, 1.365), 0.128, 0.136),  # cheeks
        ((0.0, -0.010, 1.445), 0.138, 0.145),  # eyes/temples
        ((0.0, -0.004, 1.535), 0.132, 0.138),  # forehead
        ((0.0, 0.002, 1.615), 0.105, 0.112),  # upper crown
        ((0.0, 0.004, 1.665), 0.055, 0.062),  # top
    ]
    _add_loft_tube(bm, head_sections, segs, asset_transform, 2, smooth)

    # Layered hair cap (fitted cleanly over upper/back head)
    hair_sections = [
        ((0.0, 0.028, 1.38), 0.134, 0.120),
        ((0.0, 0.018, 1.48), 0.146, 0.146),
        ((0.0, 0.008, 1.56), 0.142, 0.148),
        ((0.0, 0.005, 1.635), 0.115, 0.122),
        ((0.0, 0.005, 1.685), 0.062, 0.068),
    ]
    _add_loft_tube(bm, hair_sections, segs, asset_transform, 3, smooth)

    # Inset eyes (nested flush into facial surface, not bulging spheres)
    for side in (-1.0, 1.0):
        eye_mat = asset_transform @ _matrix(
            [side * 0.048, -0.136, 1.445], [0, 0, 0], [0.022, 0.012, 0.025]
        )
        before = set(bm.faces)
        bmesh.ops.create_uvsphere(bm, u_segments=14, v_segments=10, radius=1.0, matrix=eye_mat)
        for f in bm.faces:
            if f not in before:
                f.material_index = 4
                f.smooth = smooth
        pupil_mat = asset_transform @ _matrix(
            [side * 0.048, -0.145, 1.445], [0, 0, 0], [0.012, 0.008, 0.015]
        )
        before = set(bm.faces)
        bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=8, radius=1.0, matrix=pupil_mat)
        for f in bm.faces:
            if f not in before:
                f.material_index = 3
                f.smooth = smooth

    # Continuous Legs + Shoes (grounded at z=0.0)
    for side in (-1.0, 1.0):
        lx = side * 0.095
        # Shorts cuff (upper thigh, positive clearance over leg)
        shorts_sections = [
            ((lx, 0.0, 0.56), 0.088, 0.090),
            ((lx, 0.0, 0.66), 0.092, 0.094),
            ((lx, 0.0, 0.77), 0.098, 0.098),
        ]
        _add_loft_tube(bm, shorts_sections, segs, asset_transform, 1, smooth)

        # Lower thigh + knee + calf (skin)
        leg_sections = [
            ((lx, 0.0, 0.16), 0.044, 0.048),  # ankle/sock top
            ((lx, 0.006, 0.30), 0.056, 0.060),  # calf
            ((lx, -0.004, 0.43), 0.054, 0.058),  # knee
            ((lx, 0.0, 0.58), 0.072, 0.075),  # upper thigh (inside shorts cuff)
        ]
        _add_loft_tube(bm, leg_sections, segs, asset_transform, 2, smooth)

        # Socks
        sock_sections = [
            ((lx, 0.0, 0.065), 0.044, 0.048),
            ((lx, 0.0, 0.18), 0.048, 0.052),
        ]
        _add_loft_tube(bm, sock_sections, segs, asset_transform, 4, smooth)

        # Sculpted athletic shoe grounded at z=0.0
        shoe_sections = [
            ((lx, -0.032, 0.006), 0.052, 0.105),
            ((lx, -0.028, 0.030), 0.050, 0.098),
            ((lx, -0.010, 0.068), 0.046, 0.068),
        ]
        _add_loft_tube(bm, shoe_sections, segs, asset_transform, 5 if is_sport else 3, smooth)

    # Continuous Arms (angled slightly outward in athletic stance)
    for side in (-1.0, 1.0):
        # Short sleeve
        sleeve_sections = [
            ((side * 0.175, 0.0, 1.14), 0.064, 0.064),
            ((side * 0.235, 0.0, 1.03), 0.056, 0.056),
        ]
        _add_loft_tube(bm, sleeve_sections, segs, asset_transform, 0, smooth)

        # Arm + forearm + hand
        arm_sections = [
            ((side * 0.225, 0.0, 1.05), 0.048, 0.048),
            ((side * 0.265, 0.006, 0.93), 0.044, 0.044),  # elbow
            ((side * 0.295, -0.015, 0.80), 0.038, 0.038),  # forearm
            ((side * 0.310, -0.025, 0.72), 0.030, 0.026),  # wrist
            ((side * 0.318, -0.030, 0.66), 0.038, 0.024),  # palm
            ((side * 0.320, -0.032, 0.625), 0.026, 0.016),  # fingers
        ]
        _add_loft_tube(bm, arm_sections, segs, asset_transform, 2, smooth)

    # Optional table tennis paddle in right hand for sport_character
    if is_sport:
        paddle_blade = asset_transform @ _matrix(
            [0.33, -0.095, 0.66], [78, 0, -15], [0.075, 0.080, 0.012]
        )
        before = set(bm.faces)
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=20,
            radius1=1.0,
            radius2=1.0,
            depth=1.0,
            matrix=paddle_blade,
        )
        for f in bm.faces:
            if f not in before:
                f.material_index = 5
                f.smooth = smooth

    return slot_names


def _build_asset_object(
    spec: dict[str, Any],
    name: str,
    collection: bpy.types.Collection,
    style: str,
    yaw: float,
) -> tuple[bpy.types.Object, list[bpy.types.Material], list[str]]:
    asset = str(spec.get("asset", "generic"))
    recipe = ASSET_RECIPES.get(asset) or ASSET_RECIPES["generic"]
    parts = recipe.get("parts", ASSET_RECIPES["generic"]["parts"])
    primary_rgb = spec.get("color_rgb") or recipe.get(
        "default_color", ASSET_RECIPES["generic"]["default_color"]
    )
    material_key = spec.get("material") or recipe.get("default_material")

    # Apply object-level scale from the NL build plan (previously ignored!)
    raw_scale = spec.get("scale") or [1.0, 1.0, 1.0]
    asset_scale = [
        float(raw_scale[0]) if len(raw_scale) > 0 else 1.0,
        float(raw_scale[1]) if len(raw_scale) > 1 else 1.0,
        float(raw_scale[2]) if len(raw_scale) > 2 else 1.0,
    ]
    asset_transform = Matrix.Diagonal(Vector((asset_scale[0], asset_scale[1], asset_scale[2], 1.0)))
    if yaw:
        asset_transform = Matrix.Rotation(math.radians(yaw), 4, "Z") @ asset_transform

    bm = bmesh.new()
    slot_names: list[str] = []
    smooth = style not in _FLAT_STYLES
    warnings: list[str] = []

    if asset in {"character", "sport_character"} and style != "PIXEL":
        slot_names = _build_organic_character_bmesh(
            bm, asset_transform, style, is_sport=(asset == "sport_character")
        )
    else:
        for part in parts:
            slot = str(part.get("material", "primary"))
            if slot not in slot_names:
                slot_names.append(slot)
            material_index = slot_names.index(slot)
            faces = _add_part(bm, part, 0.0, style)
            for face in faces:
                face.material_index = material_index
                face.smooth = smooth
        if bm.verts:
            bmesh.ops.transform(bm, matrix=asset_transform, verts=bm.verts)

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()

    materials: list[bpy.types.Material] = []
    for slot in slot_names:
        material = _make_material(f"{name}_{slot}", slot, list(primary_rgb), material_key, style)
        mesh.materials.append(material)
        materials.append(material)

    obj = bpy.data.objects.new(name, mesh)
    obj["nl_asset"] = asset
    obj["nl_style"] = style
    collection.objects.link(obj)
    if not mesh.vertices:
        warnings.append(f"Asset '{asset}' produced an empty mesh")
    return obj, materials, warnings


def _mesh_bounds(mesh: bpy.types.Mesh) -> tuple[Vector, Vector]:
    if not mesh.vertices:
        return Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.0))
    xs = [vertex.co.x for vertex in mesh.vertices]
    ys = [vertex.co.y for vertex in mesh.vertices]
    zs = [vertex.co.z for vertex in mesh.vertices]
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def _unique_name(base: str) -> str:
    if base not in bpy.data.objects:
        return base
    index = 2
    while f"{base}_{index}" in bpy.data.objects:
        index += 1
    return f"{base}_{index}"


def _layout_offsets(spec: dict[str, Any], seed: int) -> list[Vector]:
    count = max(1, int(spec.get("count", 1) or 1))
    spacing = max(0.1, float(spec.get("spacing", 1.5) or 1.5))
    layout = str(spec.get("layout", "single"))

    if layout == "row":
        return [Vector(((i - (count - 1) / 2.0) * spacing, 0.0, 0.0)) for i in range(count)]
    if layout == "circle":
        radius = max(spacing, spacing * count / math.tau)
        return [
            Vector(
                (
                    radius * math.cos(math.tau * i / count),
                    radius * math.sin(math.tau * i / count),
                    0.0,
                )
            )
            for i in range(count)
        ]
    if layout == "grid":
        columns = max(1, math.ceil(math.sqrt(count)))
        rows = max(1, math.ceil(count / columns))
        return [
            Vector(
                (
                    (i % columns - (columns - 1) / 2.0) * spacing,
                    (i // columns - (rows - 1) / 2.0) * spacing,
                    0.0,
                )
            )
            for i in range(count)
        ]
    if layout == "scatter":
        rng = random.Random(seed)
        radius = max(spacing, spacing * count / 2.0)
        offsets = []
        for _ in range(count):
            angle = rng.random() * math.tau
            distance = radius * (0.25 + 0.75 * rng.random())
            offsets.append(Vector((distance * math.cos(angle), distance * math.sin(angle), 0.0)))
        return offsets
    return [Vector((0.0, 0.0, 0.0)) for _ in range(count)]


def _ground_target(spec: dict[str, Any], offset: Vector) -> Vector:
    location = spec.get("location") or [0.0, 0.0, 0.0]
    return Vector(
        (
            float(location[0]) + offset.x,
            float(location[1]) + offset.y,
            float(location[2] if len(location) > 2 else 0.0),
        )
    )


def _anchor_bounds(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    if obj.type != "MESH" or obj.data is None:
        return obj.location.copy(), obj.location.copy()
    low, high = _mesh_bounds(obj.data)
    return obj.location + low, obj.location + high


def _slot_offset(index: int, width: float, depth: float) -> Vector:
    """Spread multiple objects across an anchor's top surface."""
    columns = 3
    column = index % columns
    row = index // columns
    return Vector(
        (
            (column - 1) * width * 0.28,
            (row - 0.5) * depth * 0.24 if row else 0.0,
            0.0,
        )
    )


def _position_object(
    obj: bpy.types.Object,
    spec: dict[str, Any],
    target: Vector,
    anchors: dict[str, list[bpy.types.Object]],
) -> tuple[Vector, str | None]:
    low, high = _mesh_bounds(obj.data)
    width = max(0.001, high.x - low.x)
    depth = max(0.001, high.y - low.y)
    height = max(0.001, high.z - low.z)
    center_x = (low.x + high.x) / 2.0
    center_y = (low.y + high.y) / 2.0

    placement = str(spec.get("placement", "ground"))
    anchor_key = spec.get("anchor")
    anchor_objs = anchors.get(str(anchor_key), []) if anchor_key else []
    warning = None

    base = target.copy()
    if placement != "ground" and anchor_objs:
        anchor = anchor_objs[-1]
        anchor_low, anchor_high = _anchor_bounds(anchor)
        anchor_center_x = (anchor_low.x + anchor_high.x) / 2.0
        anchor_center_y = (anchor_low.y + anchor_high.y) / 2.0
        anchor_width = max(0.001, anchor_high.x - anchor_low.x)
        anchor_depth = max(0.001, anchor_high.y - anchor_low.y)
        gap = max(0.25, float(spec.get("spacing", 1.5)) * 0.35)

        if placement == "on_top":
            base.x = anchor_center_x
            base.y = anchor_center_y
            base.z = anchor_high.z + 0.005
        elif placement == "next_to":
            base.x = anchor_high.x + gap + width / 2.0
            # Spread siblings along the anchor's depth so they do not overlap.
            base.y = anchor_center_y + target.x
            base.z = anchor_low.z
        elif placement == "behind":
            base.x = anchor_center_x + target.x
            base.y = anchor_high.y + gap + depth / 2.0
            base.z = anchor_low.z
        elif placement == "front":
            base.x = anchor_center_x + target.x
            base.y = anchor_low.y - gap - depth / 2.0
            base.z = anchor_low.z

        if placement == "on_top":
            # Position the object's centre over the anchor surface, but let
            # the caller spread multiple objects across it.
            base.x += target.x
            base.y += target.y
            base.z += 0.0
            # Keep the object inside the anchor footprint.
            base.x = max(anchor_low.x + width / 2.0, min(anchor_high.x - width / 2.0, base.x))
            base.y = max(anchor_low.y + depth / 2.0, min(anchor_high.y - depth / 2.0, base.y))
            if anchor_width < width:
                base.x = anchor_center_x
            if anchor_depth < depth:
                base.y = anchor_center_y
    elif placement != "ground":
        warning = f"Anchor '{anchor_key}' for '{obj.name}' was not found; placed on the ground."

    hover = float(ASSET_RECIPES.get(str(spec.get("asset")), {}).get("hover", 0.0))
    obj.location = (
        base.x - center_x,
        base.y - center_y,
        base.z - low.z + hover,
    )
    return Vector((width, depth, height)), warning


def _ensure_collection(name: str) -> bpy.types.Collection:
    collection = bpy.data.collections.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(collection)
    elif collection.name not in {child.name for child in bpy.context.scene.collection.children}:
        try:
            bpy.context.scene.collection.children.link(collection)
        except RuntimeError:
            pass
    return collection


def _clear_default_objects() -> list[str]:
    """Safely remove only unmodified factory-default Cube/Camera/Light objects."""
    removed = []
    for name, object_type in (("Cube", "MESH"), ("Camera", "CAMERA"), ("Light", "LIGHT")):
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != object_type:
            continue
        # Guard against deleting user-edited objects that happen to share a default name
        if obj.get("nl_asset") or obj.modifiers:
            continue
        if object_type == "MESH":
            if len(obj.data.vertices) != 8 or len(obj.data.polygons) != 6:
                continue
            if obj.location.length > 0.01 or (obj.scale - Vector((1.0, 1.0, 1.0))).length > 0.01:
                continue
        bpy.data.objects.remove(obj, do_unlink=True)
        removed.append(name)
    return removed


def _ground_color(material_name: str) -> list[float]:
    return {
        "grass": [0.16, 0.38, 0.14],
        "sand": [0.78, 0.68, 0.46],
        "snow": [0.90, 0.92, 0.95],
        "stone": [0.42, 0.42, 0.40],
        "water": [0.10, 0.28, 0.45],
    }.get(material_name, [0.34, 0.36, 0.33])


def _create_box_object(
    name: str,
    location: tuple[float, float, float],
    scale: tuple[float, float, float],
    material: bpy.types.Material,
    collection: bpy.types.Collection,
) -> bpy.types.Object:
    bm = bmesh.new()
    matrix = Matrix.Translation(Vector(location)) @ Matrix.Diagonal(Vector((*scale, 1.0)))
    bmesh.ops.create_cube(bm, size=1.0, matrix=matrix)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def _aim_at(obj: bpy.types.Object, target: Vector) -> None:
    direction = target - obj.location
    if direction.length < 1e-6:
        return
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _create_light(
    name: str,
    location: tuple[float, float, float],
    energy: float,
    size: float,
    color: tuple[float, float, float],
    collection: bpy.types.Collection,
    target: Vector,
) -> bpy.types.Object:
    light_data = bpy.data.lights.new(name, type="AREA")
    light_data.energy = energy
    light_data.size = size
    light_data.color = color
    obj = bpy.data.objects.new(name, light_data)
    obj.location = location
    _aim_at(obj, target)
    collection.objects.link(obj)
    return obj


def _create_camera(
    name: str,
    location: tuple[float, float, float],
    target: Vector,
    lens: float,
    collection: bpy.types.Collection,
) -> bpy.types.Object:
    camera_data = bpy.data.cameras.new(name)
    camera_data.lens = lens
    obj = bpy.data.objects.new(name, camera_data)
    obj.location = location
    _aim_at(obj, target)
    collection.objects.link(obj)
    bpy.context.scene.camera = obj
    return obj


def _frame_distance(
    objects: list[bpy.types.Object],
    center: Vector,
    direction: Vector,
    lens: float = 35.0,
    margin: float = 1.06,
) -> float:
    """Camera distance that fits every object's bounding box in frame."""
    scene = bpy.context.scene
    aspect = scene.render.resolution_y / max(1, scene.render.resolution_x)
    tan_h = 18.0 / lens
    tan_v = tan_h * aspect
    forward = (-direction).normalized()
    right = forward.cross(Vector((0.0, 0.0, 1.0)))
    if right.length < 1e-6:
        right = Vector((1.0, 0.0, 0.0))
    right.normalize()
    up = right.cross(forward)

    required = 0.0
    for obj in objects:
        low, high = _anchor_bounds(obj)
        for x in (low.x, high.x):
            for y in (low.y, high.y):
                for z in (low.z, high.z):
                    corner = Vector((x, y, z)) - center
                    need = max(
                        abs(corner.dot(right)) / tan_h,
                        abs(corner.dot(up)) / tan_v,
                    ) - corner.dot(forward)
                    required = max(required, need)
    return max(2.0, required * margin)


def _populate_scene(
    plan: dict[str, Any],
    collection: bpy.types.Collection,
    created: list[bpy.types.Object],
    warnings: list[str],
) -> dict[str, Any]:
    scene_spec = plan.get("scene") or {}
    info: dict[str, Any] = {"ground": None, "lights": [], "camera": None}

    # Frame the actual scene bounds so off-centre groups stay in shot.
    low = Vector((0.0, 0.0, 0.0))
    high = Vector((0.0, 0.0, 0.0))
    if created:
        bounds = [_anchor_bounds(obj) for obj in created]
        low = Vector(
            (
                min(pair[0].x for pair in bounds),
                min(pair[0].y for pair in bounds),
                min(pair[0].z for pair in bounds),
            )
        )
        high = Vector(
            (
                max(pair[1].x for pair in bounds),
                max(pair[1].y for pair in bounds),
                max(pair[1].z for pair in bounds),
            )
        )
    center = (low + high) * 0.5
    radius = max((high - low).length * 0.5, 0.75)

    if scene_spec.get("ground"):
        ground_material = _make_material(
            "NL_Ground_Mat",
            "primary",
            _ground_color(str(scene_spec.get("ground_material", "ground"))),
            "stone",
            "LOW_POLY",
        )
        ground_size = max(radius * 8.0, 30.0)
        ground = _create_box_object(
            _unique_name("NL_Ground"),
            (center.x, center.y, -0.02),
            (ground_size, ground_size, 0.02),
            ground_material,
            collection,
        )
        info["ground"] = ground.name

    if scene_spec.get("lighting"):
        # Crisp directional SUN key light for vibrant shadows + soft sky fill + rim
        sun_data = bpy.data.lights.new(_unique_name("NL_SunKey"), type="SUN")
        sun_data.energy = 3.2
        sun_data.color = (1.0, 0.96, 0.88)
        sun_data.angle = math.radians(2.2)
        sun_obj = bpy.data.objects.new(sun_data.name, sun_data)
        sun_obj.location = (center.x + 8.0, center.y - 6.0, center.z + 12.0)
        _aim_at(sun_obj, Vector((center.x, center.y, center.z)))
        collection.objects.link(sun_obj)
        info["lights"].append(sun_obj.name)

        distance = max(4.0, radius * 1.6)
        target = Vector((center.x, center.y, center.z))
        energy_scale = max(1.0, (radius / 5.0) ** 1.4)
        for name, offset, energy, size, color in (
            (
                "NL_Fill",
                (-distance * 0.9, -distance * 0.4, distance * 0.7),
                120.0,
                distance * 0.9,
                (0.78, 0.88, 1.0),
            ),
            (
                "NL_Rim",
                (-distance * 0.4, distance, distance * 0.8),
                160.0,
                distance * 0.6,
                (1.0, 0.94, 0.86),
            ),
        ):
            location = (center.x + offset[0], center.y + offset[1], center.z + offset[2])
            obj = _create_light(
                _unique_name(name),
                location,
                energy * energy_scale,
                size,
                color,
                collection,
                target,
            )
            info["lights"].append(obj.name)

    if scene_spec.get("camera"):
        direction = Vector((0.8, -1.0, 0.55)).normalized()
        distance = _frame_distance(created, center, direction, lens=35.0)
        camera = _create_camera(
            _unique_name("NL_Camera"),
            tuple(center + direction * distance),
            Vector((center.x, center.y, center.z + radius * 0.1)),
            35.0,
            collection,
        )
        info["camera"] = camera.name

    world_color = scene_spec.get("world_color")
    if world_color:
        world = bpy.context.scene.world
        if world is None:
            world = bpy.data.worlds.new("NL_World")
            bpy.context.scene.world = world
        world.use_nodes = True
        background = world.node_tree.nodes.get("Background")
        if background is not None:
            background.inputs[0].default_value = (*world_color, 1.0)
            background.inputs[1].default_value = 1.0

    return info


# ============================================================================
# Command entry point
# ============================================================================


def _validate_plan(plan: Any) -> tuple[bool, str | None]:
    if not isinstance(plan, dict):
        return False, "Missing or invalid 'plan' object"
    objects = plan.get("objects")
    if not isinstance(objects, list) or not objects:
        return False, "Plan contains no objects"
    return True, None


def handle_build(params: dict[str, Any]) -> dict[str, Any]:
    """Build all objects described by a natural-language modeling plan."""
    plan = params.get("plan")
    ok, error = _validate_plan(plan)
    if not ok:
        return {
            "success": False,
            "error": {
                "code": "INVALID_PLAN",
                "message": error,
                "suggestion": "Call blender_nl_plan first to inspect the parsed plan.",
            },
        }

    collection_name = str(params.get("collection") or plan.get("collection") or "NL_Build")
    style = str(params.get("style") or plan.get("style") or "LOW_POLY").upper()
    raw_seed = params.get("seed")
    if raw_seed is None:
        raw_seed = plan.get("seed", 20260318)
    try:
        seed = int(raw_seed)
    except (TypeError, ValueError):
        seed = 20260318
    clear_defaults = bool(params.get("clear_defaults", True))
    create_scene = bool(params.get("create_scene", True))

    warnings: list[str] = list(plan.get("warnings") or [])
    created: list[bpy.types.Object] = []
    materials_created = 0
    anchors: dict[str, list[bpy.types.Object]] = {}
    anchor_slot_cursor: dict[str, int] = {}
    clean_start = False

    try:
        ensure_object_mode()
        if clear_defaults:
            clean_start = bool(_clear_default_objects())

        collection = _ensure_collection(collection_name)

        for spec in plan.get("objects", []):
            if not isinstance(spec, dict):
                continue

            asset = str(spec.get("asset", "generic"))
            label = str(spec.get("label") or asset).replace(" ", "_")
            count = max(1, min(200, int(spec.get("count", 1) or 1)))
            layout = str(spec.get("layout", "single"))
            placement = str(spec.get("placement", "ground"))
            offsets = _layout_offsets(spec, seed + len(created))

            # Distribute multiple groups sitting on the same anchor.
            anchor_key = str(spec.get("anchor") or "")
            slot_start = 0
            if placement == "on_top" and anchor_key:
                slot_start = anchor_slot_cursor.get(anchor_key, 0)

            stack_top: float | None = None
            spec_objects: list[bpy.types.Object] = []

            for index in range(count):
                name = _unique_name(f"NL_{label}_{len(created) + 1:02d}")
                yaw = 0.0
                if layout == "scatter":
                    yaw = random.Random(seed + len(created) * 31 + index).uniform(0.0, 360.0)

                obj, materials, asset_warnings = _build_asset_object(
                    spec, name, collection, style, yaw
                )
                warnings.extend(asset_warnings)
                materials_created += len(materials)

                target = _ground_target(spec, offsets[index])
                anchor_objs = anchors.get(str(spec.get("anchor")), []) if spec.get("anchor") else []
                if placement == "on_top" and anchor_objs:
                    anchor_low, anchor_high = _anchor_bounds(anchor_objs[-1])
                    width = max(0.001, anchor_high.x - anchor_low.x)
                    depth = max(0.001, anchor_high.y - anchor_low.y)
                    slot = slot_start + index
                    slot_offset = _slot_offset(slot, width, depth)
                    target = Vector((slot_offset.x, slot_offset.y, 0.0))

                _size, positioning_warning = _position_object(obj, spec, target, anchors)
                if positioning_warning:
                    warnings.append(positioning_warning)

                # Prevent scattered objects from spawning inside previously placed buildings/props
                if layout == "scatter" and placement == "ground" and created:
                    low_o, high_o = _anchor_bounds(obj)
                    half_w = max(0.25, (high_o.x - low_o.x) * 0.5)
                    half_d = max(0.25, (high_o.y - low_o.y) * 0.5)
                    margin = 0.40
                    rng_push = random.Random(seed + len(created) * 97 + index)
                    for attempt in range(24):
                        cx = (low_o.x + high_o.x) * 0.5
                        cy = (low_o.y + high_o.y) * 0.5
                        collided = False
                        for prev in created:
                            pl, ph = _anchor_bounds(prev)
                            pcx = (pl.x + ph.x) * 0.5
                            pcy = (pl.y + ph.y) * 0.5
                            phw = max(0.25, (ph.x - pl.x) * 0.5)
                            phd = max(0.25, (ph.y - pl.y) * 0.5)
                            if abs(cx - pcx) < (half_w + phw + margin) and abs(cy - pcy) < (
                                half_d + phd + margin
                            ):
                                collided = True
                                break
                        if not collided:
                            break
                        ang = rng_push.uniform(0.0, math.tau)
                        step = 1.6 + attempt * 0.65
                        obj.location.x += math.cos(ang) * step
                        obj.location.y += math.sin(ang) * step
                        low_o, high_o = _anchor_bounds(obj)

                if layout == "stack":
                    low, high = _mesh_bounds(obj.data)
                    if stack_top is None:
                        stack_top = obj.location.z + high.z
                    else:
                        obj.location.z = stack_top - low.z
                        stack_top = obj.location.z + high.z

                created.append(obj)
                spec_objects.append(obj)

            if placement == "on_top" and anchor_key:
                anchor_slot_cursor[anchor_key] = slot_start + count
            anchors.setdefault(asset, []).extend(spec_objects)

        scene_info: dict[str, Any] = {"ground": None, "lights": [], "camera": None}
        if create_scene:
            scene_info = _populate_scene(plan, collection, created, warnings)

        if created:
            bpy.context.view_layer.objects.active = created[-1]

        return {
            "success": True,
            "data": {
                "collection": collection.name,
                "style": style,
                "created_count": len(created),
                "objects": [
                    {
                        "name": obj.name,
                        "asset": obj.get("nl_asset", ""),
                        "location": [round(value, 4) for value in obj.location],
                        "dimensions": [
                            round(high - low, 4)
                            for low, high in zip(
                                _mesh_bounds(obj.data)[0],
                                _mesh_bounds(obj.data)[1],
                                strict=True,
                            )
                        ],
                    }
                    for obj in created
                ],
                "materials_created": materials_created,
                "scene": scene_info,
                "cleared_defaults": clean_start,
                "warnings": warnings,
            },
        }

    except Exception as exc:  # pragma: no cover - exercised inside Blender only
        return {
            "success": False,
            "error": {
                "code": "NL_BUILD_ERROR",
                "message": str(exc),
                "created_before_error": [obj.name for obj in created],
            },
        }
