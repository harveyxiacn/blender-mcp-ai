"""Rule-based natural-language parser for the Blender NL modeling tools.

The MCP server is the LLM-facing side of this project, but a tool call still has
to arrive at Blender as concrete data.  This module turns a short English or
简体中文 description (for example ``"三棵低多边形树和一辆红色汽车"``) into a
deterministic JSON *build plan* that the addon can execute without any external
service:

* style detection (low poly / toon / pixel / realistic / ...)
* object vocabulary (trees, tables, cars, robots, props, ...)
* counts, colours, materials, size adjectives and layout (row/circle/grid/...)
* simple spatial relations (on top of / next to / behind / in front of)
* optional scene setup (ground, lighting, camera)

The parser deliberately stays dependency-free and side-effect-free so it can be
unit tested on any machine, not only inside Blender.
"""

from __future__ import annotations

import math
import random
import re
from typing import Any

# ============================================================================
# Vocabulary
# ============================================================================

# Canonical asset name -> aliases.  Aliases are matched longest-first, so
# "treasure chest" wins over "chest" and "松树" wins over "树".
ASSET_ALIASES: dict[str, tuple[str, ...]] = {
    "cube": ("cube", "box", "block", "立方体", "方块", "盒子"),
    "sphere": ("sphere", "ball", "球体", "球"),
    "cylinder": ("cylinder", "圆柱体", "圆柱"),
    "cone": ("cone", "圆锥体", "圆锥", "锥体"),
    "torus": ("torus", "donut", "doughnut", "ring", "圆环", "甜甜圈"),
    "plane": ("plane", "flat plane", "平面"),
    "table": ("table", "desk", "dining table", "桌子", "书桌", "餐桌", "木桌", "桌"),
    "chair": ("chair", "stool", "椅子", "凳子", "木椅", "餐椅", "椅"),
    "bench": ("bench", "long bench", "长椅", "长凳"),
    "tree": ("tree", "树木", "大树", "树"),
    "pine_tree": ("pine tree", "pine", "fir", "christmas tree", "松树", "圣诞树", "杉树"),
    "potted_plant": (
        "potted plant",
        "houseplant",
        "plant",
        "盆栽",
        "绿植",
        "植物",
    ),
    "flower": ("flower", "花朵", "花"),
    "rock": ("rock", "stone", "boulder", "石头", "岩石", "石块"),
    "house": ("house", "home", "cottage", "房子", "房屋", "小屋", "别墅"),
    "tower": ("tower", "building", "skyscraper", "塔楼", "塔", "大楼", "建筑"),
    "car": ("car", "vehicle", "automobile", "汽车", "轿车", "车"),
    "robot": ("robot", "机器人"),
    "character": ("character", "person", "human", "figure", "角色", "人物", "小人"),
    "sword": ("sword", "blade", "剑", "刀"),
    "shield": ("shield", "盾牌", "盾"),
    "lamp": ("lamp", "desk lamp", "street lamp", "台灯", "路灯", "灯具"),
    "book": ("book", "书本", "书"),
    "mug": ("mug", "cup", "tea cup", "coffee cup", "马克杯", "茶杯", "杯子", "杯"),
    "barrel": ("barrel", "cask", "木桶", "桶"),
    "crate": ("crate", "wooden crate", "板条箱", "木箱"),
    "chest": ("treasure chest", "chest", "宝箱", "箱子"),
    "fence": ("fence", "栅栏", "围栏"),
    "arch": ("arch", "portal", "gate", "拱门", "传送门", "大门"),
    "mountain": ("mountain", "hill", "高山", "小山", "山"),
    "cloud": ("cloud", "云朵", "云"),
    "crystal": ("crystal", "gem", "crystal cluster", "水晶", "宝石", "晶体"),
    "mushroom": ("mushroom", "蘑菇"),
    "campfire": ("campfire", "fire pit", "篝火", "营火", "火堆"),
    "planet": ("planet", "星球", "行星"),
}

# Domain-specific assets live in a separate vocabulary so the addon's core
# recipe table can add matching recipes independently while the parser still
# resolves the full merged vocabulary (``ALL_ASSET_ALIASES``) on every scan.
DOMAIN_ASSET_ALIASES: dict[str, tuple[str, ...]] = {
    "sport_character": (
        "乒乓球运动员",
        "羽毛球运动员",
        "网球运动员",
        "篮球运动员",
        "足球运动员",
        "运动员",
        "球员",
        "选手",
        "table tennis player",
        "ping pong player",
        "ping-pong player",
        "badminton player",
        "tennis player",
        "basketball player",
        "football player",
        "soccer player",
        "sports player",
        "sport player",
        "player",
        "athlete",
    ),
    "table_tennis_table": (
        "乒乓球桌",
        "乒乓球台",
        "球台",
        "table tennis table",
        "ping pong table",
        "ping-pong table",
    ),
    "table_tennis_paddle": (
        "乒乓球拍",
        "球拍",
        "拍子",
        "table tennis paddle",
        "ping pong paddle",
        "ping-pong paddle",
        "racket",
        "paddle",
    ),
    "table_tennis_ball": (
        "乒乓球",
        "ping pong ball",
        "ping-pong ball",
        "table tennis ball",
    ),
    "lighthouse": ("lighthouse", "灯塔"),
    "bridge": ("wooden bridge", "footbridge", "bridge", "木桥", "小桥", "桥"),
    "market_stall": ("market stall", "food stall", "stall", "booth", "小摊", "摊位", "集市摊"),
    "balloon_arch": ("balloon arch", "气球拱门", "彩虹拱门"),
    "fruit_tree": ("fruit tree", "apple tree", "orange tree", "果树", "苹果树", "橘子树"),
}

ALL_ASSET_ALIASES: dict[str, tuple[str, ...]] = {
    **ASSET_ALIASES,
    **DOMAIN_ASSET_ALIASES,
}

# Default colour for the "primary" material slot of each asset.  A colour in the
# description overrides this value.
ASSET_DEFAULT_COLORS: dict[str, list[float]] = {
    "cube": [0.55, 0.60, 0.68],
    "sphere": [0.55, 0.62, 0.75],
    "cylinder": [0.58, 0.60, 0.64],
    "cone": [0.65, 0.58, 0.48],
    "torus": [0.70, 0.55, 0.35],
    "plane": [0.55, 0.60, 0.55],
    "table": [0.48, 0.31, 0.17],
    "chair": [0.52, 0.35, 0.20],
    "bench": [0.50, 0.33, 0.19],
    "tree": [0.20, 0.50, 0.22],
    "pine_tree": [0.13, 0.38, 0.20],
    "potted_plant": [0.22, 0.52, 0.24],
    "flower": [0.85, 0.30, 0.42],
    "rock": [0.48, 0.48, 0.46],
    "house": [0.82, 0.76, 0.64],
    "tower": [0.58, 0.60, 0.66],
    "car": [0.75, 0.12, 0.15],
    "robot": [0.62, 0.66, 0.72],
    "character": [0.84, 0.66, 0.52],
    "sword": [0.72, 0.74, 0.78],
    "shield": [0.35, 0.42, 0.66],
    "lamp": [0.88, 0.78, 0.52],
    "book": [0.32, 0.45, 0.68],
    "mug": [0.86, 0.84, 0.78],
    "barrel": [0.55, 0.36, 0.20],
    "crate": [0.55, 0.40, 0.24],
    "chest": [0.55, 0.34, 0.18],
    "fence": [0.58, 0.45, 0.30],
    "arch": [0.62, 0.58, 0.52],
    "mountain": [0.42, 0.44, 0.46],
    "cloud": [0.92, 0.94, 0.97],
    "crystal": [0.35, 0.78, 0.92],
    "mushroom": [0.80, 0.22, 0.20],
    "campfire": [0.95, 0.45, 0.12],
    "planet": [0.48, 0.56, 0.78],
    "generic": [0.58, 0.62, 0.70],
}

DOMAIN_ASSET_DEFAULT_COLORS: dict[str, list[float]] = {
    "sport_character": [0.80, 0.62, 0.50],
    "table_tennis_table": [0.10, 0.28, 0.52],
    "table_tennis_paddle": [0.78, 0.16, 0.14],
    "table_tennis_ball": [0.94, 0.93, 0.90],
}
ASSET_DEFAULT_COLORS.update(DOMAIN_ASSET_DEFAULT_COLORS)

# Character modifier vocabulary.  These descriptive phrases belong to the
# nearest character / sport_character (clothing, hair, equipment, pose) and
# their character spans are consumed before asset scanning.  That prevents
# "球衣" / "球拍" / "球鞋" from spawning stray spheres or paddles.
MODIFIER_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "clothing": {
        "jersey": ("运动上衣", "球衣", "jersey", "sports shirt", "shirt"),
        "sportswear": ("运动套装", "运动服", "sportswear", "tracksuit", "uniform"),
        "shorts": ("短裤", "shorts"),
        "sneakers": ("运动鞋", "球鞋", "sneakers", "sneaker", "trainers", "trainer"),
        "wristband": ("护腕", "wristband", "sweatband"),
        "headband": ("发带", "headband"),
        "pants": ("运动长裤", "长裤", "pants", "trousers"),
    },
    "hair": {
        "short_hair": ("短发", "short hair"),
        "long_hair": ("长发", "long hair"),
        "black_hair": ("黑发", "black hair"),
        "ponytail": ("马尾辫", "马尾", "ponytail"),
    },
    "equipment": {
        "paddle": (
            "右手拿着球拍",
            "左手拿着球拍",
            "右手握球拍",
            "左手握球拍",
            "右手握拍",
            "左手握拍",
            "右手持拍",
            "左手持拍",
            "握住球拍",
            "握着球拍",
            "拿球拍",
            "握球拍",
            "握拍",
            "持拍",
            "holding a ping pong paddle",
            "holding a table tennis paddle",
            "holding the paddle",
            "holding a paddle",
            "holding a racket",
            "holds a paddle",
            "hold a paddle",
        ),
    },
    "pose": {
        "ready_stance": (
            "准备姿势",
            "准备动作",
            "ready stance",
            "ready position",
            "athletic stance",
        ),
    },
}

# Some hair aliases carry their own colour ("黑发", "black hair").
_MODIFIER_ALIAS_COLORS: dict[str, str] = {
    "黑发": "black",
    "black hair": "black",
    "金发": "gold",
    "blonde hair": "gold",
    "白发": "white",
    "white hair": "white",
    "红发": "red",
    "red hair": "red",
    "棕发": "brown",
    "brown hair": "brown",
}

# Single-character Chinese primitive aliases are guarded by a compound-word
# blocklist so they never fire from inside another word ("球衣", "球拍", ...).
_SINGLE_CHAR_CJK_ASSETS: set[str] = {
    "球",
    "桌",
    "椅",
    "树",
    "山",
    "云",
    "书",
    "杯",
    "花",
    "车",
    "剑",
    "盾",
    "塔",
}

_SINGLE_CHAR_BLOCKERS: dict[str, tuple[str, ...]] = {
    "球": (
        "球衣",
        "球裤",
        "球鞋",
        "球拍",
        "球员",
        "球队",
        "球迷",
        "球台",
        "球桌",
        "球网",
        "球馆",
        "球场",
        "球赛",
        "球形",
        "球体",
        "地球",
        "气球",
        "眼球",
        "星球",
        "雪球",
        "火球",
        "水球",
        "冰球",
        "篮球",
        "足球",
        "网球",
        "羽毛球",
        "乒乓球",
        "桌球",
        "台球",
        "棒球",
        "排球",
        "高尔夫球",
    ),
    "桌": ("桌面", "桌腿", "桌布", "桌角", "桌游", "桌垫"),
    "椅": ("椅背", "椅腿", "椅面", "轮椅"),
    "树": ("树叶", "树枝", "树干", "树根", "树皮", "树林", "果树", "树荫"),
    "山": ("山脉", "山谷", "山顶", "山坡", "山洞", "山水", "火山", "雪山", "山丘"),
    "云": ("云彩", "乌云", "白云", "云层", "云海", "云朵"),
    "书": (
        "书架",
        "书房",
        "书包",
        "书店",
        "书页",
        "书籍",
        "书法",
        "证书",
        "秘书",
        "说明书",
    ),
    "杯": ("奖杯", "杯面", "水杯"),
    "花": (
        "花瓶",
        "花瓣",
        "花盆",
        "花园",
        "花纹",
        "花环",
        "雪花",
        "浪花",
        "烟花",
        "火花",
        "棉花",
        "花生",
    ),
    "车": (
        "车身",
        "车窗",
        "车轮",
        "车库",
        "车站",
        "火车",
        "自行车",
        "卡车",
        "马车",
        "跑车",
        "赛车",
        "车辆",
    ),
    "剑": ("剑柄", "剑刃", "剑鞘", "剑客", "宝剑", "长剑", "短剑"),
    "盾": ("矛盾",),
    "塔": ("塔顶", "塔身", "灯塔", "铁塔", "金字塔", "宝塔"),
}

# Character-like assets that accept modifier attributes.
_CHARACTER_ASSETS: set[str] = {"character", "sport_character"}

# Colour name -> RGB (linear-ish values tuned for the Principled BSDF).
COLOR_ALIASES: dict[str, tuple[list[float], tuple[str, ...]]] = {
    "red": ([0.78, 0.10, 0.12], ("red", "红色", "红")),
    "orange": ([0.92, 0.42, 0.10], ("orange", "橙色", "橙")),
    "yellow": ([0.92, 0.78, 0.16], ("yellow", "黄色", "黄")),
    "green": ([0.18, 0.55, 0.24], ("green", "绿色", "绿")),
    "cyan": ([0.15, 0.68, 0.72], ("cyan", "teal", "青色", "青", "蓝绿")),
    "blue": ([0.12, 0.32, 0.82], ("blue", "蓝色", "蓝")),
    "navy": ([0.09, 0.14, 0.38], ("navy", "藏青", "深蓝")),
    "purple": ([0.48, 0.22, 0.70], ("purple", "violet", "紫色", "紫")),
    "pink": ([0.88, 0.42, 0.62], ("pink", "magenta", "粉色", "粉", "洋红")),
    "brown": ([0.42, 0.27, 0.15], ("brown", "棕色", "棕", "褐色", "褐")),
    "black": ([0.035, 0.035, 0.04], ("black", "黑色", "黑")),
    "white": ([0.92, 0.92, 0.90], ("white", "白色", "白")),
    "gray": ([0.45, 0.46, 0.48], ("gray", "grey", "灰色", "灰")),
    "gold": ([0.95, 0.68, 0.18], ("gold", "golden", "金色", "金")),
    "silver": ([0.78, 0.80, 0.84], ("silver", "银色", "银")),
    "beige": ([0.82, 0.74, 0.60], ("beige", "cream", "米色", "奶油色", "米")),
    "lime": ([0.62, 0.82, 0.18], ("lime", "黄绿", "青柠")),
}

# Material preset -> aliases.  These affect metallic/roughness/transmission.
MATERIAL_ALIASES: dict[str, tuple[str, ...]] = {
    "wood": ("wood", "wooden", "timber", "木制", "木质", "木"),
    "metal": ("metal", "metallic", "steel", "iron", "金属", "钢铁", "铁"),
    "gold": ("gold", "golden", "金色", "金"),
    "silver": ("silver", "银色", "银"),
    "glass": ("glass", "transparent", "玻璃", "透明"),
    "stone": ("stone", "granite", "concrete", "石制", "石头", "石", "混凝土", "水泥"),
    "marble": ("marble", "大理石"),
    "fabric": ("fabric", "cloth", "textile", "布艺", "布料", "织物"),
    "plastic": ("plastic", "塑料"),
    "ceramic": ("ceramic", "porcelain", "陶瓷"),
    "emissive": ("emissive", "glowing", "neon", "发光", "霓虹", "自发光"),
}

STYLE_ALIASES: dict[str, tuple[str, ...]] = {
    "PIXEL": ("pixel art", "pixel style", "8-bit", "8bit", "voxel", "像素风", "像素"),
    "LOW_POLY": (
        "low poly",
        "lowpoly",
        "low-poly",
        "low polygon",
        "低多边形",
        "低模",
        "低面数",
        "低面",
    ),
    "TOON": (
        "toon",
        "cartoon",
        "cel shade",
        "cel-shaded",
        "anime",
        "manga",
        "卡通",
        "动漫",
        "二次元",
        "赛璐璐",
    ),
    "STYLIZED": ("stylized", "stylised", "风格化"),
    "HAND_PAINTED": ("hand painted", "hand-painted", "painterly", "手绘"),
    "SEMI_REALISTIC": ("semi realistic", "semi-realistic", "semi realistic", "半写实"),
    "PBR_REALISTIC": (
        "pbr",
        "physically based",
        "photorealistic",
        "realistic",
        "写实",
        "真实感",
        "照片级",
    ),
    "AAA": ("aaa", "cinematic", "film quality", "电影级", "3a", "3A"),
}

LAYOUT_ALIASES: dict[str, tuple[str, ...]] = {
    "row": ("in a row", "row of", "line of", "lined up", "一排", "一字排开", "排成一行", "成排"),
    "circle": (
        "in a circle",
        "circle of",
        "ring of",
        "around",
        "围成一圈",
        "围成圈",
        "一圈",
        "环形",
    ),
    "grid": ("grid of", "in a grid", "matrix", "方阵", "网格", "矩阵"),
    "scatter": ("scattered", "scatter", "randomly", "random", "散落", "散布", "随机", "零散"),
    "stack": ("stacked", "stack", "pile of", "piled", "堆叠", "叠放", "一堆", "一摞"),
}

# Relation name -> (aliases, needs longest-match).  English "on" is matched
# separately because "on the grass" is a ground phrase, not an on-top anchor.
RELATION_ALIASES: dict[str, tuple[str, ...]] = {
    "on_top": (
        "on top of",
        "on top",
        "atop",
        "above",
        "resting on",
        "placed on",
        "sitting on",
        "on the",
        "on a",
        "on",
        "inside",
        "in",
        "上面",
        "上方",
        "之上",
    ),
    "next_to": (
        "next to",
        "beside",
        "near",
        "alongside",
        "旁边有",
        "旁边",
        "挨着",
        "靠着",
    ),
    "behind": ("in back of", "behind", "后面", "后边", "背后"),
    "front": ("in front of", "front of", "前面", "前边"),
}

# Bare Chinese "上" only counts as a relation in a locative construction such as
# "桌子上有一本书" / "木桌上放着杯子".
_CHINESE_ON_PATTERN = re.compile(r"上(?=有|放|摆|立|坐|躺|是|还|也|的)")

_GROUND_WORDS = (
    "ground",
    "floor",
    "grass",
    "lawn",
    "terrain",
    "platform",
    "地面",
    "地上",
    "草地",
    "草坪",
    "地板",
    "地台",
    "平台",
    "土地",
)

_LIGHTING_WORDS = (
    "lighting",
    "light",
    "lights",
    "illumination",
    "lit",
    "灯光",
    "打光",
    "照明",
    "布光",
)

_CAMERA_WORDS = (
    "camera",
    "shot",
    "render",
    "renderer",
    "相机",
    "镜头",
    "渲染",
)

_SCENE_WORDS = ("scene", "scenery", "场景", "环境")

_COUNT_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "a couple": 2,
    "couple": 2,
    "a few": 3,
    "few": 3,
    "several": 4,
    "many": 6,
    "dozen": 12,
}

_CN_DIGITS: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_CN_MEASURE_WORDS = "个只棵树张把辆座栋块盏本杯件朵片台架条根名位间扇艘"

_SIZE_PATTERNS: tuple[tuple[tuple[str, ...], tuple[float, float, float]], ...] = (
    (("very big", "huge", "giant", "enormous", "巨大", "超大"), (2.0, 2.0, 2.0)),
    (("big", "large", "大号", "大型", "大"), (1.45, 1.45, 1.45)),
    (("tiny", "micro", "迷你", "微小"), (0.4, 0.4, 0.4)),
    (("small", "little", "小号", "小型", "小"), (0.62, 0.62, 0.62)),
    (("tall", "high", "高个子", "高大", "高"), (1.0, 1.0, 1.5)),
    (("short", "矮小", "矮"), (1.0, 1.0, 0.7)),
    (("wide", "broad", "宽大", "宽"), (1.4, 1.4, 1.0)),
    (("narrow", "thin", "细长", "窄"), (0.65, 0.65, 1.0)),
)

_GROUND_MATERIALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("grass", ("grass", "lawn", "草地", "草坪")),
    ("sand", ("sand", "beach", "沙地", "沙滩", "沙")),
    ("snow", ("snow", "snowy", "雪地", "雪")),
    ("stone", ("stone", "concrete", "石地", "石板", "水泥", "混凝土")),
    ("water", ("water", "水面", "水")),
)

_STOPWORDS = {
    # articles / quantifiers / prepositions / verbs
    "a",
    "an",
    "the",
    "this",
    "that",
    "these",
    "those",
    "there",
    "is",
    "are",
    "was",
    "were",
    "be",
    "with",
    "and",
    "or",
    "of",
    "for",
    "to",
    "in",
    "on",
    "at",
    "by",
    "from",
    "into",
    "over",
    "under",
    "near",
    "next",
    "beside",
    "behind",
    "front",
    "top",
    "inside",
    "made",
    "create",
    "make",
    "build",
    "add",
    "place",
    "put",
    "show",
    "scene",
    "object",
    "model",
    "camera",
    "light",
    "lighting",
    "lights",
    "studio",
    "render",
    "shot",
    "ground",
    "floor",
    "grass",
    "platform",
    "terrain",
    "background",
    # adjectives / colours / materials / styles
    "big",
    "small",
    "large",
    "little",
    "tiny",
    "huge",
    "giant",
    "tall",
    "short",
    "wide",
    "narrow",
    "red",
    "orange",
    "yellow",
    "green",
    "cyan",
    "blue",
    "navy",
    "purple",
    "pink",
    "brown",
    "black",
    "white",
    "gray",
    "grey",
    "gold",
    "golden",
    "silver",
    "beige",
    "lime",
    "wood",
    "wooden",
    "metal",
    "metallic",
    "glass",
    "stone",
    "fabric",
    "plastic",
    "ceramic",
    "marble",
    "emissive",
    "glowing",
    "neon",
    "low",
    "high",
    "poly",
    "pixel",
    "toon",
    "cartoon",
    "anime",
    "stylized",
    "realistic",
    "cinematic",
    "hand",
    "painted",
    "semi",
    "pbr",
    "aaa",
}

_CN_STOPWORDS = (
    "一个",
    "一只",
    "一棵",
    "一张",
    "一把",
    "一辆",
    "一座",
    "一栋",
    "一块",
    "一盏",
    "一本",
    "一杯",
    "一件",
    "一朵",
    "一片",
    "一台",
    "一架",
    "一条",
    "一根",
    "一些",
    "的",
    "和",
    "与",
    "及",
    "以及",
    "在",
    "上",
    "下",
    "里",
    "中",
    "有",
    "放",
    "摆",
    "是",
    "低",
    "高",
    "多",
    "边",
    "形",
    "大",
    "小",
    "红",
    "橙",
    "黄",
    "绿",
    "青",
    "蓝",
    "紫",
    "粉",
    "棕",
    "黑",
    "白",
    "灰",
    "金",
    "银",
    "木",
    "石",
    "金属",
    "玻璃",
    "塑料",
    "陶瓷",
    "布",
    "发光",
    "卡通",
    "动漫",
    "写实",
    "风格",
    "相机",
    "镜头",
    "灯光",
    "背景",
    "场景",
    "环境",
    "地面",
    "地板",
    "草地",
    "平台",
)

# Filler characters/words used only for coverage diagnostics.  They are
# stripped from leftover text so genuine unrecognised descriptors surface as
# ``diagnostics.unresolved`` while grammatical glue does not create noise.
_CN_FILLER_CHARS = (
    "的得了着过是在有和与及以及并而且但却若则因为所其之这那此该每各某"
    "个只棵树张把辆座栋块盏本杯件朵片台架条根名位间扇艘双对群堆摞些"
    "一二两三四五六七八九十百零〇几多少许很"
    "穿戴着拿握持带系配被给向从到于为以跟同还也又就都才更最太挺"
    "上下里中旁边前后左右内外"
    "手手臂脚头腿"
    "放置摆立坐躺站走动跑跳看"
    "做成作使用"
)

_EN_FILLER_WORDS = {
    "wear",
    "wears",
    "wearing",
    "dressed",
    "clad",
    "hold",
    "holds",
    "holding",
    "grip",
    "grips",
    "gripping",
    "carry",
    "carries",
    "carrying",
    "hand",
    "hands",
    "right",
    "left",
    "arm",
    "arms",
    "leg",
    "legs",
    "stand",
    "standing",
    "pose",
    "posed",
}

_CLAUSE_SPLIT = re.compile(r"[,，;；。.!?！？\n]+|\b(?:and|with)\b|和|与|及|以及")
_REL_VERB = re.compile(
    r"\b(?:there\s+(?:is|are)|is|are|has|have|placed|sits?|stands?|lies?|lying|"
    r"puts?|rests?)\b|有|放|摆|立|坐|躺|是"
)

# Assets that make plausible "on top of / next to" anchors when a relation
# clause does not name the anchor explicitly ("a table with a cup and a book
# on top" -> the table is the anchor, not the cup).
_LARGE_ANCHORS = {
    "table",
    "bench",
    "chest",
    "crate",
    "barrel",
    "house",
    "tower",
    "car",
    "arch",
    "character",
    "sport_character",
    "robot",
    "mountain",
    "plane",
    "table_tennis_table",
}


# ============================================================================
# Low-level helpers
# ============================================================================


def _iter_alias(text: str, alias: str, *, plurals: bool = False) -> list[tuple[int, int]]:
    """Return every span of ``alias`` in ``text``.

    ASCII aliases use word boundaries so ``"car"`` does not match ``"carpet"``.
    CJK aliases use plain substring matching (Chinese has no word separators).
    With ``plurals=True`` simple English plurals (``trees``, ``boxes``) are
    accepted as well, which keeps descriptions like "four chairs" natural.
    """
    if not alias:
        return []
    if re.fullmatch(r"[a-z0-9][a-z0-9 _-]*", alias):
        suffixes = [""]
        if plurals and not alias.endswith("s"):
            suffixes.extend(["s", "es"])
        spans: list[tuple[int, int]] = []
        for suffix in suffixes:
            pattern = re.compile(r"(?<![a-z0-9])" + re.escape(alias + suffix) + r"(?![a-z0-9])")
            spans.extend((m.start(), m.end()) for m in pattern.finditer(text))
        return sorted(set(spans))
    spans = []
    start = 0
    while True:
        idx = text.find(alias, start)
        if idx < 0:
            return spans
        spans.append((idx, idx + len(alias)))
        start = idx + len(alias)


def _contains(text: str, alias: str) -> bool:
    return bool(_iter_alias(text, alias))


def _contains_any(text: str, aliases: tuple[str, ...]) -> bool:
    return any(_contains(text, alias) for alias in aliases)


def _normalize(text: str) -> str:
    text = text.replace("，", ",").replace("。", ".").replace("；", ";")
    text = text.replace("！", "!").replace("？", "?").replace("、", ",")
    return re.sub(r"\s+", " ", text).strip().lower()


def _cn_number(text: str) -> int:
    """Convert a small Chinese numeral (1-999) to an integer."""
    if not text:
        return 0
    total = 0
    section = 0
    for char in text:
        if char in _CN_DIGITS:
            section = _CN_DIGITS[char]
        elif char == "十":
            section = (section or 1) * 10
            total += section
            section = 0
        elif char == "百":
            section = (section or 1) * 100
            total += section
            section = 0
    return total + section


def _extract_count(clause: str) -> tuple[int, bool]:
    """Extract a count from a clause.  Returns ``(count, approximate)``."""
    lowered = clause.lower()

    # Chinese numerals require a measure word: 三棵树 / 一辆车 / 两把椅子.
    cn_match = re.search(
        rf"([零〇一二两三四五六七八九十百]{{1,4}})\s*([{_CN_MEASURE_WORDS}])",
        clause,
    )
    if cn_match:
        value = _cn_number(cn_match.group(1))
        if value > 0:
            return min(value, 200), False

    # Common Chinese approximations.
    for word, value in (("一对", 2), ("一双", 2), ("几个", 3), ("几棵", 3), ("一些", 3)):
        if word in clause:
            return value, True
    if any(word in clause for word in ("许多", "很多", "一大堆", "一群")):
        return 6, True
    if "一堆" in clause or "一摞" in clause:
        return 5, True

    # Arabic numerals (ignore decimals and percentages).
    digit_match = re.search(r"(?<![\d.])(\d{1,3})(?![\d.%])", lowered)
    if digit_match:
        value = int(digit_match.group(1))
        if 0 < value <= 200:
            return value, False

    # English number words, longest phrase first.
    for word in sorted(_COUNT_WORDS, key=len, reverse=True):
        pattern = r"(?<![a-z])" + re.escape(word) + r"(?![a-z])"
        if re.search(pattern, lowered):
            return _COUNT_WORDS[word], word in {"a couple", "a few", "few", "several", "many"}

    return 1, False


def _extract_color(clause: str) -> tuple[str | None, list[float] | None]:
    candidates: list[tuple[int, str, list[float]]] = []
    for name, (rgb, aliases) in COLOR_ALIASES.items():
        for alias in aliases:
            spans = _iter_alias(clause, alias)
            for start, _end in spans:
                candidates.append((start, name, rgb))
    if not candidates:
        return None, None
    _start, name, rgb = min(candidates, key=lambda item: item[0])
    return name, list(rgb)


def _extract_material(clause: str) -> str | None:
    candidates: list[tuple[int, str]] = []
    for name, aliases in MATERIAL_ALIASES.items():
        for alias in aliases:
            for start, _end in _iter_alias(clause, alias):
                candidates.append((start, name))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])[1]


def _extract_scale(clause: str) -> list[float]:
    for aliases, scale in _SIZE_PATTERNS:
        if _contains_any(clause, aliases):
            return list(scale)
    return [1.0, 1.0, 1.0]


def _extract_layout(clause: str, count: int) -> str:
    for layout, aliases in LAYOUT_ALIASES.items():
        if _contains_any(clause, aliases):
            return layout
    if count > 1:
        return "row"
    return "single"


def _detect_style(text: str) -> str:
    for style, aliases in STYLE_ALIASES.items():
        if _contains_any(text, aliases):
            return style
    return "LOW_POLY"


def _detect_scene(text: str) -> dict[str, Any]:
    ground = _contains_any(text, _GROUND_WORDS)
    lighting = _contains_any(text, _LIGHTING_WORDS)
    camera = _contains_any(text, _CAMERA_WORDS)
    if _contains_any(text, _SCENE_WORDS):
        ground = True
        lighting = True
        camera = True

    ground_material = "ground"
    for name, aliases in _GROUND_MATERIALS:
        if _contains_any(text, aliases):
            ground_material = name
            break

    return {
        "ground": ground,
        "ground_material": ground_material,
        "lighting": lighting,
        "camera": camera,
        "world_color": None,
    }


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """Replace the given character spans with spaces (positions stay stable)."""
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for index in range(max(0, start), min(len(chars), end)):
            chars[index] = " "
    return "".join(chars)


def _single_char_blocked(text: str, start: int, end: int, alias: str) -> bool:
    """True when a single-char Chinese alias sits inside a known compound word."""
    for blocker in _SINGLE_CHAR_BLOCKERS.get(alias, ()):
        match = text.find(blocker)
        while match >= 0:
            if match <= start and match + len(blocker) >= end:
                return True
            match = text.find(blocker, match + 1)
    return False


def _find_color_near(
    clause: str, modifier_start: int, modifier_end: int
) -> tuple[str | None, list[float] | None, tuple[int, int] | None]:
    """Find the colour modifier closest to a modifier span (usually before it)."""
    best_before: tuple[tuple[int, int, int], str, list[float], tuple[int, int]] | None = None
    best_after: tuple[tuple[int, int, int], str, list[float], tuple[int, int]] | None = None
    for name, (rgb, aliases) in COLOR_ALIASES.items():
        for alias in aliases:
            for start, end in _iter_alias(clause, alias):
                if end <= modifier_start:
                    distance = modifier_start - end
                    if distance <= 12:
                        key = (distance, -(end - start), -start)
                        if best_before is None or key < best_before[0]:
                            best_before = (key, name, list(rgb), (start, end))
                elif start >= modifier_end:
                    distance = start - modifier_end
                    if distance <= 6:
                        key = (distance, -(end - start), start)
                        if best_after is None or key < best_after[0]:
                            best_after = (key, name, list(rgb), (start, end))
    chosen = best_before or best_after
    if chosen is None:
        return None, None, None
    return chosen[1], chosen[2], chosen[3]


def _find_modifiers(clause: str) -> list[dict[str, Any]]:
    """Find clothing/hair/equipment/pose phrases and their spans.

    Modifier spans are reserved before asset scanning, so words such as
    "球衣", "球拍" or "holding a paddle" cannot fall through to primitive
    asset aliases like "球" / "paddle".
    """
    candidates: list[tuple[int, int, int, str, str, str]] = []
    for kind, items in MODIFIER_ALIASES.items():
        for item, aliases in items.items():
            for alias in aliases:
                for start, end in _iter_alias(clause, alias, plurals=True):
                    candidates.append((-(end - start), start, end, kind, item, alias))

    candidates.sort(key=lambda entry: (entry[0], entry[1]))
    selected: list[tuple[int, int, str, str, str]] = []
    occupied: list[tuple[int, int]] = []
    for _neg_length, start, end, kind, item, alias in candidates:
        if any(not (end <= used_start or start >= used_end) for used_start, used_end in occupied):
            continue
        selected.append((start, end, kind, item, alias))
        occupied.append((start, end))

    selected.sort(key=lambda entry: entry[0])
    modifiers: list[dict[str, Any]] = []
    for start, end, kind, item, alias in selected:
        hand: str | None = None
        phrase_start = start
        prefix = clause[:start]
        hand_match = re.search(r"\b(right|left)\s+hand\s*$", prefix)
        if hand_match:
            hand = hand_match.group(1)
            phrase_start = hand_match.start()
        elif prefix.endswith(("右手", "右臂")):
            hand = "right"
            phrase_start = start - 2
        elif prefix.endswith(("左手", "左臂")):
            hand = "left"
            phrase_start = start - 2
        if hand is None:
            matched_text = clause[start:end]
            if "右手" in matched_text or "右臂" in matched_text:
                hand = "right"
            elif "左手" in matched_text or "左臂" in matched_text:
                hand = "left"
            elif "right hand" in matched_text:
                hand = "right"
            elif "left hand" in matched_text:
                hand = "left"

        color_name, color_rgb, color_span = _find_color_near(clause, start, end)
        if color_name is None:
            embedded_color = _MODIFIER_ALIAS_COLORS.get(alias.lower())
            if embedded_color in COLOR_ALIASES:
                color_name = embedded_color
                color_rgb = list(COLOR_ALIASES[embedded_color][0])

        modifiers.append(
            {
                "kind": kind,
                "item": item,
                "label": alias,
                "phrase": clause[phrase_start:end],
                "start": phrase_start,
                "end": end,
                "color": color_name,
                "color_rgb": color_rgb,
                "color_span": color_span,
                "hand": hand,
            }
        )
    return modifiers


def _all_ignored_aliases() -> list[str]:
    """Vocabulary terms that count as recognised/ignored in coverage reports."""
    aliases: list[str] = []
    for _style, style_aliases in STYLE_ALIASES.items():
        aliases.extend(style_aliases)
    for _name, (_rgb, color_aliases) in COLOR_ALIASES.items():
        aliases.extend(color_aliases)
    for _name, material_aliases in MATERIAL_ALIASES.items():
        aliases.extend(material_aliases)
    for _layout, layout_aliases in LAYOUT_ALIASES.items():
        aliases.extend(layout_aliases)
    for size_aliases, _scale in _SIZE_PATTERNS:
        aliases.extend(size_aliases)
    aliases.extend(_GROUND_WORDS)
    aliases.extend(_LIGHTING_WORDS)
    aliases.extend(_CAMERA_WORDS)
    aliases.extend(_SCENE_WORDS)
    aliases.extend(_CN_STOPWORDS)
    aliases.extend(_STOPWORDS)
    aliases.extend(_COUNT_WORDS)
    aliases.extend(
        (
            "there",
            "has",
            "have",
            "placed",
            "sits",
            "sit",
            "stands",
            "stand",
            "lies",
            "lie",
            "lying",
            "puts",
            "put",
            "rests",
            "rest",
            "sitting",
            "resting",
            "dressed",
            "wearing",
            "holding",
            "gripping",
            "carrying",
            "一对",
            "一双",
            "几个",
            "几棵",
            "一些",
            "许多",
            "很多",
            "一大堆",
            "一群",
            "一堆",
            "一摞",
        )
    )
    return aliases


def _find_unresolved(clause: str, consumed_spans: list[tuple[int, int]]) -> list[str]:
    """Return substantive description terms not covered by recognised spans."""
    chars = list(clause)
    for start, end in consumed_spans:
        for index in range(max(0, start), min(len(chars), end)):
            chars[index] = " "

    for alias in _all_ignored_aliases():
        for start, end in _iter_alias(clause, alias):
            for index in range(start, end):
                chars[index] = " "

    for match in re.finditer(r"\d+", clause):
        for index in range(match.start(), match.end()):
            chars[index] = " "
    cn_count = re.compile(rf"[零〇一二两三四五六七八九十百]{{1,4}}\s*[{_CN_MEASURE_WORDS}]")
    for match in cn_count.finditer(clause):
        for index in range(match.start(), match.end()):
            chars[index] = " "

    leftover = "".join(chars)
    terms: list[str] = []
    for match in re.finditer(r"[a-z][a-z0-9_-]*", leftover):
        token = match.group(0).strip("-_")
        if len(token) >= 2 and token not in _STOPWORDS and token not in _EN_FILLER_WORDS:
            terms.append(token)
    for match in re.finditer(r"[一-鿿]+", leftover):
        run = match.group(0)
        for filler in _CN_FILLER_CHARS:
            run = run.replace(filler, "")
        if run:
            terms.append(run)

    unique: list[str] = []
    for term in terms:
        if term not in unique:
            unique.append(term)
    return unique


def _find_assets(
    text: str, reserved_spans: list[tuple[int, int]] | None = None
) -> list[dict[str, Any]]:
    """Find non-overlapping asset mentions with entity priority.

    Modifier spans (reserved by :func:`_find_modifiers`) are respected, then
    multi-character / domain entities win over single-character Chinese
    primitives, and longest aliases win ties.
    """
    reserved = list(reserved_spans or [])
    candidates: list[tuple[int, int, int, int, str, str]] = []
    for asset, aliases in ALL_ASSET_ALIASES.items():
        for alias in aliases:
            for start, end in _iter_alias(text, alias, plurals=True):
                is_single = alias in _SINGLE_CHAR_CJK_ASSETS
                if is_single and _single_char_blocked(text, start, end, alias):
                    continue
                priority = 1 if is_single else 0
                candidates.append((priority, -(end - start), start, end, asset, alias))

    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    selected: list[tuple[int, int, str, str]] = []
    occupied: list[tuple[int, int]] = list(reserved)
    for _priority, _neg_length, start, end, asset, alias in candidates:
        if any(not (end <= used_start or start >= used_end) for used_start, used_end in occupied):
            continue
        selected.append((start, end, asset, alias))
        occupied.append((start, end))

    selected.sort(key=lambda item: item[0])
    return [
        {"asset": asset, "alias": alias, "start": start, "end": end}
        for start, end, asset, alias in selected
    ]


def _find_relation(clause: str) -> tuple[str | None, int, int]:
    """Return ``(relation, start, end)`` for the first relation in a clause."""
    best: tuple[int, int, int, str] | None = None

    def consider(start: int, end: int, relation: str) -> None:
        nonlocal best
        if best is None:
            best = (start, end, end - start, relation)
            return
        best_start, _best_end, best_length, _best_relation = best
        if start < best_start or (start == best_start and (end - start) > best_length):
            best = (start, end, end - start, relation)

    for relation, aliases in RELATION_ALIASES.items():
        for alias in aliases:
            matches = _iter_alias(clause, alias)
            if matches:
                consider(matches[0][0], matches[0][1], relation)

    cn = _CHINESE_ON_PATTERN.search(clause)
    if cn:
        consider(cn.start(), cn.end(), "on_top")

    if best is None:
        return None, -1, -1
    return best[3], best[0], best[1]


def _clause_is_ground_phrase(clause: str, relation: str) -> bool:
    if relation != "on_top":
        return False
    return _contains_any(clause, _GROUND_WORDS)


def _extract_unknown_noun(clause: str) -> str | None:
    """Best-effort noun extraction for assets outside the built-in library.

    Only used when no known asset was found in the clause.  This keeps the tool
    useful for ``"a dragon"`` instead of failing outright; the addon then builds
    a generic blockout.
    """
    for match in re.finditer(
        r"\b(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|\d{1,3})\s+"
        r"((?:[a-z][a-z-]*\s+){0,2}[a-z][a-z-]*)",
        clause.lower(),
    ):
        words = match.group(1).split()
        for word in words:
            cleaned = word.strip(".,;:!?")
            if len(cleaned) < 3 or cleaned in _STOPWORDS:
                continue
            return cleaned
        # Entire phrase was stopwords; try the next match.

    cn_match = re.search(
        rf"[零〇一二两三四五六七八九十百\d]{{1,3}}\s*[{_CN_MEASURE_WORDS}]\s*" r"([一-鿿]{1,6})",
        clause,
    )
    if cn_match:
        word = cn_match.group(1)
        for stop in _CN_STOPWORDS:
            if word.startswith(stop):
                word = word[len(stop) :]
        if word and word not in _CN_STOPWORDS:
            return word
    return None


def _spacing_for(asset: str) -> float:
    """Reasonable default spacing between instances of an asset."""
    large = {"house", "tower", "mountain", "tree", "pine_tree", "arch"}
    small = {"book", "mug", "crystal", "mushroom", "flower", "lamp", "sword", "shield"}
    if asset in large:
        return 3.5
    if asset in small:
        return 0.8
    if asset in {"table", "bench", "car", "robot", "character", "fence"}:
        return 2.2
    if asset == "sport_character":
        return 1.8
    if asset == "table_tennis_table":
        return 2.6
    if asset in {"table_tennis_paddle", "table_tennis_ball"}:
        return 0.5
    return 1.5


def _group_width(spec: dict[str, Any]) -> float:
    """Estimated horizontal footprint of one object group."""
    count = max(1, int(spec.get("count", 1) or 1))
    spacing = max(0.1, float(spec.get("spacing", 1.5) or 1.5))
    layout = str(spec.get("layout", "single"))

    if count == 1 or layout == "single":
        return spacing * 1.2
    if layout == "row":
        return count * spacing * 1.1
    if layout == "circle":
        return 2.0 * max(spacing, spacing * count / math.tau)
    if layout == "grid":
        return max(1, math.ceil(math.sqrt(count))) * spacing * 1.1
    if layout == "scatter":
        return 2.0 * max(spacing, spacing * count / 2.0)
    if layout == "stack":
        return spacing * 1.2
    return count * spacing


def _arrange_ground_groups(objects: list[dict[str, Any]]) -> None:
    """Lay independent ground groups out in a centred row.

    Without this every group starts at the origin, so "three trees and a car"
    builds the car inside the middle tree.  Groups that are anchored to another
    object (``on_top``, ``next_to``, ...) keep their zero location because the
    addon resolves them relative to their anchor.
    """
    ground = [
        obj
        for obj in objects
        if obj.get("placement") == "ground"
        and obj.get("anchor") is None
        and list(obj.get("location") or [0.0, 0.0, 0.0]) == [0.0, 0.0, 0.0]
    ]
    if len(ground) < 2:
        return
    if len(ground) != sum(
        1 for obj in objects if obj.get("placement") == "ground" and obj.get("anchor") is None
    ):
        # A caller edited at least one location; leave the layout untouched.
        return

    widths = [_group_width(obj) for obj in ground]
    gap = 1.5
    total = sum(widths) + gap * (len(ground) - 1)
    cursor = -total / 2.0
    for spec, width in zip(ground, widths, strict=True):
        spec["location"][0] = round(cursor + width / 2.0, 3)
        cursor += width + gap


# ============================================================================
# Plan construction
# ============================================================================


def _new_object_spec(asset: str, label: str | None = None) -> dict[str, Any]:
    return {
        "asset": asset,
        "label": label or asset,
        "count": 1,
        "color": None,
        "color_rgb": None,
        "material": None,
        "scale": [1.0, 1.0, 1.0],
        "layout": "single",
        "spacing": _spacing_for(asset),
        "location": [0.0, 0.0, 0.0],
        "placement": "ground",
        "anchor": None,
        "rotation": [0.0, 0.0, 0.0],
        "approximate_count": False,
        "attributes": {},
    }


def _apply_modifier_entry(spec: dict[str, Any], modifier: dict[str, Any]) -> None:
    """Store a clothing/hair/equipment/pose modifier on a character spec."""
    attributes = spec.setdefault("attributes", {})
    entry: dict[str, Any] = {
        "item": modifier["item"],
        "label": modifier["label"],
        "phrase": modifier.get("phrase", modifier["label"]),
    }
    if modifier.get("color"):
        entry["color"] = modifier["color"]
        entry["color_rgb"] = list(modifier.get("color_rgb") or [])
    if modifier.get("hand"):
        entry["hand"] = modifier["hand"]
    bucket = attributes.setdefault(modifier["kind"], [])
    if entry not in bucket:
        bucket.append(entry)


def _apply_modifier_list(spec: dict[str, Any], modifiers: list[dict[str, Any]]) -> None:
    for modifier in modifiers:
        _apply_modifier_entry(spec, modifier)


def _last_character_spec(objects: list[dict[str, Any]]) -> dict[str, Any] | None:
    for obj in reversed(objects):
        if obj.get("asset") in _CHARACTER_ASSETS:
            return obj
    return None


def _apply_subject_attributes(spec: dict[str, Any], clause: str) -> None:
    color_name, color_rgb = _extract_color(clause)
    spec["color"] = color_name
    spec["color_rgb"] = color_rgb

    material = _extract_material(clause)
    if material is None and color_name in {"gold", "silver"}:
        material = color_name
    spec["material"] = material

    spec["scale"] = _extract_scale(clause)
    spec["count"], spec["approximate_count"] = _extract_count(clause)
    spec["layout"] = _extract_layout(clause, spec["count"])


def _record_unique(collection: list[str], value: str) -> None:
    if value and value not in collection:
        collection.append(value)


def _record_unresolved(
    terms: list[str],
    warnings: list[str],
    unresolved: list[str],
) -> None:
    for term in terms:
        _record_unique(unresolved, term)
        warnings.append(
            f"Unresolved description term '{term}' was not mapped to geometry; "
            "refine the description or call blender_nl_library for supported terms."
        )


def _process_clause(
    clause: str,
    context: dict[str, Any],
    objects: list[dict[str, Any]],
    warnings: list[str],
    recognized: list[str],
    unresolved: list[str],
) -> None:
    modifiers = _find_modifiers(clause)
    modifier_spans = [(int(m["start"]), int(m["end"])) for m in modifiers]
    modifier_mask_spans = list(modifier_spans)
    for modifier in modifiers:
        color_span = modifier.get("color_span")
        if color_span:
            modifier_mask_spans.append((int(color_span[0]), int(color_span[1])))

    assets = _find_assets(clause, reserved_spans=modifier_spans)
    relation, rel_start, rel_end = _find_relation(clause)
    relation_span = (rel_start, rel_end) if rel_start >= 0 else None
    if relation and _clause_is_ground_phrase(clause, relation):
        relation = None

    for modifier in modifiers:
        _record_unique(recognized, str(modifier["item"]))
    for item in assets:
        _record_unique(recognized, str(item["asset"]))

    consumed_spans = [(int(item["start"]), int(item["end"])) for item in assets]
    consumed_spans.extend(modifier_spans)
    if relation_span:
        consumed_spans.append(relation_span)

    if not assets:
        if modifiers:
            target = _last_character_spec(objects)
            pending = context.setdefault("pending_modifiers", [])
            if target is not None:
                if pending:
                    _apply_modifier_list(target, pending)
                    pending.clear()
                    pending_count = context.pop("pending_count", None)
                    if pending_count and target.get("count", 1) == 1:
                        target["count"] = pending_count
                        target["layout"] = _extract_layout(clause, pending_count)
                _apply_modifier_list(target, modifiers)
            else:
                pending.extend(modifiers)
                count, _approximate = _extract_count(clause)
                if count > 1:
                    context["pending_count"] = count

        clause_unresolved = _find_unresolved(clause, consumed_spans)
        if clause_unresolved:
            _record_unresolved(clause_unresolved, warnings, unresolved)
            noun = _extract_unknown_noun(clause)
            if noun:
                spec = _new_object_spec("generic", noun)
                _apply_subject_attributes(spec, _mask_spans(clause, modifier_mask_spans))
                if relation and context.get("anchor"):
                    spec["placement"] = relation
                    spec["anchor"] = context["anchor"]
                objects.append(spec)
                warnings.append(
                    f"'{noun}' has no built-in recipe; a generic blockout will be created. "
                    "Use blender_nl_library to see supported assets."
                )
        return

    # Split assets into subject and anchor around the relation.
    subject_assets: list[dict[str, Any]] = []
    anchor_asset: dict[str, Any] | None = None
    anchor_explicit = False
    if relation:
        before = [item for item in assets if item["end"] <= rel_start]
        after = [item for item in assets if item["start"] >= rel_end]
        verb_after = bool(_REL_VERB.search(clause[rel_end:]))

        if verb_after:
            anchor_asset = before[-1] if before else None
            subject_assets = after or [item for item in assets if item is not anchor_asset]
        elif before:
            subject_assets = before
            anchor_asset = after[0] if after else None
        else:
            # A leading locative ("next to the table", "旁边有两把椅子") has no
            # explicit anchor in this clause; the anchor comes from context.
            subject_assets = list(assets)
            anchor_asset = None

        anchor_explicit = anchor_asset is not None
        if anchor_asset is None:
            subject_keys = {item["asset"] for item in subject_assets}
            seen = [asset for asset in context.get("seen_assets", []) if asset not in subject_keys]
            large = [asset for asset in seen if asset in _LARGE_ANCHORS]
            context_anchor = large[-1] if large else (seen[-1] if seen else None)
            if context_anchor is None:
                fallback = context.get("anchor") or context.get("last_asset")
                context_anchor = fallback if fallback not in subject_keys else None
            if context_anchor:
                anchor_asset = {"asset": context_anchor, "alias": context_anchor}
        if not subject_assets:
            subject_assets = [item for item in assets if item is not anchor_asset]
        if relation == "on_top" and anchor_asset is None and not subject_assets:
            subject_assets = list(assets)
    else:
        subject_assets = list(assets)

    # 1) Anchor is built first and stays on the ground.  Attributes that belong
    # to the anchor (for example "wooden table") are read from the part of the
    # clause before the anchor mention, so they do not leak to its subjects.
    anchor_index: int | None = None
    anchor_spec_obj: dict[str, Any] | None = None
    if anchor_asset is not None:
        anchor_end = anchor_asset.get("end")
        anchor_clause = (
            _mask_spans(clause[: int(anchor_end)], modifier_mask_spans)
            if isinstance(anchor_end, int)
            else str(anchor_asset.get("alias", ""))
        )
        anchor_color_name, anchor_color_rgb = _extract_color(anchor_clause)
        anchor_material = _extract_material(anchor_clause)
        if anchor_material is None and anchor_color_name in {"gold", "silver"}:
            anchor_material = anchor_color_name

        for index, obj in enumerate(objects):
            if obj["asset"] == anchor_asset["asset"] and obj["placement"] == "ground":
                anchor_index = index
                break
        if anchor_index is None:
            anchor_spec = _new_object_spec(anchor_asset["asset"])
            anchor_spec["count"] = 1
            anchor_spec["color"] = anchor_color_name
            anchor_spec["color_rgb"] = anchor_color_rgb
            anchor_spec["material"] = anchor_material
            objects.append(anchor_spec)
            anchor_index = len(objects) - 1
            anchor_spec_obj = anchor_spec
        else:
            existing = objects[anchor_index]
            anchor_spec_obj = existing
            if existing.get("material") is None:
                existing["material"] = anchor_material
            if existing.get("color") is None:
                existing["color"] = anchor_color_name
                existing["color_rgb"] = anchor_color_rgb

    # 2) Subjects inherit relation + anchor.
    relation_name = relation or context.get("relation")
    anchor_name = (
        anchor_asset["asset"]
        if anchor_asset
        else (context.get("anchor") if relation_name else None)
    )
    # Do not turn a ground phrase into an on-top placement.
    if relation_name and not anchor_name:
        relation_name = None

    new_character_specs: list[dict[str, Any]] = []
    for item in subject_assets:
        spec = _new_object_spec(item["asset"])
        subject_clause = _mask_spans(clause, modifier_mask_spans)
        if anchor_asset is not None and anchor_asset.get("alias"):
            # Do not inherit the anchor's colour/material/count
            # ("木桌上有一个杯子" must not make the cup wooden).
            anchor_start = anchor_asset.get("start")
            anchor_end = anchor_asset.get("end")
            if isinstance(anchor_start, int) and isinstance(anchor_end, int):
                subject_clause = _mask_spans(subject_clause, [(anchor_start, anchor_end)])
            else:
                subject_clause = subject_clause.replace(str(anchor_asset["alias"]), " ", 1)
        _apply_subject_attributes(spec, subject_clause)
        if relation_name and anchor_name:
            spec["placement"] = relation_name
            spec["anchor"] = anchor_name
        if spec["asset"] in _CHARACTER_ASSETS:
            new_character_specs.append(spec)
        objects.append(spec)

    # 2b) Attach clothing/hair/equipment/pose modifiers to the nearest
    # character.  Modifiers in an earlier modifier-only clause are queued and
    # flushed when that character is finally created.
    pending = list(context.get("pending_modifiers") or [])
    character_target = new_character_specs[-1] if new_character_specs else None
    if character_target is not None and pending:
        _apply_modifier_list(character_target, pending)
        context["pending_modifiers"] = []
        pending = []
        pending_count = context.pop("pending_count", None)
        if pending_count and character_target.get("count", 1) == 1:
            character_target["count"] = pending_count
            character_target["layout"] = _extract_layout(clause, pending_count)
    if modifiers:
        if (
            character_target is None
            and anchor_spec_obj is not None
            and anchor_spec_obj.get("asset") in _CHARACTER_ASSETS
        ):
            character_target = anchor_spec_obj
        if character_target is None:
            character_target = _last_character_spec(objects)
        if character_target is not None:
            if pending:
                _apply_modifier_list(character_target, pending)
                context["pending_modifiers"] = []
                pending = []
                pending_count = context.pop("pending_count", None)
                if pending_count and character_target.get("count", 1) == 1:
                    character_target["count"] = pending_count
                    character_target["layout"] = _extract_layout(clause, pending_count)
            _apply_modifier_list(character_target, modifiers)
        else:
            context.setdefault("pending_modifiers", []).extend(modifiers)

    # 3) Remember context for the next clause.
    if relation_name and anchor_name:
        context["relation"] = relation_name
        context["anchor"] = anchor_name
    if subject_assets:
        context["last_asset"] = subject_assets[-1]["asset"]
    elif anchor_asset is not None:
        context["last_asset"] = anchor_asset["asset"]

    seen_assets = context.setdefault("seen_assets", [])
    for item in assets:
        if item["asset"] not in seen_assets:
            seen_assets.append(item["asset"])

    # 4) A trailing "on top" may refer to siblings mentioned earlier.
    if (
        relation_name == "on_top"
        and anchor_name
        and not anchor_explicit
        and anchor_index is not None
    ):
        for index, obj in enumerate(objects):
            if (
                index > anchor_index
                and obj["asset"] != anchor_name
                and obj["placement"] == "ground"
                and obj["anchor"] is None
            ):
                obj["placement"] = "on_top"
                obj["anchor"] = anchor_name

    clause_unresolved = _find_unresolved(clause, consumed_spans)
    if clause_unresolved:
        _record_unresolved(clause_unresolved, warnings, unresolved)


def parse_description(
    description: str,
    *,
    style: str | None = None,
    default_style: str = "LOW_POLY",
    auto_scene: bool = False,
    seed: int | None = None,
) -> dict[str, Any]:
    """Parse a natural-language description into a JSON build plan.

    Args:
        description: English or Chinese description.
        style: Optional style override (LOW_POLY, TOON, PIXEL, ...).
        default_style: Style used when the description does not mention one.
        auto_scene: Force ground + lighting + camera in the plan.
        seed: Seed for scatter layout.

    Returns:
        A JSON-serialisable build plan.  Never raises for empty/unknown input;
        callers should inspect ``objects`` and ``warnings``.
    """
    text = _normalize(description or "")
    warnings: list[str] = []

    if style:
        style_key = style.upper().replace("-", "_").replace(" ", "_")
        detected_style = style_key if style_key in STYLE_ALIASES else _detect_style(style)
        if detected_style not in STYLE_ALIASES:
            detected_style = _detect_style(text) if text else default_style
    else:
        detected_style = _detect_style(text) if text else default_style

    scene = _detect_scene(text) if text else _detect_scene("")
    if auto_scene:
        scene["ground"] = True
        scene["lighting"] = True
        scene["camera"] = True

    objects: list[dict[str, Any]] = []
    context: dict[str, Any] = {"relation": None, "anchor": None, "last_asset": None}
    recognized: list[str] = []
    unresolved: list[str] = []

    if text:
        for raw_clause in _CLAUSE_SPLIT.split(text):
            clause = raw_clause.strip()
            if clause:
                _process_clause(
                    clause,
                    context,
                    objects,
                    warnings,
                    recognized,
                    unresolved,
                )

    if not objects:
        warnings.append(
            "No supported object was found. Describe objects such as 'two trees and a red car' "
            "or use blender_nl_library to list the vocabulary."
        )

    # Build anchors before the objects that sit on them.
    anchor_keys = {obj["anchor"] for obj in objects if obj.get("anchor")}
    objects.sort(key=lambda obj: 0 if obj["asset"] in anchor_keys else 1)
    _arrange_ground_groups(objects)

    if seed is None:
        seed = 20260318

    generic_used = any(obj.get("asset") == "generic" for obj in objects)
    if not objects and not recognized:
        confidence = 0.0
    else:
        confidence = 0.95
        if generic_used:
            confidence -= 0.35
        confidence -= 0.12 * len(unresolved)
        if not objects:
            confidence = min(confidence, 0.2)
        confidence = round(max(0.0, min(1.0, confidence)), 2)

    diagnostics = {
        "recognized": recognized,
        "unresolved": unresolved,
        "confidence": confidence,
        "warnings": list(warnings),
    }

    return {
        "version": "1.0",
        "description": description,
        "style": detected_style,
        "seed": seed,
        "objects": objects,
        "scene": scene,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def summarize_plan(plan: dict[str, Any]) -> str:
    """Human-readable one-block summary used in tool responses."""
    lines = [
        f"Style: {plan.get('style', 'LOW_POLY')}",
        f"Objects: {len(plan.get('objects', []))}",
    ]
    for obj in plan.get("objects", []):
        line = f"- {obj['count']}x {obj['label']}"
        if obj.get("color"):
            line += f" ({obj['color']})"
        if obj.get("material"):
            line += f" [{obj['material']}]"
        if obj.get("placement") != "ground":
            line += f" {obj['placement']} {obj.get('anchor')}"
        lines.append(line)
    scene_bits = [
        name for name in ("ground", "lighting", "camera") if plan.get("scene", {}).get(name)
    ]
    if scene_bits:
        lines.append("Scene: " + ", ".join(scene_bits))
    return "\n".join(lines)


def list_vocabulary() -> dict[str, Any]:
    """Return the parser vocabulary for discovery / prompt assistance."""
    return {
        "assets": {asset: list(aliases) for asset, aliases in sorted(ALL_ASSET_ALIASES.items())},
        "domain_assets": {
            asset: list(aliases) for asset, aliases in sorted(DOMAIN_ASSET_ALIASES.items())
        },
        "modifiers": {
            kind: {item: list(aliases) for item, aliases in items.items()}
            for kind, items in MODIFIER_ALIASES.items()
        },
        "styles": {style: list(aliases) for style, aliases in STYLE_ALIASES.items()},
        "colors": {name: list(aliases) for name, (_rgb, aliases) in COLOR_ALIASES.items()},
        "materials": {name: list(aliases) for name, aliases in MATERIAL_ALIASES.items()},
        "layouts": {name: list(aliases) for name, aliases in LAYOUT_ALIASES.items()},
        "relations": {name: list(aliases) for name, aliases in RELATION_ALIASES.items()},
        "size_adjectives": [
            {"aliases": list(aliases), "scale": list(scale)} for aliases, scale in _SIZE_PATTERNS
        ],
        "examples": [
            "three low-poly pine trees and a red car on a grass ground",
            "a wooden table with a cup and a book on top",
            "草地上有三棵低多边形树和一辆红色汽车",
            "一张木桌，上面有一个杯子和一本书",
            "五个散落的岩石和一个发光的蓝色水晶",
            "a robot next to a treasure chest, with studio lighting and a camera",
        ],
    }


def scatter_offsets(count: int, spacing: float, seed: int) -> list[list[float]]:
    """Deterministic scatter offsets shared by the plan preview and addon."""
    rng = random.Random(seed)
    radius = max(spacing, spacing * max(1, count) / 2.0)
    offsets = []
    for _ in range(count):
        angle = rng.random() * math.tau
        distance = radius * (0.25 + 0.75 * rng.random())
        offsets.append([distance * math.cos(angle), distance * math.sin(angle), 0.0])
    return offsets
