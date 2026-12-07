"""Candidate masks, reviewable boxes and COCO/YOLO coordinate conventions."""

from __future__ import annotations

import math
import numpy as np
from scipy.ndimage import binary_closing, find_objects, label


def _merge_candidate_boxes(
    boxes: list[list[int]],
    containment_threshold: float = 0.85,
    merge_gap: int = 4,
) -> list[list[int]]:
    """Absorb nested fragment boxes and merge immediately adjacent shards."""
    ordered = sorted(
        boxes,
        key=lambda b: (b[2] - b[0]) * (b[3] - b[1]),
        reverse=True,
    )
    changed = True
    while changed and len(ordered) > 1:
        changed = False
        kept: list[list[int]] = []
        consumed = [False] * len(ordered)
        for i, box_a in enumerate(ordered):
            if consumed[i]:
                continue
            ax0, ay0, ax1, ay1 = box_a
            for j in range(i + 1, len(ordered)):
                if consumed[j]:
                    continue
                bx0, by0, bx1, by1 = ordered[j]
                inter_w = max(0, min(ax1, bx1) - max(ax0, bx0))
                inter_h = max(0, min(ay1, by1) - max(ay0, by0))
                inter = inter_w * inter_h
                area_a = (ax1 - ax0) * (ay1 - ay0)
                area_b = (bx1 - bx0) * (by1 - by0)
                contained = area_b > 0 and (inter / area_b) >= containment_threshold

                gap_x = max(0, max(ax0, bx0) - min(ax1, bx1))
                gap_y = max(0, max(ay0, by0) - min(ay1, by1))
                adjacent = merge_gap > 0 and gap_x <= merge_gap and gap_y <= merge_gap
                if adjacent and not contained:
                    mx0, my0 = min(ax0, bx0), min(ay0, by0)
                    mx1, my1 = max(ax1, bx1), max(ay1, by1)
                    merged_area = (mx1 - mx0) * (my1 - my0)
                    # Only merge adjacent fragments if it does not grossly inflate separate fire sources.
                    if area_b >= 0.25 * area_a and merged_area > 1.6 * (area_a + area_b - inter):
                        adjacent = False

                if contained or adjacent:
                    ax0, ay0 = min(ax0, bx0), min(ay0, by0)
                    ax1, ay1 = max(ax1, bx1), max(ay1, by1)
                    consumed[j] = True
                    changed = True
            kept.append([ax0, ay0, ax1, ay1])
        ordered = sorted(
            kept,
            key=lambda b: (b[2] - b[0]) * (b[3] - b[1]),
            reverse=True,
        )
    return ordered


def boxes_from_mask(
    mask: np.ndarray,
    min_area: int = 16,
    *,
    min_area_ratio: float = 0.0005,
    min_side: int = 10,
    close_size: int = 5,
    containment_threshold: float = 0.85,
    merge_gap: int = 4,
) -> list[list[int]]:
    array = np.asarray(mask)
    if array.ndim != 2:
        raise ValueError("Mask must be a two-dimensional image")
    binary = array > 0
    if not np.any(binary):
        return []

    height, width = binary.shape
    apply_cleanup = min(height, width) >= 128

    if apply_cleanup and close_size > 1:
        binary = binary_closing(binary, structure=np.ones((close_size, close_size), dtype=bool))

    structure = np.ones((3, 3), dtype=int) if apply_cleanup else None
    components, _ = label(binary, structure=structure)
    effective_min_area = (
        max(min_area, int(height * width * min_area_ratio)) if apply_cleanup else min_area
    )
    effective_min_side = min_side if apply_cleanup else 1

    result = []
    for i, region in enumerate(find_objects(components), 1):
        if region is None or np.count_nonzero(components[region] == i) < effective_min_area:
            continue
        y, x = region
        if (x.stop - x.start) < effective_min_side or (y.stop - y.start) < effective_min_side:
            continue
        result.append([x.start, y.start, x.stop, y.stop])

    if apply_cleanup and len(result) > 1:
        result = _merge_candidate_boxes(
            result,
            containment_threshold=containment_threshold,
            merge_gap=merge_gap,
        )
    return result


def validate_boxes(boxes, width: int, height: int) -> None:
    for box in boxes:
        if len(box) != 4 or any(
            not isinstance(x, (int, float)) or not math.isfinite(x) for x in box
        ):
            raise ValueError("Box must contain four finite numbers")
        x0, y0, x1, y1 = box
        if not 0 <= x0 < x1 <= width or not 0 <= y0 < y1 <= height:
            raise ValueError(f"Invalid or out-of-bounds box: {box}")


def largest_box_fraction(boxes, width: int, height: int) -> float | None:
    """Area of the largest candidate box relative to its image."""
    if not boxes:
        return None
    return max((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in boxes) / (width * height)


def candidate_touches_edge(boxes, width: int, height: int) -> bool:
    return any(x0 == 0 or y0 == 0 or x1 == width or y1 == height for x0, y0, x1, y1 in boxes)


def yolo_lines(boxes, width: int, height: int) -> str:
    validate_boxes(boxes, width, height)
    return "".join(
        f"0 {(a + c) / 2 / width:.8f} {(b + d) / 2 / height:.8f} {(c - a) / width:.8f} {(d - b) / height:.8f}\n"
        for a, b, c, d in boxes
    )


def box_iou(a, b) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    intersection = max(0, min(ax1, bx1) - max(ax0, bx0)) * max(0, min(ay1, by1) - max(ay0, by0))
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - intersection
    return intersection / union if union > 0 else 0.0
