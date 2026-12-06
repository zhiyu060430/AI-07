"""Apply a trained project detector to imported images, with immutable result lineage."""

from pathlib import Path
import math

from .dataset import ready_manifest
from .io import read_json, resolve_artifact, sha256, write_json

REPORT = "detections.json"


def inputs(root, request):
    model = resolve_artifact(root, request["weights_path"])
    batch = resolve_artifact(root, request["batch_path"])
    if sha256(model) != request["model_sha256"]:
        raise ValueError("检测模型文件已改变")
    if sha256(batch / "manifest.json") != request["manifest_sha256"]:
        raise ValueError("真实批次清单已改变")
    samples = ready_manifest(batch)["samples"]
    if not 1 <= len(samples) <= 3000 or any(row.get("source") != "real" for row in samples):
        raise ValueError("请选择 1 至 3000 张图片的真实批次")
    if len({row["sample_id"] for row in samples}) != len(samples):
        raise ValueError("真实批次含重复样本标识")
    if "sample_ids" in request:
        selected = request["sample_ids"]
        by_id = {row["sample_id"]: row for row in samples}
        if not selected or len(set(selected)) != len(selected) or not set(selected) <= by_id.keys():
            raise ValueError("抽样记录与真实批次清单不一致")
        samples = [by_id[id] for id in selected]
    return model, batch, samples


def run(job_root, engine_root=Path("/app")):
    from ultralytics import YOLO

    request = read_json(job_root / "detection-request.json")
    model_path, batch, samples = inputs(engine_root, request)
    model = YOLO(str(model_path), task="detect")
    if model.names != {0: "fire"}:
        raise ValueError("请选择已训练的单类 fire 检测模型")
    threshold = request["threshold"]
    rows = []
    for offset in range(0, len(samples), 16):
        group = samples[offset : offset + 16]
        images = [resolve_artifact(batch, item["image"]) for item in group]
        for path, item in zip(images, group, strict=True):
            if sha256(path) != item["sha256"]:
                raise ValueError("真实图片与冻结清单不一致")
        predictions = model.predict(
            [str(path) for path in images],
            imgsz=request["imgsz"],
            conf=threshold,
            max_det=100,
            verbose=False,
        )
        for item, path, result in zip(group, images, predictions, strict=True):
            if Path(result.path).resolve() != path or tuple(result.orig_shape) != (
                item["height"],
                item["width"],
            ):
                raise ValueError("检测结果与真实图片尺寸或顺序不一致")
            boxes = result.boxes
            found = [
                {"xyxy": xyxy, "score": score}
                for xyxy, score in zip(
                    boxes.xyxy.cpu().tolist(), boxes.conf.cpu().tolist(), strict=True
                )
            ]
            rows.append({"sample_id": item["sample_id"], "detections": found})
        print(f"火焰检测 {len(rows)}/{len(samples)}", flush=True)
    report = {
        key: request[key]
        for key in (
            "run_id",
            "model_job_id",
            "model_group",
            "model_sha256",
            "manifest_sha256",
            "threshold",
            "imgsz",
        )
    }
    report["samples"] = rows
    report["detected_images"] = sum(bool(row["detections"]) for row in rows)
    write_json(job_root / REPORT, report)


def validate_report(root, request, job_root):
    report = read_json(job_root / REPORT)
    _, _, samples = inputs(root, request)
    for key in (
        "run_id",
        "model_job_id",
        "model_group",
        "model_sha256",
        "manifest_sha256",
        "threshold",
        "imgsz",
    ):
        if report.get(key) != request[key]:
            raise ValueError("检测报告来源与作业不一致")
    rows = report["samples"]
    if len(rows) != len(samples):
        raise ValueError("检测报告未覆盖整个批次")
    for row, sample in zip(rows, samples, strict=True):
        if (
            row["sample_id"] != sample["sample_id"]
            or not isinstance(row["detections"], list)
            or len(row["detections"]) > 100
        ):
            raise ValueError("检测报告样本标识或框数量不合法")
        for box in row["detections"]:
            score, coords = box["score"], box["xyxy"]
            if type(score) not in (int, float) or not request["threshold"] - 1e-6 <= score <= 1:
                raise ValueError("预测框置信度不合法")
            if (
                not isinstance(coords, list)
                or len(coords) != 4
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in coords)
            ):
                raise ValueError("预测框坐标不合法")
            x0, y0, x1, y1 = coords
            if not (0 <= x0 < x1 <= sample["width"] and 0 <= y0 < y1 <= sample["height"]):
                raise ValueError("预测框超出真实图片范围")
    if report["detected_images"] != sum(bool(row["detections"]) for row in rows):
        raise ValueError("检测报告计数不一致")
    return report
