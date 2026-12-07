"""FDS macro-physics and spatial-temporal feature extraction for visual guidance.

Pure NumPy/SciPy physical post-processing: extracts active combustion zones,
plume geometry, smoke layer height, thermal peaks, fire growth stage, and
solver-derived hazard tier from lossless FDS 3D slices and HRR curves.
"""

from __future__ import annotations

import math
import numpy as np

SCHEMA = "ai07.fds-features.v1"
OBSTRUCTION_SOOT_THRESHOLD = 0.05  # kg/m3; FDS fills solid cells with bulk density (~1.16)
SPECIFIC_EXTINCTION_M2_KG = 8700.0  # Mulholland flaming soot specific extinction Km
HRRPUV_ACTIVE_CUTOFF = 5.0  # kW/m3 threshold for active flaming reaction zone
HAZARD_ORDER = {"low": 0, "medium": 1, "high": 2, "extreme": 3}


def _clean_soot(soot: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    solid = soot > OBSTRUCTION_SOOT_THRESHOLD
    cleaned = np.where(solid, np.float32(0.0), np.maximum(soot, 0.0))
    return cleaned, solid


def _connected_components_3d(mask: np.ndarray) -> list[np.ndarray]:
    """Pure-NumPy 6-connected component extraction on active voxels (no scipy needed)."""
    coords = np.argwhere(mask)
    if coords.size == 0:
        return []
    unvisited = {tuple(int(v) for v in pt) for pt in coords}
    groups = []
    neighbors = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    while unvisited:
        start = unvisited.pop()
        stack = [start]
        comp = [start]
        while stack:
            cx, cy, cz = stack.pop()
            for dx, dy, dz in neighbors:
                nxt = (cx + dx, cy + dy, cz + dz)
                if nxt in unvisited:
                    unvisited.remove(nxt)
                    stack.append(nxt)
                    comp.append(nxt)
        groups.append(np.asarray(comp, dtype=np.intp))
    return groups


def _active_fires(
    hrrpuv: np.ndarray,
    coordinates: dict[str, np.ndarray],
    cutoff: float = HRRPUV_ACTIVE_CUTOFF,
) -> list[dict]:
    x, y, z = (np.asarray(coordinates[k], dtype=np.float64) for k in ("x", "y", "z"))
    dx = float(np.median(np.diff(x))) if len(x) > 1 else 0.2
    dy = float(np.median(np.diff(y))) if len(y) > 1 else 0.2
    dz = float(np.median(np.diff(z))) if len(z) > 1 else 0.2
    cell_vol = dx * dy * dz

    mask = hrrpuv > cutoff
    if not mask.any():
        return []
    fires = []
    for pts in _connected_components_3d(mask):
        ix, iy, iz = pts[:, 0], pts[:, 1], pts[:, 2]
        weights = np.maximum(hrrpuv[ix, iy, iz].astype(np.float64), 0.0)
        total = float(weights.sum())
        if total <= 1e-9:
            continue
        px, py, pz = x[ix], y[iy], z[iz]
        cx = float((weights * px).sum() / total)
        cy = float((weights * py).sum() / total)
        cz = float((weights * pz).sum() / total)

        # Estimate plume lean (dx/dz, dy/dz) from lower vs upper half of flame zone.
        tilt_x = 0.0
        tilt_y = 0.0
        z_min_v, z_max_v = float(pz.min()), float(pz.max())
        if z_max_v > z_min_v + 1e-6:
            z_mid = 0.5 * (z_min_v + z_max_v)
            low_sel = pz <= z_mid
            high_sel = pz > z_mid
            lw_sum = float(weights[low_sel].sum())
            hw_sum = float(weights[high_sel].sum())
            if lw_sum > 1e-9 and hw_sum > 1e-9:
                low_x = float((weights[low_sel] * px[low_sel]).sum() / lw_sum)
                low_y = float((weights[low_sel] * py[low_sel]).sum() / lw_sum)
                low_z = float((weights[low_sel] * pz[low_sel]).sum() / lw_sum)
                high_x = float((weights[high_sel] * px[high_sel]).sum() / hw_sum)
                high_y = float((weights[high_sel] * py[high_sel]).sum() / hw_sum)
                high_z = float((weights[high_sel] * pz[high_sel]).sum() / hw_sum)
                span_z = max(high_z - low_z, dz)
                tilt_x = float(np.clip((high_x - low_x) / span_z, -2.5, 2.5))
                tilt_y = float(np.clip((high_y - low_y) / span_z, -2.5, 2.5))

        x0, x1 = float(px.min() - dx / 2), float(px.max() + dx / 2)
        y0, y1 = float(py.min() - dy / 2), float(py.max() + dy / 2)
        z0, z1 = float(z_min_v - dz / 2), float(z_max_v + dz / 2)
        fires.append(
            {
                "center_m": [round(cx, 4), round(cy, 4), round(cz, 4)],
                "bounds_m": [round(v, 4) for v in (x0, x1, y0, y1, max(0.0, z0), z1)],
                "local_hrr_kw": round(total * cell_vol, 4),
                "max_hrrpuv_kw_m3": round(float(weights.max()), 4),
                "plume_height_m": round(max(dz, z1 - max(0.0, z0)), 4),
                "plume_tilt_xy": [round(tilt_x, 4), round(tilt_y, 4)],
            }
        )
    fires.sort(key=lambda item: item["local_hrr_kw"], reverse=True)
    return fires[:8]


def _smoke_layer_metrics(
    temperature: np.ndarray,
    soot: np.ndarray,
    solid: np.ndarray,
    z: np.ndarray,
    ambient_temp_c: float,
    scene_type: str,
) -> dict:
    fluid = ~solid
    nz = len(z)
    temp_profile = np.full(nz, ambient_temp_c, dtype=np.float64)
    soot_profile = np.zeros(nz, dtype=np.float64)
    has_fluid = np.zeros(nz, dtype=bool)
    for k in range(nz):
        plane = fluid[:, :, k]
        if plane.any():
            has_fluid[k] = True
            temp_profile[k] = float(temperature[:, :, k][plane].mean())
            soot_profile[k] = float(soot[:, :, k][plane].mean())

    top_fluid = nz - 1
    while top_fluid > 0 and not has_fluid[top_fluid]:
        top_fluid -= 1
    room_height = float(z[top_fluid]) if nz else 3.0
    temp_rise = temp_profile - ambient_temp_c
    max_rise = float(temp_rise[: top_fluid + 1].max()) if nz else 0.0
    max_soot_plane = float(soot_profile[: top_fluid + 1].max()) if nz else 0.0

    # N-percentage interface detection (15% of peak vertical temperature rise or soot)
    # applied to indoor rooms; outdoor scenes report plume top / None for ceiling layer.
    layer_height = room_height
    if scene_type == "indoor" and (max_rise >= 10.0 or max_soot_plane >= 1e-5):
        t_thresh = 0.15 * max_rise if max_rise >= 10.0 else float("inf")
        s_thresh = 0.15 * max_soot_plane if max_soot_plane >= 1e-5 else float("inf")

        def _in_layer(k: int) -> bool:
            return temp_rise[k] >= t_thresh or soot_profile[k] >= s_thresh

        # Scan from highest fluid layer downward (skipping solid ceiling slabs).
        idx = top_fluid
        while idx > 0 and (
            _in_layer(idx) or (z[idx] >= 0.5 * room_height and _in_layer(idx - 1))
        ):
            idx -= 1
        if idx == 0 and _in_layer(0):
            layer_height = float(z[0])
        elif idx < top_fluid:
            # Linearly interpolate crossing between z[idx] and z[idx + 1] for continuous descent.
            frac = 0.0
            if math.isfinite(t_thresh) and temp_rise[idx + 1] >= t_thresh:
                denom = max(float(temp_rise[idx + 1] - temp_rise[idx]), 1e-9)
                frac = max(frac, float(np.clip((temp_rise[idx + 1] - t_thresh) / denom, 0.0, 1.0)))
            if math.isfinite(s_thresh) and soot_profile[idx + 1] >= s_thresh:
                denom = max(float(soot_profile[idx + 1] - soot_profile[idx]), 1e-12)
                frac = max(
                    frac, float(np.clip((soot_profile[idx + 1] - s_thresh) / denom, 0.0, 1.0))
                )
            layer_height = float(z[idx + 1] - frac * (z[idx + 1] - z[idx]))
        else:
            layer_height = float(z[top_fluid])

    upper_mask = (z >= layer_height - 1e-6) & has_fluid
    upper_temp = float(temp_profile[upper_mask].mean()) if upper_mask.any() else ambient_temp_c
    upper_soot = float(soot_profile[upper_mask].mean()) if upper_mask.any() else 0.0
    fluid_temp = temperature[fluid] if fluid.any() else temperature
    fluid_soot = soot[fluid] if fluid.any() else soot
    peak_temp = float(fluid_temp.max()) if fluid_temp.size else ambient_temp_c
    mean_soot = float(fluid_soot.mean()) if fluid_soot.size else 0.0
    max_soot = float(fluid_soot.max()) if fluid_soot.size else 0.0
    extinction = mean_soot * SPECIFIC_EXTINCTION_M2_KG

    return {
        "smoke_layer_height_m": round(layer_height, 4) if scene_type == "indoor" else None,
        "room_height_m": round(room_height, 4),
        "upper_layer_temp_c": round(upper_temp, 3),
        "upper_layer_soot_kg_m3": round(upper_soot, 8),
        "peak_temp_c": round(peak_temp, 3),
        "mean_soot_kg_m3": round(mean_soot, 8),
        "max_soot_kg_m3": round(max_soot, 8),
        "mean_extinction_m_inv": round(extinction, 6),
    }


def _classify_stage(
    hrr_kw: float,
    hrr_growth_kw_s: float,
    peak_hrr_kw: float,
    active_fire_count: int,
) -> str:
    if active_fire_count == 0 and hrr_kw < 1.0:
        return "no_fire"
    ref = max(peak_hrr_kw, 1.0)
    ratio = hrr_kw / ref
    if hrr_growth_kw_s < -2.0 and ratio < 0.8:
        return "decay"
    if ratio >= 0.8:
        return "fully_developed"
    if hrr_kw < 25.0 or ratio < 0.15:
        return "incipient"
    return "growth"


def _classify_hazard(
    peak_temp_c: float,
    hrr_kw: float,
    smoke_layer_height_m: float | None,
) -> tuple[str, list[str]]:
    basis = []
    tier = "low"

    def elevate(target: str, reason: str):
        nonlocal tier
        basis.append(reason)
        if HAZARD_ORDER[target] > HAZARD_ORDER[tier]:
            tier = target

    if peak_temp_c >= 500.0:
        elevate("extreme", f"peak_temp_c={peak_temp_c:.1f}>=500")
    elif peak_temp_c >= 180.0:
        elevate("high", f"peak_temp_c={peak_temp_c:.1f}>=180")
    elif peak_temp_c >= 60.0:
        elevate("medium", f"peak_temp_c={peak_temp_c:.1f}>=60")

    if hrr_kw >= 600.0:
        elevate("extreme", f"hrr_kw={hrr_kw:.1f}>=600")
    elif hrr_kw >= 250.0:
        elevate("high", f"hrr_kw={hrr_kw:.1f}>=250")
    elif hrr_kw >= 50.0:
        elevate("medium", f"hrr_kw={hrr_kw:.1f}>=50")

    if smoke_layer_height_m is not None:
        if smoke_layer_height_m <= 1.0:
            elevate("extreme", f"smoke_layer_height_m={smoke_layer_height_m:.2f}<=1.0")
        elif smoke_layer_height_m <= 1.5:
            elevate("high", f"smoke_layer_height_m={smoke_layer_height_m:.2f}<=1.5")
        elif smoke_layer_height_m <= 2.0:
            elevate("medium", f"smoke_layer_height_m={smoke_layer_height_m:.2f}<=2.0")

    if not basis:
        basis.append("below_medium_thresholds")
    return tier, basis


def extract_frame_features(
    arrays: dict[str, np.ndarray],
    coordinates: dict[str, np.ndarray],
    time_s: float,
    *,
    hrr_kw: float | None = None,
    hrr_growth_kw_s: float = 0.0,
    peak_hrr_kw: float = 100.0,
    ambient_temp_c: float = 20.0,
    scene_type: str = "indoor",
) -> dict:
    temperature = np.asarray(arrays["temperature_c"], dtype=np.float32)
    soot_raw = np.asarray(arrays["soot_kg_m3"], dtype=np.float32)
    hrrpuv = np.asarray(arrays["hrrpuv_kw_m3"], dtype=np.float32)
    soot, solid = _clean_soot(soot_raw)

    fires = _active_fires(hrrpuv, coordinates)
    integrated_hrr = sum(item["local_hrr_kw"] for item in fires)
    effective_hrr = float(hrr_kw) if hrr_kw is not None else integrated_hrr
    smoke = _smoke_layer_metrics(
        temperature,
        soot,
        solid,
        np.asarray(coordinates["z"], dtype=np.float64),
        ambient_temp_c,
        scene_type,
    )
    stage = _classify_stage(effective_hrr, hrr_growth_kw_s, peak_hrr_kw, len(fires))
    hazard, basis = _classify_hazard(
        smoke["peak_temp_c"], effective_hrr, smoke["smoke_layer_height_m"]
    )
    return {
        "time_s": round(float(time_s), 4),
        "hrr_kw": round(effective_hrr, 4),
        "hrr_growth_kw_s": round(float(hrr_growth_kw_s), 4),
        "active_fire_count": len(fires),
        "active_fires": fires,
        **smoke,
        "fire_stage": stage,
        "hazard_level": hazard,
        "hazard_basis": basis,
    }


def extract_case_features(
    frames_data: list[dict],
    *,
    hrr_times: np.ndarray | None = None,
    hrr_values: np.ndarray | None = None,
    config: dict | None = None,
) -> dict:
    cfg = config or {}
    ambient = float(cfg.get("ambient_temperature_c", 20.0))
    scene_type = str(cfg.get("scene_type", "indoor"))
    configured_peak = float(cfg.get("peak_hrr_kw", 100.0))

    observed_peak = configured_peak
    if hrr_values is not None and len(hrr_values):
        observed_peak = max(float(np.max(hrr_values)), 1.0)

    extracted = []
    for i, item in enumerate(frames_data):
        t = float(item["time_s"])
        hrr_kw = None
        growth = 0.0
        if hrr_times is not None and hrr_values is not None and len(hrr_times) >= 2:
            hrr_kw = float(np.interp(t, hrr_times, hrr_values))
            dt = 0.25
            t0 = max(float(hrr_times[0]), t - dt)
            t1 = min(float(hrr_times[-1]), t + dt)
            if t1 > t0 + 1e-6:
                growth = float(
                    (np.interp(t1, hrr_times, hrr_values) - np.interp(t0, hrr_times, hrr_values))
                    / (t1 - t0)
                )
        feat = extract_frame_features(
            item["arrays"],
            item["coordinates"],
            t,
            hrr_kw=hrr_kw,
            hrr_growth_kw_s=growth,
            peak_hrr_kw=observed_peak,
            ambient_temp_c=ambient,
            scene_type=scene_type,
        )
        if "file" in item:
            feat["file"] = item["file"]
        extracted.append(feat)

    # Aggregate case summary
    peak_hrr = max((f["hrr_kw"] for f in extracted), default=0.0)
    peak_temp = max((f["peak_temp_c"] for f in extracted), default=ambient)
    layer_heights = [
        f["smoke_layer_height_m"] for f in extracted if f["smoke_layer_height_m"] is not None
    ]
    min_layer = min(layer_heights) if layer_heights else None
    max_hazard = max(
        (f["hazard_level"] for f in extracted),
        key=lambda lvl: HAZARD_ORDER.get(lvl, 0),
        default="low",
    )
    tilts = [
        fire["plume_tilt_xy"]
        for f in extracted
        for fire in f["active_fires"]
        if fire["local_hrr_kw"] > 1.0
    ]
    dominant_tilt = (
        [
            round(float(np.mean([v[0] for v in tilts])), 4),
            round(float(np.mean([v[1] for v in tilts])), 4),
        ]
        if tilts
        else [0.0, 0.0]
    )
    return {
        "schema": SCHEMA,
        "status": "success",
        "scene_type": scene_type,
        "summary": {
            "frame_count": len(extracted),
            "peak_hrr_kw": round(peak_hrr, 4),
            "peak_temp_c": round(peak_temp, 3),
            "min_smoke_layer_height_m": round(min_layer, 4) if min_layer is not None else None,
            "max_hazard_level": max_hazard,
            "dominant_plume_tilt_xy": dominant_tilt,
        },
        "frames": extracted,
        "limitation": "Solver-derived macro metrics from FDS 3D slices; hazard tiers are engineering proxies, not field sensor validation.",
    }


def _build_emitter_spec(fire: dict) -> dict:
    b = fire["bounds_m"]
    cx, cy, _cz = fire["center_m"]
    local_hrr = max(0.0, float(fire["local_hrr_kw"]))
    heat = max(0.25, min(local_hrr / 200.0, 3.0))
    w = max(0.18, float(b[1] - b[0]))
    d = max(0.18, float(b[3] - b[2]))
    base_z = max(0.0, float(b[4]))
    plume_h = max(0.35, float(fire.get("plume_height_m", max(0.35, float(b[5]) - base_z))))
    emitter_h = float(np.clip(min(w, d) * 0.12, 0.06, 0.12))
    radius = float(np.clip(0.5 * math.sqrt(w * d), 0.12, 0.65))
    fuel_amount = float(np.clip(0.85 + 0.55 * heat, 0.65, 2.2))
    temp_val = float(np.clip(1.6 + 0.55 * heat, 1.4, 3.2))
    return {
        "location": [round(cx, 4), round(cy, 4), round(base_z + emitter_h * 0.5, 4)],
        "base_z_m": round(base_z, 4),
        "footprint_xy": [round(w, 4), round(d, 4)],
        "emitter_height_m": round(emitter_h, 4),
        "bounds_m": [round(float(v), 4) for v in b],
        "plume_height_m": round(plume_h, 4),
        "radius_m": round(radius, 4),
        "fuel_amount": round(fuel_amount, 4),
        "temperature": round(temp_val, 4),
        "velocity_z": round(float(np.clip(1.1 + 0.55 * heat, 1.0, 2.8)), 4),
        "local_hrr_kw": round(local_hrr, 4),
    }


def _track_case_emitters(
    all_frames: list[dict],
    fallback_emitters: list[dict],
    t_end: float,
) -> list[dict]:
    """Track FDS active fire zones across time for spatio-temporal Mantaflow animation."""
    zones: list[dict] = []
    for f_idx, frame in enumerate(all_frames):
        for fire in frame.get("active_fires") or []:
            cx, cy = float(fire["center_m"][0]), float(fire["center_m"][1])
            b = fire["bounds_m"]
            w = max(0.18, float(b[1] - b[0]))
            d = max(0.18, float(b[3] - b[2]))
            matched = None
            best_dist = float("inf")
            for zone in zones:
                dist = math.hypot(cx - zone["cx"], cy - zone["cy"])
                threshold = max(0.75, 0.6 * max(w, d, zone["max_w"], zone["max_d"]))
                if dist <= threshold and dist < best_dist:
                    best_dist = dist
                    matched = zone
            if matched is None:
                matched = {
                    "cx": cx,
                    "cy": cy,
                    "max_w": w,
                    "max_d": d,
                    "min_z": max(0.0, float(b[4])),
                    "peak_fire": fire,
                    "peak_hrr": float(fire.get("local_hrr_kw", 0.0)),
                    "by_frame": {},
                }
                zones.append(matched)
            else:
                matched["max_w"] = max(matched["max_w"], w)
                matched["max_d"] = max(matched["max_d"], d)
                matched["min_z"] = min(matched["min_z"], max(0.0, float(b[4])))
                if float(fire.get("local_hrr_kw", 0.0)) > matched["peak_hrr"]:
                    matched["peak_hrr"] = float(fire.get("local_hrr_kw", 0.0))
                    matched["peak_fire"] = fire
                    matched["cx"] = cx
                    matched["cy"] = cy
            prev = matched["by_frame"].get(f_idx)
            if prev is None or float(fire.get("local_hrr_kw", 0.0)) > float(
                prev.get("local_hrr_kw", 0.0)
            ):
                matched["by_frame"][f_idx] = fire

    if not zones:
        result = []
        for em in fallback_emitters:
            kfs = []
            for frame in all_frames:
                t = float(frame.get("time_s", 0.0))
                hrr = float(frame.get("hrr_kw", 0.0))
                active = hrr >= 1.0
                kfs.append(
                    {
                        "time_s": round(t, 4),
                        "fraction": round(t / max(t_end, 1e-6), 4),
                        "active": active,
                        "scale_xy": [1.0, 1.0] if active else [0.15, 0.15],
                        "fuel_scale": 1.0 if active else 0.0,
                        "temp_scale": 1.0 if active else 0.2,
                    }
                )
            result.append({**em, "keyframes": kfs})
        return result

    zones.sort(key=lambda z: z["peak_hrr"], reverse=True)
    tracked = []
    for zone in zones[:6]:
        spec = _build_emitter_spec(zone["peak_fire"])
        max_w = max(0.18, zone["max_w"])
        max_d = max(0.18, zone["max_d"])
        spec["footprint_xy"] = [round(max_w, 4), round(max_d, 4)]
        spec["base_z_m"] = round(zone["min_z"], 4)
        spec["location"][2] = round(zone["min_z"] + spec["emitter_height_m"] * 0.5, 4)
        peak_hrr = max(zone["peak_hrr"], 1.0)
        kfs = []
        for f_idx, frame in enumerate(all_frames):
            t = float(frame.get("time_s", 0.0))
            frac = t / max(t_end, 1e-6)
            fire = zone["by_frame"].get(f_idx)
            if fire is None:
                kfs.append(
                    {
                        "time_s": round(t, 4),
                        "fraction": round(frac, 4),
                        "active": False,
                        "scale_xy": [0.15, 0.15],
                        "fuel_scale": 0.0,
                        "temp_scale": 0.2,
                    }
                )
            else:
                b = fire["bounds_m"]
                cur_w = max(0.18, float(b[1] - b[0]))
                cur_d = max(0.18, float(b[3] - b[2]))
                cur_hrr = max(0.0, float(fire.get("local_hrr_kw", 0.0)))
                ratio = float(np.clip(cur_hrr / peak_hrr, 0.0, 1.2))
                # Modulate early ramp-up footprint by sqrt(HRR ratio) so fire visibly grows outward.
                growth = float(np.clip(math.sqrt(max(ratio, 0.04)), 0.28, 1.0))
                sx = float(np.clip((cur_w / max_w) * growth, 0.2, 1.05))
                sy = float(np.clip((cur_d / max_d) * growth, 0.2, 1.05))
                kfs.append(
                    {
                        "time_s": round(t, 4),
                        "fraction": round(frac, 4),
                        "active": True,
                        "scale_xy": [round(sx, 4), round(sy, 4)],
                        "fuel_scale": round(float(np.clip(0.25 + 0.75 * ratio, 0.25, 1.15)), 4),
                        "temp_scale": round(float(np.clip(0.55 + 0.45 * ratio, 0.55, 1.1)), 4),
                    }
                )
        tracked.append({**spec, "keyframes": kfs})
    return tracked


def _smooth_temporal_smoke_metrics(
    frame_feature: dict,
    case_features: dict | None,
    *,
    sigma_s: float = 1.5,
) -> tuple[float | None, float]:
    """Gaussian-smooth smoke layer height & extinction over time to prevent frame-to-frame flicker."""
    raw_layer_h = frame_feature.get("smoke_layer_height_m")
    raw_ext = max(0.0, float(frame_feature.get("mean_extinction_m_inv", 0.0)))
    all_frames = (case_features or {}).get("frames") or []
    t_cur = frame_feature.get("time_s")
    if len(all_frames) <= 1 or t_cur is None:
        return (float(raw_layer_h) if raw_layer_h is not None else None), raw_ext

    t0 = float(t_cur)
    ext_num, ext_den = 0.0, 0.0
    lh_num, lh_den = 0.0, 0.0
    for f in all_frames:
        tf = f.get("time_s")
        if tf is None:
            continue
        w = math.exp(-0.5 * ((float(tf) - t0) / max(sigma_s, 1e-3)) ** 2)
        ext_num += w * max(0.0, float(f.get("mean_extinction_m_inv", 0.0)))
        ext_den += w
        fh = f.get("smoke_layer_height_m")
        if fh is not None:
            lh_num += w * float(fh)
            lh_den += w

    smoothed_ext = ext_num / ext_den if ext_den > 0 else raw_ext
    if raw_layer_h is None:
        smoothed_lh = None
    elif lh_den > 0:
        smoothed_lh = lh_num / lh_den
    else:
        smoothed_lh = float(raw_layer_h)
    return smoothed_lh, smoothed_ext


def map_fds_to_mantaflow(
    frame_feature: dict,
    case_features: dict | None,
    config: dict,
    *,
    weather: str = "clear",
) -> dict:
    """Deterministic mapping from FDS physical metrics to Blender Mantaflow parameters."""
    lx, ly, lz = [float(v) for v in config.get("room_size_m", (4.0, 4.0, 3.0))]
    fx, fy = [float(v) for v in config.get("fire_center_m", (lx / 2, ly / 2))]
    fw, fd = [float(v) for v in config.get("fire_size_m", (0.6, 0.6))]

    hrr_kw = max(0.0, float(frame_feature.get("hrr_kw", 0.0)))
    peak_temp_c = float(frame_feature.get("peak_temp_c", 20.0))
    mean_soot = max(0.0, float(frame_feature.get("mean_soot_kg_m3", 0.0)))
    layer_h, extinction = _smooth_temporal_smoke_metrics(frame_feature, case_features)
    room_ceiling_z = float(frame_feature.get("room_height_m") or lz)

    # Build emitter list from FDS active fire regions (or fallback to burner if zero/incipient).
    fires = frame_feature.get("active_fires") or []
    emitters = []
    if fires:
        emitters = [_build_emitter_spec(fire) for fire in fires]
    elif hrr_kw >= 1.0:
        heat = max(0.25, min(hrr_kw / 200.0, 3.0))
        w, d = max(0.18, fw), max(0.18, fd)
        emitter_h = float(np.clip(min(w, d) * 0.12, 0.06, 0.12))
        radius = float(np.clip(0.5 * math.sqrt(w * d), 0.12, 0.65))
        emitters.append(
            {
                "location": [round(fx, 4), round(fy, 4), round(emitter_h * 0.5, 4)],
                "base_z_m": 0.0,
                "footprint_xy": [round(w, 4), round(d, 4)],
                "emitter_height_m": round(emitter_h, 4),
                "bounds_m": [
                    round(fx - w / 2, 4),
                    round(fx + w / 2, 4),
                    round(fy - d / 2, 4),
                    round(fy + d / 2, 4),
                    0.0,
                    round(emitter_h, 4),
                ],
                "plume_height_m": round(max(0.5, 0.7 * heat), 4),
                "radius_m": round(radius, 4),
                "fuel_amount": round(float(np.clip(0.85 + 0.55 * heat, 0.65, 2.2)), 4),
                "temperature": round(float(np.clip(1.6 + 0.55 * heat, 1.4, 3.2)), 4),
                "velocity_z": round(float(np.clip(1.1 + 0.55 * heat, 1.0, 2.8)), 4),
                "local_hrr_kw": round(hrr_kw, 4),
            }
        )

    # Smoke density and ambient dimming from FDS soot & smoke layer descent.
    weather_smoke_scale = {"clear": 1.0, "fog": 1.15, "rain": 1.5, "snow": 1.15}.get(weather, 1.0)
    flame_smoke = float(
        np.clip((0.45 + 1.8 * math.log1p(mean_soot * 1e4) / 5.0) * weather_smoke_scale, 0.3, 2.4)
    )

    smoke_descent_ratio = 0.0
    if layer_h is not None and room_ceiling_z > 0.5:
        smoke_descent_ratio = float(
            np.clip((room_ceiling_z - float(layer_h)) / room_ceiling_z, 0.0, 0.85)
        )
    ambient_dimming = float(
        np.clip(1.0 - 0.5 * smoke_descent_ratio - 0.18 * math.tanh(extinction * 1.5), 0.25, 1.0)
    )

    ceiling_layer_enabled = (
        config.get("scene_type") == "indoor"
        and layer_h is not None
        and float(layer_h) < room_ceiling_z - 0.15
        and (
            mean_soot > 1e-6
            or peak_temp_c > float(config.get("ambient_temperature_c", 20.0)) + 20.0
        )
    )
    ceiling_smoke_density = (
        float(
            np.clip(
                0.08 + 0.55 * math.tanh(extinction * 2.5 + smoke_descent_ratio * 0.6), 0.05, 0.85
            )
        )
        if ceiling_layer_enabled
        else 0.0
    )

    # Wind vector combining configured FDS wind and solved plume lean.
    wind_m_s = float(config.get("wind_m_s", 0.0))
    wind_axis = str(config.get("wind_axis", "x")).lower()
    wx = wind_m_s if wind_axis == "x" else 0.0
    wy = wind_m_s if wind_axis == "y" else 0.0
    tilt = (case_features or {}).get("summary", {}).get("dominant_plume_tilt_xy", [0.0, 0.0])
    if abs(wx) < 1e-4 and abs(wy) < 1e-4 and (abs(tilt[0]) > 0.05 or abs(tilt[1]) > 0.05):
        wx = float(np.clip(tilt[0] * 1.5, -3.0, 3.0))
        wy = float(np.clip(tilt[1] * 1.5, -3.0, 3.0))

    # Temporal HRR keyframes for Mantaflow bake progression.
    keyframes = []
    all_frames = (case_features or {}).get("frames") or [frame_feature]
    peak_case_hrr = max((float(f.get("hrr_kw", 0.0)) for f in all_frames), default=max(hrr_kw, 1.0))
    peak_case_hrr = max(peak_case_hrr, 1.0)
    t_end = max(
        (float(f.get("time_s", 0.0)) for f in all_frames),
        default=max(float(frame_feature.get("time_s", 1.0)), 1.0),
    )
    for f in all_frames:
        frac = float(f.get("time_s", 0.0)) / max(t_end, 1e-6)
        ratio = float(np.clip(float(f.get("hrr_kw", 0.0)) / peak_case_hrr, 0.0, 1.2))
        keyframes.append(
            {
                "time_s": round(float(f.get("time_s", 0.0)), 4),
                "fraction": round(frac, 4),
                "fuel_scale": round(0.15 + 0.85 * ratio if ratio > 0.02 else 0.0, 4),
                "temp_scale": round(0.4 + 0.6 * ratio if ratio > 0.02 else 0.2, 4),
            }
        )

    case_emitters = _track_case_emitters(all_frames, emitters, t_end)

    return {
        "schema": "ai07.fds-mantaflow-mapping.v1",
        "source_time_s": frame_feature.get("time_s"),
        "fire_stage": frame_feature.get("fire_stage"),
        "hazard_level": frame_feature.get("hazard_level"),
        "emitters": emitters,
        "case_emitters": case_emitters,
        "flame_smoke": round(flame_smoke, 4),
        "ambient_dimming_factor": round(ambient_dimming, 4),
        "ceiling_smoke_layer": {
            "enabled": ceiling_layer_enabled,
            "z_min_m": round(float(layer_h), 4)
            if layer_h is not None
            else round(room_ceiling_z, 4),
            "z_max_m": round(room_ceiling_z, 4),
            "density": round(ceiling_smoke_density, 4),
        },
        "wind_vector_m_s": [round(wx, 4), round(wy, 4)],
        "timeline_keyframes": keyframes,
    }
