from pathlib import Path
import pytest
from PIL import Image
from fire_modeling import video
from fire_modeling.adapters import RenderResult
from fire_modeling.config import SceneConfig
from fire_modeling.io import write_json, sha256, read_json


def test_encoded_boundaries_are_separate_from_physical_time():
    item = video.playback_metadata(
        {"timeline": [{"time_s": 0}, {"time_s": 20 / 11}, {"time_s": 20}]}
    )
    assert item["timeline"][1]["playback_start_s"] == 22 / 12
    assert item["timeline"][1]["time_s"] == 20 / 11
    assert item["playback_duration_s"] == 241 / 12
    dense = video.playback_metadata({"timeline": [{"time_s": 0}, {"time_s": 0.01}, {"time_s": 1}]})
    assert not dense["timeline"][0]["encoded"] and dense["timeline"][1]["encoded"]


def test_video_uses_fixed_camera_chronological_real_fields(tmp_path, monkeypatch):
    c = SceneConfig(width=64, height=64)
    volume = tmp_path / "physics/volume"
    volume.mkdir(parents=True)
    frames = []
    for i in range(3):
        path = volume / f"{i}.npz"
        path.write_bytes(bytes([i]))
        frames.append({"time_s": float(i), "file": path.name, "sha256": sha256(path)})
    write_json(
        volume / "volume.json",
        {"schema": "ai07.fds-volume.v1", "status": "success", "frames": frames},
    )
    write_json(
        tmp_path / "physics/handoff.json",
        {"config": c.to_dict(), "volume_sha256": sha256(volume / "volume.json")},
    )
    requests = []

    class Engine:
        def render(self, request):
            requests.append(request)
            return RenderResult(
                Image.new("RGB", (64, 64)), Image.new("L", (64, 64)), "fds_openvdb_volume"
            )

    def encode(args, **kw):
        out_arg = Path(args[-1])
        target = Path(read_json(out_arg)["output"]) if out_arg.suffix == ".json" else out_arg
        target.write_bytes(b"fake-test-mp4" * 20)

    monkeypatch.setattr(video.subprocess, "run", encode)
    result = video.render_video(c, tmp_path, renderer=Engine())
    assert [r.volume.name for r in requests] == ["0.npz", "1.npz", "2.npz"]
    assert {r.viewpoint for r in requests} == {"侧视"}
    assert all(r.positive and r.weather == "clear" and r.seed == c.seed for r in requests)
    assert result["videos"][0]["source_frames"] == 3
    video.render_video(c, tmp_path, renderer=Engine())
    assert len(requests) == 3
    assert read_json(tmp_path / "video/progress.json")["completed"] == 3
    video.validate_video(tmp_path, read_json(tmp_path / "physics/handoff.json")["config"])
    (tmp_path / "video/camera-0.mp4").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="视频校验"):
        video.validate_video(tmp_path, read_json(tmp_path / "physics/handoff.json")["config"])


def test_video_worker_and_reused_generation_have_separate_plans(tmp_path, monkeypatch):
    from platform_api import worker

    monkeypatch.setattr(worker, "ROOT", tmp_path)
    p = {"config": SceneConfig().to_dict(), "route": "physics", "count": 2, "enhance": True}
    plan = worker.command_plan({"id": "a" * 24, "kind": "video", "payload": p})
    assert [v[0] for v in plan] == ["physics", "video"] and "video" in plan[-1][1]
    p["source_simulation_id"] = "b" * 24
    plan = worker.command_plan({"id": "c" * 24, "kind": "generate", "payload": p})
    assert [v[0] for v in plan] == ["blender", "enhance"] and "--source-root" in plan[0][1]
    p["source_simulation_id"] = "../../escape"
    with pytest.raises(ValueError):
        worker.command_plan({"id": "d" * 24, "kind": "generate", "payload": p})


def test_video_supports_frame_sequence_without_mp4_and_on_demand_encode(tmp_path, monkeypatch):
    c = SceneConfig(width=64, height=64)
    volume = tmp_path / "physics/volume"
    volume.mkdir(parents=True)
    frames = []
    for i in range(2):
        path = volume / f"{i}.npz"
        path.write_bytes(bytes([i + 1]))
        frames.append({"time_s": float(i), "file": path.name, "sha256": sha256(path)})
    write_json(
        volume / "volume.json",
        {"schema": "ai07.fds-volume.v1", "status": "success", "frames": frames},
    )
    write_json(
        tmp_path / "physics/handoff.json",
        {"config": c.to_dict(), "volume_sha256": sha256(volume / "volume.json")},
    )

    class Engine:
        def render(self, request):
            return RenderResult(
                Image.new("RGB", (64, 64)), Image.new("L", (64, 64)), "fds_openvdb_volume"
            )

    called = []

    def encode(args, **kw):
        called.append(args)
        out_arg = Path(args[-1])
        target = Path(read_json(out_arg)["output"]) if out_arg.suffix == ".json" else out_arg
        target.write_bytes(b"fake-on-demand-mp4" * 20)

    monkeypatch.setattr(video.subprocess, "run", encode)
    result = video.render_video(c, tmp_path, renderer=Engine(), encode_mp4=False)
    assert not called
    assert result["videos"][0]["file"] is None
    assert result["videos"][0]["mp4_ready"] is False
    video.validate_video(tmp_path, read_json(tmp_path / "physics/handoff.json")["config"])
    encoded = video.encode_video_file(tmp_path / "video", 0)
    assert len(called) == 1
    assert encoded["file"] == "camera-0.mp4" and encoded["mp4_ready"] is True


def test_original_editor_streams_live_frames_and_resolves_relative_paths(tmp_path, monkeypatch):
    from fire_modeling import original_editor
    from platform_api.app import _resolve_video_frame_path

    raw = tmp_path / "original-0"
    video_dir = tmp_path / "video"
    (raw / "frames/rgb").mkdir(parents=True)
    (raw / "frames/mask").mkdir(parents=True)
    video_dir.mkdir(parents=True)

    snapshots = []

    class FakeProc:
        def __init__(self):
            self.step = 0

        def poll(self):
            if self.step == 0:
                (raw / "frames/rgb/v0_l0_f000.png").write_bytes(b"png0")
                (raw / "frames/mask/v0_l0_f000_flame_0001.png").write_bytes(b"mask0")
                self.step = 1
                return None
            if self.step == 1:
                snapshots.append(read_json(video_dir / "live-video.json"))
                (raw / "frames/rgb/v0_l0_f001.png").write_bytes(b"png1")
                (raw / "frames/mask/v0_l0_f001_flame_0002.png").write_bytes(b"mask1")
                self.step = 2
                return 0
            return 0

    monkeypatch.setattr(original_editor.subprocess, "Popen", lambda cmd: FakeProc())
    monkeypatch.setattr(original_editor.time, "sleep", lambda _: None)

    original_editor._run_blender_streaming(
        ["blender"],
        raw,
        video_dir,
        repeat=0,
        weathers=["晴"],
        views=["侧视"],
        frames=2,
        total_frames=2,
        finished_videos=[],
    )
    assert len(snapshots) == 1
    assert snapshots[0]["completed"] == 1
    assert snapshots[0]["total"] == 2
    assert snapshots[0]["videos"][0]["timeline"] == [
        {"time_s": 0.0, "file": "../original-0/frames/rgb/v0_l0_f000.png"}
    ]
    final_live = read_json(video_dir / "live-video.json")
    assert final_live["completed"] == 2
    assert len(final_live["videos"][0]["timeline"]) == 2
    entry = final_live["videos"][0]["timeline"][0]
    assert (
        _resolve_video_frame_path(tmp_path, entry, "image")
        == (raw / "frames/rgb/v0_l0_f000.png").resolve()
    )
    assert (
        _resolve_video_frame_path(tmp_path, entry, "mask")
        == (raw / "frames/mask/v0_l0_f000_flame_0001.png").resolve()
    )


def test_streaming_error_timeout_and_frame_path_validation(tmp_path, monkeypatch):
    import subprocess

    from fastapi import HTTPException
    import pytest

    from fire_modeling import original_editor
    from platform_api.app import _resolve_video_frame_path

    raw = tmp_path / "original-0"
    video_dir = tmp_path / "video"
    (raw / "frames/rgb").mkdir(parents=True)
    (raw / "frames/mask").mkdir(parents=True)
    video_dir.mkdir(parents=True)

    class FailProc:
        def poll(self):
            return 2

    monkeypatch.setattr(original_editor.subprocess, "Popen", lambda cmd: FailProc())
    with pytest.raises(subprocess.CalledProcessError):
        original_editor._run_blender_streaming(
            ["blender"], raw, video_dir, 0, ["晴"], ["侧视"], 1, 1, []
        )

    killed = []

    class HangProc:
        def __init__(self):
            self.alive = True

        def poll(self):
            return None if self.alive else -9

        def kill(self):
            killed.append(True)
            self.alive = False

        def wait(self):
            return -9

    monkeypatch.setattr(original_editor.subprocess, "Popen", lambda cmd: HangProc())
    with pytest.raises(subprocess.TimeoutExpired):
        original_editor._run_blender_streaming(
            ["blender"], raw, video_dir, 0, ["晴"], ["侧视"], 1, 1, [], timeout=-1
        )
    assert killed == [True]

    with pytest.raises(HTTPException) as exc_bounds:
        _resolve_video_frame_path(tmp_path, {"file": "../../escape.png"}, "image")
    assert exc_bounds.value.status_code == 400

    with pytest.raises(HTTPException) as exc_missing:
        _resolve_video_frame_path(tmp_path, {"file": "missing.png"}, "image")
    assert exc_missing.value.status_code == 404

    img = raw / "frames/rgb/only_rgb.png"
    img.write_bytes(b"png")
    with pytest.raises(HTTPException) as exc_mask:
        _resolve_video_frame_path(
            tmp_path, {"file": "../original-0/frames/rgb/only_rgb.png"}, "mask"
        )
    assert exc_mask.value.status_code == 404

    with pytest.raises(HTTPException) as exc_kind:
        _resolve_video_frame_path(
            tmp_path, {"file": "../original-0/frames/rgb/only_rgb.png"}, "other"
        )
    assert exc_kind.value.status_code == 400


def test_encode_video_file_falls_back_to_ffmpeg_and_resolves_blender_env(tmp_path, monkeypatch):
    from fire_modeling import video

    fake_blender = tmp_path / "custom-blender.exe"
    fake_blender.write_bytes(b"")
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    monkeypatch.setenv("BLENDER_EXE", str(fake_blender))
    assert video._resolve_blender("nonexistent-blender") == str(fake_blender.resolve())

    video_dir = tmp_path / "video"
    (video_dir / "camera-0" / "0000").mkdir(parents=True)
    (video_dir / "camera-0" / "0001").mkdir(parents=True)
    f0 = video_dir / "camera-0" / "0000" / "frame.png"
    f1 = video_dir / "camera-0" / "0001" / "frame.png"
    Image.new("RGB", (64, 64), (255, 80, 0)).save(f0)
    Image.new("RGB", (64, 64), (255, 160, 40)).save(f1)
    output = video_dir / "camera-0.mp4"
    write_json(
        video_dir / "encode-0.json",
        {
            "width": 64,
            "height": 64,
            "fps": 12,
            "root": "/container/path/that/does/not/exist",
            "output": "/container/path/that/does/not/exist/camera-0.mp4",
            "frames": [
                {"time_s": 0.0, "file": "camera-0/0000/frame.png"},
                {"time_s": 0.5, "file": "camera-0/0001/frame.png"},
            ],
        },
    )

    monkeypatch.setattr(video, "_resolve_blender", lambda blender="blender": None)
    if video._resolve_ffmpeg():
        encoded = video.encode_video_file(video_dir, 0)
        assert encoded["file"] == "camera-0.mp4"
        assert encoded["mp4_ready"] is True
        assert output.is_file() and output.stat().st_size > 100
    else:
        monkeypatch.setattr(video, "_resolve_ffmpeg", lambda: "ffmpeg")
        monkeypatch.setattr(
            video.subprocess,
            "run",
            lambda args, **kw: Path(args[-1]).write_bytes(b"fake-ffmpeg-mp4" * 20),
        )
        encoded = video.encode_video_file(video_dir, 0)
        assert encoded["file"] == "camera-0.mp4" and encoded["mp4_ready"] is True

    monkeypatch.setattr(video, "_resolve_ffmpeg", lambda: None)
    with pytest.raises(FileNotFoundError):
        video.encode_video_file(video_dir, 0)
