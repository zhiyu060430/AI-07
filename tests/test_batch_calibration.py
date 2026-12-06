from fire_modeling.batch_calibration import decide, features, sample_for_inference, trial_plan
from fire_modeling.io import write_json
from platform_api.db import Job, Run
from test_platform import login
from test_real_references import batch, create
from test_synthesis import source

PATH = "/api/projects/ai07/synthesis/batch-calibration"


def test_sampling_spans_events_without_reusing_ids():
    samples = [{"sample_id": str(i), "group_id": str(i // 30)} for i in range(90)]
    picked = sample_for_inference(samples, 6)
    assert len(set(picked)) == 6
    assert {int(id) // 30 for id in picked} == {0, 1, 2}


def test_equal_area_thin_flame_stops_automatic_batch():
    real = [{"group_id": "event", "width": 64, "height": 64, "boxes": [[10, 10, 30, 20]]}] * 6
    plan = trial_plan(source(), {"features": features(real), "trusted": True}, 3)
    rows = [
        {
            "group_id": "simulation",
            "width": 64,
            "height": 64,
            "boxes": [[10, 10, 20, 30]],
            "sample_id": item["sample_id"],
        }
        for item in plan["items"]
    ]
    result = decide(plan, rows)
    assert result["state"] == "needs_review"
    assert result["selected"]["differences"]["area"] == 0
    assert "aspect" in result["selected"]["failed_metrics"]
    assert result["selected"]["features"]["aspect"] == 0.5
    # Old queued plans continue with the metrics frozen at submission.
    plan["batch_calibration"]["version"] = 1
    assert decide(plan, rows)["state"] == "accepted"


def complete_trial(client, monkeypatch, job, box):
    from fire_modeling import synthesis_pipeline

    monkeypatch.setattr(
        synthesis_pipeline, "validate_synthesis", lambda *_: {"raw": 12, "augmented": 0}
    )
    worker = {"x-worker-key": (client.test_root / ".cache/platform/worker.key").read_text()}
    lease = client.post("/api/internal/claim", headers=worker).json()
    assert lease["id"] == job["id"]
    plan = job["payload"]["plan"]
    rows = [
        {
            "sample_id": i["sample_id"],
            "group_id": i["source_id"],
            "width": 64,
            "height": 64,
            "boxes": [box],
        }
        for i in plan["items"]
    ]
    write_json(
        client.test_root / "artifacts/platform/jobs" / job["id"] / "render/manifest.json",
        {"samples": rows},
    )
    response = client.post(
        "/api/internal/jobs/" + job["id"],
        headers=worker,
        json={"lease": lease["lease"], "status": "succeeded", "result": {}},
    )
    assert response.status_code == 200, response.text


def test_trusted_batch_auto_queues_production_without_exposing_trials(client, monkeypatch):
    from platform_api import batch_calibration as calibration

    login(client)
    batch(client)
    monkeypatch.setattr(calibration, "plan_for", lambda *_: {"sources": [source()]})
    monkeypatch.setattr(calibration, "verify_guided_source", lambda *_: None)
    reviewed = [
        {
            "sample_id": str(i),
            "group_id": "event",
            "sha256": str(i),
            "width": 64,
            "height": 64,
            "boxes": [[1, 2, 10, 12]],
            "review_status": "approved",
        }
        for i in range(9)
    ]
    monkeypatch.setattr(calibration, "sample_views", lambda _: reviewed)
    body = {
        "run_id": "reference-real",
        "source_id": "a" * 24,
        "idempotency_key": "same-calibration",
    }
    response = client.post(PATH, json=body)
    assert response.status_code == 200, response.text
    job = response.json()
    assert len(job["payload"]["plan"]["items"]) == 12
    assert job["payload"]["plan"]["counts"]["new_fds_solves"] == 0
    assert client.post(PATH, json=body).json()["id"] == job["id"]
    complete_trial(client, monkeypatch, job, [1, 2, 10, 12])
    with client.factory() as db:
        saved = db.get(Job, job["id"])
        result = saved.result["batch_calibration"]
        assert result["state"] == "accepted"
        assert result["selected"]["key"] == "baseline"
        child = db.get(Job, result["production_job_id"])
        assert child.payload["plan"]["calibrated_from"]["trial_id"] == saved.id
        assert child.status == "queued" and len(child.payload["plan"]["items"]) == 3
        assert db.get(Run, saved.id) is None


def test_holdout_rejected_by_reference_and_by_batch(client, monkeypatch):
    from platform_api import batch_calibration as calibration

    login(client)
    batch(client)
    holdout = create(client, purpose="holdout").json()
    monkeypatch.setattr(calibration, "plan_for", lambda *_: {"sources": [source()]})
    monkeypatch.setattr(calibration, "verify_guided_source", lambda *_: None)
    body = {"source_id": "a" * 24, "idempotency_key": "manual-calibration"}
    assert client.post(PATH, json={**body, "reference_id": holdout["id"]}).status_code == 400
    assert client.post(PATH, json={**body, "run_id": "reference-real"}).status_code == 400


def test_small_reference_stops_for_single_confirmation(client, monkeypatch):
    from platform_api import batch_calibration as calibration

    login(client)
    batch(client)
    reference = create(client).json()
    monkeypatch.setattr(calibration, "plan_for", lambda *_: {"sources": [source()]})
    monkeypatch.setattr(calibration, "verify_guided_source", lambda *_: None)
    response = client.post(
        PATH,
        json={
            "source_id": "a" * 24,
            "idempotency_key": "manual-calibration",
            "reference_id": reference["id"],
        },
    )
    assert response.status_code == 200, response.text
    job = response.json()
    complete_trial(client, monkeypatch, job, [1, 2, 10, 12])
    with client.factory() as db:
        result = db.get(Job, job["id"]).result["batch_calibration"]
        assert result["state"] == "needs_review" and "production_job_id" not in result
    confirm = PATH + "/" + job["id"] + "/confirm"
    child = client.post(confirm, json={"candidate": "baseline"})
    assert child.status_code == 200, child.text
    assert client.post(confirm, json={"candidate": "baseline"}).json()["id"] == child.json()["id"]


def test_unreviewed_batch_reuses_checkpoint_and_keeps_estimates_provisional(client, monkeypatch):
    from platform_api import batch_calibration as calibration

    login(client)
    real = batch(client)
    # Keep one reviewed row and let the project detector handle the pending rows.
    review_file = real / "reviews.json"
    from fire_modeling.io import read_json

    reviews = read_json(review_file)
    reviews["current"] = {"0": reviews["current"]["0"]}
    write_json(review_file, reviews)
    model_id = "b" * 24
    with client.factory.begin() as db:
        db.add(
            Job(
                id=model_id,
                project_id="ai07",
                kind="detector-pair",
                status="succeeded",
                idempotency_key="test-calibration-detector",
                payload={},
                result={"groups": {"baseline": {}}},
            )
        )
    weights = (
        client.test_root / "artifacts/platform/jobs" / model_id / "results/baseline/weights/best.pt"
    )
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"test checkpoint")
    monkeypatch.delenv("AI07_GPU_ENABLED", raising=False)
    monkeypatch.setattr(calibration, "plan_for", lambda *_: {"sources": [source()]})
    monkeypatch.setattr(calibration, "verify_guided_source", lambda *_: None)
    response = client.post(
        PATH,
        json={
            "run_id": "reference-real",
            "source_id": "a" * 24,
            "idempotency_key": "inference-calibration",
        },
    )
    assert response.status_code == 200, response.text
    job = response.json()
    payload = job["payload"]
    assert job["kind"] == "detector-inference" and payload["model_job_id"] == model_id
    assert payload["sample_ids"] == ["0", "1", "2"]
    worker = {"x-worker-key": (client.test_root / ".cache/platform/worker.key").read_text()}
    lease = client.post("/api/internal/claim", headers=worker).json()
    report = {
        key: payload[key]
        for key in (
            "run_id",
            "model_job_id",
            "model_group",
            "model_sha256",
            "manifest_sha256",
            "threshold",
            "imgsz",
        )
    }
    report.update(
        samples=[
            {"sample_id": id, "detections": [{"xyxy": [1, 2, 10, 12], "score": 0.8}]}
            for id in payload["sample_ids"]
        ],
        detected_images=3,
    )
    write_json(client.test_root / "artifacts/platform/jobs" / job["id"] / "detections.json", report)
    finished = client.post(
        "/api/internal/jobs/" + job["id"],
        headers=worker,
        json={"lease": lease["lease"], "status": "succeeded"},
    )
    assert finished.status_code == 200, finished.text
    with client.factory() as db:
        child = db.get(Job, db.get(Job, job["id"]).result["calibration_job_id"])
        evidence = child.payload["plan"]["batch_calibration"]["evidence"]
        assert evidence["origin"] == "detector_estimate" and evidence["trusted"] is False
        assert evidence["features"]["images"] == 3
