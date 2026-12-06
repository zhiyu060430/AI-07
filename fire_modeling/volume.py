"""Lossless FDS 3D slices -> bounded NPZ contract -> Blender/OpenVDB.

Raw SI/solver units remain unchanged; appearance transfer happens in the renderer.
"""

from pathlib import Path
import numpy as np
from .io import read_json, write_json, sha256, resolve_artifact

SCHEMA = "ai07.fds-volume.v1"
QUANTITIES = {
    "temperature_c": "TEMPERATURE",
    "soot_kg_m3": "SOOT DENSITY",
    "hrrpuv_kw_m3": "HRRPUV",
}


def validate_arrays(arrays, coordinates):
    shape = tuple(len(coordinates[k]) for k in ("x", "y", "z"))
    if min(shape) < 2 or np.prod(shape) > 160000:
        raise ValueError("三维网格尺寸超限或为空")
    for axis in coordinates.values():
        delta = np.diff(axis)
        if (
            not np.isfinite(axis).all()
            or (delta <= 0).any()
            or not np.allclose(delta, delta[0], rtol=1e-4, atol=1e-6)
        ):
            raise ValueError("体积坐标必须有限、递增、均匀")
    steps = [float(np.diff(coordinates[k])[0]) for k in ("x", "y", "z")]
    if not np.allclose(steps, steps[0], rtol=1e-4, atol=1e-6):
        raise ValueError("当前OpenVDB交接仅支持等距立方网格")
    for key in QUANTITIES:
        value = arrays[key]
        if value.shape != shape or not np.isfinite(value).all():
            raise ValueError("体积数据形状或有限性校验失败")
        if key != "temperature_c" and value.min() < -1e-7:
            raise ValueError("烟炱/热释放率不可为负")
    return shape


FDS_RENDER_ROUTES = {"fds_guided_mantaflow", "fds_openvdb_volume"}


def export_volume(directory: Path, frame_count=None, config: dict | None = None):
    import fdsreader
    from .fds_features import extract_case_features
    from .physics import read_hrr

    execution = read_json(directory / "execution.json")
    if execution.get("status") != "success":
        raise ValueError("FDS未成功，不可导出体积")
    fdsreader.settings.ENABLE_CACHING = False
    sim = fdsreader.Simulation(str(directory))
    fields = {}
    coordinates = times = None
    for key, quantity in QUANTITIES.items():
        matches = [
            s for s in sim.slices if s.orientation == 0 and s.quantity.name.upper() == quantity
        ]
        if len(matches) != 1:
            raise ValueError(f"需要唯一完整三维场：{quantity}")
        slc = matches[0]
        value, coords = slc.to_global(return_coordinates=True)
        if value.ndim != 4 or value.size > 20000000:
            raise ValueError("体积场维度或时空预算超限")
        if coordinates is not None and (
            not np.array_equal(times, slc.times)
            or any(not np.allclose(coords[k], coordinates[k]) for k in coords)
        ):
            raise ValueError("各物理场的时间/空间坐标未对齐")
        fields[key] = value
        coordinates = coords
        times = np.asarray(slc.times)
    out = directory / "volume"
    out.mkdir(exist_ok=True)
    frames = []
    feature_inputs = []
    indices = np.unique(
        np.linspace(0, len(times) - 1, min(frame_count or 41, len(times))).astype(int)
    )
    for i in indices:
        arrays = {key: np.asarray(value[i], dtype=np.float32) for key, value in fields.items()}
        shape = validate_arrays(arrays, coordinates)
        path = out / f"frame-{i:04d}.npz"
        np.savez_compressed(path, **arrays, **{k + "_m": v for k, v in coordinates.items()})
        heat = np.maximum(arrays["hrrpuv_kw_m3"], 0)
        weight = float(heat.sum())
        centroid = (
            [
                float(
                    (
                        heat.sum(axis=tuple(j for j in range(3) if j != axis)) * coordinates[key]
                    ).sum()
                    / weight
                )
                for axis, key in enumerate(("x", "y", "z"))
            ]
            if weight > 1e-9
            else None
        )
        feature_inputs.append(
            {
                "time_s": float(times[i]),
                "file": path.name,
                "arrays": arrays,
                "coordinates": coordinates,
            }
        )
        frames.append(
            {
                "time_s": float(times[i]),
                "file": path.name,
                "sha256": sha256(path),
                "max_hrrpuv_kw_m3": float(arrays["hrrpuv_kw_m3"].max()),
                "combustion_centroid_m": centroid,
            }
        )
    hrr_times = hrr_values = None
    input_name = execution.get("input")
    if input_name:
        hrr_csv = directory / f"{Path(input_name).stem}_hrr.csv"
        if hrr_csv.is_file():
            hrr_times, hrr_values = read_hrr(hrr_csv)
    cfg = config
    if cfg is None and (directory.parent / "config.json").is_file():
        cfg = read_json(directory.parent / "config.json")
    features_report = extract_case_features(
        feature_inputs, hrr_times=hrr_times, hrr_values=hrr_values, config=cfg
    )
    features_path = out / "fds_features.json"
    write_json(features_path, features_report)
    for frame_entry, feat in zip(frames, features_report["frames"], strict=True):
        frame_entry["fds_physics"] = {
            "time_s": feat["time_s"],
            "hrr_kw": feat["hrr_kw"],
            "peak_temp_c": feat["peak_temp_c"],
            "smoke_layer_height_m": feat["smoke_layer_height_m"],
            "fire_stage": feat["fire_stage"],
            "hazard_level": feat["hazard_level"],
            "active_fire_count": feat["active_fire_count"],
        }
    report = {
        "schema": SCHEMA,
        "status": "success",
        "axis_order": "XYZ",
        "shape": list(shape),
        "quantities": QUANTITIES,
        "frames": frames,
        "features_file": features_path.name,
        "features_sha256": sha256(features_path),
        "limitation": "真实FDS三维场；光学传递函数未物理标定，网格插值不会增加求解精度。",
    }
    write_json(out / "volume.json", report)
    return report


def load_frame_features(volume_path: Path, config: dict | None = None) -> tuple[dict, dict | None]:
    """Load extracted FDS frame features; compute on-the-fly for legacy NPZ cases."""
    from .fds_features import extract_frame_features

    volume_dir = volume_path.parent
    features_path = volume_dir / "fds_features.json"
    if features_path.is_file():
        case_features = read_json(features_path)
        for frame in case_features.get("frames", []):
            if frame.get("file") == volume_path.name:
                return frame, case_features
    with np.load(volume_path, allow_pickle=False) as data:
        arrays = {
            "temperature_c": np.array(data["temperature_c"], dtype=np.float32),
            "soot_kg_m3": np.array(data["soot_kg_m3"], dtype=np.float32),
            "hrrpuv_kw_m3": np.array(data["hrrpuv_kw_m3"], dtype=np.float32),
        }
        coords = {k: np.array(data[k + "_m"], dtype=np.float64) for k in ("x", "y", "z")}
    cfg = config or {}
    time_s = 0.0
    if (volume_dir / "volume.json").is_file():
        for entry in read_json(volume_dir / "volume.json").get("frames", []):
            if entry.get("file") == volume_path.name:
                time_s = float(entry.get("time_s", 0.0))
                break
    frame = extract_frame_features(
        arrays,
        coords,
        time_s,
        peak_hrr_kw=float(cfg.get("peak_hrr_kw", 100.0)),
        ambient_temp_c=float(cfg.get("ambient_temperature_c", 20.0)),
        scene_type=str(cfg.get("scene_type", "indoor")),
    )
    frame["file"] = volume_path.name
    return frame, None


def select_frame(directory: Path, time_s: float):
    report = read_json(directory / "volume.json")
    if report.get("schema") != SCHEMA or report.get("status") != "success":
        raise ValueError("不支持或不完整的体积交接")
    frames = report["frames"]
    if not frames or not frames[0]["time_s"] <= time_s <= frames[-1]["time_s"]:
        raise ValueError("请求时间不在体积求解覆盖范围内")
    entry = min(frames, key=lambda f: abs(f["time_s"] - time_s))
    path = resolve_artifact(directory, entry["file"])
    if sha256(path) != entry["sha256"]:
        raise ValueError("FDS三维场校验失败")
    return path, entry


def validate_volume_run(root: Path, config: dict):
    """Completion gate: source hashes, actual renderer, lineage and image integrity."""
    physics = root.parent / "physics"
    handoff = read_json(physics / "handoff.json")
    from .config import SceneConfig

    if SceneConfig.from_dict(handoff["config"]) != SceneConfig.from_dict(config):
        raise ValueError("求解与渲染场景配置不一致")
    if (
        handoff.get("status") != "success"
        or sha256(resolve_artifact(physics, handoff["hrr_csv"])) != handoff["sha256"]
    ):
        raise ValueError("FDS源交接未通过")
    volume = resolve_artifact(physics, handoff["volume_manifest"])
    if sha256(volume) != handoff["volume_sha256"]:
        raise ValueError("三维场清单校验失败")
    manifest = read_json(root / "manifest.json")
    for sample in manifest["samples"]:
        if sha256(resolve_artifact(root, sample["image"])) != sample["sha256"]:
            raise ValueError("图像校验失败")
        entry = sample.get("physical_volume")
        if not entry or entry.get("backend") != "FDS":
            raise ValueError("缺少FDS三维场来源")
        _, actual = select_frame(volume.parent, entry["time_s"])
        if actual["sha256"] != entry["sha256"]:
            raise ValueError("样本物理场来源不一致")
        if sample["parent_id"] is None:
            index = manifest["samples"].index(sample)
            # The enhanced manifest retains all original rows before its children.
            info = read_json(root.parent / "render/blender" / f"{index:05d}" / "render.json")
            if (
                info.get("route") not in FDS_RENDER_ROUTES
                or info.get("physical_backend") != "FDS"
            ):
                raise ValueError("禁止将参数化回退标记为三维场渲染成功")
