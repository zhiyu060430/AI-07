"""Small editable cases with distinct geometry. No upstream source mutations."""

import copy
import math
from .editor_contract import bind_config
from .mesh_recommendation import recommend_mesh


def wall(id, xb, name=None):
    return {
        "id": id,
        "name": name or id,
        "role": "inert",
        "center": [(xb[i] + xb[i + 1]) / 2 for i in (0, 2, 4)],
        "size": [xb[i + 1] - xb[i] for i in (0, 2, 4)],
    }


def room_shell(x, y, z, door=True):
    t = 0.2
    result = [
        wall("west", (0, t, 0, y, 0, z), "西墙"),
        wall("south", (0, x, 0, t, 0, z), "南墙"),
        wall("north", (0, x, y - t, y, 0, z), "北墙"),
        wall("ceiling", (0, x, 0, y, z - t, z), "顶板"),
    ]
    if door:
        a = y / 2 - 0.6
        b = y / 2 + 0.6
        result += [
            wall("east-a", (x - t, x, 0, a, 0, z), "门侧墙A"),
            wall("east-b", (x - t, x, b, y, 0, z), "门侧墙B"),
            wall("lintel", (x - t, x, a, b, 2.2, z), "门梁"),
        ]
    return result


def piece(asset, x, y, z, size=None, fuel="木材"):
    return {
        "asset_id": asset,
        "x": x,
        "y": y,
        "z": z,
        "yaw": 0,
        "fuel_type": fuel,
        "ignition": False,
        **({"size": size} if size else {}),
    }


WIDE_SMALL_FLAME_SCENE = "tpl_forest_wide_small_flame"
UAV_TESTPAD_SCENE = "tpl_uav_testpad_fire"

TEMPLATES = {
    "furnished-room": {
        "name": "家具房间 · 门口通风",
        "scenario": "房间火灾",
        "domain": [6, 4, 3],
        "origin": [1.2, 1.2, 0.2],
        "hrr": 180,
        "fire": [0.6, 0.6],
        "description": "小型房间、门洞与家具遮挡，保留火源上方空间。",
        "structures": room_shell(6, 4, 3),
        "placements": [
            piece("painted_wooden_sofa", 3.8, 2.8, 0.4),
            piece("WoodenTable_01", 4.5, 1.1, 0.375),
        ],
    },
    "indoor-fire-occlusion": {
        "name": "室内 · 火焰部分遮挡",
        "scenario": "房间火灾",
        "domain": [6, 4, 3],
        "origin": [1.8, 2, 0.2],
        "hrr": 150,
        "fire": [0.55, 0.55],
        "description": "实体挡板位于侧视机位与火源之间，遮住火焰下部；俯视机位用于观察其余可见区域。",
        "structures": room_shell(6, 4, 3)
        + [wall("fire-screen", (3.2, 3.45, 1.65, 2.35, 0, 0.95), "遮挡板")],
        "placements": [],
        "camera": {"location": [5.2, 2, 1.25], "target": [1.8, 2, 0.82], "focal_mm": 26},
    },
    "corridor": {
        "name": "走廊 · 端部开口",
        "scenario": "房间火灾",
        "domain": [10, 2.4, 3],
        "origin": [2, 1.2, 0.2],
        "hrr": 200,
        "fire": [0.6, 0.6],
        "description": "狭长走廊与端部开口，观察受限空间的烟气输运。",
        "structures": room_shell(10, 2.4, 3, False),
        "placements": [
            piece("wooden_crate_01", 5, 1.7, 0.4),
            piece("WoodenTable_01", 7.5, 0.7, 0.375, size=[1.2, 0.6, 0.75]),
        ],
    },
    "warehouse": {
        "name": "仓储 · 两排堆物通道",
        "scenario": "房间火灾",
        "domain": [8, 6, 3],
        "origin": [2, 3, 0.2],
        "hrr": 300,
        "fire": [0.8, 0.8],
        "description": "两排货架与中间通道，检查局部遮挡及烟气通道。",
        "structures": room_shell(8, 6, 3)
        + [
            wall("rack-a", (3.5, 7, 1, 1.6, 0, 2), "货架A"),
            wall("rack-b", (3.5, 7, 4.4, 5, 0, 2), "货架B"),
        ],
        "placements": [
            piece("wooden_crate_01", 4, 2.1, 0.4),
            piece("wooden_crate_01", 5.5, 3.9, 0.4),
        ],
    },
    "shrubland": {
        "name": "灌木场地 · 小尺度横风",
        "scenario": "林区火灾",
        "domain": [8, 6, 4],
        "origin": [2, 3, 0.2],
        "hrr": 300,
        "fire": [0.8, 0.8],
        "wind": 1,
        "description": "缩小室外计算域，布置疏密灌木；风作用进入FDS。",
        "structures": [],
        "placements": [
            piece("potted_plant_04", 4, 1.2, 0.4, size=[0.8, 0.8, 0.8], fuel="植被"),
            piece("potted_plant_04", 5.2, 4.5, 0.5, size=[1, 1, 1], fuel="植被"),
            piece("potted_plant_04", 6.5, 2.8, 0.4, size=[0.8, 0.8, 0.8], fuel="植被"),
        ],
    },
    "wood-yard": {
        "name": "木堆场地 · 遮挡与横风",
        "scenario": "林区火灾",
        "domain": [6, 6, 3],
        "origin": [2, 2, 0.2],
        "hrr": 250,
        "fire": [0.8, 0.8],
        "wind": 0.6,
        "description": "木箱/木堆形成障碍，留出直接观察火源的机位。",
        "structures": [],
        "placements": [
            piece("wooden_crate_01", 4, 1.2, 0.4),
            piece("wooden_crate_01", 4, 3.4, 0.4),
            piece("wooden_crate_01", 4, 3.4, 1.2),
        ],
    },
    "industrial-yard": {
        "name": "工业场地 · 设备与油类火源",
        "scenario": "工业区火灾",
        "domain": [8, 6, 4],
        "origin": [2, 2, 0.2],
        "hrr": 350,
        "fire": [0.8, 0.8],
        "wind": 0.5,
        "fuel": "汽油",
        "description": "小尺度设备障碍与规定HRR油类等效火源；不含储罐爆炸模型。",
        "structures": [
            wall("equipment", (4, 5.2, 3.8, 5, 0, 2), "设备障碍"),
            wall("rack", (5.5, 7, 1, 1.5, 0, 1.6), "管架简化体"),
        ],
        "placements": [
            piece("wooden_crate_01", 6, 3, 0.4),
            piece("wooden_crate_01", 6.8, 4.8, 0.4),
        ],
    },
    "outdoor-ground-fire": {
        "name": "室外明火 · 林缘地表火",
        "scenario": "林区火灾",
        "domain": [8, 6, 4],
        "origin": [3, 3, 0.2],
        "hrr": 240,
        "fire": [1.05, 0.65],
        "wind": 0.55,
        "description": "贴地火焰、林缘背景和林下残木。",
        "structures": [],
        "placements": [
            piece("PineTree_1", 1.0, 5.03, 1.35, fuel="植被"),
            piece("PineTree_2", 3.0, 5.01, 1.7824, fuel="植被"),
            piece("Bush_2", 1.25, 3.25, 0.5553, fuel="植被"),
            {**piece("WoodLog", 5.3, 4.4, 0.3742), "yaw": math.pi / 2},
        ],
        "camera": {"location": [5.6, 1.25, 1.65], "target": [3, 3, 0.63], "focal_mm": 44},
    },
    "outdoor-woodpile-fire": {
        "name": "室外明火 · 木堆旁火焰",
        "scenario": "林区火灾",
        "domain": [8, 6, 4],
        "origin": [3.1, 3.2, 0.2],
        "hrr": 440,
        "fire": [0.85, 0.85],
        "wind": 0.25,
        "description": "明火位于木堆前方，采用地面斜侧视角。",
        "structures": [],
        "placements": [
            {**piece("WoodLog", 3.2, 4.65, 0.3742), "yaw": math.pi / 2},
            {**piece("WoodLog", 3.2, 5.35, 0.3742), "yaw": math.pi / 2},
            {**piece("WoodLog", 3.2, 5.0, 1.1225), "yaw": math.pi / 2},
            piece("PineTree_1", 5.7, 5.03, 1.35, fuel="植被"),
            piece("Bush_1", 1.15, 4.6, 0.6209, fuel="植被"),
        ],
        "camera": {"location": [1.2, 1.2, 1.35], "target": [3.1, 3.2, 0.82], "focal_mm": 42},
    },
    "outdoor-paved-fire": {
        "name": "室外明火 · 铺装场地",
        "scenario": "工业区火灾",
        "domain": [8, 6, 4],
        "origin": [3.1, 2.8, 0.2],
        "hrr": 310,
        "fire": [0.6, 0.6],
        "wind": 0.35,
        "description": "铺装地面、远侧围挡和便携容器周边的单火源。",
        "structures": [wall("fence-wall", (0.6, 7.5, 5.45, 5.65, 0, 2.4), "场地围挡")],
        "placements": [
            piece("Barrel_01", 1.72, 3.8, 0.44),
            piece("barrel_03", 4.2, 4.4, 0.4653),
            piece("wooden_crate_02", 5.25, 4.76, 0.232),
        ],
        "camera": {"location": [5.75, 1, 1.5], "target": [3.1, 2.8, 0.85], "focal_mm": 47},
    },
}
TEMPLATES["forest-wide-small-flame"] = {
    **TEMPLATES["shrubland"],
    "name": "林缘 · 横向小火",
    "description": "等面积狭长火源与固定侧视机位。本组对照已通过框面积和形态检查。",
    "fire": [0.25, 2.25],
    "wind": 0,
    "cell_size_m": 0.125,
    "output_frames": 12,
    "camera": {"location": [7.3, 1.3, 1.6], "target": [2, 3, 1.1], "focal_mm": 14},
    "placements": [
        *TEMPLATES["shrubland"]["placements"],
        {**piece("Bush_1", 3.7, 3.2, 0.62085, [1.3284, 1.69, 1.2417], "植被"), "name": "灌木 11"},
    ],
}
TEMPLATES["uav-testpad-fire"] = {
    "name": "无人机俯拍 · 实验场写实明火",
    "scenario": "工业区火灾",
    "domain": [10, 10, 6.4],
    "origin": [5.0, 5.0, 0.2],
    "hrr": 260,
    "fire": [0.8, 0.8],
    "wind": 0.4,
    "fuel": "木材",
    "cell_size_m": 0.2,
    "description": "面向 FID 对齐的无人机斜俯拍硬化实验场地：水泥/沥青写实地表、中央炭化木柴火堆、晴天物理日光与少量外围 Poly Haven 写实道具（无低模资产）。",
    "structures": [],
    "placements": [
        {**piece("Barrel_01", 1.9, 7.8, 0.44), "yaw": 0.35},
        {**piece("barrel_03", 2.8, 8.2, 0.4653), "yaw": 0.85},
        {**piece("wooden_crate_02", 8.1, 7.6, 0.232), "yaw": 0.42},
    ],
    "viewpoints": ["俯视", "侧视"],
    "cameras": {
        "俯视": {"location": [8.6, 1.4, 5.95], "target": [5.0, 5.0, 0.45], "focal_mm": 24},
        "侧视": {"location": [8.6, 1.4, 5.95], "target": [5.0, 5.0, 0.45], "focal_mm": 24},
    },
    "lights": [
        {
            "id": "uav-sun",
            "name": "晴天日光",
            "type": "SUN",
            "color": [1.0, 0.96, 0.91],
            "energy": 4.2,
            "size": 0.02,
            "size_y": 0.02,
            "spot_size": 0.7854,
            "spot_blend": 0.15,
            "location": [5.0, 5.0, 6.0],
            "rotation": [0.66, 0.14, 0.85],
            "enabled": True,
        }
    ],
}


def build_template(id):
    if id not in TEMPLATES:
        raise ValueError("未知场景模板")
    t = copy.deepcopy(TEMPLATES[id])
    x, y, z = t["origin"]
    default_side = t.get(
        "camera",
        {
            "location": (
                [5.5, 3, 1.6]
                if id == "warehouse"
                else [min(t["domain"][0] - 0.5, x + 2.8), max(0.5, y - 1.7), 1.6]
            ),
            "target": [x, y, 1.1],
            "focal_mm": 32,
        },
    )
    raw = {
        "scenario": t["scenario"],
        "revision": 1,
        "domain": t["domain"],
        "origin": t["origin"],
        "origin_fuel": t.get("fuel", "木材"),
        "structures": t["structures"],
        "placements": t["placements"],
        "viewpoints": t.get("viewpoints", ["侧视"]),
        "cameras": t.get("cameras", {"侧视": default_side}),
        **({"lights": t["lights"]} if "lights" in t else {}),
    }
    base = {
        "scene_id": "tpl_" + id.replace("-", "_"),
        "cell_size_m": 0.1,
        "peak_hrr_kw": t["hrr"],
        "fire_size_m": t["fire"],
        "duration_s": 12,
        "ramp_up_s": 2,
        "width": 512,
        "height": 512,
        "render_samples": 48,
        "wind_m_s": t.get("wind", 0),
        "ambient_temperature_c": 20,
        **({"output_frames": t["output_frames"]} if "output_frames" in t else {}),
    }
    recommendation = recommend_mesh(base, raw)
    config = bind_config(
        {**base, "cell_size_m": t.get("cell_size_m", recommendation["recommended"]["cell_size_m"])},
        raw,
    )
    return config, recommendation


def template_catalog():
    result = []
    for id, t in TEMPLATES.items():
        c, r = build_template(id)
        result.append(
            {
                "id": id,
                "name": t["name"],
                "base_scenario": t["scenario"],
                "description": t["description"],
                "domain_m": list(c.room_size_m),
                "cell_size_m": c.cell_size_m,
                "cells": math.prod(round(n / c.cell_size_m) for n in c.room_size_m),
                "warnings": r["warnings"],
                "geometry": "项目自建简化几何；规定HRR，非真实材料热解校准",
            }
        )
    return result
