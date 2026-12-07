"""Render real 3D preset cover images from scene_templates.py using Blender."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fire_modeling.editor_contract import bind_config, upstream  # noqa: E402
from fire_modeling.io import write_json  # noqa: E402
from fire_modeling.scene_templates import TEMPLATES, build_template  # noqa: E402


BASE_SCENARIOS = {
    "room": ("房间火灾", "room_default", 180.0, [0.6, 0.6]),
    "forest": ("林区火灾", "forest_default", 320.0, [1.0, 1.0]),
    "industrial": ("工业区火灾", "industrial_default", 400.0, [1.0, 1.0]),
}

GROUND_SURFACE_BY_SLUG = {
    "forest": "grass_and_soil",
    "shrubland": "grass_and_soil",
    "wood-yard": "grass_and_soil",
    "outdoor-ground-fire": "grass_and_soil",
    "outdoor-woodpile-fire": "grass_and_soil",
    "forest-wide-small-flame": "grass_and_soil",
    "industrial": "weathered_pavement",
    "industrial-yard": "weathered_pavement",
    "outdoor-paved-fire": "weathered_pavement",
    "uav-testpad-fire": "experimental_pad",
}

# Overview framing for presets that don't define a custom camera, so covers show
# both the fire origin and surrounding 3D props/structures.
COVER_CAMERAS = {
    "furnished-room": {"location": [5.5, 0.45, 1.95], "target": [2.4, 2.0, 0.95], "focal_mm": 24},
    "corridor": {"location": [9.4, 1.2, 1.7], "target": [3.5, 1.2, 1.0], "focal_mm": 24},
    "warehouse": {"location": [7.5, 3.0, 2.1], "target": [2.8, 3.0, 1.0], "focal_mm": 24},
    "shrubland": {"location": [7.4, 0.8, 1.8], "target": [3.2, 3.0, 0.8], "focal_mm": 26},
    "wood-yard": {"location": [5.5, 0.6, 1.7], "target": [2.8, 2.5, 0.8], "focal_mm": 26},
    "industrial-yard": {"location": [7.5, 0.6, 2.1], "target": [3.5, 3.0, 0.9], "focal_mm": 24},
    "room": {"location": [7.4, 0.6, 2.1], "target": [2.8, 2.6, 1.0], "focal_mm": 24},
    "forest": {"location": [28.0, 11.5, 4.2], "target": [20.0, 20.0, 2.2], "focal_mm": 28},
    "industrial": {"location": [26.0, 2.5, 5.2], "target": [13.0, 8.5, 2.2], "focal_mm": 24},
}


def build_base_scenario_config(slug: str) -> dict:
    scenario, scene_id, hrr_kw, fire_size = BASE_SCENARIOS[slug]
    p = upstream()
    fuel = "植被" if scenario == "林区火灾" else "汽油" if scenario == "工业区火灾" else "木材"
    raw = {
        "schema": "ai07.editor-scene.v1",
        "revision": 1,
        "scenario": scenario,
        "origin_fuel": fuel,
        "placements": p.default_placements(scenario),
        "origin": None,
        "cameras": {},
        "gas_domain": None,
        "simulation": None,
        "structures": None,
        "domain": None,
        "lights": None,
        "viewpoints": ["侧视"],
    }
    base = {
        "scene_id": scene_id,
        "cell_size_m": 0.25 if scenario != "房间火灾" else 0.1,
        "peak_hrr_kw": hrr_kw,
        "fire_size_m": fire_size,
        "duration_s": 12.0,
        "ramp_up_s": 2.0,
        "width": 640,
        "height": 360,
        "render_samples": 32,
        "wind_m_s": 0.4 if scenario != "房间火灾" else 0.0,
        "ambient_temperature_c": 20.0,
    }
    return bind_config(base, raw).to_dict()


def build_preset_configs() -> dict[str, dict]:
    configs: dict[str, dict] = {}
    for slug in TEMPLATES:
        cfg, _ = build_template(slug)
        configs[slug] = cfg.to_dict()
    for slug in BASE_SCENARIOS:
        configs[slug] = build_base_scenario_config(slug)
    return configs


def write_synthetic_features(volume_dir: Path, cfg: dict) -> Path:
    volume_dir.mkdir(parents=True, exist_ok=True)
    hrr_kw = float(cfg.get("peak_hrr_kw", 200.0))
    lz = float(cfg.get("room_size_m", [6.0, 4.0, 3.0])[2])
    indoor = cfg.get("scene_type") == "indoor"
    frame = {
        "file": "frame-0000.npz",
        "time_s": float(cfg.get("duration_s", 12.0)) * 0.75,
        "hrr_kw": hrr_kw,
        "peak_temp_c": 780.0,
        "mean_soot_kg_m3": 0.00018 if indoor else 0.00012,
        "mean_extinction_m_inv": 0.22 if indoor else 0.08,
        "smoke_layer_height_m": max(1.4, lz * 0.68) if indoor else None,
        "room_height_m": lz,
        "active_fires": [],
        "active_fire_count": 1,
    }
    features = {
        "schema": "ai07.fds-features.v1",
        "frames": [frame],
        "summary": {"dominant_plume_tilt_xy": [0.0, 0.0]},
    }
    write_json(volume_dir / "fds_features.json", features)
    dummy_npz = volume_dir / "frame-0000.npz"
    dummy_npz.write_bytes(b"")
    return dummy_npz


def render_one(
    slug: str,
    cfg: dict,
    out_dir: Path,
    blender_exe: str,
    width: int,
    height: int,
    samples: int,
    mantaflow_resolution: int,
) -> Path:
    cfg = dict(cfg)
    cfg["width"] = width
    cfg["height"] = height
    cfg["render_samples"] = samples
    if slug in COVER_CAMERAS and isinstance(cfg.get("editor_scene"), dict):
        editor_scene = dict(cfg["editor_scene"])
        cameras = dict(editor_scene.get("cameras") or {})
        cameras["侧视"] = COVER_CAMERAS[slug]
        editor_scene["cameras"] = cameras
        cfg["editor_scene"] = editor_scene

    work_dir = out_dir / "_work" / slug
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    volume_path = write_synthetic_features(work_dir / "volume", cfg)
    ground_surface = GROUND_SURFACE_BY_SLUG.get(slug)
    profile = {
        "name": "preset-cover",
        "exposure": 0.6,
        "mantaflow_resolution": mantaflow_resolution,
        **({"ground_surface": ground_surface} if ground_surface else {}),
        **({"lighting_preset": "sunny_daylight"} if ground_surface == "experimental_pad" else {}),
    }
    viewpoints = (cfg.get("editor_scene") or {}).get("viewpoints") or ["侧视"]
    job_path = work_dir / "job.json"
    write_json(
        job_path,
        {
            "config": cfg,
            "seed": 42,
            "angle": 35.0,
            "weather": "clear",
            "strength": 1.0,
            "positive": True,
            "output": str(work_dir.resolve()),
            "volume": str(volume_path.resolve()),
            "viewpoint": viewpoints[0],
            "profile": profile,
            "controls": False,
        },
    )

    script = REPO_ROOT / "fire_modeling" / "fds_mantaflow_scene.py"
    env = dict(os.environ)
    cmd = [
        blender_exe,
        "--background",
        "--factory-startup",
        "--python",
        str(script),
        "--",
        str(job_path),
    ]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Blender failed for {slug} (exit {proc.returncode}):\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
        )

    rgb_png = work_dir / "rgb.png"
    if not rgb_png.is_file():
        raise RuntimeError(f"Missing rgb.png for {slug}")

    target_png = out_dir / f"{slug}.png"
    shutil.copy2(rgb_png, target_png)
    try:
        from PIL import Image

        with Image.open(target_png) as img:
            img.convert("RGB").save(out_dir / f"{slug}.jpg", format="JPEG", quality=90)
        target_png.unlink()
        return out_dir / f"{slug}.jpg"
    except ImportError:
        return target_png


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "web" / "src" / "assets" / "preset-covers",
    )
    parser.add_argument("--blender-exe", default="blender")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=360)
    parser.add_argument("--samples", type=int, default=32)
    parser.add_argument("--resolution", type=int, default=64)
    parser.add_argument("--only", default="", help="Comma-separated preset slugs to render")
    args = parser.parse_args()

    resolved_blender = shutil.which(args.blender_exe)
    if not resolved_blender:
        raise SystemExit(f"Blender executable not found: {args.blender_exe}")

    configs = build_preset_configs()
    selected = (
        [s.strip() for s in args.only.split(",") if s.strip()]
        if args.only
        else list(configs.keys())
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for slug in selected:
        if slug not in configs:
            raise SystemExit(f"Unknown preset slug: {slug}")
        print(f"Rendering {slug}...", flush=True)
        result = render_one(
            slug,
            configs[slug],
            args.output_dir,
            resolved_blender,
            args.width,
            args.height,
            args.samples,
            args.resolution,
        )
        print(f"  -> {result}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
