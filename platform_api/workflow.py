"""Batch workflow and evaluation application API; engines execute in workers."""

import hashlib
import json
import os
from collections import Counter
from fastapi import APIRouter, Depends
from sqlalchemy import select
from .dependencies import application, current_user, db_session
from .db import Run, Scene, Version, Job, Link
from .services import sample_views, root_for, uid
from fire_modeling.evaluation_data import (
    PAIR_SAMPLING,
    dataset_coverage,
    fid_version_samples,
    freeze_reviewed,
    freeze_fid_version,
    detector_inputs,
    select_real_budget,
    select_synthetic_inputs,
    synthetic_exposure_plan,
)
from fire_modeling.io import read_json, write_json, sha256
from .payloads import require

router = APIRouter(prefix="/api/projects/{project}")


def submission_key(kind, material):
    """Stable key so the same expensive evaluation is queued only once."""
    blob = json.dumps(material, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return kind + ":" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:40]


@router.get("/workflow")
def workflow(project: str, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project)
    scenes = list(db.scalars(select(Scene).where(Scene.project_id == project)))
    result = []
    weather = Counter()
    views = Counter()
    groups = set()
    for run in db.scalars(
        select(Run).where(Run.project_id == project).order_by(Run.created.desc())
    ):
        samples = sample_views(run)
        counts = Counter(s["review_status"] for s in samples)
        for s in samples:
            if run.route != "real":
                weather[s.get("weather", "unknown")] += 1
                views[(s.get("scene_editor") or {}).get("viewpoint", "unknown")] += 1
                groups.add(s["group_id"])
        result.append(
            {
                "id": run.id,
                "name": run.name,
                "route": run.route,
                "total": len(samples),
                "auto_pass": sum(
                    bool(s.get("quality", {}) and s["quality"].get("auto_screen_pass"))
                    for s in samples
                ),
                "pending": counts["pending"],
                "approved": counts["approved"],
                "rejected": counts["rejected"],
                "enhanced": sum(s["source"] == "diffusion" for s in samples),
                "label_studio_connected": bool(db.get(Link, run.id)),
            }
        )
    return {
        "coverage": {
            "saved_scenes": len(scenes),
            "scenario_types": dict(
                Counter(
                    (s.config.get("editor_scene") or {}).get(
                        "scenario", s.config.get("scene_type", "unknown")
                    )
                    for s in scenes
                )
            ),
            "source_groups": len(groups),
            "weather_samples": dict(weather),
            "viewpoint_samples": dict(views),
            "note": "场景名称数量不代表独立物理工况或真实数据覆盖；unknown表示历史样本缺少条件记录。",
        },
        "runs": result,
    }


def version_root(db, project, id, user):
    web = application()
    v = web.scoped(db, Version, str(id), user)
    if v.project_id != project or v.status != "published":
        raise ValueError("请选择当前项目已发布的数据版本")
    return web.STATE / "dvc-repository/datasets" / v.id


def completed_synthesis_jobs(db, project):
    return {
        job.id: job
        for job in db.scalars(
            select(Job).where(
                Job.project_id == project,
                Job.status == "succeeded",
                Job.kind.in_(("generate", "editor", "video", "synthesis")),
            )
        )
    }


def synthesis_mode(job, jobs):
    if not job:
        return "other"
    payload = job.payload
    base = jobs.get((payload.get("base_render") or {}).get("job_id"))
    if base:
        payload = base.payload
    plan = payload.get("plan") or {}
    if plan.get("batch_calibration") or plan.get("framing_trial") or plan.get("guided_preview"):
        return "trial"
    if plan.get("calibrated_from") or (payload.get("tuning") or {}).get("applied_fields"):
        return "tuned"
    sources = [jobs.get(source.get("id")) for source in plan.get("sources", [])]
    if sources and all(
        source and (source.payload.get("tuning") or {}).get("applied_fields") for source in sources
    ):
        return "tuned"
    return "other"


def published_real_holdouts(db, project):
    """Protect versioned detector validation and test images in FID development runs."""
    web = application()
    hashes, groups = set(), set()
    versions = db.scalars(
        select(Version)
        .join(Run, Run.id == Version.run_id)
        .where(Version.project_id == project, Version.status == "published", Run.route == "real")
    )
    for version in versions:
        path = web.STATE / "dvc-repository/datasets" / version.id / "version.json"
        if not path.is_file() or sha256(path) != version.result.get("manifest_sha256"):
            continue
        for row in read_json(path)["samples"]:
            if row["source"] == "real" and row["split"] in {"val", "test"}:
                hashes.add(row["sha256"])
                if row.get("group_id"):
                    groups.add(row["group_id"])
    return hashes, groups


@router.get("/evaluations/capabilities")
def capabilities(project: str, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project)
    jobs = completed_synthesis_jobs(db, project)
    modes = {
        job.result["run_id"]: synthesis_mode(job, jobs)
        for job in jobs.values()
        if job.result.get("run_id")
    }
    fid_versions = []
    for v in db.scalars(
        select(Version)
        .join(Run, Run.id == Version.run_id)
        .where(Version.project_id == project, Version.status == "published", Run.route == "physics")
        .order_by(Version.created.desc())
    ):
        if v.result.get("superseded_by") or v.result.get("split_policy") != "training_only":
            continue
        path = web.STATE / "dvc-repository/datasets" / v.id / "version.json"
        try:
            if sha256(path) != v.result.get("manifest_sha256"):
                continue
            rows = fid_version_samples(read_json(path))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        images = [
            {
                "source": s["source"],
                "sha256": s["sha256"],
                "review_status": "approved",
                "boxes": s["boxes"],
            }
            for s in rows
            if s["boxes"]
        ]
        if len(images) >= 2:
            fid_versions.append({"id": v.id, "name": v.name, "images": images})
    held_hashes, held_groups = published_real_holdouts(db, project)
    return {
        "weights": [p.name for p in (web.ROOT / "models").glob("*.pt") if p.name == "yolo11n.pt"],
        "real_data_required": True,
        "synthetic_modes": modes,
        "fid_versions": fid_versions,
        "fid_development_exclusions": {
            "hashes": sorted(held_hashes),
            "groups": sorted(held_groups),
        },
    }


@router.post("/evaluations/distribution")
def distribution(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    frozen_version = None
    version_dir = None
    if data.get("synthetic_version"):
        if data.get("synthetic_run"):
            raise ValueError("请选择一个合成数据来源")
        frozen_version = web.scoped(db, Version, str(data["synthetic_version"]), user)
        version_dir = version_root(db, project, frozen_version.id, user)
        if (
            frozen_version.result.get("superseded_by")
            or frozen_version.result.get("split_policy") != "training_only"
        ):
            raise ValueError("请选择当前可用的已发布合成训练版本")
        if sha256(version_dir / "version.json") != frozen_version.result.get("manifest_sha256"):
            raise ValueError("合成版本清单校验失败")
    synthetic = web.scoped(
        db,
        Run,
        frozen_version.run_id if frozen_version else str(data.get("synthetic_run", "")),
        user,
    )
    if synthetic.project_id != project or synthetic.route != "physics":
        raise ValueError("需选择同项目物理/扩散合成批次；程序预览不可用于该评价")
    jobs = completed_synthesis_jobs(db, project)
    synthetic_job = (
        None
        if frozen_version
        else next((job for job in jobs.values() if job.result.get("run_id") == synthetic.id), None)
    )
    mode = synthesis_mode(synthetic_job, jobs)
    requested_mode = data.get("synthetic_mode", "all")
    if requested_mode not in ("all", "tuned", "other") or requested_mode not in ("all", mode):
        raise ValueError("所选批次没有与筛选条件一致的合成来源记录")
    metric = data.get("metric", "fid")
    dims = data.get("dims", 64)
    if (
        metric not in {"fid", "color-js"}
        or type(dims) is not int
        or dims not in {64, 192, 768, 2048}
    ):
        raise ValueError("评价指标或特征维度不合法")
    reference = None
    ref_root = None
    if data.get("reference_id"):
        from .references import owned, load_snapshot

        reference = owned(db, project, data["reference_id"], user)
        if data.get("intent", "calibration") != (
            "acceptance" if reference.purpose == "holdout" else "calibration"
        ):
            raise ValueError("独立验收参照不能用于调参，请选择对应评价用途")
        ref_root, _ = load_snapshot(reference)
        real_id = reference.run_id
    else:
        real = web.scoped(db, Run, str(data.get("real_run", "")), user)
        if real.project_id != project or real.route != "real":
            raise ValueError("请选择同项目真实参照")
        if data.get("intent", "calibration") != "calibration":
            raise ValueError("独立验收需选择已冻结的独立真实参照")
        real_id = real.id
    positive_only = data.get("positive_only", bool(reference))
    if type(positive_only) is not bool or (reference and not positive_only):
        raise ValueError("真实参照对比仅使用有火样本")
    views = data.get("views", ["whole", "flame"] if reference else ["whole"])
    if (
        not isinstance(views, list)
        or not views
        or any(not isinstance(v, str) for v in views)
        or len(views) != len(set(views))
        or any(v not in {"whole", "flame"} for v in views)
    ):
        raise ValueError("请选择整图或火焰区域评价")
    id = uid()
    relative = "artifacts/platform/evaluation-inputs/" + id
    base = web.ROOT / relative
    from .integrations import review_lock

    held_hashes, held_groups = (
        published_real_holdouts(db, project)
        if not reference or reference.purpose == "calibration"
        else (set(), set())
    )

    with review_lock:
        if ref_root is not None:
            import shutil

            a = read_json(ref_root / "snapshot.json")
            if any(
                s["sha256"] in held_hashes or s.get("group_id") in held_groups for s in a["samples"]
            ):
                raise ValueError("开发参照包含检测验证或测试样本，请重新冻结训练侧参照")
            shutil.copytree(ref_root, base / "real")
        else:
            real_ids = {
                s["sample_id"]
                for s in sample_views(real)
                if s["review_status"] == "approved"
                and (not positive_only or s["boxes"])
                and s["sha256"] not in held_hashes
                and s.get("group_id") not in held_groups
            }
            if len(real_ids) < 2:
                raise ValueError("剔除检测验证和测试留出后，开发对比需要至少两张已审核真实图")
            a = freeze_reviewed(
                root_for(real), base / "real", sample_ids=real_ids, fire_only=positive_only
            )
        choice = data.get("selection", "all")
        if version_dir is not None:
            b = freeze_fid_version(version_dir, base / "synthetic", choice, positive_only)
        else:
            b = freeze_reviewed(
                root_for(synthetic), base / "synthetic", choice, fire_only=positive_only
            )
    if {s["sha256"] for s in a["samples"]} & {s["sha256"] for s in b["samples"]}:
        raise ValueError("真实与合成参照存在重复图像")
    if min(len(a["samples"]), len(b["samples"])) < 2:
        raise ValueError("FID每组至少需要2张审核图片，单张参照暂不能作分布对比")
    if not reference:
        from .db import RealReference

        groups = {s.get("group_id") for s in a["samples"]}
        hashes = {s["sha256"] for s in a["samples"]}
        for held in db.scalars(
            select(RealReference).where(
                RealReference.project_id == project, RealReference.purpose == "holdout"
            )
        ):
            if groups & set(held.snapshot["groups"]) or hashes & set(held.snapshot["image_sha256"]):
                raise ValueError("批次包含独立验收参照，请明确选择该参照并使用验收用途")
    provenance = []
    if synthetic_job:
        job = synthetic_job
        sources = job.payload.get("plan", {}).get("sources") or [job.payload]
        for s in sources:
            origin = jobs.get(s.get("id"))
            provenance.append(
                {
                    "job_id": s.get("id", job.id),
                    "scene_id": s.get("scene_id"),
                    "scene_revision": s.get("scene_revision"),
                    "config": s.get("config"),
                    "real_reference": s.get("real_reference"),
                    "tuning": s.get("tuning") or (origin.payload.get("tuning") if origin else None),
                    "render_options": job.payload.get("plan", {}).get("options")
                    or job.payload.get("generation"),
                }
            )
    metadata = {
        "real_run": real_id,
        "synthetic_run": synthetic.id,
        "synthetic_run_name": synthetic.name,
        "real_snapshot_sha256": sha256(base / "real/snapshot.json"),
        "synthetic_snapshot_sha256": sha256(base / "synthetic/snapshot.json"),
        "selection": data.get("selection", "all"),
        "synthetic_mode": mode,
        "review_gate": True,
        "positive_only": positive_only,
        "counts": {"real": len(a["samples"]), "synthetic": len(b["samples"])},
    }
    if frozen_version:
        metadata["synthetic_version"] = {
            "id": frozen_version.id,
            "name": frozen_version.name,
            "sha256": frozen_version.result["manifest_sha256"],
            "image_sources": dict(Counter(s["source"] for s in b["samples"])),
            "source_run_ids": frozen_version.result.get("scene_selection", {}).get(
                "source_run_ids", [synthetic.id]
            ),
        }
    if not reference:
        metadata.update(real_run_name=real.name, intent="calibration")
    metadata["source_groups"] = {
        name: len({s["group_id"] for s in snapshot["samples"] if s.get("group_id")})
        for name, snapshot in (("real", a), ("synthetic", b))
    }
    if reference:
        metadata.update(
            real_reference={
                "id": reference.id,
                "name": reference.name,
                "purpose": reference.purpose,
                "sha256": reference.snapshot["sha256"],
            },
            intent=data.get("intent", "calibration"),
            synthetic_provenance=provenance,
            conditions=reference.snapshot["conditions"],
            lineage_status=(
                "reference_matched"
                if provenance
                and all(
                    (s.get("real_reference") or {}).get("id") == reference.id for s in provenance
                )
                else "reference_mismatch"
                if any(s.get("real_reference") for s in provenance)
                else "legacy_unlinked"
            ),
            temporal_similarity=False,
        )
    write_json(base / "comparison.json", metadata)
    planned = []
    for view in views:
        suffix = ""
        view_metadata = {**metadata, "view": view}
        if view == "flame":
            from .references import freeze_flame_crops

            ca = freeze_flame_crops(base / "real", base / "real-flame")
            cb = freeze_flame_crops(base / "synthetic", base / "synthetic-flame")
            suffix = "-flame"
            view_metadata.update(
                crop_policy=ca["policy"],
                crop_padding_fraction=ca["padding_fraction"],
                real_crop_sha256=sha256(base / "real-flame/snapshot.json"),
                synthetic_crop_sha256=sha256(base / "synthetic-flame/snapshot.json"),
                source_groups={
                    name: len({s["group_id"] for s in crop["samples"] if s["group_id"]})
                    for name, crop in (("real", ca), ("synthetic", cb))
                },
                counts={"real": len(ca["samples"]), "synthetic": len(cb["samples"])},
            )
        key = submission_key(
            "fid",
            {
                "real": real_id,
                "reference": reference.id if reference else None,
                "synthetic": frozen_version.id if frozen_version else synthetic.id,
                "real_snapshot": metadata["real_snapshot_sha256"],
                "synthetic_snapshot": metadata["synthetic_snapshot_sha256"],
                "selection": metadata["selection"],
                "synthetic_mode": mode,
                "positive_only": positive_only,
                "metric": metric,
                "dims": dims,
                "view": view,
            },
        )
        planned.append(
            {
                "name": "分布对比 · " + ("火焰区域" if view == "flame" else "整图"),
                "real_path": relative + "/real" + suffix + "/images",
                "synthetic_path": relative + "/synthetic" + suffix + "/images",
                "metric": metric,
                "dims": dims,
                "evaluation_snapshot": view_metadata,
                "idempotency_key": key,
            }
        )
    jobs = [web.enqueue(db, project, user, payload, "fid") for payload in planned]
    return {**jobs[0], "batch_jobs": [j["id"] for j in jobs]}


@router.post("/evaluations/detector-comparisons")
def detector_comparison(
    project: str, data: dict, user=Depends(current_user), db=Depends(db_session)
):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    require(data, "real_version", "synthetic_version")
    real = version_root(db, project, data["real_version"], user)
    synthetic = version_root(db, project, data["synthetic_version"], user)
    splits, syn, _ = detector_inputs(real, synthetic, all_reviewed=True)
    full_real_count = len(splits["train"])
    params = {
        "epochs": data.get("epochs", 5),
        "batch": data.get("batch", 4),
        "imgsz": data.get("imgsz", 384),
        "seed": data.get("seed", 42),
        "device": "cpu" if os.getenv("AI07_GPU_ENABLED") == "0" else "0",
    }
    for k, lo, hi in [
        ("epochs", 1, 50),
        ("batch", 1, 16),
        ("imgsz", 64, 640),
        ("seed", 0, 2147483647),
    ]:
        if type(params[k]) is not int or not lo <= params[k] <= hi:
            raise ValueError("训练参数越界：" + k)
    if params["imgsz"] % 32:
        raise ValueError("输入尺寸需为32的倍数")
    for field, choices, default in (
        ("real_fraction", (0.25, 1), 1),
        ("synthetic_fraction", (0.1, 0.3, None), None),
        ("evaluation_split", ("val", "test"), "test"),
        ("synthetic_selection", ("all", "raw", "background", "flame"), "all"),
    ):
        value = data.get(field, default)
        if isinstance(value, bool) or value not in choices:
            raise ValueError("检测对照选项不合法：" + field)
        if field in data:
            params[field] = value
    splits["train"] = select_real_budget(splits["train"], params.get("real_fraction", 1))
    syn = select_synthetic_inputs(syn, params.get("synthetic_selection", "all"))
    params.update(
        synthetic_pool="all_reviewed",
        scoring_policy="shared_dev_threshold",
        sampling_policy=PAIR_SAMPLING,
    )
    if params.get("synthetic_fraction") is None:
        params["budget_strategy"] = "retain_real_equal_updates"
    indices, groups = synthetic_exposure_plan(
        syn, full_real_count, params.get("synthetic_fraction"), params["seed"], PAIR_SAMPLING
    )
    counts = {**{k: len(v) for k, v in splits.items()}, "synthetic_train": len(syn)}
    if data.get("preview") is True:
        return {
            "counts": counts,
            "synthetic_groups": groups,
            "synthetic_image_sources": dict(Counter(row["source"] for row in syn)),
            "coverage": {
                "real_train": dataset_coverage(splits["train"]),
                "synthetic_train": dataset_coverage([syn[i] for i in indices]),
                "scoring": dataset_coverage(splits[params.get("evaluation_split", "test")]),
            },
        }
    weights = data.get("weights", "yolo11n.pt")
    if weights != "yolo11n.pt" or not (web.ROOT / "models" / weights).is_file():
        raise ValueError("请选择已安装的公开检测初始权重")
    real_sha = sha256(real / "version.json")
    synthetic_sha = sha256(synthetic / "version.json")
    weights_sha = sha256(web.ROOT / "models" / weights)
    key = submission_key(
        "detector-pair",
        {
            "real": str(data["real_version"]),
            "synthetic": str(data["synthetic_version"]),
            "real_sha256": real_sha,
            "synthetic_sha256": synthetic_sha,
            "weights_sha256": weights_sha,
            "parameters": params,
        },
    )
    return web.enqueue(
        db,
        project,
        user,
        {
            "name": "真实 / 真实＋合成 检测对照",
            "real_version": str(data["real_version"]),
            "synthetic_version": str(data["synthetic_version"]),
            "real_version_name": db.get(Version, str(data["real_version"])).name,
            "synthetic_version_name": db.get(Version, str(data["synthetic_version"])).name,
            "real_version_sha256": real_sha,
            "synthetic_version_sha256": synthetic_sha,
            "weights": weights,
            "weights_sha256": weights_sha,
            "parameters": params,
            "counts": counts,
            "synthetic_groups": groups,
            "idempotency_key": key,
        },
        "detector-pair",
    )
