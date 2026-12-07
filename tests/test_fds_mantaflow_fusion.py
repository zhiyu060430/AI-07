"""Unit and integration tests for FDS-guided Mantaflow fusion, feature extraction,
batch FDS perturbation, dual-backend routing, smoke masks, and physics labels."""

from __future__ import annotations

import py_compile
from pathlib import Path
import numpy as np
import pytest
from PIL import Image, ImageDraw

from fire_modeling.adapters import RenderResult
from fire_modeling.blender_adapter import _select_scene_script
from fire_modeling.config import SceneConfig
from fire_modeling.dataset import export_version, publish, review
from fire_modeling.fds_features import (
    extract_case_features,
    extract_frame_features,
    map_fds_to_mantaflow,
)
from fire_modeling.fds_perturbation import generate_perturbed_configs, prepare_perturbed_fds_batch
from fire_modeling.io import read_json, sha256, write_json
from fire_modeling.synthesis_contracts import RenderProfile
from fire_modeling.volume import load_frame_features


def _synthetic_3d_fields(
    *,
    peak_temp_c=420.0,
    soot_upper=0.002,
    hrrpuv_peak=320.0,
    tilt_x_cells=1,
    add_obstruction=True,
):
    nx, ny, nz = 12, 12, 10
    coords = {
        "x": np.linspace(0.2, 2.4, nx),
        "y": np.linspace(0.2, 2.4, ny),
        "z": np.linspace(0.15, 2.85, nz),
    }
    temp = np.full((nx, ny, nz), 20.0, dtype=np.float32)
    soot = np.zeros((nx, ny, nz), dtype=np.float32)
    hrr = np.zeros((nx, ny, nz), dtype=np.float32)

    # Lower flame core at (5, 5, 1..2), upper flame core tilted in +x at (5+tilt, 5, 3..4)
    hrr[4:7, 4:7, 1:3] = hrrpuv_peak
    hrr[4 + tilt_x_cells : 7 + tilt_x_cells, 4:7, 3:5] = hrrpuv_peak * 0.65
    temp[4:7, 4:7, 1:4] = peak_temp_c
    # Upper smoke layer above z index 5 (z >= 1.65 m)
    temp[:, :, 5:] = np.maximum(temp[:, :, 5:], 135.0)
    soot[:, :, 5:] = soot_upper
    if add_obstruction:
        # FDS fills solid cells with bulk density ~1.16 kg/m3
        soot[0:2, 0:2, :] = 1.16
        temp[0:2, 0:2, :] = 20.0
    return {"temperature_c": temp, "soot_kg_m3": soot, "hrrpuv_kw_m3": hrr}, coords


def test_fds_feature_extraction_filters_solids_and_detects_layer_tilt_and_hazard():
    arrays, coords = _synthetic_3d_fields(peak_temp_c=420.0, soot_upper=0.002, tilt_x_cells=2)
    feat = extract_frame_features(
        arrays,
        coords,
        time_s=6.0,
        hrr_kw=280.0,
        hrr_growth_kw_s=12.0,
        peak_hrr_kw=300.0,
        ambient_temp_c=20.0,
        scene_type="indoor",
    )
    # Obstruction placeholder (1.16 kg/m3) must be masked out!
    assert feat["max_soot_kg_m3"] < 0.05
    assert feat["active_fire_count"] == 1
    fire = feat["active_fires"][0]
    assert fire["plume_tilt_xy"][0] > 0.1
    assert feat["smoke_layer_height_m"] is not None
    assert 1.2 <= feat["smoke_layer_height_m"] <= 2.1
    assert feat["peak_temp_c"] == pytest.approx(420.0, abs=1.0)
    assert feat["fire_stage"] == "fully_developed"
    assert feat["hazard_level"] == "high"


def test_map_fds_to_mantaflow_monotonic_and_bounded():
    low_arrays, coords = _synthetic_3d_fields(
        peak_temp_c=45.0, soot_upper=0.0, hrrpuv_peak=20.0, tilt_x_cells=0
    )
    high_arrays, _ = _synthetic_3d_fields(
        peak_temp_c=560.0, soot_upper=0.006, hrrpuv_peak=450.0, tilt_x_cells=2
    )
    cfg = SceneConfig(scene_type="indoor", room_size_m=(4.0, 4.0, 3.0)).to_dict()
    case = extract_case_features(
        [
            {"time_s": 1.0, "file": "f1.npz", "arrays": low_arrays, "coordinates": coords},
            {"time_s": 5.0, "file": "f2.npz", "arrays": high_arrays, "coordinates": coords},
        ],
        hrr_times=np.array([0.0, 1.0, 5.0]),
        hrr_values=np.array([0.0, 20.0, 620.0]),
        config=cfg,
    )
    assert case["summary"]["max_hazard_level"] == "extreme"
    m_low = map_fds_to_mantaflow(case["frames"][0], case, cfg, weather="clear")
    m_high = map_fds_to_mantaflow(case["frames"][1], case, cfg, weather="clear")
    assert m_high["emitters"][0]["fuel_amount"] > m_low["emitters"][0]["fuel_amount"]
    assert m_high["flame_smoke"] > m_low["flame_smoke"]
    assert m_high["ambient_dimming_factor"] < m_low["ambient_dimming_factor"]
    assert m_high["ceiling_smoke_layer"]["enabled"] is True
    assert len(m_high["timeline_keyframes"]) == 2


def test_dual_backend_profile_and_script_routing():
    default_profile = RenderProfile.parse().to_dict()
    assert "visual_backend" not in default_profile
    assert _select_scene_script(Path("frame.npz"), default_profile).name == "fds_mantaflow_scene.py"

    vdb_profile = RenderProfile.parse({"visual_backend": "fds_openvdb"}).to_dict()
    assert vdb_profile["visual_backend"] == "fds_openvdb"
    assert _select_scene_script(Path("frame.npz"), vdb_profile).name == "fds_volume_scene.py"
    assert _select_scene_script(None, default_profile).name == "blender_scene.py"

    with pytest.raises(ValueError, match="视觉渲染后端"):
        RenderProfile.parse({"visual_backend": "invalid"})


def test_blender_scene_scripts_compile_cleanly():
    root = Path(__file__).resolve().parents[1] / "fire_modeling"
    for name in ("fds_volume_scene.py", "fds_mantaflow_scene.py", "blender_scene.py"):
        py_compile.compile(str(root / name), doraise=True)


def test_fds_perturbation_reproducible_and_writes_batch(tmp_path):
    base = SceneConfig(scene_id="room_base", scene_type="outdoor", room_size_m=(6.0, 6.0, 4.0))
    spec = {
        "count": 4,
        "seed": 123,
        "peak_hrr_kw_range": [80, 320],
        "ramp_up_s_range": [1.0, 4.0],
        "fire_offset_x_m": [-0.8, 0.8],
        "fire_offset_y_m": [-0.8, 0.8],
        "wind_speed_range": [0.5, 5.0],
        "wind_axes": ["+x", "-y"],
        "physical_weathers": ["晴", "雨"],
    }
    first = generate_perturbed_configs(base, spec)
    second = generate_perturbed_configs(base, spec)
    assert [c["perturbations"] for c in first] == [c["perturbations"] for c in second]
    assert len({c["perturbations"]["peak_hrr_kw"] for c in first}) == 4
    assert {c["perturbations"]["physical_weather"] for c in first} == {"晴", "雨"}

    manifest = prepare_perturbed_fds_batch(base, spec, tmp_path / "batch")
    assert manifest["count"] == 4
    assert (tmp_path / "batch/perturbation_manifest.json").is_file()
    for case in manifest["cases"]:
        assert (tmp_path / "batch" / case["fds_input"]).is_file()


def test_legacy_npz_on_the_fly_feature_extraction(tmp_path):
    arrays, coords = _synthetic_3d_fields()
    npz = tmp_path / "frame-0001.npz"
    np.savez_compressed(npz, **arrays, **{k + "_m": v for k, v in coords.items()})
    frame, case = load_frame_features(npz, SceneConfig().to_dict())
    assert case is None
    assert frame["active_fire_count"] == 1
    assert frame["hazard_level"] in {"medium", "high", "extreme"}


def test_video_and_dataset_export_preserve_fire_only_and_emit_smoke_and_physics(
    tmp_path, monkeypatch
):
    from fire_modeling import video

    c = SceneConfig(width=64, height=64)
    volume = tmp_path / "physics/volume"
    volume.mkdir(parents=True)
    frames = []
    for i in range(2):
        path = volume / f"{i}.npz"
        path.write_bytes(bytes([i + 1]))
        frames.append(
            {
                "time_s": float(i + 1),
                "file": path.name,
                "sha256": sha256(path),
                "max_hrrpuv_kw_m3": 120.0,
                "fds_physics": {
                    "time_s": float(i + 1),
                    "hrr_kw": 180.0,
                    "peak_temp_c": 380.0,
                    "smoke_layer_height_m": 1.65,
                    "fire_stage": "growth",
                    "hazard_level": "high",
                    "active_fire_count": 1,
                },
            }
        )
    write_json(
        volume / "volume.json",
        {"schema": "ai07.fds-volume.v1", "status": "success", "frames": frames},
    )
    write_json(
        tmp_path / "physics/handoff.json",
        {"config": c.to_dict(), "volume_sha256": sha256(volume / "volume.json")},
    )

    class GuidedEngine:
        def render(self, request):
            rgb = Image.new("RGB", (64, 64), (30 + int(request.volume.stem) * 10, 40, 50))
            mask = Image.new("L", (64, 64), 0)
            ImageDraw.Draw(mask).rectangle((20, 20, 40, 45), fill=255)
            smoke = Image.new("L", (64, 64), 0)
            ImageDraw.Draw(smoke).rectangle((10, 5, 50, 30), fill=200)
            return RenderResult(rgb, mask, "fds_guided_mantaflow", smoke_mask=smoke)

    def fake_encode(args, **kw):
        spec = read_json(Path(args[-1]))
        Path(spec["output"]).write_bytes(b"fake-mp4" * 20)

    monkeypatch.setattr(video.subprocess, "run", fake_encode)
    video.render_video(c, tmp_path, renderer=GuidedEngine())

    run_dir = tmp_path / "video"
    manifest = read_json(run_dir / "manifest.json")
    assert all(s["source"] == "fds_guided_mantaflow" for s in manifest["samples"])
    assert all(s["fds_physics"]["hazard_level"] == "high" for s in manifest["samples"])
    assert all(s.get("smoke_mask") and len(s["smoke_boxes"]) == 1 for s in manifest["samples"])

    # Approve and publish -> export: COCO/YOLO remain single-class fire, plus physics_labels.json & masks_smoke/
    for s in manifest["samples"]:
        review(run_dir, s["sample_id"], "tester", "approved")
    ver_dir = tmp_path / "published"
    publish(run_dir, ver_dir, "v-fusion-test")
    exp_dir = tmp_path / "exported"
    export_version(ver_dir, exp_dir)

    coco = read_json(exp_dir / "coco.json")
    assert coco["categories"] == [{"id": 1, "name": "fire"}]
    physics = read_json(exp_dir / "physics_labels.json")
    assert physics["count"] == 2
    assert physics["samples"][0]["fds_physics"]["smoke_layer_height_m"] == 1.65
    assert (exp_dir / physics["samples"][0]["smoke_mask"]).is_file()


def test_blender_threads_and_cycles_gpu_auto_selection(monkeypatch):
    from types import SimpleNamespace
    from fire_modeling.blender_adapter import configure_cycles, resolve_blender_threads

    monkeypatch.setenv("BLENDER_THREADS", "12")
    assert resolve_blender_threads() == 12
    monkeypatch.delenv("BLENDER_THREADS", raising=False)
    monkeypatch.setenv("OMP_NUM_THREADS", "8")
    assert resolve_blender_threads() == 8

    # Simulate a Cycles CUDA GPU available
    gpu_dev = SimpleNamespace(type="CUDA", use=False)
    cpu_dev = SimpleNamespace(type="CPU", use=True)
    prefs = SimpleNamespace(
        compute_device_type="NONE",
        devices=[gpu_dev, cpu_dev],
        get_devices=lambda: None,
    )
    fake_bpy = SimpleNamespace(
        context=SimpleNamespace(
            preferences=SimpleNamespace(addons={"cycles": SimpleNamespace(preferences=prefs)})
        )
    )
    fake_scene = SimpleNamespace(
        render=SimpleNamespace(threads_mode="AUTO", threads=1),
        cycles=SimpleNamespace(
            device="CPU",
            use_adaptive_sampling=False,
            adaptive_threshold=0.1,
            volume_step_rate=1.0,
            volume_max_steps=1024,
        ),
    )
    monkeypatch.setenv("AI07_BLENDER_GPU", "1")
    info = configure_cycles(fake_bpy, fake_scene)
    assert info["device"] == "GPU" and info["backend"] == "CUDA" and info["threads"] == 8
    assert fake_scene.cycles.device == "GPU"
    assert gpu_dev.use is True and cpu_dev.use is False
    assert fake_scene.cycles.use_adaptive_sampling is True

    # Forced CPU mode falls back cleanly
    monkeypatch.setenv("AI07_BLENDER_GPU", "0")
    info_cpu = configure_cycles(fake_bpy, fake_scene)
    assert info_cpu["device"] == "CPU" and fake_scene.cycles.device == "CPU"


def test_smoke_layer_detection_skips_solid_ceiling_slab():
    arrays, coords = _synthetic_3d_fields(
        peak_temp_c=380.0, soot_upper=0.0015, add_obstruction=False
    )
    # Top 2 z-slices completely filled by an indoor ceiling OBST (soot ~ 1.16 kg/m3, temp = 20 C).
    arrays["soot_kg_m3"][:, :, -2:] = 1.16
    arrays["temperature_c"][:, :, -2:] = 20.0
    feat = extract_frame_features(
        arrays,
        coords,
        time_s=8.0,
        hrr_kw=120.0,
        peak_hrr_kw=150.0,
        ambient_temp_c=20.0,
        scene_type="indoor",
    )
    assert feat["room_height_m"] < float(coords["z"][-1])
    assert feat["smoke_layer_height_m"] is not None
    assert feat["smoke_layer_height_m"] < feat["room_height_m"] - 0.15
    cfg = SceneConfig(scene_type="indoor", room_size_m=(4.0, 4.0, 3.0)).to_dict()
    mapping = map_fds_to_mantaflow(feat, None, cfg, weather="clear")
    assert mapping["ceiling_smoke_layer"]["enabled"] is True
    assert mapping["ceiling_smoke_layer"]["z_max_m"] == pytest.approx(
        feat["room_height_m"], abs=1e-3
    )


def test_case_emitters_track_footprint_growth_and_secondary_spread():
    f0_arr, coords = _synthetic_3d_fields(peak_temp_c=20.0, soot_upper=0.0, hrrpuv_peak=0.0)
    f1_arr, _ = _synthetic_3d_fields(peak_temp_c=240.0, soot_upper=0.0002, hrrpuv_peak=60.0)
    f2_arr, _ = _synthetic_3d_fields(peak_temp_c=480.0, soot_upper=0.002, hrrpuv_peak=360.0)
    # Add a secondary fire zone far from the primary burner only on frame 2.
    f2_arr["hrrpuv_kw_m3"][9:11, 9:11, 1:3] = 280.0
    cfg = SceneConfig(scene_type="indoor", room_size_m=(4.0, 4.0, 3.0)).to_dict()
    case = extract_case_features(
        [
            {"time_s": 0.0, "file": "f0.npz", "arrays": f0_arr, "coordinates": coords},
            {"time_s": 2.0, "file": "f1.npz", "arrays": f1_arr, "coordinates": coords},
            {"time_s": 10.0, "file": "f2.npz", "arrays": f2_arr, "coordinates": coords},
        ],
        hrr_times=np.array([0.0, 2.0, 10.0]),
        hrr_values=np.array([0.0, 40.0, 320.0]),
        config=cfg,
    )
    mapping = map_fds_to_mantaflow(case["frames"][2], case, cfg, weather="clear")
    zones = mapping["case_emitters"]
    assert len(zones) == 2
    primary, secondary = zones[0], zones[1]
    assert "footprint_xy" in primary and primary["emitter_height_m"] <= 0.12
    # Primary zone grows from off -> small -> full
    assert primary["keyframes"][0]["fuel_scale"] == 0.0
    assert primary["keyframes"][1]["scale_xy"][0] < primary["keyframes"][2]["scale_xy"][0]
    # Secondary zone is inactive on frames 0 and 1, then activates on frame 2
    assert secondary["keyframes"][0]["active"] is False
    assert secondary["keyframes"][1]["active"] is False
    assert secondary["keyframes"][1]["fuel_scale"] == 0.0
    assert secondary["keyframes"][2]["active"] is True
    assert secondary["keyframes"][2]["fuel_scale"] > 0.0


def test_ignited_combustible_object_burns_top_and_sides():
    from fire_modeling.editor_contract import bind_config, editor_fds_input

    base = SceneConfig(scene_id="table_test", scene_type="indoor", duration_s=10.0).to_dict()
    raw_scene = {
        "scenario": "房间火灾",
        "origin_fuel": "木材",
        "origin": [1.5, 1.5, 0.2],
        "placements": [
            {
                "asset_id": "wooden_crate_01",
                "name": "木桌",
                "x": 1.5,
                "y": 1.5,
                "z": 0.4,
                "yaw": 0.0,
                "fuel_type": "木材",
                "ignition": True,
                "size": [1.2, 0.8, 0.75],
            }
        ],
        "viewpoints": ["侧视"],
    }
    cfg = bind_config(base, raw_scene)
    deck = editor_fds_input(cfg)
    ign_line = next(line for line in deck.splitlines() if "SURF_IDS='IGNITION_" in line)
    assert "SURF_IDS='IGNITION_" in ign_line
    # Top and all four sides share the ignition surface so flames wrap from base/legs upward.
    surf_name = ign_line.split("SURF_IDS='", 1)[1].split("'", 1)[0]
    assert f"SURF_IDS='{surf_name}','{surf_name}','INERT'" in ign_line


def test_match_emitter_to_fuels_attaches_to_burning_object_only():
    from fire_modeling.fds_mantaflow_scene import _match_emitter_to_fuels

    fuels = [
        {
            "index": 0,
            "name": "盆栽",
            "lo": [1.11, 0.95, 0.735],
            "hi": [1.61, 1.45, 1.235],
            "center": [1.36, 1.20, 0.985],
            "size": [0.5, 0.5, 0.5],
        },
        {
            "index": 1,
            "name": "沙发",
            "lo": [0.50, 2.10, 0.0],
            "hi": [2.70, 3.00, 0.80],
            "center": [1.60, 2.55, 0.40],
            "size": [2.2, 0.9, 0.8],
        },
        {
            "index": 2,
            "name": "木桌",
            "lo": [0.625, 0.905, 0.0],
            "hi": [1.825, 1.605, 0.75],
            "center": [1.225, 1.255, 0.375],
            "size": [1.2, 0.7, 0.75],
        },
    ]

    # Table burning with plume reaching above the potted plant: only table should match.
    table_emitter = {
        "location": [1.2662, 1.2476, 0.06],
        "bounds_m": [0.3125, 2.1875, 0.5625, 1.9375, 0.0, 1.3125],
    }
    matched = _match_emitter_to_fuels(table_emitter, fuels)
    assert [f["name"] for f in matched] == ["木桌"]

    # Elevated ignition on the potted plant itself should match the plant.
    plant_emitter = {
        "location": [1.36, 1.20, 0.76],
        "bounds_m": [1.05, 1.65, 0.90, 1.50, 0.70, 1.55],
    }
    matched_plant = _match_emitter_to_fuels(plant_emitter, fuels)
    assert [f["name"] for f in matched_plant] == ["盆栽"]

    # Open-floor fire away from furniture should return empty (falls back to cylinder).
    floor_emitter = {
        "location": [5.0, 4.5, 0.06],
        "bounds_m": [4.6, 5.4, 4.1, 4.9, 0.0, 1.1],
    }
    assert _match_emitter_to_fuels(floor_emitter, fuels) == []


def test_smoke_layer_detection_ignores_single_plane_turbulent_dip():
    arrays, coords = _synthetic_3d_fields(
        peak_temp_c=380.0, soot_upper=0.002, add_obstruction=False
    )
    # Introduce a single-slice turbulent dip inside the upper hot smoke layer (~2.0m).
    mid_k = int(np.argmin(np.abs(coords["z"] - 2.0)))
    arrays["temperature_c"][:, :, mid_k] = 20.0
    arrays["soot_kg_m3"][:, :, mid_k] = 0.0
    feat = extract_frame_features(
        arrays,
        coords,
        time_s=7.0,
        hrr_kw=120.0,
        peak_hrr_kw=150.0,
        ambient_temp_c=20.0,
        scene_type="indoor",
    )
    assert feat["smoke_layer_height_m"] is not None
    assert feat["smoke_layer_height_m"] < 1.85


def test_map_fds_to_mantaflow_smooths_transient_layer_height_spikes():
    cfg = SceneConfig(scene_type="indoor", room_size_m=(4.0, 4.0, 3.0)).to_dict()
    raw_heights = [2.75, 2.75, 2.75, 0.50, 0.65, 0.75, 1.75, 0.75, 0.75, 0.75]
    frames = [
        {
            "time_s": i * 0.5,
            "hrr_kw": 95.0,
            "peak_temp_c": 220.0,
            "mean_soot_kg_m3": 0.0002,
            "mean_extinction_m_inv": 0.02,
            "smoke_layer_height_m": h,
            "room_height_m": 2.75,
            "active_fires": [],
            "fire_stage": "steady",
            "hazard_level": "medium",
        }
        for i, h in enumerate(raw_heights)
    ]
    case = {"frames": frames, "summary": {"dominant_plume_tilt_xy": [0.0, 0.0]}}
    dimmings = [
        map_fds_to_mantaflow(f, case, cfg, weather="clear")["ambient_dimming_factor"]
        for f in frames
    ]
    max_step = max(abs(b - a) for a, b in zip(dimmings, dimmings[1:]))
    assert max_step < 0.08
    # The single-frame 1.75m spike at index 6 should not cause a bright flash above neighbors.
    assert dimmings[6] <= max(dimmings[5], dimmings[7]) + 0.02
