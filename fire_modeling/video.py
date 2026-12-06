"""Fixed-camera FDS videos and the same source frames as dataset candidates."""

from pathlib import Path
import os
import shutil
import subprocess
import time
import json
import hashlib
from .adapters import RenderRequest, create_renderer
from .io import read_json, write_json, sha256, resolve_artifact
from .volume import FDS_RENDER_ROUTES, select_frame
from .config import SceneConfig
from .synthesis_contracts import RenderProfile


def playback_metadata(item, fps=12):
    """Mirror video_encode's frame boundaries; keep solver time independent."""
    rows = item["timeline"]
    start = rows[0]["time_s"]
    end = max(2, round((rows[-1]["time_s"] - start) * fps) + 1)
    timeline = []
    for i, row in enumerate(rows):
        first = round((row["time_s"] - start) * fps)
        last = round((rows[i + 1]["time_s"] - start) * fps) if i + 1 < len(rows) else end
        timeline.append({**row, "playback_start_s": first / fps, "encoded": last > first})
    return {**item, "fps": fps, "playback_duration_s": end / fps, "timeline": timeline}


def _resolve_blender(blender: str = "blender") -> str | None:
    candidates = [
        blender,
        os.environ.get("BLENDER_BIN", ""),
        os.environ.get("BLENDER_EXE", ""),
        "blender",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        found = shutil.which(candidate)
        if found:
            return found
        path = Path(candidate)
        if path.is_file():
            return str(path.resolve())
    return None


def _resolve_ffmpeg() -> str | None:
    candidates = [
        os.environ.get("FFMPEG_BIN", ""),
        os.environ.get("FFMPEG_EXE", ""),
        "ffmpeg",
        "/usr/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        found = shutil.which(candidate)
        if found:
            return found
        path = Path(candidate)
        if path.is_file():
            return str(path.resolve())
    return None


def _encode_with_ffmpeg(
    out: Path, index: int, spec: dict, root_dir: Path, output: Path, ffmpeg_exe: str, log
):
    fps = int(spec["fps"])
    frames = spec.get("frames") or []
    if not frames:
        raise ValueError("视频编码清单缺少帧")
    start = frames[0]["time_s"]
    end = max(2, round((frames[-1]["time_s"] - start) * fps) + 1)
    lines = ["ffconcat version 1.0"]
    last_path = None
    for i, entry in enumerate(frames):
        first = 1 + round((entry["time_s"] - start) * fps)
        last = (
            1 + round((frames[i + 1]["time_s"] - start) * fps) if i + 1 < len(frames) else end + 1
        )
        if last <= first:
            continue
        frame_path = (root_dir / entry["file"]).resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{frame_path}'")
        lines.append(f"duration {(last - first) / fps:.6f}")
        last_path = frame_path
    if last_path is None:
        raise ValueError("视频编码清单无有效帧")
    lines.append(f"file '{last_path}'")
    concat_path = out / f"encode-{index}.ffconcat"
    concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    width = int(spec["width"])
    height = int(spec["height"])
    try:
        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_path),
                "-vf",
                f"fps={fps},scale={width}:{height}:flags=lanczos,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "23",
                "-movflags",
                "+faststart",
                str(output),
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=300,
        )
    finally:
        concat_path.unlink(missing_ok=True)


def encode_video_file(out: Path, index: int, blender: str = "blender"):
    spec_path = out / f"encode-{index}.json"
    if not spec_path.is_file():
        raise ValueError("缺少视频编码清单")
    spec = read_json(spec_path)
    spec_root = Path(spec["root"])
    root_dir = spec_root if spec_root.is_dir() else out
    output = Path(spec["output"]) if spec_root.is_dir() else out / Path(spec["output"]).name
    blender_exe = _resolve_blender(blender)
    ffmpeg_exe = None if blender_exe else _resolve_ffmpeg()
    with (out / f"encode-{index}.log").open("w", encoding="utf-8") as log:
        if blender_exe:
            subprocess.run(
                [
                    blender_exe,
                    "--background",
                    "--factory-startup",
                    "--python",
                    str(Path(__file__).with_name("video_encode.py")),
                    "--",
                    str(spec_path),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=300,
            )
        elif ffmpeg_exe:
            _encode_with_ffmpeg(out, index, spec, root_dir, output, ffmpeg_exe, log)
        else:
            raise FileNotFoundError(f"未找到 Blender ({blender}) 或 FFmpeg 可执行文件")
    if not output.is_file() or output.stat().st_size < 100:
        raise ValueError("MP4编码结果不存在")
    return {"file": output.name, "sha256": sha256(output), "mp4_ready": True}


def render_video(config, root, blender="blender", renderer=None, encode_mp4: bool = True):
    physics = root / "physics"
    handoff = read_json(physics / "handoff.json")
    if SceneConfig.from_dict(handoff["config"]) != config:
        raise ValueError("视频与求解配置不一致")
    volume = physics / "volume"
    report = read_json(volume / "volume.json")
    if sha256(volume / "volume.json") != handoff["volume_sha256"]:
        raise ValueError("视频三维场清单校验失败")
    frames = report["frames"]
    if len(frames) < 2 or any(b["time_s"] <= a["time_s"] for a, b in zip(frames, frames[1:])):
        raise ValueError("视频需要至少两个递增求解时间帧")
    out = root / "video"
    out.mkdir(exist_ok=True)
    engine = renderer or create_renderer("blender", blender)
    views = config.editor_scene["viewpoints"] if config.editor_scene else ["侧视"]
    videos = []
    started = time.monotonic()
    completed = 0
    total = len(views) * len(frames)
    profile = RenderProfile().to_dict()
    fingerprint = hashlib.sha256(
        json.dumps(
            {"config": config.to_dict(), "profile": profile}, sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()

    def progress(phase, view):
        write_json(
            out / "progress.json",
            {
                "phase": phase,
                "viewpoint": view,
                "completed": completed,
                "total": total,
                "elapsed_s": time.monotonic() - started,
            },
        )

    for v, view in enumerate(views):
        timeline = []
        for i, entry in enumerate(frames):
            path, actual = select_frame(volume, entry["time_s"])
            work = out / f"camera-{v}" / f"{i:04d}"
            image = work / "frame.png"
            checkpoint = work / "frame-state.json"
            reusable = False
            if checkpoint.is_file() and image.is_file():
                previous = read_json(checkpoint)
                reusable = previous == {
                    "config": fingerprint,
                    "volume": actual["sha256"],
                    "viewpoint": view,
                    "image": sha256(image),
                }
            elif (
                image.is_file()
                and (work / "job.json").is_file()
                and (work / "render.json").is_file()
            ):
                old = read_json(work / "job.json")
                record = read_json(work / "render.json")
                reusable = (
                    SceneConfig.from_dict(old["config"]) == config
                    and old.get("viewpoint") == view
                    and record.get("route") in FDS_RENDER_ROUTES
                    and record.get("volume_file") == path.name
                    and record.get("optical_transfer") == profile
                )
            progress("固定机位渲染", view)
            frame_source = "fds_guided_mantaflow"
            if not reusable:
                result = engine.render(
                    RenderRequest(
                        config,
                        work,
                        config.seed,
                        config.camera_angles_deg[v],
                        "clear",
                        1,
                        True,
                        path,
                        view,
                        profile,
                    )
                )
                if result.source not in FDS_RENDER_ROUTES:
                    raise ValueError("视频禁止非FDS渲染回退")
                frame_source = result.source
                image.parent.mkdir(parents=True, exist_ok=True)
                result.image.save(image)
                result.mask.save(work / "mask.png")
                if result.smoke_mask is not None:
                    result.smoke_mask.save(work / "smoke_mask.png")
            else:
                if (work / "render.json").is_file():
                    frame_source = read_json(work / "render.json").get("route", frame_source)
                print(f"video {view}: 复用完成帧 {i + 1}", flush=True)
            write_json(
                checkpoint,
                {
                    "config": fingerprint,
                    "volume": actual["sha256"],
                    "viewpoint": view,
                    "image": sha256(image),
                },
            )
            timeline.append(
                {
                    "time_s": entry["time_s"],
                    "file": str(image.relative_to(out)),
                    "sha256": sha256(image),
                    "volume_sha256": actual["sha256"],
                    "source": frame_source,
                }
            )
            print(f"video {view}: {i + 1}/{len(frames)}", flush=True)
            completed += 1
            progress("固定机位渲染", view)
            live_videos = [
                *videos,
                {
                    "file": None,
                    "sha256": None,
                    "mp4_ready": False,
                    "viewpoint": view,
                    "camera_angle_deg": config.camera_angles_deg[v],
                    "source_frames": len(frames),
                    "start_s": timeline[0]["time_s"],
                    "end_s": timeline[-1]["time_s"],
                    "timeline": list(timeline),
                },
            ]
            write_json(
                out / "live-video.json",
                {
                    "schema": "ai07.simulation-video.v1",
                    "status": "rendering",
                    "completed": completed,
                    "total": total,
                    "videos": live_videos,
                },
            )
        output = out / f"camera-{v}.mp4"
        spec = {
            "width": config.width,
            "height": config.height,
            "fps": 12,
            "frames": timeline,
            "root": str(out.resolve()),
            "output": str(output.resolve()),
        }
        write_json(out / f"encode-{v}.json", spec)
        if encode_mp4:
            progress("MP4编码", view)
            encoded_meta = encode_video_file(out, v, blender)
        else:
            encoded_meta = {"file": None, "sha256": None, "mp4_ready": False}
        videos.append(
            {
                "viewpoint": view,
                **encoded_meta,
                "weather": config.physical_weather,
                "source_frames": len(timeline),
                "start_s": timeline[0]["time_s"],
                "end_s": timeline[-1]["time_s"],
                "timeline": timeline,
            }
        )
    from .fds_weather import condition

    result = {
        "physical_conditions": condition(config),
        "schema": "ai07.simulation-video.v1",
        "status": "success",
        "config": config.to_dict(),
        "scene_revision": (config.editor_scene or {}).get("revision"),
        "videos": videos,
        "render_profile": profile,
        "sampling": "固定相机；真实求解时刻逐帧渲染；时间间隔内保持最近帧，无AI补帧；12fps编码不代表求解帧率",
    }
    write_json(out / "video.json", result)
    # The very same frames/masks enter review; no second rendering is necessary.
    from PIL import Image
    import numpy as np
    from .annotations import boxes_from_mask
    from .quality import inspect_run

    samples = []
    for vi, item in enumerate(videos):
        for f, entry in enumerate(item["timeline"]):
            mask_file = str(Path(entry["file"]).parent / "mask.png")
            with Image.open(out / mask_file) as mask:
                boxes = boxes_from_mask(np.asarray(mask.convert("L")) > 32)
            smoke_file = str(Path(entry["file"]).parent / "smoke_mask.png")
            smoke_extra = {}
            if (out / smoke_file).is_file():
                with Image.open(out / smoke_file) as sm:
                    smoke_boxes = boxes_from_mask(np.asarray(sm.convert("L")) > 32)
                smoke_extra = {"smoke_mask": smoke_file, "smoke_boxes": smoke_boxes}
            field = next(e for e in frames if e["sha256"] == entry["volume_sha256"])
            samples.append(
                {
                    "sample_id": f"{config.scene_id}_v{vi}_f{f:03d}",
                    "image": entry["file"],
                    "mask": mask_file,
                    **smoke_extra,
                    "sha256": entry["sha256"],
                    "width": config.width,
                    "height": config.height,
                    "boxes": boxes,
                    "source": entry.get("source", "fds_guided_mantaflow"),
                    "seed": config.seed,
                    "group_id": root.name,
                    "parent_id": None,
                    "expected_fire": field.get("max_hrrpuv_kw_m3", 0) > 1,
                    "physical_volume": {**field, "backend": "FDS"},
                    **({"fds_physics": field["fds_physics"]} if "fds_physics" in field else {}),
                    "scene_editor": {
                        "revision": (config.editor_scene or {}).get("revision"),
                        "viewpoint": item["viewpoint"],
                    },
                    "combo_index": vi,
                    "frame_index": f,
                    "weather": config.physical_weather,
                    "annotation_status": "pending_review",
                }
            )
    manifest = {
        "status": "success_candidates_only",
        "config": config.to_dict(),
        "samples": samples,
        "stages": [{"name": "fds_video_frames", "status": "success"}],
    }
    write_json(out / "manifest.json", manifest)
    write_json(out / "quality.json", inspect_run(out, manifest))
    progress("完成", "")
    return result


def validate_video(root, config):
    video = read_json(root / "video/video.json")
    if video.get("status") != "success" or SceneConfig.from_dict(
        video.get("config", {})
    ) != SceneConfig.from_dict(config):
        raise ValueError("视频未完成或场景不一致")
    if not video.get("videos"):
        raise ValueError("缺少视频")
    for item in video["videos"]:
        if item.get("file"):
            path = resolve_artifact(root / "video", item["file"])
            if path.suffix != ".mp4" or sha256(path) != item["sha256"]:
                raise ValueError("视频校验失败")
        if len(item["timeline"]) < 2:
            raise ValueError("视频缺少时间序列")
        for entry in item["timeline"]:
            if sha256(resolve_artifact(root / "video", entry["file"])) != entry["sha256"]:
                raise ValueError("视频帧校验失败")
    return video
