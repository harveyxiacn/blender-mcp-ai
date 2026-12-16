# Natural-Language Modeling & Prompt Master

Two tool families that let an agent go from a sentence to a scene — and from an
art-direction prompt to a build plan — without a separate LLM call per step.

| Family | Module | Tools | What it does |
|---|---|---|---|
| Natural-language modeling | `nl_modeling` | 4 | Parse English/中文 into a structured plan; build it in Blender |
| Prompt master | `prompt_master` | 4 | Generate/enhance art-direction prompts; convert one into a modeling brief |

Both modules are part of `CORE_MODULES`, so they are available in the default
`skill` profile and in every other profile without activating a skill.

## Natural-language modeling

### Tools

| Tool | Description | Key parameters |
|---|---|---|
| `blender_nl_build` | Parse a description and build it in one call | `description` (required), `collection`, `style`, `auto_scene`, `create_scene`, `clear_defaults`, `seed` |
| `blender_nl_plan` | Parse into a plan **without touching the scene** | `description` (required), `style`, `auto_scene`, `seed` |
| `blender_nl_build_plan` | Execute a plan returned by `blender_nl_plan` (editable) | `plan` (required), `collection`, `create_scene`, `clear_defaults` |
| `blender_nl_library` | List the supported assets, styles, colors, materials, layouts and relations | — |

### Quick start

```python
# One-shot build
blender_nl_build(
    description="three low-poly pine trees and a red car on a grass ground",
    auto_scene=True,
)

# Plan, inspect, then build
plan = blender_nl_plan(description="一张木桌，上面有一个杯子和一本书")
plan["data"]["plan"]["objects"][0]["material"] = "marble"
blender_nl_build_plan(plan=plan["data"]["plan"])
```

`blender_nl_build` returns the created objects, material count, and the scene
elements it added, together with the parsed plan and a human-readable summary:

```
Style: LOW_POLY
Objects: 2
- 3x pine_tree
- 1x car (red)
Scene: ground, lighting, camera
```

![Example output: three low-poly pine trees and a red car built from one sentence](../assets/nl_modeling_example.png)

### What the parser understands

A description is split into clauses at commas, `and`, `with`, and the Chinese
`,` / `和` / `与` / `还有`. Each clause is scanned for, in any order:

| Element | Examples |
|---|---|
| Count | `three`, `5`, `二十` |
| Size | `big`, `tiny`, `tall`, `wide`, `小号`, `高大` (scales the asset) |
| Color | `red`, `蓝色`, `emerald` |
| Material | `wooden`, `metal`, `glass`, `发光` |
| Asset | `table`, `pine tree`, `桌子`, `水晶` (35 built-in assets, see below) |
| Layout | `in a row`, `in a circle`, `in a grid`, `scattered`, `stacked`, `一排`, `散落` |
| Relation | `on top of`, `next to`, `behind`, `in front of`, `上面`, `旁边` |

So all of these produce the same plan:

```
three big red wooden chairs
三把大号红色木椅
```

Keyword scanning is case-insensitive and plural aware (`chair` / `chairs`,
`trees` / `树`). Unknown nouns still produce an object: they fall back to a
generic proxy mesh labelled with the noun, plus a warning, so a description is
never silently dropped.

### Assets

```
arch, barrel, bench, book, campfire, car, chair, character, chest, cloud,
cone, crate, crystal, cube, cylinder, fence, flower, house, lamp, mountain,
mug, mushroom, pine_tree, plane, planet, potted_plant, robot, rock, shield,
sphere, sword, table, torus, tower, tree
```

Call `blender_nl_library` for the full alias table (including Chinese names) —
it is the authoritative list and also returns the style/color/material/layout
vocabulary.

### Styles

| Plan style | Trigger phrases | Geometry treatment |
|---|---|---|
| `PIXEL` | pixel art, 8-bit, voxel, 像素风 | Very low segment counts, blocky forms |
| `LOW_POLY` | low poly, 低多边形, 低模 | 8–16 segments, flat shading |
| `TOON` | toon, cartoon, anime, 卡通 | Smooth simplified forms, flat colors |
| `STYLIZED` | stylized, 风格化 | Default proportions, graphic shapes |
| `HAND_PAINTED` | hand-painted, 手绘 | Smooth shading, warm palette |
| `SEMI_REALISTIC` | semi-realistic, 半写实 | Balanced segment counts |
| `PBR_REALISTIC` | photorealistic, 写实 | 24–64 segments, physical materials |
| `AAA` | cinematic, 电影级, 3A | High segment counts, layered materials |

Pass `style=` to override what the text implies.

### Relations and layout

* `on top` / `上面` attaches an object to the nearest preceding large anchor
  (`table`, `chest`, …). Several objects can share one anchor; they are spread
  across its top surface.
* `next to`, `behind`, `in front of` position an object relative to its anchor.
* Layouts apply within one asset group: `in a circle`, `in a row`, `in a grid`,
  `scattered`, `stacked`. Groups that are independent on the ground are laid
  out in a centred row automatically, so one group never lands inside another.

### Scene setup

The description can also request scene elements:

| Phrase | Effect |
|---|---|
| `grass ground`, `草地上`, `with a ground` | Ground plane, colour taken from `grass` / `sand` / `snow` / `stone` / `water` |
| `lighting`, `studio lighting`, `灯光` | Three-point area lighting |
| `camera`, `相机` | Camera framed automatically around the built objects |
| `auto_scene=True` | Force all three |

The camera is placed from the actual bounding box of the created objects — it
uses a 35 mm lens and scales its distance with the scene radius, so a wide row
of objects stays fully in frame.

### The plan format

`blender_nl_plan` is pure computation on the server side: it never contacts
Blender. That makes it the safe place to review or edit a scene before building
it.

```json
{
  "version": "1.0",
  "description": "a wooden table with a cup and a book on top",
  "style": "LOW_POLY",
  "seed": 20260318,
  "objects": [
    {
      "asset": "table", "label": "table", "count": 1,
      "color": null, "color_rgb": null, "material": "wood",
      "scale": [1.0, 1.0, 1.0], "layout": "single", "spacing": 2.2,
      "location": [0.0, 0.0, 0.0], "placement": "ground", "anchor": null,
      "rotation": [0.0, 0.0, 0.0], "approximate_count": false
    },
    {
      "asset": "mug", "label": "mug", "count": 1,
      "color": null, "color_rgb": null, "material": null,
      "scale": [1.0, 1.0, 1.0], "layout": "single", "spacing": 0.8,
      "location": [0.0, 0.0, 0.0], "placement": "on_top", "anchor": "table",
      "rotation": [0.0, 0.0, 0.0], "approximate_count": false
    }
  ],
  "scene": {
    "ground": true, "ground_material": "ground",
    "lighting": true, "camera": true, "world_color": null
  },
  "warnings": []
}
```

| Field | Meaning |
|---|---|
| `count` | Instances created from this spec |
| `color` / `color_rgb` | Named colour and its resolved sRGB value |
| `material` | Material preset (`wood`, `metal`, `glass`, `emissive`, …) |
| `scale` | Per-axis multiplier applied to the recipe |
| `layout` / `spacing` | `single`, `row`, `circle`, `grid`, `scatter`, `stack` |
| `placement` / `anchor` | `ground`, `on_top`, `next_to`, `behind`, `front` |
| `location` / `rotation` | Plan-space position and Euler rotation |
| `approximate_count` | `true` when the parser inferred a count from a vague phrase |
| `warnings` | Unrecognised phrases and fallbacks, surfaced instead of hidden |

Editing a plan is the intended way to fine-tune a build: change counts, swap
colours, rename labels, then call `blender_nl_build_plan`. The addon validates
the plan again before creating anything.

## Prompt master

### Tools

| Tool | Description | Key parameters |
|---|---|---|
| `blender_prompt_generate` | Build an optimized prompt plus negative prompt and variants | `subject` (required), `target`, `style`, `details`, `material`, `lighting`, `composition`, `background`, `palette`, `negative`, `variations` (1–8), `seed` |
| `blender_prompt_enhance` | Improve an existing rough prompt | `prompt` (required), `target`, `style`, `lighting`, `composition`, `details`, `negative` |
| `blender_prompt_library` | List every target/style/lighting/composition/material/background/palette key | — |
| `blender_prompt_to_modeling_brief` | Turn a visual idea into a modeling brief + NL build plan | `subject` (required), `style`, `details`, `material`, `auto_build`, `collection` |

### Targets

| Target | Prompt emphasis |
|---|---|
| `image` | Illustration framing, single hero subject |
| `texture` | Seamless, tileable, top-down, no directional lighting/shadow |
| `3d_model` | Centered at origin, clean topology, game-ready, orthographic views |
| `render` | Camera, lens, lighting, depth of field, final-frame quality |
| `animation` | Motion language, loop, key pose, frame consistency |
| `blender_brief` | Shape language and production constraints for a 3D artist |

### Styles and modifiers

Style presets: `concept_art`, `photorealistic`, `cinematic`, `anime`, `toon`,
`low_poly`, `pixel_art`, `sci_fi`, `cyberpunk`, `fantasy`, `dark_fantasy`,
`claymation`, `watercolor`, `isometric`, `product`, `3d_render`,
`hand_painted`, `stylized`.

Modifiers: lighting — `studio`, `golden_hour`, `dramatic`, `neon`, `overcast`,
`moonlight`, `candle`, `flat`, `rim`; composition — `three_quarter`, `front`,
`side`, `top_down`, `close_up`, `wide`, `low_angle`, `isometric`, `portrait`,
`diorama`; materials — `wood`, `metal`, `gold`, `stone`, `fabric`, `glass`,
`skin`, `leather`, `emissive`, `ceramic`, `plastic`; backgrounds — `neutral`,
`white`, `black`, `transparent`, `environment`, `gradient`; palettes — `warm`,
`cool`, `vibrant`, `muted`, `monochrome`, `pastel`, `high_contrast`, `earthy`,
`neon`.

Unspecified modifiers fall back to whatever the style and target imply — a
`cinematic` style picks dramatic lighting, an `isometric` style picks an
isometric composition, and a `texture` target picks top-down framing. Unknown
style keys are preserved in `unused_terms` rather than discarded.

### Example

```python
blender_prompt_generate(
    subject="a weathered treasure chest",
    target="3d_model",
    style="low_poly",
    material="wood",
    variations=3,
)
```

Returns `prompt`, `negative_prompt`, `variants` (each with its own lighting and
composition), `structure` (the resolved subject/target/style/material/lighting
breakdown), `suggested_tools`, `tips` and `unused_terms`.

`blender_prompt_enhance` returns `original`, `enhanced`, `negative_prompt`,
`changes` (a human-readable list of what was added) and `suggested_tools`, so
an agent can explain its edit instead of silently rewriting the prompt.

### From prompt to model

`blender_prompt_to_modeling_brief` closes the loop:

1. Generates a `blender_brief` prompt for the subject.
2. Maps the prompt style onto a Blender style (`low_poly → LOW_POLY`,
   `anime`/`toon → TOON`, `photorealistic → PBR_REALISTIC`,
   `watercolor → HAND_PAINTED`, …).
3. Parses the subject into an NL plan.
4. Returns a `modeling_brief` containing proportions/forms, material direction,
   a detail checklist, pitfalls to avoid, acceptance checks and a narrative
   brief.
5. With `auto_build=True`, executes the plan immediately and attaches the
   `build_result`.

```python
blender_prompt_to_modeling_brief(
    subject="a neon cyberpunk street vendor",
    style="cyberpunk",
    auto_build=True,
)
```

## Tips and limitations

* The parser is deterministic and local — no external LLM, no network, no API
  key. The same description always yields the same plan.
* Build quality is primitives-and-recipes, not sculpting. Use the plan to
  block out a scene, then refine with the modeling/material tools (activate the
  `modeling` or `materials` skill).
* `clear_defaults` (default `true`) removes Blender's default `Cube`, `Camera`
  and `Light` only — never user objects.
* `create_scene=False` builds the objects without adding a ground, lights or
  camera, which is useful when importing into an existing scene.
* Check `warnings` in every result. Unknown nouns and fallback proxies are
  reported there rather than failing silently; unrecognised adjectives are
  simply ignored.
* Seeds make `scatter` layouts and random rotations reproducible. Pass the same
  `seed` to recreate the same arrangement.
