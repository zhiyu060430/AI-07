"""Select reviewed scene samples across source batches for version publication."""

from collections import Counter, defaultdict

from sqlalchemy import select
from fire_modeling.dataset import version_assignments
from fire_modeling.scene_coverage import scene_kind

from .db import Job, Run
from .services import root_for, sample_views


SCENES = {"aerial", "indoor", "multiple", "outdoor", "negative"}


def split_preview(samples, route):
    if not samples:
        return {"split_error": "暂无审核通过的样本"}
    try:
        assignments = version_assignments(
            samples, training_only=route == "physics", require_all=route == "real"
        )
    except ValueError as exc:
        return {"split_error": str(exc)}
    counts = Counter(assignments.values())
    return {"splits": {split: counts[split] for split in ("train", "val", "test")}}


def sample_scene(sample, target=None):
    boxes = sample["boxes"]
    if sample["route"] == "real":
        scene = sample.get("real_scene")
        if scene not in SCENES:
            return None
        if scene == "negative":
            return scene if not boxes else None
        if scene == "multiple" and len(boxes) < 2:
            return None
        if scene == "aerial" and not any(
            (x2 - x1) * (y2 - y1) < 0.01 * sample["width"] * sample["height"]
            for x1, y1, x2, y2 in boxes
        ):
            return None
        return scene if boxes else None
    if sample.get("expected_fire") is False:
        return "negative" if not boxes else None
    if not boxes and sample["review_status"] == "approved":
        return None
    kind = scene_kind(
        sample["scene_type"],
        (sample.get("scene_editor") or {}).get("viewpoint"),
        target,
        sample.get("minimum_candidate_boxes", 1) > 1 or (sample.get("fire_source_count") or 0) > 1,
    )
    if sample["review_status"] != "approved" or kind not in ("multiple", "outdoor"):
        return kind
    if len(boxes) >= 2:
        return "multiple"
    return None if kind == "multiple" else "outdoor"


def scene_version_inputs(db, project, scene, route):
    if not isinstance(scene, str) or scene not in SCENES or route not in ("real", "physics"):
        raise ValueError("请选择场景类型和数据来源")
    jobs = db.scalars(select(Job).where(Job.project_id == project, Job.status == "succeeded"))
    targets = {
        job.result.get("run_id"): job.payload.get("plan", {}).get("guided_from", {}).get("target")
        for job in jobs
        if job.result.get("run_id")
    }
    runs = db.scalars(
        select(Run)
        .where(Run.project_id == project, Run.route == route)
        .order_by(Run.created.desc(), Run.id)
    )
    selections = defaultdict(set)
    source_runs = {}
    seen = {}
    duplicate_records = defaultdict(list)
    selected_samples = []
    eligible = 0
    for run in runs:
        for sample in sample_views(run):
            if (
                sample["review_status"] != "approved"
                or sample_scene(sample, targets.get(run.id)) != scene
            ):
                continue
            eligible += 1
            digest = sample["sha256"]
            boxes = sorted(sample["boxes"])
            duplicate_records[digest].append(
                {
                    "run_id": run.id,
                    "run_name": run.name,
                    "sample_id": sample["sample_id"],
                    "boxes": boxes,
                    "image": sample["url"],
                    "width": sample["width"],
                    "height": sample["height"],
                }
            )
            if digest in seen:
                continue
            seen[digest] = boxes
            selections[run.id].add(sample["sample_id"])
            source_runs[run.id] = run
            selected_samples.append(
                {"sample_id": run.id + "_" + sample["sample_id"], "group_id": sample["group_id"]}
            )
    conflicts = [
        {"sha256": digest, "samples": records}
        for digest, records in duplicate_records.items()
        if any(record["boxes"] != seen[digest] for record in records)
    ]
    split = (
        {"split_error": f"{len(conflicts)} 组重复图像的审核框不一致，请先复核"}
        if conflicts
        else split_preview(selected_samples, route)
    )
    return (
        source_runs,
        {root_for(run): (id, selections[id]) for id, run in source_runs.items()},
        {
            "scene": scene,
            "route": route,
            "source_run_ids": list(source_runs),
            "approved": eligible,
            "count": len(seen),
            "duplicates": eligible - len(seen),
            "conflicts": conflicts,
            **split,
        },
    )
