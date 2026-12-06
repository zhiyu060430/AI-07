"""Exercise import, inference queue, artifact gates and separate reviewed scoring."""

from io import BytesIO
import json
from zipfile import ZipFile

from PIL import Image

from fire_modeling.io import write_json
from fire_modeling.synthesis_contracts import RenderProfile
from platform_api.db import Job
from test_platform import login

PREFIX = "/api/projects/ai07"


def test_raw_import_detection_and_review_are_separate(client):
    login(client)
    model_id = "a" * 24
    with client.factory.begin() as db:
        db.add(
            Job(
                id=model_id,
                project_id="ai07",
                kind="detector-pair",
                status="succeeded",
                idempotency_key="test-model",
                payload={"name": "Test", "parameters": {"imgsz": 384}},
                result={"groups": {"augmented": {}}},
            )
        )
    root = client.test_root / "artifacts/platform/jobs"
    weights = root / model_id / "results/augmented/weights/best.pt"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"fixture model")
    choices = client.get(PREFIX + "/detection/models").json()
    assert [(m["job_id"], m["group"]) for m in choices] == [(model_id, "augmented")]

    files = BytesIO()
    with ZipFile(files, "w") as archive:
        archive.writestr(
            "coco.json",
            json.dumps(
                {
                    "images": [{"id": 1, "file_name": "fire.png", "width": 64, "height": 64}],
                    "annotations": [],
                    "categories": [{"id": 1, "name": "fire"}],
                }
            ),
        )
        pixels = BytesIO()
        Image.new("RGB", (64, 64), (12, 24, 36)).save(pixels, "PNG")
        archive.writestr("images/fire.png", pixels.getvalue())
    imported = client.post(
        PREFIX + "/import-coco",
        files={"file": ("dev.zip", files.getvalue())},
        data={"source_url": "https://example.org/test", "license_note": "fixture"},
    )
    assert imported.status_code == 200, imported.text
    batch = imported.json()["id"]
    samples = [s for s in client.get(PREFIX + "/samples").json() if s["run_id"] == batch]
    sample = samples[0]
    assert sample["boxes"] == [] and sample["review_status"] == "pending"
    args = {
        "run_id": batch,
        "model_job_id": model_id,
        "model_group": "augmented",
        "threshold": 0.25,
    }
    invalid = client.post(
        PREFIX + "/detection/jobs", json={**args, "model_group": "../../untrusted"}
    )
    assert invalid.status_code == 400
    submitted = client.post(PREFIX + "/detection/jobs", json=args)
    assert submitted.status_code == 200, submitted.text
    task = submitted.json()
    report_url = PREFIX + "/detection/jobs/" + task["id"]
    assert client.get(report_url).status_code == 409
    headers = {"x-worker-key": (client.test_root / ".cache/platform/worker.key").read_text()}
    claim = client.post("/api/internal/claim", headers=headers).json()
    assert claim["id"] == task["id"]
    report = {
        key: task["payload"][key]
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
            {
                "sample_id": sample["sample_id"],
                "detections": [{"xyxy": [3, 4, 20, 30], "score": 0.8}],
            }
        ],
        detected_images=1,
    )
    result_file = root / task["id"] / "detections.json"
    done = "/api/internal/jobs/" + task["id"]
    write_json(result_file, {**report, "samples": []})
    finish = {"lease": claim["lease"], "status": "succeeded"}
    assert client.post(done, headers=headers, json=finish).status_code == 400
    write_json(result_file, report)
    assert client.post(done, headers=headers, json=finish).status_code == 200
    visible = client.get(report_url).json()
    assert visible["samples"] == report["samples"] and visible["reviewed_metrics"] is None
    review = client.post(
        "/api/runs/" + batch + "/review",
        json={"sample_id": sample["sample_id"], "decision": "approved", "boxes": [[3, 4, 20, 30]]},
    )
    assert review.status_code == 200, review.text
    compared = client.get(report_url).json()
    assert compared["reviewed_metrics"]["tp"] == 1 and compared["reviewed_metrics"]["fn"] == 0
    write_json(result_file, {**report, "detected_images": 0})
    assert client.get(report_url).status_code == 409


def test_fixed_optics_profile_is_explicit_and_preserves_legacy_default():
    assert "transfer_mode" not in RenderProfile.parse({"exposure": 0}).to_dict()
    assert RenderProfile.parse({"transfer_mode": "fixed"}).to_dict()["transfer_mode"] == "fixed"
