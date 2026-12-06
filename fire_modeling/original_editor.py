"""Run the supplied original Mantaflow script unchanged, publish native artifacts."""

import importlib
import subprocess
import time
from pathlib import Path
import numpy as np
from PIL import Image, ImageEnhance, ImageFilter
from .editor_contract import upstream, resolved_scene
from .io import write_json, sha256, new_directory
from .quality import inspect_run


def _scan_live_videos(raw: Path, repeat: int, weathers, views, frames: int, finished_videos: list):
    live_videos = list(finished_videos)
    completed = sum(len(v["timeline"]) for v in finished_videos)
    for wi, weather in enumerate(weathers):
        for vi, view in enumerate(views):
            timeline = []
            for f in range(frames):
                stem = f"v{vi}_l{wi}_f{f:03d}"
                image_file = raw / "frames/rgb" / f"{stem}.png"
                mask_files = list((raw / "frames/mask").glob(stem + "_flame_*.png"))
                if (
                    not image_file.is_file()
                    or image_file.stat().st_size == 0
                    or not mask_files
                    or mask_files[0].stat().st_size == 0
                ):
                    break
                timeline.append(
                    {
                        "time_s": f / 12,
                        "file": f"../original-{repeat}/frames/rgb/{stem}.png",
                    }
                )
            if timeline:
                completed += len(timeline)
                live_videos.append(
                    {
                        "file": None,
                        "sha256": None,
                        "mp4_ready": False,
                        "viewpoint": view,
                        "weather": weather,
                        "source_frames": frames,
                        "start_s": 0,
                        "end_s": (len(timeline) - 1) / 12,
                        "timeline": timeline,
                    }
                )
    return completed, live_videos


def _run_blender_streaming(
    cmd: list[str],
    raw: Path,
    video: Path,
    repeat: int,
    weathers,
    views,
    frames: int,
    total_frames: int,
    finished_videos: list,
    timeout: float = 1200,
) -> None:
    proc = subprocess.Popen(cmd)
    deadline = time.monotonic() + timeout
    last_completed = -1
    try:
        while True:
            ret = proc.poll()
            completed, live_videos = _scan_live_videos(
                raw, repeat, weathers, views, frames, finished_videos
            )
            if completed != last_completed and live_videos:
                last_completed = completed
                write_json(
                    video / "live-video.json",
                    {
                        "schema": "ai07.simulation-video.v1",
                        "status": "rendering",
                        "completed": completed,
                        "total": total_frames,
                        "videos": live_videos,
                    },
                )
            if ret is not None:
                if ret != 0:
                    raise subprocess.CalledProcessError(ret, cmd)
                break
            if time.monotonic() > deadline:
                proc.kill()
                proc.wait()
                raise subprocess.TimeoutExpired(cmd, timeout)
            time.sleep(0.5)
    except BaseException:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        raise


def run_original(config, root, generation, blender="blender", encode_mp4: bool = False):
    p = upstream()
    module = importlib.import_module("firephantom.physics.blender_scene")
    scene, spec = resolved_scene(config.editor_scene)
    out = new_directory(root / "render")
    (out / "images").mkdir()
    (out / "masks").mkdir()
    video = root / "video"
    video.mkdir()
    views = generation["viewpoints"]
    weathers = generation["weathers"]
    frames = generation["frame_count"]
    manifest = {
        "schema_version": 1,
        "status": "running",
        "config": config.to_dict(),
        "samples": [],
        "stages": [],
    }
    write_json(out / "config.json", config.to_dict())
    write_json(out / "manifest.json", manifest)
    combos = []
    videos = []
    start = time.monotonic()
    try:
        preview = p.layout_preview(
            scene["scenario"],
            scene["placements"],
            scene["origin_fuel"],
            origin=scene["origin"],
            cameras=scene["cameras"],
            gas_domain_override=scene["gas_domain"],
            viewpoints=views,
            lights=scene["lights"],
            simulation=scene["simulation"],
            structures=scene["structures"],
            domain=scene["domain"],
            frame_count=frames,
        )
        for repeat in range(generation["count"]):
            raw = root / f"original-{repeat}"
            raw.mkdir()
            layout = p.prepare(
                spec, scene["placements"], scene["origin_fuel"], preview["gas_domain"]
            )
            script = module.render_blender(
                spec,
                generation["wind_speed"] + repeat * generation["wind_step"],
                generation["temperature"],
                generation["humidity"],
                scene["origin_fuel"],
                render_output=str((raw / "frames").resolve()),
                layout=layout,
                viewpoints=views,
                looks=[(preview["environment"], w) for w in weathers],
                frame_count=frames,
                seed=(config.seed if generation["seed"] is None else generation["seed"]) + repeat,
                camera_overrides=scene["cameras"],
                lights=preview["lights"],
                simulation=scene["simulation"],
            )
            (raw / "scene.py").write_text(script, encoding="utf-8")
            write_json(
                root / "editor-progress.json",
                {
                    "phase": "mantaflow",
                    "repeat": repeat + 1,
                    "repeats": generation["count"],
                    "total_frames": len(views) * len(weathers) * frames * generation["count"],
                    "started": time.time(),
                },
            )
            _run_blender_streaming(
                [blender, "--background", "--factory-startup", "--python", str(raw / "scene.py")],
                raw,
                video,
                repeat,
                weathers,
                views,
                frames,
                len(views) * len(weathers) * frames * generation["count"],
                videos,
                timeout=1200,
            )
            for wi, weather in enumerate(weathers):
                for vi, view in enumerate(views):
                    index = len(combos)
                    ids = []
                    timeline = []
                    for f in range(frames):
                        stem = f"v{vi}_l{wi}_f{f:03d}"
                        image_file = raw / "frames/rgb" / f"{stem}.png"
                        mask_files = list((raw / "frames/mask").glob(stem + "_flame_*.png"))
                        if not image_file.is_file() or not mask_files:
                            raise ValueError("原版渲染缺少帧或火焰掩码，禁止图片回退")
                        with Image.open(image_file) as image, Image.open(mask_files[0]) as mask:
                            image = image.convert("RGB")
                            mask = mask.convert("L").point(lambda v: 255 if v > 40 else 0)
                            arr = np.array(mask)
                            ys, xs = np.nonzero(arr)
                            boxes = (
                                [
                                    [
                                        int(xs.min()),
                                        int(ys.min()),
                                        int(xs.max() + 1),
                                        int(ys.max() + 1),
                                    ]
                                ]
                                if len(xs)
                                else []
                            )
                            for augmentation in [None] + generation["augmentations"]:
                                sid = f"{config.scene_id}_{index:03d}_{f:03d}" + (
                                    ""
                                    if augmentation is None
                                    else "_" + str(generation["augmentations"].index(augmentation))
                                )
                                picture = image.copy()
                                if augmentation == "噪声":
                                    picture = Image.fromarray(
                                        np.uint8(
                                            np.clip(
                                                np.asarray(picture, dtype=float)
                                                + np.random.default_rng(config.seed + f).normal(
                                                    0, 5, np.asarray(picture).shape
                                                ),
                                                0,
                                                255,
                                            )
                                        )
                                    )
                                elif augmentation == "模糊":
                                    picture = picture.filter(ImageFilter.GaussianBlur(0.8))
                                elif augmentation == "光照变化":
                                    picture = ImageEnhance.Brightness(picture).enhance(0.8)
                                target = out / "images" / f"{sid}.png"
                                picture.save(target)
                                mask.save(out / "masks" / f"{sid}.png")
                                manifest["samples"].append(
                                    {
                                        "sample_id": sid,
                                        "image": f"images/{sid}.png",
                                        "mask": f"masks/{sid}.png",
                                        "sha256": sha256(target),
                                        "width": image.width,
                                        "height": image.height,
                                        "source": "classical_photometric"
                                        if augmentation
                                        else "original_mantaflow_not_fds",
                                        "seed": config.seed + repeat,
                                        "parent_id": None
                                        if augmentation is None
                                        else f"{config.scene_id}_{index:03d}_{f:03d}",
                                        "group_id": f"{config.scene_id}_{repeat}",
                                        "expected_fire": True,
                                        "boxes": boxes,
                                        "annotation_status": "pending_review",
                                        "scene_editor": {
                                            "revision": scene["revision"],
                                            "viewpoint": view,
                                        },
                                        "combo_index": index,
                                        "frame_index": f,
                                        "augmentation": augmentation,
                                        "weather": weather,
                                        "flame_area": float((arr > 0).mean()),
                                        "auto_screen_pass": float((arr > 0).mean())
                                        >= generation["min_flame_area"],
                                    }
                                )
                                ids.append(sid)
                                if augmentation is None:
                                    timeline.append(
                                        {
                                            "time_s": f / 12,
                                            "file": f"../render/images/{sid}.png",
                                            "sha256": sha256(target),
                                        }
                                    )
                                    write_json(
                                        video / "live-video.json",
                                        {
                                            "schema": "ai07.simulation-video.v1",
                                            "status": "rendering",
                                            "completed": sum(len(v["timeline"]) for v in videos)
                                            + len(timeline),
                                            "total": len(weathers)
                                            * len(views)
                                            * generation["count"]
                                            * frames,
                                            "videos": [
                                                *videos,
                                                {
                                                    "file": None,
                                                    "sha256": None,
                                                    "mp4_ready": False,
                                                    "viewpoint": view,
                                                    "weather": weather,
                                                    "source_frames": frames,
                                                    "start_s": 0,
                                                    "end_s": (len(timeline) - 1) / 12,
                                                    "timeline": list(timeline),
                                                },
                                            ],
                                        },
                                    )
                    output = video / f"camera-{index}.mp4"
                    specification = {
                        "width": image.width,
                        "height": image.height,
                        "fps": 12,
                        "root": str(video.resolve()),
                        "output": str(output.resolve()),
                        "frames": timeline,
                    }
                    write_json(video / f"encode-{index}.json", specification)
                    if encode_mp4:
                        subprocess.run(
                            [
                                blender,
                                "--background",
                                "--factory-startup",
                                "--python",
                                str(Path(__file__).with_name("video_encode.py")),
                                "--",
                                str(video / f"encode-{index}.json"),
                            ],
                            check=True,
                            timeout=180,
                        )
                        encoded_meta = {
                            "file": output.name,
                            "sha256": sha256(output),
                            "mp4_ready": True,
                        }
                    else:
                        encoded_meta = {"file": None, "sha256": None, "mp4_ready": False}
                    videos.append(
                        {
                            **encoded_meta,
                            "viewpoint": view,
                            "weather": weather,
                            "source_frames": frames,
                            "start_s": 0,
                            "end_s": (frames - 1) / 12,
                            "timeline": timeline,
                        }
                    )
                    combos.append(
                        {
                            "index": index,
                            "repeat_index": repeat,
                            "scene": preview["environment"],
                            "weather": weather,
                            "viewpoint": view,
                            "frames": frames,
                            "sample_ids": ids,
                            "video_index": index,
                        }
                    )
                    write_json(root / "editor-result.json", {"combos": combos})
                    write_json(out / "manifest.json", manifest)
        manifest["status"] = "success_candidates_only"
        manifest["stages"] = [
            {
                "name": "original_mantaflow",
                "status": "success",
                "elapsed_s": round(time.monotonic() - start, 2),
            }
        ]
        write_json(out / "manifest.json", manifest)
        write_json(out / "quality.json", inspect_run(out, manifest))
        write_json(
            video / "video.json",
            {
                "schema": "ai07.simulation-video.v1",
                "status": "success",
                "config": config.to_dict(),
                "scene_revision": scene["revision"],
                "videos": videos,
                "sampling": "原版Mantaflow逐帧模拟；每个天气独立烘焙；不是FDS三维场",
            },
        )
    except Exception as exc:
        write_json(out / "manifest.json", {**manifest, "status": "failed", "error": str(exc)})
        raise
