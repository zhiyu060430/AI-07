"""Compare manually tracked flame motion on a shared event timeline."""

import math

import numpy as np


VARIABLES = {
    "tilt_deg": (-180, 180),
    "height_norm": (0, 1),
    "centroid_x_norm": (0, 1),
    "centroid_y_norm": (0, 1),
}


def track(data, variables=None):
    """Validate and normalize annotated frames and return their video offset in seconds."""
    if variables is None:
        variables = VARIABLES
    if not isinstance(data, dict):
        raise ValueError("走势标注需为 JSON 对象")
    frames = data.get("frames")
    if not isinstance(frames, list) or not 3 <= len(frames) <= 1200:
        raise ValueError("每组需要 3 至 1200 个标注帧")
    span, offset = [], data.get("video_start_s", 0)
    if type(offset) not in (int, float) or not math.isfinite(offset) or offset < 0:
        raise ValueError("视频起始偏移必须为非负秒数")
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("每个走势标注帧需为对象")
        row = []
        for key, (low, high) in {"time_s": (0, 3600), **variables}.items():
            value = frame.get(key)
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not low <= value <= high
            ):
                raise ValueError(f"走势标注字段 {key} 须在 {low} 至 {high} 之间")
            row.append(value)
        if span and row[0] <= span[-1][0]:
            raise ValueError("走势标注时间须严格递增")
        span.append(row)
    return np.asarray(span, dtype=float), float(offset)


def compare_track(reference, simulation, max_gap_s):
    if (
        type(max_gap_s) not in (int, float)
        or not math.isfinite(max_gap_s)
        or not 0 < max_gap_s <= 10
    ):
        raise ValueError("允许的相邻仿真标注间隔须大于 0 且不超过 10 秒")
    provided = {
        key
        for data in (reference, simulation)
        if isinstance(data, dict)
        for frame in (data.get("frames") if isinstance(data.get("frames"), list) else [])
        if isinstance(frame, dict)
        for key in frame
    }
    variables = {
        key: bounds for key, bounds in VARIABLES.items() if key != "tilt_deg" or key in provided
    }
    if "area_norm" in provided:
        variables["area_norm"] = (0, 1)
    a, a_offset = track(reference, variables)
    b, b_offset = track(simulation, variables)
    onset = [data.get("onset_time_s") for data in (reference, simulation)]
    if any(value is not None for value in onset):
        for value, frames in zip(onset, (a, b), strict=True):
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not 0 <= value <= frames[0, 0]
            ):
                raise ValueError("两侧均需标注可见起始时刻，且应早于或等于首个跟踪帧")
    probes = a[:, 0]
    index = np.clip(np.searchsorted(b[:, 0], probes), 1, len(b) - 1)
    left, right = b[index - 1, 0], b[index, 0]
    exact = (probes == left) | (probes == right)
    covered = (probes >= left) & (probes <= right) & (exact | (right - left <= max_gap_s))
    actual = a[covered]
    if len(actual) < 3:
        raise ValueError("共同时间窗内少于 3 个可比较标注，请检查时间对齐和最大插值间隔")
    measured = {key: actual[:, col] for col, key in enumerate(variables, 1)}
    predicted = {}
    for col, key in enumerate(variables, 1):
        curve = b[:, col]
        if key == "tilt_deg":
            curve = np.rad2deg(np.unwrap(np.deg2rad(curve)))
        values = np.interp(actual[:, 0], b[:, 0], curve)
        predicted[key] = (values + 180) % 360 - 180 if key == "tilt_deg" else values
    delta = {key: predicted[key] - measured[key] for key in variables}
    result = {
        "schema": "ai07.flame-motion.v1",
        "sample_count": len(actual),
        "real_count": len(a),
        "synthetic_count": len(b),
        "coverage": len(actual) / len(a),
        "max_gap_s": max_gap_s,
        "time_s": actual[:, 0].tolist(),
        "video_start_s": {"real": a_offset, "synthetic": b_offset},
        "mae": {
            "height_norm": float(np.abs(delta["height_norm"]).mean()),
            "centroid_norm": float(
                np.hypot(delta["centroid_x_norm"], delta["centroid_y_norm"]).mean()
            ),
        },
        "series": {
            name: {key: values.tolist() for key, values in series.items()}
            for name, series in (("real", measured), ("synthetic", predicted))
        },
    }
    if "tilt_deg" in variables:
        result["mae"]["tilt_deg"] = float(np.abs((delta["tilt_deg"] + 180) % 360 - 180).mean())
    if "area_norm" in variables:
        result["mae"]["area_norm"] = float(np.abs(delta["area_norm"]).mean())
    if onset[0] is not None:
        result["onset_time_s"] = {
            "real": onset[0],
            "synthetic": onset[1],
            "signed_error": onset[1] - onset[0],
        }
    return result


def motion_error(reference, simulation, max_gap_s):
    real_tracks = reference.get("tracks") if isinstance(reference, dict) else None
    synthetic_tracks = simulation.get("tracks") if isinstance(simulation, dict) else None
    if real_tracks is None and synthetic_tracks is None:
        return compare_track(reference, simulation, max_gap_s)
    if (
        not isinstance(real_tracks, dict)
        or not isinstance(synthetic_tracks, dict)
        or not 1 <= len(real_tracks) <= 12
        or real_tracks.keys() != synthetic_tracks.keys()
        or any(not isinstance(id, str) or not id.strip() or len(id) > 64 for id in real_tracks)
    ):
        raise ValueError("两侧轨迹须使用相同的 1 至 12 个火点 ID")

    def aligned_track(document, points):
        if not isinstance(points, dict):
            raise ValueError("每个火点的轨迹必须为 JSON 对象")
        return {**points, "video_start_s": document.get("video_start_s", 0)}

    results = {}
    for id in real_tracks:
        try:
            results[id] = compare_track(
                aligned_track(reference, real_tracks[id]),
                aligned_track(simulation, synthetic_tracks[id]),
                max_gap_s,
            )
        except ValueError as exc:
            raise ValueError(f"火点 {id}：{exc}") from exc
    return {"schema": "ai07.flame-motion.v2", "tracks": results}
