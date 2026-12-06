"""Controlled batch parameter perturbation for FDS scenario generation.

Generates reproducible Latin-Hypercube perturbed FDS configurations (fire
position, HRR, ramp-up, wind speed/axis, ambient temperature/humidity, weather),
validating grid alignment and obstacle clearance before writing or solving.
"""

from __future__ import annotations

from dataclasses import replace
import math
from pathlib import Path
import numpy as np

from .config import SceneConfig
from .io import new_directory, sha256, write_json
from .physics import fds_input, run_fds

SCHEMA = "ai07.fds-perturbation.v1"
ALLOWED_WIND_AXES = ("+x", "-x", "+y", "-y")
ALLOWED_WEATHERS = ("晴", "雨")


def _parse_range(value, default_val: float, name: str) -> tuple[float, float]:
    if value is None:
        return (float(default_val), float(default_val))
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"扰动区间 {name} 必须为二元数组 [min, max]")
    lo, hi = float(value[0]), float(value[1])
    if not (math.isfinite(lo) and math.isfinite(hi)) or lo > hi:
        raise ValueError(f"扰动区间 {name} 范围无效")
    return (lo, hi)


def _lhs(n: int, lo: float, hi: float, rng: np.random.Generator) -> list[float]:
    if abs(hi - lo) < 1e-12:
        return [lo] * n
    bins = np.arange(n, dtype=np.float64)
    u = (bins + rng.uniform(0.0, 1.0, size=n)) / n
    rng.shuffle(u)
    return [float(lo + val * (hi - lo)) for val in u]


def _snap(value: float, step: float, lo: float, hi: float) -> float:
    snapped = round(value / step) * step
    return float(min(max(snapped, lo), hi))


def generate_perturbed_configs(base: SceneConfig, spec: dict | None = None) -> list[dict]:
    base.validate()
    s = dict(spec or {})
    count = int(s.get("count", 4))
    if not 1 <= count <= 64:
        raise ValueError("扰动工况数量需在 1 至 64 之间")
    seed = int(s.get("seed", base.seed))
    rng = np.random.default_rng(seed)

    hrr_lo, hrr_hi = _parse_range(s.get("peak_hrr_kw_range"), base.peak_hrr_kw, "peak_hrr_kw_range")
    ramp_lo, ramp_hi = _parse_range(s.get("ramp_up_s_range"), base.ramp_up_s, "ramp_up_s_range")
    dx_lo, dx_hi = _parse_range(s.get("fire_offset_x_m"), 0.0, "fire_offset_x_m")
    dy_lo, dy_hi = _parse_range(s.get("fire_offset_y_m"), 0.0, "fire_offset_y_m")
    temp_lo, temp_hi = _parse_range(
        s.get("ambient_temperature_c_range"),
        base.ambient_temperature_c,
        "ambient_temperature_c_range",
    )
    hum_lo, hum_hi = _parse_range(
        s.get("humidity_pct_range"), base.ambient_relative_humidity_pct, "humidity_pct_range"
    )
    wind_lo, wind_hi = _parse_range(
        s.get("wind_speed_range"), abs(base.wind_m_s), "wind_speed_range"
    )

    wind_axes = list(s.get("wind_axes") or [f"{'-' if base.wind_m_s < 0 else '+'}{base.wind_axis}"])
    if any(a not in ALLOWED_WIND_AXES for a in wind_axes):
        raise ValueError("风向列表仅支持 +x, -x, +y, -y")
    weathers = list(s.get("physical_weathers") or [base.physical_weather])
    if any(w not in ALLOWED_WEATHERS for w in weathers):
        raise ValueError("FDS 物理天气仅支持 晴 / 雨")

    hrr_samples = _lhs(count, hrr_lo, hrr_hi, rng)
    ramp_samples = _lhs(count, ramp_lo, ramp_hi, rng)
    dx_samples = _lhs(count, dx_lo, dx_hi, rng)
    dy_samples = _lhs(count, dy_lo, dy_hi, rng)
    temp_samples = _lhs(count, temp_lo, temp_hi, rng)
    hum_samples = _lhs(count, hum_lo, hum_hi, rng)
    wind_samples = _lhs(count, wind_lo, wind_hi, rng)

    lx, ly, _lz = base.room_size_m
    fw, fd = base.fire_size_m
    step = base.cell_size_m
    min_x, max_x = fw / 2 + step, lx - fw / 2 - step
    min_y, max_y = fd / 2 + step, ly - fd / 2 - step

    cases = []
    for i in range(count):
        weather = weathers[i % len(weathers)]
        axis_spec = wind_axes[i % len(wind_axes)]
        wind_sign = -1.0 if axis_spec.startswith("-") else 1.0
        wind_axis = axis_spec[-1]
        wind_val = 0.0 if base.scene_type == "indoor" else round(wind_sign * wind_samples[i], 3)

        candidate = None
        last_error = None
        for attempt in range(16):
            off_x = dx_samples[i] if attempt == 0 else float(rng.uniform(dx_lo, dx_hi))
            off_y = dy_samples[i] if attempt == 0 else float(rng.uniform(dy_lo, dy_hi))
            cx = _snap(base.fire_center_m[0] + off_x, step, min_x, max_x)
            cy = _snap(base.fire_center_m[1] + off_y, step, min_y, max_y)
            editor_scene = None
            if base.editor_scene is not None:
                editor_scene = {
                    **base.editor_scene,
                    "origin": [cx, cy, float(base.editor_scene["origin"][2])],
                }
            ramp = round(min(max(ramp_samples[i], 0.5), base.duration_s - 0.5), 3)
            trial = replace(
                base,
                scene_id=f"{base.scene_id}_p{i:03d}",
                fire_center_m=(cx, cy),
                peak_hrr_kw=round(hrr_samples[i], 3),
                ramp_up_s=ramp,
                ambient_temperature_c=round(temp_samples[i], 2),
                ambient_relative_humidity_pct=round(hum_samples[i], 2),
                wind_m_s=wind_val,
                wind_axis=wind_axis,
                physical_weather=weather,
                rain_mm_h=base.rain_mm_h
                if (weather == "雨" and base.rain_mm_h > 0)
                else (5.0 if weather == "雨" else 0.0),
                seed=seed + i,
                editor_scene=editor_scene,
            )
            try:
                trial.validate()
                fds_input(trial)
                candidate = trial
                break
            except ValueError as exc:
                last_error = exc
        if candidate is None:
            raise ValueError(f"第 {i + 1} 个扰动工况无法找到合法火源位置：{last_error}")

        cases.append(
            {
                "index": i,
                "case_id": candidate.scene_id,
                "config": candidate,
                "perturbations": {
                    "fire_center_m": list(candidate.fire_center_m),
                    "peak_hrr_kw": candidate.peak_hrr_kw,
                    "ramp_up_s": candidate.ramp_up_s,
                    "ambient_temperature_c": candidate.ambient_temperature_c,
                    "ambient_relative_humidity_pct": candidate.ambient_relative_humidity_pct,
                    "wind_m_s": candidate.wind_m_s,
                    "wind_axis": candidate.wind_axis,
                    "physical_weather": candidate.physical_weather,
                },
            }
        )
    return cases


def prepare_perturbed_fds_batch(
    base: SceneConfig,
    spec: dict | None,
    output: Path,
    *,
    run_fds_solver: bool = False,
    fds_exe: str = "fds",
) -> dict:
    root = new_directory(output)
    cases = generate_perturbed_configs(base, spec)
    records = []
    for item in cases:
        cfg: SceneConfig = item["config"]
        case_dir = root / item["case_id"]
        case_dir.mkdir(parents=True, exist_ok=True)
        write_json(case_dir / "config.json", cfg.to_dict())
        fds_path = case_dir / f"{cfg.scene_id}.fds"
        fds_path.write_text(fds_input(cfg), encoding="utf-8")
        entry = {
            "index": item["index"],
            "case_id": item["case_id"],
            "directory": item["case_id"],
            "fds_input": f"{item['case_id']}/{fds_path.name}",
            "fds_sha256": sha256(fds_path),
            "perturbations": item["perturbations"],
            "status": "prepared",
        }
        if run_fds_solver:
            physics_dir = case_dir / "physics"
            physics_dir.mkdir()
            hrr_csv = run_fds(cfg, physics_dir, fds_exe)
            from .volume import export_volume

            vol_report = export_volume(physics_dir, cfg.output_frames, config=cfg.to_dict())
            write_json(
                physics_dir / "handoff.json",
                {
                    "status": "success",
                    "config": cfg.to_dict(),
                    "hrr_csv": hrr_csv.name,
                    "sha256": sha256(hrr_csv),
                    "volume_manifest": "volume/volume.json",
                    "volume_sha256": sha256(physics_dir / "volume/volume.json"),
                },
            )
            entry["status"] = "solved"
            entry["hrr_csv"] = f"{item['case_id']}/physics/{hrr_csv.name}"
            entry["features_file"] = (
                f"{item['case_id']}/physics/volume/{vol_report['features_file']}"
            )
        records.append(entry)
    manifest = {
        "schema": SCHEMA,
        "base_scene_id": base.scene_id,
        "count": len(records),
        "solved": run_fds_solver,
        "spec": dict(spec or {}),
        "cases": records,
    }
    write_json(root / "perturbation_manifest.json", manifest)
    return manifest
