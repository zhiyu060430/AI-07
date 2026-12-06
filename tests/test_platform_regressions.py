"""Regression contracts for defects that previously passed silently."""

import time

import httpx
import pytest
from sqlalchemy import select

from platform_api import worker, workflow
from platform_api.db import Experiment, Job
from platform_api.job_outcome import JobFailure, failure_message, failure_result, success_result
from platform_api.remote_import import _yolo_fire_boxes
from platform_api.synthesis import scenario_names
from fire_modeling.io import write_json
from test_platform import login, sample


def detector_report():
    groups = {
        name: {
            "mAP50": value,
            "mAP50_95": value,
            "precision": value,
            "recall": value,
            "train_iterations": 10,
        }
        for name, value in [("baseline", 0.40), ("augmented", 0.45)]
    }
    return {
        "groups": groups,
        "comparable_training_iterations": True,
        "delta_pp": {"mAP50": 5, "mAP50_95": 5, "precision": 5, "recall": 5},
        "elapsed_s": 12.5,
    }


def worker_headers(client):
    return {"x-worker-key": (client.test_root / ".cache/platform/worker.key").read_text()}


def queue_detector_job(client, job_id="c" * 24):
    with client.factory.begin() as db:
        db.add(
            Job(
                id=job_id,
                project_id="ai07",
                idempotency_key="detector-regression",
                kind="detector-pair",
                payload={"name": "检测对照回归"},
                status="queued",
                stage="queued",
                result={},
                log="",
            )
        )
    headers = worker_headers(client)
    claimed = client.post("/api/internal/claim", headers=headers).json()
    assert claimed["id"] == job_id
    return headers, claimed["lease"]


def test_missing_required_fields_return_400(client):
    login(client)
    response = client.post("/api/projects/ai07/scenes", json={})
    assert response.status_code == 400 and "config" in response.json()["detail"]
    response = client.post("/api/projects/ai07/jobs", json={})
    assert response.status_code == 400 and "config" in response.json()["detail"]
    s = sample(client)
    response = client.post(f"/api/runs/{s['run_id']}/review", json={})
    assert response.status_code == 400 and "sample_id" in response.json()["detail"]
    response = client.post("/api/projects/ai07/experiments", json={"kind": "physical"})
    assert response.status_code == 400 and "reference" in response.json()["detail"]


def test_detector_success_records_experiment_with_timing(client):
    login(client)
    headers, lease = queue_detector_job(client)
    response = client.post(
        "/api/internal/jobs/" + ("c" * 24),
        headers=headers,
        json={"lease": lease, "status": "succeeded", "result": detector_report()},
    )
    assert response.status_code == 200, response.text
    with client.factory.begin() as db:
        rows = list(db.scalars(select(Experiment).where(Experiment.kind == "detector-pair")))
        assert len(rows) == 1 and rows[0].result["elapsed_s"] == 12.5
    listed = client.get("/api/projects/ai07/experiments").json()
    assert listed[0]["kind"] == "detector-pair"


def test_startup_backfills_previous_detector_reports(client):
    from platform_api import services

    with client.factory.begin() as db:
        db.add(
            Job(
                id="b" * 24,
                project_id="ai07",
                idempotency_key="detector-backfill",
                kind="detector-pair",
                payload={"name": "历史对照"},
                status="succeeded",
                stage="succeeded",
                result=detector_report(),
                log="",
            )
        )
    services.initialize()
    services.initialize()
    with client.factory.begin() as db:
        rows = list(db.scalars(select(Experiment).where(Experiment.kind == "detector-pair")))
        assert len(rows) == 1 and rows[0].id == "b" * 24


def test_detector_success_rejects_incomplete_report(client):
    login(client)
    headers, lease = queue_detector_job(client, "e" * 24)
    report = detector_report()
    report["comparable_training_iterations"] = False
    response = client.post(
        "/api/internal/jobs/" + ("e" * 24),
        headers=headers,
        json={"lease": lease, "status": "succeeded", "result": report},
    )
    assert response.status_code == 400
    with client.factory.begin() as db:
        assert not list(db.scalars(select(Experiment).where(Experiment.kind == "detector-pair")))


def test_success_result_keeps_elapsed_over_artifact_json(tmp_path):
    write_json(tmp_path / "evaluation.json", {"metric": "FID-64", "value": 3.2})
    result = success_result(
        {"id": "a" * 24, "kind": "fid", "payload": {"route": None}}, time.time() - 2, tmp_path
    )
    assert result["value"] == 3.2 and result["elapsed_s"] >= 1.9


def test_failure_result_is_timed_and_operator_readable():
    result = failure_result(httpx.ConnectError("connection refused"), time.time() - 1)
    assert result["elapsed_s"] >= 0.9 and "通信失败" in result["error"]
    assert "developer.mozilla.org" not in result["error"]
    assert failure_message(JobFailure("任务达到交互预算")) == "任务达到交互预算"
    assert failure_message(RuntimeError("engine exploded")) == "任务执行失败，请查看详细日志"


def test_submission_key_is_stable_and_bounded():
    first = workflow.submission_key("fid", {"real": "a", "metric": "fid", "dims": 64})
    same = workflow.submission_key("fid", {"dims": 64, "metric": "fid", "real": "a"})
    other = workflow.submission_key("fid", {"real": "b", "metric": "fid", "dims": 64})
    assert first == same and first != other and 8 <= len(first) <= 100


def test_yolo_label_errors_name_the_line():
    assert _yolo_fire_boxes("", 0) == []
    with pytest.raises(ValueError, match="第1行.*5列"):
        _yolo_fire_boxes("0 0.5 0.5\n", 0)
    with pytest.raises(ValueError, match="第2行.*数字"):
        _yolo_fire_boxes("0 0.5 0.5 0.2 0.2\n0 x 0.5 0.2 0.2\n", 0)


def test_synthesis_scenario_lookup_tolerates_missing_sources():
    plan = {
        "sources": [
            {"id": "a", "config": {"editor_scene": {"scenario": "房间火灾"}}},
            {"id": "b", "config": {}},
        ]
    }
    assert scenario_names(plan) == {"a": "房间火灾", "b": "未知场景"}
    assert scenario_names({"sources": []}) == {}


def test_metrics_remains_scrapeable_in_private_mode(client, monkeypatch):
    login(client)
    client.post("/api/logout")
    monkeypatch.setenv("AI07_REQUIRE_LOGIN", "1")
    monkeypatch.delenv("AI07_METRICS_TOKEN", raising=False)
    assert client.get("/metrics").status_code == 200
    monkeypatch.setenv("AI07_METRICS_TOKEN", "scrape-secret")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"x-metrics-token": "scrape-secret"}).status_code == 200


def test_stale_worker_job_explains_the_interruption(client):
    login(client)
    with client.factory.begin() as db:
        db.add(
            Job(
                id="d" * 24,
                project_id="ai07",
                idempotency_key="stale-regression",
                kind="generate",
                payload={"name": "失联任务"},
                status="running",
                stage="preparing",
                lease="old",
                result={},
                log="",
                updated=time.time() - 100,
            )
        )
    client.post("/api/internal/claim", headers=worker_headers(client))
    with client.factory.begin() as db:
        row = db.get(Job, "d" * 24)
        assert row.status == "interrupted" and "失联" in row.result["error"]


def test_simulation_stage_plan_has_no_blender(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "ROOT", tmp_path)
    plan = worker.command_plan(
        {
            "id": "f" * 24,
            "kind": "simulation",
            "payload": {
                "name": "FDS",
                "route": "physics",
                "enhance": False,
                "config": {"scene_id": "room", "width": 64, "height": 64, "duration_s": 1},
            },
        }
    )
    assert [stage for stage, _, _ in plan] == ["physics"]
