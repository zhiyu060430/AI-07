"""Estimate and rank camera framing from reviewed and rendered box sizes."""

from collections import defaultdict
import math
from statistics import median

from .annotations import largest_box_fraction


def target_fraction(samples):
    groups = defaultdict(list)
    for sample in samples:
        area = visible_fraction(sample)
        if area is not None:
            groups[sample["group_id"]].append(area)
    if not groups:
        raise ValueError("真实参照中需要至少一张有完整火焰框的已审核图片")
    return (
        median(median(areas) for areas in groups.values()),
        sum(map(len, groups.values())),
        len(groups),
    )


def visible_fraction(sample):
    boxes = sample.get("boxes", [])
    if not boxes:
        return None
    width, height = sample["width"], sample["height"]
    largest = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    x0, y0, x1, y1 = largest
    if not (0 < x0 < x1 < width and 0 < y0 < y1 < height):
        return None
    return largest_box_fraction([largest], width, height)


def focal_candidates(target, current, scale):
    estimate = scale * math.sqrt(target / current)
    center = min(1.5, max(0.5, estimate))
    # Shift the bracket at the limits so it still yields three distinct trials.
    start = min(1.3, max(0.5, center - 0.1))
    return estimate, [round(start + offset, 2) for offset in (0, 0.1, 0.2)]


def rank_trials(samples, target, current):
    baseline_error = abs(math.log(current / target))
    ranked = []
    for sample in samples:
        area = visible_fraction(sample)
        ranked.append(
            {
                "sample_id": sample["sample_id"],
                "focal_scale": sample["render_profile"].get("focal_scale", 1),
                "fraction": area,
                "error": abs(math.log(area / target)) if area is not None else None,
            }
        )
    ranked.sort(key=lambda row: row["error"] if row["error"] is not None else math.inf)
    best = (
        ranked[0]
        if ranked and ranked[0]["error"] is not None and ranked[0]["error"] < baseline_error
        else None
    )
    return ranked, best
