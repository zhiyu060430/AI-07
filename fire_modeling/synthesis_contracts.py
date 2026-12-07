"""Pure synthesis contracts/planning. No HTTP, database, Blender or ML imports."""

from dataclasses import dataclass, asdict
from itertools import product
import hashlib
import json
import math


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


@dataclass(frozen=True)
class RenderProfile:
    name: str = "visible-v1"
    soot_density_gain: float = 800
    hrrpuv_cutoff_kw_m3: float = 1
    hrrpuv_emission_gain: float = 0.012
    exposure: float = 0.5
    color_mode: str = "reaction_ramp"
    transfer_mode: str = "frame_peak"
    focal_scale: float = 1
    camera_distance_scale: float = 1
    camera_focal_mm: float | None = None
    camera_shift_x: float = 0
    ground_surface: str | None = None
    lighting_preset: str | None = None
    flame_detail: float = 0
    visual_backend: str = "fds_mantaflow"
    mantaflow_resolution: int = 96

    def to_dict(self):
        data = asdict(self)
        if self.transfer_mode == "frame_peak":
            del data["transfer_mode"]  # Preserve old manifests and cache keys.
        if self.focal_scale == 1:
            del data["focal_scale"]
        if self.camera_distance_scale == 1:
            del data["camera_distance_scale"]
        if self.camera_focal_mm is None:
            del data["camera_focal_mm"]
        if self.camera_shift_x == 0:
            del data["camera_shift_x"]
        if self.ground_surface is None:
            del data["ground_surface"]
        if self.lighting_preset is None:
            del data["lighting_preset"]
        if self.flame_detail == 0:
            del data["flame_detail"]
        if self.visual_backend == "fds_mantaflow":
            del data["visual_backend"]
        if self.mantaflow_resolution == 96:
            del data["mantaflow_resolution"]
        return data

    @classmethod
    def parse(cls, value=None):
        value = value or {}
        if not isinstance(value, dict):
            raise ValueError("渲染配置必须为对象")
        if set(value) - set(cls.__dataclass_fields__):
            raise ValueError("未知渲染配置")
        p = cls(**value)
        for key, lo, hi in [
            ("soot_density_gain", 0, 10000),
            ("hrrpuv_cutoff_kw_m3", 0, 1000),
            ("hrrpuv_emission_gain", 0.00001, 1),
            ("exposure", -3, 3),
            ("focal_scale", 0.5, 1.5),
            ("camera_distance_scale", 1, 16),
            ("flame_detail", 0, 0.9),
        ]:
            n = getattr(p, key)
            if type(n) not in (int, float) or not math.isfinite(n) or not lo <= n <= hi:
                raise ValueError("渲染参数越界：" + key)
        if p.camera_focal_mm is not None and (
            type(p.camera_focal_mm) not in (int, float) or not 24 <= p.camera_focal_mm <= 60
        ):
            raise ValueError("无人机焦距需在24至60毫米之间")
        if type(p.camera_shift_x) not in (int, float) or not -0.3 <= p.camera_shift_x <= 0.3:
            raise ValueError("无人机镜头横向偏移必须在 ±0.3 以内")
        if p.ground_surface not in (
            None,
            "grass_and_soil",
            "weathered_pavement",
            "experimental_pad",
        ):
            raise ValueError("未知地表材质")
        if p.lighting_preset not in (None, "sunny_daylight"):
            raise ValueError("未知光照预设")
        if not isinstance(p.name, str) or not 1 <= len(p.name) <= 80:
            raise ValueError("渲染配置名称不合法")
        if not isinstance(p.color_mode, str) or p.color_mode not in {"blackbody", "reaction_ramp"}:
            raise ValueError("未知火焰颜色映射")
        if p.transfer_mode not in ("frame_peak", "fixed"):
            raise ValueError("未知体积光学映射")
        if p.visual_backend not in ("fds_mantaflow", "fds_openvdb"):
            raise ValueError("未知视觉渲染后端")
        if type(p.mantaflow_resolution) is not int or not 48 <= p.mantaflow_resolution <= 160:
            raise ValueError("Mantaflow 分辨率需在 48 至 160 之间")
        return p


BASELINE = RenderProfile("baseline-v1", 3000, 40, 0.0015, 0, "blackbody").to_dict()
AERIAL_VIEWS = {"斜俯视": 40, "陡俯视": 65}
AERIAL_COVERAGE = {"tiny": (13.1, 5, 16), "small": (5.8, 16, 48)}


def coverage_key(item):
    return (item["source_id"], item["viewpoint"], item["weather"], item["coverage_band"])


def physical_case_signature(source):
    config = source["config"]
    editor = config.get("editor_scene") or {}
    keys = (
        "scene_type",
        "room_size_m",
        "fire_center_m",
        "fire_size_m",
        "peak_hrr_kw",
        "ramp_up_s",
        "secondary_ramp_up_s",
        "ambient_temperature_c",
        "ambient_relative_humidity_pct",
        "wind_m_s",
        "wind_axis",
        "physical_weather",
        "rain_mm_h",
        "rain_diameter_um",
    )
    geometry = ("scenario", "origin", "origin_fuel", "structures", "placements")
    return fingerprint(
        {
            "config": {key: config.get(key) for key in keys},
            "geometry": {key: editor.get(key) for key in geometry},
        }
    )


def aerial_coverage_plan(sources, time_count, accepted=None, *, vary_framing=False):
    if not 2 <= len(sources) <= 4 or len({s["volume_manifest_sha256"] for s in sources}) != len(
        sources
    ):
        raise ValueError("请选择 2 至 4 个三维场不同的室外 FDS 工况")
    if len({physical_case_signature(s) for s in sources}) != len(sources):
        raise ValueError("工况的火源、几何和气象不能全部相同；单独更换机位或网格不算新工况")
    forest = all(
        (s["config"].get("editor_scene") or {}).get("scenario") == "林区火灾" for s in sources
    )
    plans = []
    for band, (distance, _, _) in AERIAL_COVERAGE.items():
        plan = build_plan(
            sources,
            {
                "viewpoints": list(AERIAL_VIEWS),
                "weathers": ["clear", "fog"],
                "time_count": time_count,
                "profile": {
                    "transfer_mode": "fixed",
                    "camera_focal_mm": 24,
                    "camera_distance_scale": distance,
                    **({"ground_surface": "grass_and_soil"} if forest else {}),
                },
            },
        )
        for item in plan["items"]:
            profile = plan["options"]["profile"]
            if vary_framing and item["viewpoint"] == "斜俯视":
                opposite = (item["weather"] == "fog") ^ (band == "small")
                shift = -0.26 if opposite else 0.26
                profile = {**profile, "camera_shift_x": shift}
                key = fingerprint({"base": item["cache_key"], "camera_shift_x": shift})
                item.update(cache_key=key, sample_id="raw_" + key[:20])
            item.update(coverage_band=band, render_profile=profile)
        plans.append(plan)
    plan = plans[0]
    items = [
        item
        for part in plans
        for item in part["items"]
        if accepted is None or coverage_key(item) in accepted
    ]
    if len(items) > 64:
        raise ValueError("多工况方案每批最多 64 张，请减少工况或采样时刻")
    plan["items"] = items
    plan["counts"].update(
        reused_fds_cases=len({i["source_id"] for i in items}),
        raw=len(items),
        requested_total=len(items),
    )
    plan["coverage"] = {"target": "aerial_coverage", "physical_validation": "unverified"}
    if vary_framing:
        plan["coverage"]["vary_framing"] = True
    return plan


def preview_only(plan):
    return bool(
        plan.get("framing_trial") or plan.get("guided_preview") or plan.get("batch_calibration")
    )


def active_frames(source):
    return [f for f in source["frames"] if f["time_s"] > 0 and f.get("max_hrrpuv_kw_m3", 0) > 1]


def build_plan(sources, options, *, frame_sha256=None):
    """Sources are already authorized and hash-verified by the application layer."""
    allowed = {
        "weathers",
        "viewpoints",
        "time_count",
        "modes",
        "variants",
        "profile",
        "controlnet",
        "strength",
        "steps",
    }
    if not isinstance(options, dict):
        raise ValueError("合成选项必须为对象")
    if set(options) - allowed:
        raise ValueError("未知合成选项")
    if not 1 <= len(sources) <= 8 or len({s["id"] for s in sources}) != len(sources):
        raise ValueError("选择1至8个不同的已完成FDS工况")
    defaults = {
        "weathers": ["clear"],
        "viewpoints": ["侧视"],
        "time_count": 2,
        "modes": [],
        "variants": 1,
        "controlnet": False,
        "strength": 0.45,
        "steps": 24,
    }
    o = {**defaults, **options}
    o["profile"] = RenderProfile.parse(o.get("profile")).to_dict()
    for key, choices in [
        ("weathers", {"clear", "fog", "rain", "snow"}),
        ("viewpoints", {"侧视", "俯视", "第一人称", *AERIAL_VIEWS}),
        ("modes", {"background", "flame"}),
    ]:
        v = o[key]
        if (
            not isinstance(v, list)
            or any(not isinstance(x, str) for x in v)
            or len(set(v)) != len(v)
            or set(v) - choices
            or (key != "modes" and not v)
        ):
            raise ValueError("合成选项不合法：" + key)
    for key, lo, hi in [("time_count", 1, 12), ("variants", 1, 3), ("steps", 10, 50)]:
        if type(o[key]) is not int or not lo <= o[key] <= hi:
            raise ValueError("数量越界：" + key)
    if (
        type(o["controlnet"]) is not bool
        or not isinstance(o["strength"], (int, float))
        or not math.isfinite(o["strength"])
        or not 0.1 <= o["strength"] <= 0.85
    ):
        raise ValueError("增强强度需为0.1至0.85")
    items = []
    for source in sources:
        if (
            any(view in AERIAL_VIEWS for view in o["viewpoints"])
            and source["config"].get("scene_type") != "outdoor"
        ):
            raise ValueError("无人机机位适用于室外工况；室内请选用场景机位")
        if (
            o["profile"].get("camera_distance_scale", 1) > 1
            or "camera_focal_mm" in o["profile"]
            or "camera_shift_x" in o["profile"]
        ) and any(view not in AERIAL_VIEWS for view in o["viewpoints"]):
            raise ValueError("远距离相机仅用于无人机机位")
        if "ground_surface" in o["profile"] and source["config"].get("scene_type") != "outdoor":
            raise ValueError("自然地表材质仅用于室外工况")
        frames = active_frames(source)
        if frame_sha256 is not None:
            frames = [f for f in frames if f["sha256"] == frame_sha256]
        if len(frames) < o["time_count"]:
            raise ValueError(
                "工况" + source["id"][:8] + "含火时间帧不足，请减少时刻数或增加求解采样"
            )
        n = o["time_count"]
        indices = (
            [round(i * (len(frames) - 1) / (n - 1)) for i in range(n)]
            if n > 1
            else [len(frames) - 1]
        )
        for frame, weather, view in product(
            [frames[i] for i in indices], o["weathers"], o["viewpoints"]
        ):
            key = {
                "source": source["id"],
                "field": frame["sha256"],
                "profile": o["profile"],
                "weather": weather,
                "viewpoint": view,
            }
            items.append(
                {
                    "sample_id": "raw_" + fingerprint(key)[:20],
                    "source_id": source["id"],
                    "field": frame,
                    "weather": weather,
                    "viewpoint": view,
                    "cache_key": fingerprint(key),
                }
            )
    augmented = len(items) * len(o["modes"]) * o["variants"]
    if len(items) > 64 or augmented > 128:
        raise ValueError("本机每批限64张原图和128张增强图，请缩减组合")
    return {
        "schema": "ai07.synthesis-plan.v1",
        "options": o,
        "sources": sources,
        "items": items,
        "counts": {
            "reused_fds_cases": len(sources),
            "new_fds_solves": 0,
            "raw": len(items),
            "requested_augmented": augmented,
            "requested_total": len(items) + augmented,
        },
        "weather_role": "visual_only_not_fds_weather",
        "camera_policy": "saved_when_present_else_scene_default",
        "time_selection": "在已有含火时刻中均匀选取；不插值新物理帧",
    }
