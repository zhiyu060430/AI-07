"""Run Blender in its own Python environment, exchanging only JSON/files."""

import os
from pathlib import Path
import shutil
import subprocess

from .config import SceneConfig
from .io import read_json, write_json


def resolve_blender_threads() -> int:
    for key in ("BLENDER_THREADS", "OMP_NUM_THREADS"):
        raw = os.environ.get(key, "").strip()
        if raw.isdigit() and int(raw) > 0:
            return min(128, int(raw))
    return min(16, max(2, (os.cpu_count() or 4) // 2))


def configure_cycles(bpy, scene) -> dict:
    """Configure Cycles for CUDA/OPTIX GPU when available, else multi-core CPU."""
    threads = resolve_blender_threads()
    scene.render.threads_mode = "FIXED"
    scene.render.threads = threads
    scene.cycles.device = "CPU"
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.03
    if hasattr(scene.cycles, "volume_step_rate"):
        scene.cycles.volume_step_rate = 1.5
    if hasattr(scene.cycles, "volume_max_steps"):
        scene.cycles.volume_max_steps = 256

    allow_gpu = os.environ.get("AI07_BLENDER_GPU", "auto").strip().lower()
    if allow_gpu not in {"0", "false", "no", "off", "cpu"}:
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            for backend in ("CUDA", "OPTIX"):
                try:
                    prefs.compute_device_type = backend
                    prefs.get_devices()
                except Exception:
                    continue
                gpu_devices = [d for d in prefs.devices if d.type == backend]
                if gpu_devices:
                    for d in prefs.devices:
                        d.use = d.type == backend
                    scene.cycles.device = "GPU"
                    return {
                        "device": "GPU",
                        "backend": backend,
                        "gpu_count": len(gpu_devices),
                        "threads": threads,
                    }
        except Exception:
            pass
    return {"device": "CPU", "backend": "CPU", "gpu_count": 0, "threads": threads}


def _select_scene_script(volume: Path | None, profile: dict | None) -> Path:
    if not volume:
        return Path(__file__).with_name("blender_scene.py")
    backend = (profile or {}).get("visual_backend", "fds_mantaflow")
    if backend == "fds_openvdb":
        return Path(__file__).with_name("fds_volume_scene.py")
    return Path(__file__).with_name("fds_mantaflow_scene.py")


def render_with_extras(
    config: SceneConfig,
    directory: Path,
    executable: str,
    *,
    seed: int,
    angle: float,
    weather: str,
    strength: float,
    positive: bool,
    volume: Path | None = None,
    viewpoint: str | None = None,
    profile=None,
    controls=False,
):
    resolved = shutil.which(executable) or (
        str(Path(executable).resolve()) if Path(executable).is_file() else None
    )
    if not resolved:
        raise RuntimeError("Blender not found; set --blender-exe or BLENDER_EXE")
    directory.mkdir(parents=True, exist_ok=True)
    job = directory / "job.json"
    write_json(
        job,
        {
            "config": config.to_dict(),
            "seed": seed,
            "angle": angle,
            "weather": weather,
            "strength": strength,
            "positive": positive,
            "output": str(directory.resolve()),
            "volume": str(volume.resolve()) if volume else None,
            "viewpoint": viewpoint,
            "profile": profile,
            "controls": controls,
        },
    )
    script = _select_scene_script(volume, profile)
    threads = resolve_blender_threads()
    env = dict(os.environ)
    env.setdefault("OMP_NUM_THREADS", str(threads))
    with (directory / "blender.log").open("w", encoding="utf-8") as log:
        proc = subprocess.run(
            [
                resolved,
                "--background",
                "--factory-startup",
                "--threads",
                str(threads),
                "--python",
                str(script),
                "--",
                str(job.resolve()),
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=1800,
            check=False,
        )
    if proc.returncode or not (directory / "render.json").is_file():
        raise RuntimeError(f"Blender rendering failed; inspect {directory / 'blender.log'}")
    from PIL import Image

    smoke_path = directory / "smoke_mask.png"
    smoke_mask = None
    if smoke_path.is_file():
        with Image.open(smoke_path) as sm:
            smoke_mask = sm.convert("L").copy()
    meta = read_json(directory / "render.json")
    with Image.open(directory / "rgb.png") as rgb, Image.open(directory / "mask.png") as mask:
        return rgb.convert("RGB").copy(), mask.convert("L").copy(), smoke_mask, meta


def render(
    config: SceneConfig,
    directory: Path,
    executable: str,
    *,
    seed: int,
    angle: float,
    weather: str,
    strength: float,
    positive: bool,
    volume: Path | None = None,
    viewpoint: str | None = None,
    profile=None,
    controls=False,
):
    rgb, mask, _smoke, _meta = render_with_extras(
        config,
        directory,
        executable,
        seed=seed,
        angle=angle,
        weather=weather,
        strength=strength,
        positive=positive,
        volume=volume,
        viewpoint=viewpoint,
        profile=profile,
        controls=controls,
    )
    return rgb, mask
