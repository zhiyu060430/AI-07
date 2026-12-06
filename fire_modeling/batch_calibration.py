"""Compare visible box distributions under a bounded, same-field render search."""

from collections import defaultdict
from statistics import median

from .annotations import largest_box_fraction
from .synthesis_contracts import active_frames, build_plan, fingerprint

MIN_POSITIVES = 6
INFERENCE_LIMIT = 48
BOX_SHAPE_LIMITS = {"width": 0.35, "height": 0.35, "aspect": 0.35}
BOX_FEATURES = ("area", "small_share", "multi_share", *BOX_SHAPE_LIMITS)


def sample_for_inference(samples, limit=INFERENCE_LIMIT):
    groups = defaultdict(list)
    for row in samples:
        groups[row["group_id"]].append(row)
    queues = []
    for key in sorted(groups):
        rows = groups[key]
        count = min(len(rows), limit)
        indices = (
            [round(i * (len(rows) - 1) / (count - 1)) for i in range(count)] if count > 1 else [0]
        )
        queues.append([rows[i]["sample_id"] for i in indices])
    chosen = []
    for index in range(limit):
        for queue in queues:
            if index < len(queue):
                chosen.append(queue[index])
                if len(chosen) == limit:
                    return chosen
    return chosen


def features(samples):
    groups = defaultdict(list)
    for row in samples:
        groups[row["group_id"]].append(row)
    summaries = []
    positives = 0
    for rows in groups.values():
        areas = [largest_box_fraction(r["boxes"], r["width"], r["height"]) or 0 for r in rows]
        positive = [(r, area) for r, area in zip(rows, areas) if area]
        positives += len(positive)
        if positive:
            sizes = []
            for row, _ in positive:
                x0, y0, x1, y1 = max(row["boxes"], key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                width, height = x1 - x0, y1 - y0
                sizes.append((width / row["width"], height / row["height"], width / height))
            summaries.append(
                {
                    "area": median(area for _, area in positive),
                    "small_share": sum(area < 0.05 for _, area in positive) / len(positive),
                    "multi_share": sum(len(r["boxes"]) > 1 for r, _ in positive) / len(positive),
                    **{
                        key: median(values)
                        for key, values in zip(BOX_SHAPE_LIMITS, zip(*sizes), strict=True)
                    },
                }
            )
    return {
        "images": len(samples),
        "positives": positives,
        "groups": len(summaries),
        **{
            key: median(row[key] for row in summaries) if summaries else None
            for key in BOX_FEATURES
        },
    }


def trial_plan(source, evidence, production_count):
    options = {"time_count": min(3, len(active_frames(source)))}
    baseline = build_plan([source], options)
    profiles = [
        ("baseline", {}),
        ("wider", {"focal_scale": 0.75}),
        ("closer", {"focal_scale": 1.25}),
        ("fixed", {"transfer_mode": "fixed"}),
    ]
    candidates = []
    items = []
    for name, profile in profiles:
        candidate = build_plan([source], {**options, "profile": profile})
        ids = []
        for item in candidate["items"]:
            ids.append(item["sample_id"])
            items.append({**item, "render_profile": candidate["options"]["profile"]})
        candidates.append(
            {"key": name, "profile": candidate["options"]["profile"], "sample_ids": ids}
        )
    baseline.update(
        items=items,
        batch_calibration={
            "version": 2,
            "evidence": evidence,
            "production_count": production_count,
            "candidates": candidates,
        },
    )
    baseline["counts"].update(raw=len(items), requested_total=len(items))
    return baseline


def relative_gap(observed, target):
    return abs(observed - target) / max(observed, target)


def decide(plan, samples):
    calibration = plan["batch_calibration"]
    evidence = calibration["evidence"]
    target = evidence["features"]
    shape_limits = BOX_SHAPE_LIMITS if calibration.get("version", 1) >= 2 else {}
    limits = {"area": 0.25, "small_share": 0.25, "multi_share": 0.25, **shape_limits}
    rows = {row["sample_id"]: row for row in samples}
    results = []
    for candidate in calibration["candidates"]:
        observed = features([rows[id] for id in candidate["sample_ids"]])
        score = None
        differences = None
        if observed["positives"] == observed["images"] and target["area"]:
            differences = {
                "area": relative_gap(observed["area"], target["area"]),
                "small_share": abs(observed["small_share"] - target["small_share"]),
                "multi_share": abs(observed["multi_share"] - target["multi_share"]),
                **{key: relative_gap(observed[key], target[key]) for key in shape_limits},
            }
            score = sum(differences.values()) / len(differences)
        failed = [k for k in limits if differences is None or differences[k] > limits[k]]
        results.append(
            {
                **candidate,
                "features": observed,
                "differences": differences,
                "score": score,
                "failed_metrics": failed,
            }
        )
    ranked = sorted((r for r in results if r["score"] is not None), key=lambda r: r["score"])
    winner = next((r for r in ranked if not r["failed_metrics"]), ranked[0] if ranked else None)
    reasons = []
    if not evidence["trusted"]:
        reasons.append("当前特征来自未验证检测结果或人工样本覆盖不足")
    if target["positives"] < MIN_POSITIVES:
        reasons.append("可用真实有火样本少于 6 张")
    if plan["options"]["time_count"] < 3:
        reasons.append("源三维场可用含火时刻少于 3 个")
    if not winner or any(
        key in winner["failed_metrics"] for key in ("area", "small_share", "multi_share")
    ):
        reasons.append("候选仍有过大的尺度、远景小火比例或多火点比例差异")
    if winner and any(key in winner["failed_metrics"] for key in shape_limits):
        reasons.append("候选最大火焰框的宽度、高度或宽高比与参照差异过大")
    return {
        "target": target,
        "evidence": evidence,
        "trials": results,
        "selected": winner,
        "state": "needs_review" if reasons else "accepted",
        "reasons": reasons,
        "plan_hash": fingerprint(plan),
    }
