"""Project-scoped batch calibration and transactional follow-up jobs."""

import os

from fastapi import Depends
from sqlalchemy import select

from fire_modeling.batch_calibration import (
    MIN_POSITIVES,
    decide,
    features,
    sample_for_inference,
    trial_plan,
)
from fire_modeling.io import read_json
from fire_modeling.synthesis_contracts import active_frames, build_plan, fingerprint
from .db import Job, RealReference, Run
from .dependencies import application, current_user, db_session
from .detection import checkpoint, request_payload, score_reviewed
from .references import load_snapshot, owned
from .services import audit, job_view, sample_views, uid
from .synthesis import plan_for, router, verify_guided_source


def holdouts(db, project, samples):
    groups = {row.get("group_id") for row in samples}
    hashes = {row["sha256"] for row in samples}
    refs = db.scalars(
        select(RealReference).where(
            RealReference.project_id == project, RealReference.purpose == "holdout"
        )
    )
    if any(
        groups.intersection(r.snapshot["groups"]) or hashes.intersection(r.snapshot["image_sha256"])
        for r in refs
    ):
        raise ValueError("批次含独立验收参照里的事件或图像，请选择另外的调参数据")


def evidence(samples, origin, lineage, trusted):
    summary = features(samples)
    return {
        "origin": origin,
        "lineage": lineage,
        "trusted": trusted,
        "features": summary,
        "features_sha256": fingerprint(
            [{k: row[k] for k in ("sample_id", "sha256", "boxes")} for row in samples]
        ),
    }


def synthesis_payload(plan, name, key):
    source = plan["sources"][0]
    return {
        "name": name,
        "plan": plan,
        "plan_hash": fingerprint(plan),
        "config": source["config"],
        "scene_id": source["scene_id"],
        "scene_ids": [source["scene_id"]],
        "scene_revision": source["scene_revision"],
        "route": "physics",
        "enhance": False,
        "pipeline_schema": "synthesis-v1",
        "idempotency_key": key,
    }


@router.post("/batch-calibration")
def submit(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    key = data.get("idempotency_key")
    if not isinstance(key, str) or not 8 <= len(key) <= 80:
        raise ValueError("缺少有效的提交标识")
    key = "auto-cal-" + key
    existing = db.scalar(select(Job).where(Job.project_id == project, Job.idempotency_key == key))
    if existing:
        return job_view(existing)
    if bool(data.get("reference_id")) == bool(data.get("run_id")):
        raise ValueError("请选择一个真实批次或调参参照")
    count = data.get("production_count", 9)
    if type(count) is not int or not 3 <= count <= 12:
        raise ValueError("批量时刻数应为 3 至 12")
    source = plan_for(
        project, {"source_ids": [data.get("source_id")], "options": {"time_count": 1}}, user, db
    )["sources"][0]
    verify_guided_source(web, source)
    count = min(count, len(active_frames(source)))
    if data.get("reference_id"):
        reference = owned(db, project, data["reference_id"], user)
        if reference.purpose != "calibration":
            raise ValueError("请选择调参参照")
        _, snapshot = load_snapshot(reference)
        frozen = evidence(
            snapshot["samples"],
            "reviewed_reference",
            {"id": reference.id, "sha256": reference.snapshot["sha256"]},
            True,
        )
    else:
        run = web.scoped(db, Run, str(data.get("run_id", "")), user)
        if run.project_id != project or run.route != "real":
            raise ValueError("请选择同项目的真实批次")
        samples = [s for s in sample_views(run) if s["review_status"] != "rejected"]
        if not samples:
            raise ValueError("真实批次中没有可用于调参的图像")
        holdouts(db, project, samples)
        reviewed = [s for s in samples if s["review_status"] == "approved"]
        complete = bool(samples) and len(reviewed) == len(samples)
        frozen = evidence(reviewed, "reviewed_batch", {"id": run.id}, complete)
        if not complete:
            model = latest_detector(web, db, project)
            if model:
                payload = request_payload(web.ROOT, run, model, "baseline")
                pending = [row for row in samples if row["review_status"] != "approved"]
                audited = sample_for_inference(reviewed, 24)
                payload["sample_ids"] = audited + sample_for_inference(pending, 48 - len(audited))
                payload.update(
                    name="自动调参 · 提取真实火焰特征",
                    idempotency_key=key,
                    scene_id=source["scene_id"],
                    batch_calibration_next={"source": source, "production_count": count},
                )
                return web.enqueue(db, project, user, payload, "detector-inference")
            if frozen["features"]["positives"] < MIN_POSITIVES:
                raise ValueError(
                    "未找到可用的项目火焰检测模型。请选择已审核的调参参照，或先在效果评价中训练检测模型"
                )
    plan = trial_plan(source, frozen, count)
    return web.enqueue(
        db, project, user, synthesis_payload(plan, "自动调参 · 对照试渲染", key), "synthesis"
    )


def latest_detector(web, db, project):
    if os.getenv("AI07_GPU_ENABLED") == "0":
        return None
    jobs = db.scalars(
        select(Job)
        .where(Job.project_id == project, Job.kind == "detector-pair", Job.status == "succeeded")
        .order_by(Job.created.desc())
    )
    for model in jobs:
        try:
            checkpoint(web.ROOT, model, "baseline")
        except ValueError:
            continue
        return model
    return None


def followup(db, job, plan, name, phase, actor="worker"):
    key = f"auto-cal-{phase}-{job.id}"
    child = db.scalar(
        select(Job).where(Job.project_id == job.project_id, Job.idempotency_key == key)
    )
    if child:
        return child
    child = Job(
        id=uid(),
        project_id=job.project_id,
        idempotency_key=key,
        kind="synthesis",
        payload=synthesis_payload(plan, name, key),
    )
    db.add(child)
    audit(db, job.project_id, actor, "提交自动调参后续任务", job=child.id, parent=job.id)
    return child


def finish_detection(db, job, report):
    continuation = job.payload.get("batch_calibration_next")
    if not continuation:
        return
    run = db.get(Run, job.payload["run_id"])
    samples = [s for s in sample_views(run) if s["review_status"] != "rejected"]
    holdouts(db, job.project_id, samples)
    predictions = {row["sample_id"]: row["detections"] for row in report["samples"]}
    floor = 0.50
    metrics, _ = score_reviewed(report["samples"], samples, floor)
    small = list(metrics["small_fire"].values()) if metrics else []
    small_total = sum(bucket["total"] for bucket in small)
    trusted = bool(
        metrics
        and metrics["images"] >= 12
        and (metrics["precision"] or 0) >= 0.85
        and (metrics["recall"] or 0) >= 0.85
        and small_total >= 6
        and sum(bucket["matched"] for bucket in small) / small_total >= 0.8
        and metrics["negative_image_false_positive_rate"] is not None
        and metrics["negative_image_false_positive_rate"] <= 0.15
    )
    rows = [
        {
            **row,
            "boxes": [
                box["xyxy"] for box in predictions[row["sample_id"]] if box["score"] >= floor
            ],
        }
        if row["review_status"] != "approved"
        else row
        for row in samples
        if row["sample_id"] in predictions
    ]
    frozen = evidence(
        rows,
        "detector_estimate",
        {
            "id": run.id,
            "detection_job_id": job.id,
            "model_sha256": report["model_sha256"],
            "confidence_floor": floor,
            "reviewed_metrics": metrics,
        },
        trusted,
    )
    plan = trial_plan(continuation["source"], frozen, continuation["production_count"])
    child = followup(db, job, plan, "自动调参 · 对照试渲染", "trial")
    job.result = {**job.result, "calibration_job_id": child.id}


def production_plan(trial, selection, id):
    source = trial["sources"][0]
    count = trial["batch_calibration"]["production_count"]
    plan = build_plan(
        [source], {**trial["options"], "time_count": count, "profile": selection["profile"]}
    )
    plan["calibrated_from"] = {
        "trial_id": id,
        "candidate": selection["key"],
        "plan_hash": fingerprint(trial),
    }
    return plan


def finish_trial(db, job, root):
    plan = job.payload["plan"]
    if not plan.get("batch_calibration"):
        return
    decision = decide(plan, read_json(root / "render/manifest.json")["samples"])
    if decision["state"] == "accepted" and not job.cancel_requested:
        batch = production_plan(plan, decision["selected"], job.id)
        child = followup(db, job, batch, "自动调参 · 批量合成", "batch")
        decision["production_job_id"] = child.id
    job.result = {**job.result, "batch_calibration": decision}


@router.post("/batch-calibration/{id}/confirm")
def confirm(project: str, id: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    job = web.scoped(db, Job, id, user)
    decision = job.result.get("batch_calibration", {})
    if (
        job.project_id != project
        or job.status != "succeeded"
        or decision.get("state") != "needs_review"
    ):
        raise ValueError("请选择待复核的自动调参作业")
    selection = next(
        (
            r
            for r in decision["trials"]
            if r["key"] == data.get("candidate")
            and r["features"]["positives"] == r["features"]["images"]
        ),
        None,
    )
    if not selection:
        raise ValueError("请选择所有试渲染帧均有火焰候选的方案")
    plan = production_plan(job.payload["plan"], selection, id)
    # Standard enqueue supplies an idempotent submission under concurrent confirmations.
    return web.enqueue(
        db,
        project,
        user,
        synthesis_payload(plan, "复核后批量合成", "auto-cal-batch-" + id),
        "synthesis",
    )
