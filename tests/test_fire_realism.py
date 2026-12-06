"""Regression coverage for solver-bound tuning and visual motion evidence."""

from dataclasses import replace

import pytest

from fire_modeling.config import SceneConfig
from fire_modeling.io import write_json
from fire_modeling.motion_evaluation import motion_error
from fire_modeling.physics import fds_input
from fire_modeling.tuning import suggest_conditions
from platform_api.db import Job
from test_platform import login
from test_real_references import PREFIX, batch, create, save_scene


def fields(report):
    return {item["field"]: item["value"] for item in report["suggestions"]}


def track(times, tilt, height, x, offset=0):
    return {
        "video_start_s": offset,
        "frames": [
            {
                "time_s": time,
                "tilt_deg": tilt,
                "height_norm": height,
                "centroid_x_norm": x,
                "centroid_y_norm": 0.5,
            }
            for time in times
        ],
    }


def test_conditions_and_effective_input():
    report = suggest_conditions(
        "小雨 5 mm/h，温度18℃，湿度 55%，风速 3 m/s，沿场景 -Y来流", {}, False, 20
    )
    assert fields(report) == {
        "weathers": ["雨"],
        "rain_mm_h": 5,
        "temperature": 18,
        "humidity": 55,
        "wind_speed": 3,
        "wind_axis": "-y",
    }
    config = replace(
        SceneConfig(),
        scene_type="outdoor",
        wind_m_s=-3,
        wind_axis="y",
        physical_weather="雨",
        rain_mm_h=5,
        ambient_temperature_c=18,
        ambient_relative_humidity_pct=55,
    )
    source = fds_input(config)
    assert "MB='YMAX', SURF_ID='WIND'" in source
    assert "MB='XMIN', SURF_ID='OPEN'" in source
    assert "TMPA=18, HUMIDITY=55" in source
    assert "AMBIENT_RAIN" in source


@pytest.mark.parametrize(
    "prompt, indoor, withheld",
    [
        ("风速 3 m/s，火焰向右", False, "wind_speed"),
        ("风速 3 m/s，沿 +X", True, "wind_speed"),
        ("无风，风速 3 m/s，沿 +X", False, "wind_speed"),
        ("雪天", False, "weathers"),
        ("小雨", False, "weathers"),
        ("风速 3 m/s、风速 7 m/s，沿 +X", False, "wind_speed"),
    ],
)
def test_ambiguous_or_unsupported_settings_are_withheld(prompt, indoor, withheld):
    report = suggest_conditions(prompt, {}, indoor, 20)
    assert withheld not in fields(report)
    assert report["notes"]


def test_motion_wraparound_alignment_and_missing_frames():
    real = track([0, 0.25, 0.5, 1, 4], 179, 0.4, 0.4, 1.2)
    simulated = track([0, 0.5, 1, 2], -179, 0.5, 0.5)
    result = motion_error(real, simulated, 0.5)
    assert result["time_s"] == [0, 0.25, 0.5, 1]
    assert result["coverage"] == 0.8
    assert result["video_start_s"]["real"] == 1.2
    assert result["mae"] == pytest.approx({"tilt_deg": 2, "height_norm": 0.1, "centroid_norm": 0.1})
    with pytest.raises(ValueError, match="共同时间窗"):
        motion_error(real, track([4, 5, 6], 0, 0.5, 0.5), 0.5)


def test_multiple_flames_use_paired_ids_and_a_shared_clock():
    real = track([1, 2, 3], 0, 0.4, 0.4)
    simulated = track([1, 2, 3], 0, 0.5, 0.4)
    for item, area, onset in ((real, 0.08, 0.2), (simulated, 0.12, 0.5)):
        item["onset_time_s"] = onset
        for frame in item["frames"]:
            frame["area_norm"] = area
    right = {
        **real,
        "frames": [
            {key: value for key, value in frame.items() if key != "tilt_deg"}
            for frame in real["frames"]
        ],
    }
    a = {"video_start_s": 4, "tracks": {"center": real, "right": right}}
    b = {"video_start_s": 7, "tracks": {"center": simulated, "right": right}}
    result = motion_error(a, b, 1)
    assert result["schema"] == "ai07.flame-motion.v2"
    assert result["tracks"]["center"]["mae"]["area_norm"] == pytest.approx(0.04)
    assert result["tracks"]["center"]["onset_time_s"]["signed_error"] == pytest.approx(0.3)
    assert result["tracks"]["right"]["mae"]["height_norm"] == 0
    assert "tilt_deg" not in result["tracks"]["right"]["mae"]
    assert result["tracks"]["right"]["video_start_s"] == {"real": 4, "synthetic": 7}
    with pytest.raises(ValueError, match="火点 ID"):
        motion_error(a, {**b, "tracks": {"middle": simulated}}, 1)


def test_tuning_and_trace_through_editor_api(client):
    login(client)
    scene = save_scene(client)
    base = {"scene_id": scene["id"], "keywords": "湿度 65%，风速 3 m/s，沿 +X"}
    response = client.post(PREFIX + "/scene-editor/tuning-suggestions", json=base)
    assert response.status_code == 200, response.text
    assert fields(response.json()) == {"humidity": 65}
    spec = {
        "scene_id": scene["id"],
        "scene_revision": 1,
        "tuning": base,
        "idempotency_key": "tuning-trace",
        "generation": {
            "engine": "fds",
            "duration_s": 5,
            "frame_count": 4,
            "humidity": 63,
            "mesh_policy": "auto",
        },
    }
    action = client.post(PREFIX + "/scene-editor/generate", json=spec)
    assert action.status_code == 200, action.text
    tuning = action.json()["payload"]["tuning"]
    assert tuning["effective"]["humidity"] == 63
    assert tuning["applied_fields"] == []
    batch(client)
    held = create(client, purpose="holdout").json()
    blocked = client.post(
        PREFIX + "/scene-editor/tuning-suggestions", json={**base, "reference_id": held["id"]}
    )
    assert blocked.status_code == 400


def test_motion_experiment_records_video_and_reference(client):
    login(client)
    batch(client)
    ref = create(client).json()
    scene = save_scene(client)
    queued = client.post(
        PREFIX + "/scene-editor/generate",
        json={
            "scene_id": scene["id"],
            "scene_revision": 1,
            "idempotency_key": "motion-video",
            "generation": {
                "engine": "fds",
                "duration_s": 5,
                "frame_count": 4,
                "mesh_policy": "auto",
            },
        },
    )
    assert queued.status_code == 200, queued.text
    job_id = queued.json()["id"]
    with client.factory.begin() as db:
        db.get(Job, job_id).status = "succeeded"
    write_json(
        client.test_root / f"artifacts/platform/jobs/{job_id}/video/video.json",
        {
            "videos": [
                {
                    "viewpoint": "侧视",
                    "sha256": "fixture",
                    "timeline": [{"time_s": 0}, {"time_s": 1}, {"time_s": 2}],
                }
            ]
        },
    )
    annotations = track([0, 1, 2], 10, 0.5, 0.5)
    request = {
        "kind": "flame-motion",
        "reference_id": ref["id"],
        "intent": "calibration",
        "group_id": ref["groups"][0],
        "job_id": job_id,
        "viewpoint": "侧视",
        "max_gap_s": 0.5,
        "real_track": annotations,
        "synthetic_track": annotations,
    }
    assert (
        client.post(PREFIX + "/experiments", json={**request, "intent": "acceptance"}).status_code
        == 400
    )
    response = client.post(PREFIX + "/experiments", json=request)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["reference_sha256"] == ref["sha256"]
    assert result["video_sha256"] == "fixture"
    assert result["sample_count"] == 3 and result["mae"]["centroid_norm"] == 0
    paired = {"video_start_s": 1, "tracks": {"center": annotations, "right": annotations}}
    response = client.post(
        PREFIX + "/experiments", json={**request, "real_track": paired, "synthetic_track": paired}
    )
    assert response.status_code == 200, response.text
    assert set(response.json()["result"]["tracks"]) == {"center", "right"}
