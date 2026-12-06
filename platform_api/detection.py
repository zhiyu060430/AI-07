"""Project-scoped batch inference with checkpoints from completed training jobs."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from fire_modeling.batch_detection import REPORT
from fire_modeling.dataset import ready_manifest
from fire_modeling.annotations import box_iou
from fire_modeling.io import read_json, resolve_artifact, sha256
from .db import Job, Run
from .dependencies import application, current_user, db_session
from .services import root_for, sample_views, uid

router = APIRouter(prefix="/api/projects/{project}/detection")
GROUPS = {"baseline": "仅真实", "augmented": "真实＋合成"}


def checkpoint(root, job, group):
    if (
        job.kind != "detector-pair"
        or job.status != "succeeded"
        or group not in GROUPS
        or group not in job.result.get("groups", {})
    ):
        raise ValueError("请选择已完成检测训练的模型")
    relative = f"artifacts/platform/jobs/{job.id}/results/{group}/weights/best.pt"
    path = resolve_artifact(root, relative)
    if not path.is_file():
        raise ValueError("该训练任务的模型文件不可用")
    return relative, path


@router.get("/models")
def models(project: str, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project)
    jobs = db.scalars(
        select(Job)
        .where(Job.project_id == project, Job.kind == "detector-pair", Job.status == "succeeded")
        .order_by(Job.created.desc())
    )
    rows = []
    for job in jobs:
        for group, label in GROUPS.items():
            try:
                checkpoint(web.ROOT, job, group)
            except ValueError:
                continue
            rows.append(
                {
                    "job_id": job.id,
                    "group": group,
                    "label": label,
                    "created": job.created,
                    "name": job.payload.get("name", "检测训练"),
                }
            )
    return rows


@router.post("/jobs")
def submit(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    batch = web.scoped(db, Run, str(data.get("run_id", "")), user)
    model_job = web.scoped(db, Job, str(data.get("model_job_id", "")), user)
    if batch.project_id != project or model_job.project_id != project or batch.route != "real":
        raise ValueError("选择同一项目的真实批次和训练模型")
    group = data.get("model_group")
    if not isinstance(group, str):
        raise ValueError("请选择模型组")
    threshold = data.get("threshold", 0.25)
    if type(threshold) not in (int, float) or not 0.01 <= threshold <= 0.99:
        raise ValueError("置信度阈值须在 0.01 至 0.99 之间")
    return web.enqueue(
        db,
        project,
        user,
        request_payload(web.ROOT, batch, model_job, group, threshold),
        "detector-inference",
    )


def request_payload(engine_root, batch, model_job, group, threshold=0.25):
    weights_relative, weights = checkpoint(engine_root, model_job, group)
    root = root_for(batch)
    samples = ready_manifest(root)["samples"]
    if not 1 <= len(samples) <= 3000 or any(item.get("source") != "real" for item in samples):
        raise ValueError("请选择 1 至 3000 张图片的真实批次")
    imgsz = model_job.payload.get("parameters", {}).get("imgsz", 384)
    if type(imgsz) is not int or not 64 <= imgsz <= 1280:
        raise ValueError("模型输入尺寸不合法")
    return {
        "name": f"{batch.name} · {GROUPS[group]} · 自动框火",
        "run_id": batch.id,
        "batch_path": root.relative_to(engine_root).as_posix(),
        "manifest_sha256": sha256(root / "manifest.json"),
        "model_job_id": model_job.id,
        "model_group": group,
        "weights_path": weights_relative,
        "model_sha256": sha256(weights),
        "threshold": threshold,
        "imgsz": imgsz,
        "idempotency_key": uid(),
    }


def score_reviewed(rows, samples, threshold):
    approved = {
        item["sample_id"]: item
        for item in samples
        if item["review_status"] == "approved" and item["review"]["image_sha256"] == item["sha256"]
    }
    outcomes = {}
    small = {"under_1pct": {"matched": 0, "total": 0}, "from_1_to_5pct": {"matched": 0, "total": 0}}
    for row in rows:
        id = row["sample_id"]
        if id not in approved:
            continue
        truth = approved[id]["boxes"]
        unmatched_truth = set(range(len(truth)))
        wrong = []
        order = sorted(
            enumerate(row["detections"]), key=lambda item: item[1]["score"], reverse=True
        )
        for index, box in order:
            if box["score"] < threshold - 1e-6:
                continue
            overlap, best = max(
                ((box_iou(box["xyxy"], truth[i]), i) for i in unmatched_truth), default=(0, -1)
            )
            if overlap >= 0.5:
                unmatched_truth.remove(best)
            else:
                wrong.append(index)
        outcomes[id] = {
            "true_count": len(truth) - len(unmatched_truth),
            "missed": sorted(unmatched_truth),
            "wrong": wrong,
            "no_fire": not truth,
        }
        image = approved[id]
        for index, (x0, y0, x1, y1) in enumerate(truth):
            fraction = (x1 - x0) * (y1 - y0) / (image["width"] * image["height"])
            if fraction < 0.05:
                bucket = small["under_1pct" if fraction < 0.01 else "from_1_to_5pct"]
                bucket["total"] += 1
                bucket["matched"] += index not in unmatched_truth
    if not outcomes:
        return None, {}
    tp = sum(s["true_count"] for s in outcomes.values())
    fp = sum(len(s["wrong"]) for s in outcomes.values())
    fn = sum(len(s["missed"]) for s in outcomes.values())
    negatives = [row for row in outcomes.values() if row["no_fire"]]
    return {
        "images": len(outcomes),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "small_fire": small,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "negative_image_false_positive_rate": sum(bool(s["wrong"]) for s in negatives)
        / len(negatives)
        if negatives
        else None,
    }, outcomes


@router.get("/jobs/{id}")
def result(project: str, id: str, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    job = web.scoped(db, Job, id, user)
    if job.project_id != project or job.kind != "detector-inference":
        raise HTTPException(404, "检测作业不存在")
    if job.status != "succeeded":
        raise HTTPException(409, "检测作业尚未成功完成")
    box_report = resolve_artifact(web.ROOT / "artifacts/platform/jobs", f"{id}/{REPORT}")
    if not box_report.is_file() or sha256(box_report) != job.result.get("report_sha256"):
        raise HTTPException(409, "检测报告缺失或已改变")
    batch = web.scoped(db, Run, job.payload["run_id"], user)
    if sha256(root_for(batch) / "manifest.json") != job.payload["manifest_sha256"]:
        raise HTTPException(409, "真实批次清单已改变")
    report = read_json(box_report)
    report["reviewed_metrics"], report["reviewed_outcomes"] = score_reviewed(
        report["samples"], sample_views(batch), report["threshold"]
    )
    return report
