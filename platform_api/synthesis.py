"""Application boundary for explicit synthesis plans and authorized FDS reuse."""

import os

from fastapi import APIRouter, Depends
from .dependencies import application, current_user, db_session
from .db import Job
from fire_modeling.io import read_json, sha256
from fire_modeling.annotations import candidate_touches_edge, largest_box_fraction
from fire_modeling.framing import focal_candidates, rank_trials, target_fraction, visible_fraction
from fire_modeling.scene_coverage import candidate_width_at_640, scene_coverage
from fire_modeling.scene_templates import WIDE_SMALL_FLAME_SCENE
from fire_modeling.synthesis_contracts import (
    AERIAL_COVERAGE,
    active_frames,
    aerial_coverage_plan,
    build_plan,
    coverage_key,
    fingerprint,
    preview_only,
)
from fastapi import HTTPException
from fastapi.responses import FileResponse
from fire_modeling.io import resolve_artifact
from .services import uid

router = APIRouter(prefix="/api/projects/{project}/synthesis")
GUIDED_TARGETS = {
    "standard": {"label": "常规可见火焰", "profile": {}},
    "small_flame": {"label": "远景小火", "profile": {"focal_scale": 0.7}},
    "wide_small_flame": {
        "label": "横向小火",
        "scene": WIDE_SMALL_FLAME_SCENE,
        "profile": {
            "transfer_mode": "fixed",
            "focal_scale": 1.17,
            "soot_density_gain": 800,
            "hrrpuv_cutoff_kw_m3": 1,
            "hrrpuv_emission_gain": 0.012,
            "exposure": 0.5,
            "color_mode": "reaction_ramp",
        },
    },
}
GUIDED_TARGETS.update(
    {
        "aerial_small": {
            "label": "无人机远景小火",
            "description": "40° 斜俯视、65° 陡俯视，晴与雾各取一张样图。",
            "options": {"viewpoints": ["斜俯视", "陡俯视"], "weathers": ["clear", "fog"]},
            "profile": {
                "transfer_mode": "fixed",
                "camera_focal_mm": 24,
                "camera_distance_scale": 13.1,
            },
        },
        "aerial_coverage": {
            "label": "无人机小火 · 多工况覆盖",
            "description": "复用 2 至 4 个室外工况。用斜俯视和陡俯视分别测试两档取景，按可见火焰尺度筛选后再扩批。",
        },
        "scene_occlusion": {
            "label": "实体遮挡",
            "description": "沿用已保存的场景几何和机位，从侧视、俯视检查火焰的可见区域。",
            "obstacle": True,
            "options": {"viewpoints": ["侧视", "俯视"], "weathers": ["clear", "fog"]},
            "profile": {"transfer_mode": "fixed"},
        },
        "separate_fires": {
            "label": "多个独立火点",
            "description": "用已有多火源工况，从两组场景机位检查火点是否分开。",
            "multiple": True,
            "options": {"viewpoints": ["侧视", "俯视"], "weathers": ["clear", "fog"]},
            "profile": {"transfer_mode": "fixed", "hrrpuv_cutoff_kw_m3": 20},
        },
    }
)


@router.get("/capabilities")
def capabilities(project: str, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project)
    inpainting, depth = enhancement_availability(web.ROOT)
    return {
        "inpainting": inpainting,
        "controlnet_depth": depth,
        "guided_targets": [
            {"id": key, "label": target["label"], "description": target["description"]}
            for key, target in GUIDED_TARGETS.items()
            if "description" in target
        ],
        "weathers": ["clear", "fog", "rain", "snow"],
        "weather_role": "visual_only",
    }


def enhancement_availability(root):
    from fire_modeling.controlled_augmentation import depth_model_variant

    inpainting = (
        os.getenv("AI07_GPU_ENABLED") != "0" and (root / "models/sd15/model_index.json").is_file()
    )
    return inpainting, inpainting and depth_model_variant(
        root / "models/controlnet-depth"
    ) is not None


def require_depth_model(root, plan):
    options = plan["options"]
    if options["modes"] and options["controlnet"] and not enhancement_availability(root)[1]:
        raise ValueError("此部署尚未就绪 ControlNet 深度增强，请先准备 GPU 和深度权重")


def plan_for(project, data, user, db, *, frame_sha256=None):
    web = application()
    web.access(db, user, project)
    ids = data.get("source_ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 8:
        raise ValueError("请选择1至8个已完成的FDS工况")
    sources = []
    for id in ids:
        job = web.scoped(db, Job, str(id), user)
        if job.project_id != project:
            raise ValueError("仿真来源不属于当前项目")
        if (
            job.kind not in {"video", "generate"}
            or job.status != "succeeded"
            or job.payload.get("route") != "physics"
        ):
            raise ValueError("来源必须为已完成的FDS工况")
        root = web.ROOT / f"artifacts/platform/jobs/{job.id}/physics"
        handoff = read_json(root / "handoff.json")
        manifest = root / "volume/volume.json"
        if sha256(manifest) != handoff["volume_sha256"]:
            raise ValueError("源三维场清单已改变")
        if handoff["config"] != job.payload["config"]:
            raise ValueError("源工况与交接配置不一致")
        sources.append(
            {
                "id": job.id,
                "scene_id": job.payload["scene_id"],
                "scene_revision": job.payload["scene_revision"],
                "config": job.payload["config"],
                "real_reference": job.payload.get("real_reference"),
                "volume_manifest_sha256": sha256(manifest),
                "frames": read_json(manifest)["frames"],
            }
        )
    return build_plan(sources, data.get("options", {}), frame_sha256=frame_sha256)


@router.post("/preview")
def preview(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    p = plan_for(project, data, user, db)
    return {
        "schema": p["schema"],
        "counts": p["counts"],
        "items": [
            {k: v for k, v in x.items() if k != "field"} | {"time_s": x["field"]["time_s"]}
            for x in p["items"]
        ],
        "plan_hash": fingerprint(p),
        "options": p["options"],
        "weather_role": p["weather_role"],
    }


@router.post("")
def submit(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    p = plan_for(project, data, user, db)
    if data.get("plan_hash") != fingerprint(p):
        raise ValueError("组合计划已变化，请重新预览后提交")
    return enqueue_plan(
        web,
        db,
        project,
        user,
        p,
        str(data.get("name", "多条件受控合成"))[:80],
        data.get("idempotency_key", ""),
    )


def enqueue_plan(web, db, project, user, p, name, key, *, base_render=None):
    require_depth_model(web.ROOT, p)
    first = p["sources"][0]
    return web.enqueue(
        db,
        project,
        user,
        {
            "name": name,
            "plan": p,
            "plan_hash": fingerprint(p),
            "config": first["config"],
            "scene_id": first["scene_id"],
            "scene_ids": list(dict.fromkeys(s["scene_id"] for s in p["sources"])),
            "scene_revision": first["scene_revision"],
            "route": "physics",
            "enhance": bool(p["options"]["modes"]),
            "pipeline_schema": "synthesis-v1",
            "idempotency_key": key,
            **({"base_render": base_render} if base_render else {}),
        },
        "synthesis",
    )


def verify_guided_source(web, source):
    from fire_modeling.synthesis_pipeline import verify_source

    try:
        verify_source(web.ROOT / "artifacts/platform/jobs", source)
    except (OSError, KeyError) as exc:
        raise ValueError("源工况缺少 FDS 交接文件，请选择新工况或在渲染页重新计算") from exc


@router.post("/guide/preview")
def guided_preview(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    target = data.get("target")
    if not isinstance(target, str) or target not in GUIDED_TARGETS:
        raise ValueError("请选择合成目标")
    if target == "aerial_coverage":
        return preview_aerial_coverage(web, project, data, user, db)
    preset = GUIDED_TARGETS[target]
    plan = plan_for(
        project,
        {
            "source_ids": [data.get("source_id")],
            "options": {**preset.get("options", {}), "profile": preset["profile"], "time_count": 1},
        },
        user,
        db,
    )
    source = plan["sources"][0]
    config = source["config"]
    scene = config.get("editor_scene") or {}
    if target == "aerial_small" and scene.get("scenario") == "林区火灾":
        plan = build_plan(
            [source],
            {
                **plan["options"],
                "profile": {**plan["options"]["profile"], "ground_surface": "grass_and_soil"},
            },
        )
    placements = scene.get("placements") or []
    if preset.get("scene") and config["scene_id"] != preset["scene"]:
        raise ValueError("请选择从「林缘 · 横向小火」模板完成的 FDS 工况")
    if preset.get("obstacle") and not (scene.get("structures") or placements):
        raise ValueError("请先在场景中放置遮挡物，保存后运行 FDS，或选择已有实体的工况")
    if preset.get("multiple") and not any(item.get("ignition") for item in placements):
        raise ValueError("请给场景物件开启次火源后运行 FDS，或选择已有多个火源的工况")
    verify_guided_source(web, source)
    available = len(active_frames(source))
    times = data.get("production_times", min(3, available))
    if type(times) is not int or not 1 <= times <= min(12, available):
        raise ValueError(f"该工况可选择 1 至 {min(12, available)} 个含火时刻")
    plan["guided_preview"] = {
        "target": target,
        "label": preset["label"],
        "production_times": times,
        "batch_count": times * plan["counts"]["raw"],
        "minimum_boxes": 2 if preset.get("multiple") else 1,
    }
    return enqueue_plan(
        web, db, project, user, plan, preset["label"] + " · 样图", data.get("idempotency_key", "")
    )


def preview_aerial_coverage(web, project, data, user, db):
    sources = plan_for(
        project, {"source_ids": data.get("source_ids"), "options": {"time_count": 1}}, user, db
    )["sources"]
    times = data.get("production_times", min(2, *(len(active_frames(s)) for s in sources)))
    limit = min(8 // len(sources), *(len(active_frames(s)) for s in sources))
    if type(times) is not int or not 1 <= times <= limit:
        raise ValueError(f"所选工况每个可采样 1 至 {limit} 个含火时刻")
    plan = aerial_coverage_plan(sources, 1, vary_framing=True)
    for source in sources:
        verify_guided_source(web, source)
    label = GUIDED_TARGETS["aerial_coverage"]["label"]
    plan["guided_preview"] = {
        "target": "aerial_coverage",
        "label": label,
        "production_times": times,
        "batch_count": times * plan["counts"]["raw"],
        "minimum_boxes": 1,
    }
    return enqueue_plan(
        web, db, project, user, plan, label + " · 样图", data.get("idempotency_key", "")
    )


@router.post("/guide/confirm")
def guided_confirm(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    job, _, folder, manifest = result_for(project, str(data.get("preview_id", "")), user, db)
    original = job.payload["plan"]
    guide = original.get("guided_preview")
    if not guide or job.status != "succeeded":
        raise ValueError("请先完成引导样图的试渲染")
    samples = manifest["samples"]
    expected = {item["sample_id"] for item in original["items"]}
    if (
        manifest.get("plan_hash") != fingerprint(original)
        or len(samples) != len(expected)
        or {s["sample_id"] for s in samples} != expected
    ):
        raise ValueError("试渲染清单与作业不一致")
    if any(sha256(resolve_artifact(folder, s["image"])) != s["sha256"] for s in samples):
        raise ValueError("试渲染图像已改变，请重新生成样图")
    production = guided_production(original, samples)
    if guide["target"] == "aerial_coverage":
        if not production["batch_count"]:
            raise ValueError(
                "扩批需要两个有效工况，覆盖两档火焰尺度；偏置取景方案还需覆盖画面左右侧"
            )
        ready = plan_for(
            project,
            {"source_ids": [s["id"] for s in original["sources"]], "options": {"time_count": 1}},
            user,
            db,
        )["sources"]
        if ready != original["sources"]:
            raise ValueError("源工况已改变，请重新生成样图")
        accepted = {tuple(key) for key in production["accepted"]}
        sources = [s for s in ready if any(key[0] == s["id"] for key in accepted)]
        for source in sources:
            verify_guided_source(web, source)
        plan = aerial_coverage_plan(
            sources,
            production["time_count"],
            accepted,
            vary_framing=bool(original["coverage"].get("vary_framing")),
        )
        plan["guided_from"] = {"preview_id": job.id, "target": guide["target"]}
        return enqueue_plan(
            web, db, project, user, plan, guide["label"] + " · 基础图", "guide-confirm-" + job.id
        )
    if not production["viewpoints"]:
        raise ValueError("没有机位通过样图检查，请调整机位或换用其他工况后重新预览")
    source = original["sources"][0]
    plan = plan_for(
        project,
        {
            "source_ids": [source["id"]],
            "options": {
                **original["options"],
                "viewpoints": production["viewpoints"],
                "time_count": production["time_count"],
            },
        },
        user,
        db,
    )
    if plan["sources"][0] != source:
        raise ValueError("源工况已改变，请重新生成样图")
    verify_guided_source(web, source)
    plan["guided_from"] = {"preview_id": job.id, "target": guide["target"]}
    if guide.get("minimum_boxes", 1) > 1:
        plan["guided_from"]["minimum_boxes"] = guide["minimum_boxes"]
    key = "guide-confirm-" + job.id
    if production["excluded"]:
        plan["guided_from"]["excluded_viewpoints"] = production["excluded"]
        key += "-screen-v1"
    return enqueue_plan(web, db, project, user, plan, guide["label"] + " · 基础图", key)


def guided_production(plan, samples):
    guide = plan["guided_preview"]
    if guide["target"] == "aerial_coverage":
        return coverage_production(plan, samples)
    options = plan["options"]
    minimum = guide.get("minimum_boxes", 1)
    screen_views = "description" in GUIDED_TARGETS.get(guide["target"], {})
    excluded = {}
    by_id = {s["sample_id"]: s for s in samples}
    for item in plan["items"]:
        s = by_id.get(item["sample_id"])
        reason = None
        if (
            not s
            or len(s["boxes"]) < minimum
            or not largest_box_fraction(s["boxes"], s["width"], s["height"])
        ):
            reason = "独立火焰候选不足" if minimum > 1 else "未找到可见火焰候选"
        elif screen_views and candidate_touches_edge(s["boxes"], s["width"], s["height"]):
            reason = "有候选框接触画面边缘"
        if reason:
            excluded.setdefault(item["viewpoint"], reason)
    views = [view for view in options["viewpoints"] if view not in excluded]
    times = guide.get("production_times", guide["batch_count"])
    return {
        "viewpoints": views,
        "excluded": excluded,
        "time_count": times,
        "batch_count": len(views) * len(options["weathers"]) * times,
    }


def coverage_production(plan, samples):
    by_id = {s["sample_id"]: s for s in samples}
    accepted, excluded = [], {}
    positions = set()
    for item in plan["items"]:
        sample = by_id.get(item["sample_id"])
        reason = coverage_rejection(item, sample)
        if reason:
            excluded[item["sample_id"]] = reason
        else:
            accepted.append(coverage_key(item))
            positions.add(candidate_position(sample))
    source_count = len({key[0] for key in accepted})
    bands = {key[3] for key in accepted}
    times = plan["guided_preview"]["production_times"]
    framing_ok = not plan.get("coverage", {}).get("vary_framing") or {"left", "right"} <= positions
    return {
        "accepted": accepted,
        "excluded": excluded,
        "source_count": source_count,
        "bands": sorted(bands),
        "viewpoints": list(dict.fromkeys(key[1] for key in accepted)),
        "time_count": times,
        "batch_count": len(accepted) * times
        if source_count >= 2 and bands == set(AERIAL_COVERAGE) and framing_ok
        else 0,
    }


def coverage_rejection(item, sample):
    if not sample or not sample["boxes"]:
        return "未找到可见火焰候选"
    if candidate_touches_edge(sample["boxes"], sample["width"], sample["height"]):
        return "有候选框接触画面边缘"
    width = candidate_width_at_640(sample)
    _, low, high = AERIAL_COVERAGE[item["coverage_band"]]
    if not low <= width < high:
        return f"火焰框约 {width:.1f} px，超出该档取景范围"


def candidate_position(sample):
    x1, _, x2, _ = max(sample["boxes"], key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    center = (x1 + x2) / (2 * sample["width"])
    return "left" if center < 0.35 else "right" if center > 0.65 else "center"


def coverage_report(plan, samples):
    by_id = {s["sample_id"]: s for s in samples}
    sources = {s["id"]: s for s in plan["sources"]}
    facets = []
    for source_id in dict.fromkeys(item["source_id"] for item in plan["items"]):
        source = sources[source_id]
        config = source["config"]
        scene = config.get("editor_scene") or {}
        local = [i for i in plan["items"] if i["source_id"] == source_id]
        present = [i for i in local if i["sample_id"] in by_id]
        accepted = [i for i in present if not coverage_rejection(i, by_id[i["sample_id"]])]
        positions = [candidate_position(by_id[i["sample_id"]]) for i in accepted]
        facets.append(
            {
                "source_id": source_id,
                "scene": scene.get("scenario", "未知场景"),
                "revision": source["scene_revision"],
                "wind_m_s": config.get("wind_m_s"),
                "wind_axis": config.get("wind_axis", "x"),
                "cell_size_m": config.get("cell_size_m"),
                "fire_sources": 1
                + sum(bool(p.get("ignition")) for p in scene.get("placements", [])),
                "has_geometry": bool(scene.get("structures") or scene.get("placements")),
                "requested": len(local),
                "rendered": len(present),
                "size_pass": len(accepted),
                "band_counts": {
                    band: sum(i["coverage_band"] == band for i in accepted)
                    for band in AERIAL_COVERAGE
                },
                "positions": {
                    position: positions.count(position) for position in ("left", "center", "right")
                },
                "multi_fire_candidates": sum(
                    len(by_id[i["sample_id"]]["boxes"]) > 1 for i in accepted
                ),
            }
        )
    return {**plan["coverage"], "cases": facets}


@router.post("/jobs/{id}/enhance")
def enhance_completed_render(
    project: str, id: str, data: dict, user=Depends(current_user), db=Depends(db_session)
):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    job, root, _, _ = result_for(project, id, user, db)
    original = job.payload["plan"]
    if job.status != "succeeded" or job.payload["enhance"] or preview_only(original):
        raise ValueError("请选择已完成的基础合成作业")
    if data.get("mode") not in ("background", "flame"):
        raise ValueError("请选择一种增强方式")
    options = {
        **original["options"],
        "modes": [data["mode"]],
        "variants": data.get("variants", 1),
        "controlnet": data.get("controlnet", False),
    }
    if original.get("coverage"):
        p = {**original, "options": options, "counts": dict(original["counts"])}
        if (
            type(options["variants"]) is not int
            or not 1 <= options["variants"] <= 3
            or type(options["controlnet"]) is not bool
        ):
            raise ValueError("增强配置不合法")
        augmented = len(p["items"]) * options["variants"]
        if augmented > 128:
            raise ValueError("每批最多 128 张增强图")
        p["counts"].update(
            requested_augmented=augmented, requested_total=len(p["items"]) + augmented
        )
    else:
        p = build_plan(original["sources"], options)
    if p["items"] != original["items"]:
        raise ValueError("增强配置与基础渲染的帧不同")
    manifest = root / "render/manifest.json"
    if read_json(manifest).get("plan_hash") != fingerprint(original):
        raise ValueError("基础渲染清单与作业不一致")
    base = {
        "job_id": job.id,
        "manifest_sha256": sha256(manifest),
        "plan_hash": fingerprint(original),
    }
    name = "背景增强" if data["mode"] == "background" else "火焰重绘实验"
    return enqueue_plan(
        web, db, project, user, p, name, data.get("idempotency_key", ""), base_render=base
    )


def result_for(project, id, user, db):
    web = application()
    job = web.scoped(db, Job, id, user)
    if job.project_id != project or job.kind != "synthesis":
        raise HTTPException(404, "合成作业不存在")
    root = web.ROOT / f"artifacts/platform/jobs/{id}"
    folder = root / "render"
    if (root / "enhanced/manifest.json").is_file() and read_json(
        root / "enhanced/manifest.json"
    ).get("status") == "success_candidates_only":
        folder = root / "enhanced"
    manifest = (
        read_json(folder / "manifest.json")
        if (folder / "manifest.json").is_file()
        else {"samples": []}
    )
    return job, root, folder, manifest


def scenario_names(plan):
    """Source id -> scenario label; historical plans may lack a source entry."""
    return {
        source.get("id"): (source.get("config", {}).get("editor_scene") or {}).get(
            "scenario", "未知场景"
        )
        for source in plan.get("sources", [])
    }


@router.post("/framing-trial")
def framing_trial(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    from .references import load_snapshot, owned

    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    reference = owned(db, project, data.get("reference_id", ""), user)
    if reference.purpose != "calibration":
        raise ValueError("焦距推荐需要调参参照")
    _, snapshot = load_snapshot(reference)
    target, images, groups = target_fraction(snapshot["samples"])
    job, root, _, _ = result_for(project, str(data.get("baseline_job_id", "")), user, db)
    original = job.payload["plan"]
    if job.status != "succeeded" or preview_only(original):
        raise ValueError("请选择已完成的基础合成结果")
    render = root / "render"
    manifest = read_json(render / "manifest.json")
    if manifest.get("plan_hash") != job.payload["plan_hash"]:
        raise ValueError("合成清单与作业不一致")
    id = data.get("sample_id")
    sample = next((s for s in manifest["samples"] if s["sample_id"] == id), None)
    item = next((s for s in original["items"] if s["sample_id"] == id), None)
    from fire_modeling.volume import FDS_RENDER_ROUTES

    if not sample or not item or sample.get("source") not in FDS_RENDER_ROUTES:
        raise ValueError("请选择基础渲染帧")
    if sha256(resolve_artifact(render, sample["image"])) != sample["sha256"]:
        raise ValueError("合成图像已改变")
    current = visible_fraction(sample)
    if current is None:
        raise ValueError("请选择有完整火焰候选框的基础渲染帧")
    profile = sample["render_profile"]
    estimate, scales = focal_candidates(target, current, profile.get("focal_scale", 1))
    frame_sha = item["field"]["sha256"]
    options = {
        "profile": profile,
        "weathers": [item["weather"]],
        "viewpoints": [item["viewpoint"]],
        "time_count": 1,
        "modes": [],
    }
    p = plan_for(
        project,
        {"source_ids": [item["source_id"]], "options": options},
        user,
        db,
        frame_sha256=frame_sha,
    )
    items = []
    for scale in scales:
        candidate = build_plan(
            p["sources"],
            {**options, "profile": {**profile, "focal_scale": scale}},
            frame_sha256=frame_sha,
        )
        items.append({**candidate["items"][0], "render_profile": candidate["options"]["profile"]})
    p["items"] = items
    p["counts"].update(raw=len(items), requested_total=len(items))
    p["time_selection"] = "使用与基线相同的 FDS 帧"
    p["framing_trial"] = {
        "reference_id": reference.id,
        "reference_name": reference.name,
        "reference_sha256": reference.snapshot["sha256"],
        "reference_images": images,
        "reference_groups": groups,
        "target": target,
        "baseline_fraction": current,
        "estimate": estimate,
        "baseline_scale": profile.get("focal_scale", 1),
        "scales": scales,
    }
    return enqueue_plan(web, db, project, user, p, "焦距推荐 · 同帧试渲染", uid())


@router.get("/jobs/{id}/result")
def result(project: str, id: str, user=Depends(current_user), db=Depends(db_session)):
    job, root, folder, m = result_for(project, id, user, db)
    url = f"/api/projects/{project}/synthesis/jobs/{id}/files/"
    plan = job.payload["plan"]
    scenes = scenario_names(plan)
    coverage_items = (
        {item["sample_id"]: item for item in plan["items"]} if plan.get("coverage") else {}
    )
    raw = {s["sample_id"]: s for s in m["samples"] if s.get("parent_id") is None}
    quality = (
        read_json(folder / "quality.json")
        if (folder / "quality.json").is_file()
        else {"samples": []}
    )
    q = {s["sample_id"]: s for s in quality["samples"]}
    rejected = m.get("rejected_enhancements", [])
    failed = root / "enhanced/manifest.json"
    if failed.is_file() and job.status == "failed":
        rejected = read_json(failed).get("rejected_enhancements", [])
    framing = job.payload["plan"].get("framing_trial")
    if framing and job.status == "succeeded":
        ranked, best = rank_trials(m["samples"], framing["target"], framing["baseline_fraction"])
        framing = {**framing, "ranked": ranked, "best": best}
    guide = job.payload["plan"].get("guided_preview")
    production = (
        guided_production(job.payload["plan"], m["samples"])
        if guide and job.status == "succeeded"
        else None
    )
    return {
        "id": id,
        "status": job.status,
        "stage": job.stage,
        "error": job.result.get("error"),
        "run_id": job.result.get("run_id"),
        "framing_trial": framing,
        "guided_preview": guide,
        "guided_production": production,
        "scene_coverage": scene_coverage(plan, raw.values(), q)
        if job.status == "succeeded" and not framing
        else [],
        **({"coverage": coverage_report(plan, m["samples"])} if plan.get("coverage") else {}),
        "counts": job.result.get("synthesis_counts"),
        "requested": job.payload["plan"]["counts"],
        "samples": [
            {
                "id": s["sample_id"],
                "image": url + s["image"],
                "mask": url + s["mask"],
                "depth": url + s["depth"],
                "parent_image": url + raw[s["parent_id"]]["image"]
                if s.get("parent_id") in raw
                else None,
                "source": s["source"],
                "mode": s.get("enhancement", {}).get("mode"),
                "weather": s["weather"],
                "scene": scenes.get(s.get("source_simulation_id"), "未知场景"),
                **(
                    {
                        "source_id": s.get("source_simulation_id"),
                        "coverage_band": coverage_items[s["sample_id"]]["coverage_band"],
                        "coverage_note": coverage_rejection(coverage_items[s["sample_id"]], s),
                        "candidate_width_at_640": candidate_width_at_640(s),
                    }
                    if s["sample_id"] in coverage_items
                    else {}
                ),
                "viewpoint": s["scene_editor"]["viewpoint"],
                "time_s": s["physical_volume"]["time_s"],
                "candidate_box_fraction": largest_box_fraction(s["boxes"], s["width"], s["height"]),
                **(
                    {
                        "image_size": [s["width"], s["height"]],
                        "candidate_boxes": [
                            [x1 / s["width"], y1 / s["height"], x2 / s["width"], y2 / s["height"]]
                            for x1, y1, x2, y2 in s["boxes"]
                        ],
                    }
                    if job.payload["plan"].get("guided_preview")
                    else {}
                ),
                "effective_focal_mm": s["scene_editor"].get("effective_focal_mm"),
                "quality": q.get(s["sample_id"]),
                "physical_ground_truth": s.get("physical_ground_truth", True),
            }
            for s in m["samples"]
        ],
        "comparisons": [
            {**c, "baseline": url + c["baseline"], "current": url + c["current"]}
            for c in m.get("comparisons", [])
        ],
        "rejected": rejected,
    }


@router.get("/jobs/{id}/files/{relative:path}")
def file(project: str, id: str, relative: str, user=Depends(current_user), db=Depends(db_session)):
    _, _, folder, m = result_for(project, id, user, db)
    allowed = {s[k] for s in m["samples"] for k in ("image", "mask", "depth", "depth_m")}
    allowed.update(c["baseline"] for c in m.get("comparisons", []))
    if relative not in allowed:
        raise HTTPException(404, "合成文件不存在")
    p = resolve_artifact(folder, relative)
    if not p.is_file():
        raise HTTPException(404, "产物尚未生成")
    return FileResponse(
        p, media_type="image/png" if p.suffix == ".png" else "application/octet-stream"
    )
