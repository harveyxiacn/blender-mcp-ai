# 自然语言建模 与 提示词生成大师

这两组工具让智能体直接用一句话搭场景，也能把美术提示词变成可执行的建模方案 ——
每一步都不需要额外调用一次大模型。

| 工具族 | 模块 | 工具数 | 作用 |
|---|---|---|---|
| 自然语言建模 | `nl_modeling` | 4 | 把英文/中文描述解析成结构化计划，并直接在 Blender 中生成 |
| 提示词生成大师 | `prompt_master` | 4 | 生成/增强美术提示词，并把提示词转成建模任务书 |

两个模块都属于 `CORE_MODULES`，因此在默认 `skill` 配置以及其余任何配置下都可用，
无需激活技能组。

## 自然语言建模

### 工具

| 工具 | 说明 | 主要参数 |
|---|---|---|
| `blender_nl_build` | 一步完成「解析 + 建模」 | `description`（必填）、`collection`、`style`、`auto_scene`、`create_scene`、`clear_defaults`、`seed` |
| `blender_nl_plan` | 只解析成计划，**不改动场景** | `description`（必填）、`style`、`auto_scene`、`seed` |
| `blender_nl_build_plan` | 执行 `blender_nl_plan` 返回的计划（可先手工修改） | `plan`（必填）、`collection`、`create_scene`、`clear_defaults` |
| `blender_nl_library` | 列出支持的资产、风格、颜色、材质、排布与位置关系 | — |

### 快速上手

```python
# 一步建模
blender_nl_build(
    description="三棵低多边形松树和一辆红色汽车，草地地面",
    auto_scene=True,
)

# 先看计划，改完再建
plan = blender_nl_plan(description="一张木桌，上面有一个杯子和一本书")
plan["data"]["plan"]["objects"][0]["material"] = "marble"
blender_nl_build_plan(plan=plan["data"]["plan"])
```

`blender_nl_build` 会返回创建的对象、材质数量、附加的场景元素，以及解析出的计划与摘要：

```
Style: LOW_POLY
Objects: 2
- 3x pine_tree
- 1x car (red)
Scene: ground, lighting, camera
```

![示例：由一句话生成的三棵低多边形松树与一辆红色汽车](../assets/nl_modeling_example.png)

### 解析器能识别什么

描述会按逗号、`and`、`with`，以及中文的 `，` / `和` / `与` / `还有` 切分成短句。
每个短句按任意顺序扫描以下元素：

| 元素 | 示例 |
|---|---|
| 数量 | `三`、`5`、`three` |
| 尺寸 | `大号`、`小`、`高大`、`宽`、`big`、`tiny`（按比例缩放资产） |
| 颜色 | `红色`、`蓝色`、`red`、`emerald` |
| 材质 | `木制`、`金属`、`玻璃`、`发光`、`wooden` |
| 资产 | `桌子`、`松树`、`水晶`、`table`、`pine tree`（内置 35 种资产） |
| 排布 | `一排`、`围成一圈`、`方阵`、`散落`、`堆叠` |
| 位置关系 | `上面`、`旁边`、`后面`、`前面`、`on top of`、`next to` |

下面两种写法会得到同一份计划：

```
三把大号红色木椅
three big red wooden chairs
```

关键字匹配不区分大小写，并支持复数（`chair` / `chairs`、`tree` / `树`）。
无法识别的名词也不会被丢弃：会生成一个同名通用占位体，并在 `warnings` 中说明。

### 内置资产

```
arch, barrel, bench, book, campfire, car, chair, character, chest, cloud,
cone, crate, crystal, cube, cylinder, fence, flower, house, lamp, mountain,
mug, mushroom, pine_tree, plane, planet, potted_plant, robot, rock, shield,
sphere, sword, table, torus, tower, tree
```

完整的别名表（含中文名）请调用 `blender_nl_library`，它同时返回风格、颜色、材质、
排布等全部词表，是权威清单。

### 风格

| 计划风格 | 触发词 | 几何处理 |
|---|---|---|
| `PIXEL` | 像素风、8-bit、voxel | 极低分段、方块化形体 |
| `LOW_POLY` | 低多边形、低模、low poly | 8–16 分段、平直着色 |
| `TOON` | 卡通、动漫、二次元、赛璐璐 | 简化平滑形体、纯色块 |
| `STYLIZED` | 风格化、stylized | 默认比例、图形化造型 |
| `HAND_PAINTED` | 手绘、painterly | 平滑着色、暖色调 |
| `SEMI_REALISTIC` | 半写实、semi-realistic | 适中分段 |
| `PBR_REALISTIC` | 写实、照片级、photorealistic | 24–64 分段、物理材质 |
| `AAA` | 电影级、3A、cinematic | 高分段、分层材质 |

传 `style=` 可以覆盖文本推断出的风格。

### 位置关系与排布

* `上面` / `on top` 会把物体放到前文最近的「大件」锚点（桌子、箱子等）之上；
  多个物体可以共用同一锚点，会自动分散在台面上。
* `旁边`、`后面`、`前面` 按锚点相对定位。
* 排布作用于同一资产组：`围成一圈`、`一排`、`方阵`、`散落`、`堆叠`。
  多个独立的地面物体组会自动排成居中的一行，避免互相穿插。

### 场景设置

描述里还可以顺便要求场景元素：

| 说法 | 效果 |
|---|---|
| `草地`、`grass ground`、`with a ground` | 生成地面，颜色取自 `grass` / `sand` / `snow` / `stone` / `water` |
| `灯光`、`studio lighting` | 三点区域光 |
| `相机`、`camera` | 相机，自动按生成物体取景 |
| `auto_scene=True` | 强制生成以上三项 |

相机会根据所有已创建物体的实际包围盒定位，使用 35mm 镜头，距离随场景半径缩放，
因此横排铺开的物体也能完整入镜。

### 计划格式

`blender_nl_plan` 完全在服务端计算，不连接 Blender，因此是审阅、修改场景的安全位置。

```json
{
  "version": "1.0",
  "description": "一张木桌，上面有一个杯子和一本书",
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

| 字段 | 含义 |
|---|---|
| `count` | 该条计划生成的实例数 |
| `color` / `color_rgb` | 颜色名及其解析后的 sRGB 值 |
| `material` | 材质预设（`wood`、`metal`、`glass`、`emissive` 等） |
| `scale` | 按轴缩放系数 |
| `layout` / `spacing` | `single`、`row`、`circle`、`grid`、`scatter`、`stack` |
| `placement` / `anchor` | `ground`、`on_top`、`next_to`、`behind`、`front` |
| `location` / `rotation` | 计划空间中的位置与欧拉旋转 |
| `approximate_count` | 数量来自模糊表述时为 `true` |
| `warnings` | 未识别的短语与回退处理，显式上报而非隐藏 |

微调建模结果的推荐做法就是改计划：改数量、换颜色、改标签，再调用
`blender_nl_build_plan`。插件在创建前会再次校验计划。

## 提示词生成大师

### 工具

| 工具 | 说明 | 主要参数 |
|---|---|---|
| `blender_prompt_generate` | 生成优化后的提示词、负面提示词与多个变体 | `subject`（必填）、`target`、`style`、`details`、`material`、`lighting`、`composition`、`background`、`palette`、`negative`、`variations`（1–8）、`seed` |
| `blender_prompt_enhance` | 增强一段粗糙的提示词 | `prompt`（必填）、`target`、`style`、`lighting`、`composition`、`details`、`negative` |
| `blender_prompt_library` | 列出全部 target/style/lighting/composition/material/background/palette 键名 | — |
| `blender_prompt_to_modeling_brief` | 把视觉创意转成建模任务书 + NL 建模计划 | `subject`（必填）、`style`、`details`、`material`、`auto_build`、`collection` |

### 目标类型

| target | 提示词侧重 |
|---|---|
| `image` | 插画构图、单一主体 |
| `texture` | 无缝、可平铺、顶视、无方向光与投影 |
| `3d_model` | 原点居中、拓扑干净、游戏可用、正交视图 |
| `render` | 相机、镜头、灯光、景深、成片质量 |
| `animation` | 运动语言、循环、关键姿态、帧间一致性 |
| `blender_brief` | 面向 3D 美术的形体语言与制作约束 |

### 风格与修饰项

风格预设：`concept_art`、`photorealistic`、`cinematic`、`anime`、`toon`、
`low_poly`、`pixel_art`、`sci_fi`、`cyberpunk`、`fantasy`、`dark_fantasy`、
`claymation`、`watercolor`、`isometric`、`product`、`3d_render`、
`hand_painted`、`stylized`。

修饰项：灯光 —— `studio`、`golden_hour`、`dramatic`、`neon`、`overcast`、
`moonlight`、`candle`、`flat`、`rim`；构图 —— `three_quarter`、`front`、
`side`、`top_down`、`close_up`、`wide`、`low_angle`、`isometric`、`portrait`、
`diorama`；材质 —— `wood`、`metal`、`gold`、`stone`、`fabric`、`glass`、
`skin`、`leather`、`emissive`、`ceramic`、`plastic`；背景 —— `neutral`、
`white`、`black`、`transparent`、`environment`、`gradient`；色调 —— `warm`、
`cool`、`vibrant`、`muted`、`monochrome`、`pastel`、`high_contrast`、`earthy`、
`neon`。

未指定的修饰项会按风格与目标自动补齐：`cinematic` 默认戏剧光，`isometric`
默认等距构图，`texture` 目标默认顶视。无法识别的风格键会保留在
`unused_terms` 中，而不是被静默丢弃。

### 示例

```python
blender_prompt_generate(
    subject="一个风化的宝箱",
    target="3d_model",
    style="low_poly",
    material="wood",
    variations=3,
)
```

返回 `prompt`、`negative_prompt`、`variants`（每个变体带自己的灯光与构图）、
`structure`（解析后的主体/目标/风格/材质/灯光）、`suggested_tools`、`tips`、
`unused_terms`。

`blender_prompt_enhance` 返回 `original`、`enhanced`、`negative_prompt`、
`changes`（改了什么，人类可读）与 `suggested_tools`，方便智能体解释自己的修改，
而不是悄悄重写提示词。

### 从提示词到模型

`blender_prompt_to_modeling_brief` 把整个回路闭合：

1. 为主体生成 `blender_brief` 提示词；
2. 把提示词风格映射为 Blender 风格（`low_poly → LOW_POLY`、
   `anime`/`toon → TOON`、`photorealistic → PBR_REALISTIC`、
   `watercolor → HAND_PAINTED` 等）；
3. 把主体解析成 NL 建模计划；
4. 返回 `modeling_brief`：比例与形体、材质方向、细节清单、需要避免的问题、
   验收标准与叙事版任务书；
5. `auto_build=True` 时立即执行计划，并附带 `build_result`。

```python
blender_prompt_to_modeling_brief(
    subject="赛博朋克霓虹街边小贩",
    style="cyberpunk",
    auto_build=True,
)
```

## 提示与限制

* 解析器完全本地、确定性运行 —— 不依赖外部大模型、网络或 API key。
  同一段描述永远得到同一份计划。
* 生成质量是「图元 + 配方」级别，不是雕刻。适合先搭 blockout，再用
  `modeling` / `materials` 技能组里的工具细化。
* `clear_defaults`（默认 `true`）只删除 Blender 默认的 `Cube`、`Camera`、
  `Light`，绝不删除用户物体。
* `create_scene=False` 只建物体，不加地面、灯光和相机，适合并入已有场景。
* 每次都要看 `warnings`：无法识别的名词与通用占位体都会在这里上报；无法识别的
  形容词会被直接忽略。
* `seed` 让 `scatter` 排布与随机旋转可复现；传同一个 `seed` 即可重现同一布局。
