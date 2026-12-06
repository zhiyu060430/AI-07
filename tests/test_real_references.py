"""Isolated reference/linkage contracts; fixture images are not research evidence."""

from copy import deepcopy

from PIL import Image

from platform_api.db import Run, Job, RealReference
from platform_api.references import conditions
from fire_modeling.io import read_json, write_json, sha256
from fire_modeling.dataset import review
from test_platform import login
import pytest

PREFIX = "/api/projects/ai07"


def batch(client, name="reference-real", source="real", group=None):
    root = client.test_root / "artifacts" / name
    rows = []
    for i in range(3):
        file = root / f"images/{i}.png"
        file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 64), (30 + i * 25, 80 if source == "real" else 120, 12)).save(file)
        rows.append(
            {
                "sample_id": str(i),
                "image": f"images/{i}.png",
                "sha256": sha256(file),
                "source": source,
                "width": 64,
                "height": 64,
                "boxes": [[1, 2, 10, 12]] if i < 2 else [],
                "parent_id": None,
                "group_id": group or name,
            }
        )
    write_json(root / "manifest.json", {"status": "success_candidates_only", "samples": rows})
    for row in rows:
        review(root, row["sample_id"], "TEST_FIXTURE", boxes=row["boxes"])
    with client.factory.begin() as db:
        db.add(
            Run(
                id=name,
                project_id="ai07",
                name=name,
                route="real" if source == "real" else "physics",
                relative_path="artifacts/" + name,
            )
        )
    return root


def create(client, **patch):
    return client.post(
        PREFIX + "/references",
        json={
            "run_id": "reference-real",
            "name": "测试参照",
            "purpose": "calibration",
            "sample_ids": ["0", "1"],
            "conditions": {},
            **patch,
        },
    )


def save_scene(client, revision=0):
    response = client.put(
        PREFIX + "/scenes/room",
        json={
            "expected_revision": revision,
            "editor_scene": {"scenario": "房间火灾", "placements": [], "viewpoints": ["侧视"]},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_unknown_conditions_are_not_synthetic_measurements():
    result = conditions({})
    assert result["wind_m_s"]["value"] is None
    with pytest.raises(ValueError):
        conditions({"wind_m_s": {"provenance": "unknown", "value": 1}})
    with pytest.raises(ValueError):
        conditions({"temperature_c": {"provenance": "measured", "value": True, "note": "test"}})
    with pytest.raises(ValueError):
        conditions({"humidity_pct": {"provenance": "provided", "value": 101, "note": "test"}})
    with pytest.raises(ValueError):
        conditions({"wind_m_s": {"provenance": "estimated", "value": 2}})


def test_reference_snapshot_does_not_follow_later_reviews(client):
    login(client)
    root = batch(client)
    row = create(
        client,
        conditions={"wind_m_s": {"provenance": "estimated", "value": 2, "note": "测试范围1–3"}},
    )
    assert row.status_code == 200, row.text
    row = row.json()
    assert row["count"] == 2 and row["conditions"]["temperature_c"]["value"] is None
    review(root, "0", "TEST_FIXTURE", boxes=[[2, 3, 11, 13]])
    detail = client.get(PREFIX + "/references/" + row["id"]).json()
    assert detail["samples"][0]["boxes"] == [[1, 2, 10, 12]]
    assert client.get(detail["samples"][0]["url"]).status_code == 200
    other = client.post("/api/projects", json={"name": "other"}).json()["id"]
    assert client.get(f"/api/projects/{other}/references/{row['id']}").status_code == 404
    assert client.get(PREFIX + f"/references/{row['id']}/images/no-such-image").status_code == 404


def test_reference_rejects_pending_negative_and_conflicting_purpose(client):
    login(client)
    root = batch(client)
    assert create(client, sample_ids=["2"]).status_code == 400
    review(root, "1", "TEST_FIXTURE", "rejected", boxes=[])
    assert create(client).status_code == 400
    review(root, "1", "TEST_FIXTURE", "approved", boxes=[[1, 2, 10, 12]])
    assert create(client).status_code == 200
    assert create(client, purpose="holdout").status_code == 400
    # An alternate event frame cannot leak into holdout merely by having a different hash.
    assert create(client, purpose="holdout", sample_ids=["1"]).status_code == 400


def test_scene_binding_revision_and_task_provenance(client):
    login(client)
    batch(client)
    ref = create(client).json()
    save_scene(client)
    path = PREFIX + "/scenes/room/reference"
    link = client.post(path, json={"reference_id": ref["id"], "expected_revision": 1})
    assert link.status_code == 200, link.text
    assert link.json()["stale"] is False
    body = {
        "scene_id": "room",
        "scene_revision": 1,
        "generation": {"engine": "fds", "frame_count": 4, "duration_s": 5, "mesh_policy": "auto"},
        "idempotency_key": "reference-test-job",
    }
    queued = client.post(PREFIX + "/scene-editor/generate", json=body)
    assert queued.status_code == 200, queued.text
    assert queued.json()["payload"]["real_reference"]["sha256"] == ref["sha256"]
    original = deepcopy(queued.json()["payload"]["real_reference"])
    save_scene(client, 1)
    assert client.get(path).json()["stale"] is True
    body.update(scene_revision=2, idempotency_key="reference-stale-job")
    assert client.post(PREFIX + "/scene-editor/generate", json=body).status_code == 409
    direct = client.post(
        PREFIX + "/scene-editor/generate",
        json={
            **body,
            "reference_mode": "independent",
            "idempotency_key": "independent-stale-reference",
        },
    )
    assert direct.status_code == 200, direct.text
    assert "real_reference" not in direct.json()["payload"]
    assert client.get(path).json()["stale"] is True
    assert (
        client.post(path, json={"reference_id": ref["id"], "expected_revision": 1}).status_code
        == 409
    )
    assert (
        client.post(path, json={"reference_id": ref["id"], "expected_revision": 2}).status_code
        == 200
    )
    with client.factory() as db:
        assert db.get(Job, queued.json()["id"]).payload["real_reference"] == original


def test_holdout_is_not_available_for_scene_tuning_or_legacy_bypass(client):
    login(client)
    batch(client)
    batch(client, "reference-synthetic", "fds_openvdb_volume")
    ref = create(client, purpose="holdout").json()
    save_scene(client)
    assert (
        client.post(
            PREFIX + "/scenes/room/reference",
            json={"reference_id": ref["id"], "expected_revision": 1},
        ).status_code
        == 400
    )
    request = {
        "reference_id": ref["id"],
        "synthetic_run": "reference-synthetic",
        "selection": "raw",
        "metric": "color-js",
    }
    assert client.post(PREFIX + "/evaluations/distribution", json=request).status_code == 400
    assert (
        client.post(
            PREFIX + "/evaluations/distribution",
            json={
                "real_run": "reference-real",
                "synthetic_run": "reference-synthetic",
                "selection": "raw",
                "metric": "color-js",
            },
        ).status_code
        == 400
    )
    accepted = client.post(
        PREFIX + "/evaluations/distribution", json={**request, "intent": "acceptance"}
    )
    assert accepted.status_code == 200, accepted.text


def test_reference_pair_freezes_identical_crop_rule_and_is_idempotent(client):
    login(client)
    real = batch(client)
    batch(client, "reference-synthetic", "fds_openvdb_volume")
    ref = create(client).json()
    body = {
        "reference_id": ref["id"],
        "synthetic_run": "reference-synthetic",
        "selection": "raw",
        "metric": "color-js",
    }
    result = client.post(PREFIX + "/evaluations/distribution", json=body)
    assert result.status_code == 200, result.text
    jobs = result.json()["batch_jobs"]
    assert len(jobs) == 2
    with client.factory() as db:
        rows = [db.get(Job, id) for id in jobs]
        assert [r.payload["evaluation_snapshot"]["view"] for r in rows] == ["whole", "flame"]
        assert all(
            r.payload["evaluation_snapshot"]["counts"] == {"real": 2, "synthetic": 2} for r in rows
        )
        cropped = client.test_root / rows[1].payload["real_path"]
        report = read_json(cropped.parent / "snapshot.json")
        assert report["padding_fraction"] == 0.15
        assert report["samples"][0]["crop_xyxy"] == [0, 0, 12, 14]
        assert Image.open(cropped / "000000.png").size == (12, 14)
        frozen_root = client.test_root / rows[0].payload["real_path"]
        assert sha256(frozen_root / "000000.png") == sha256(real / "images/0.png")
    duplicate = client.post(PREFIX + "/evaluations/distribution", json=body)
    assert duplicate.status_code == 200 and duplicate.json()["batch_jobs"] == jobs
    # The immutable real reference, including its old boxes, survives later source edits.
    review(real, "0", "TEST_FIXTURE", boxes=[[4, 4, 20, 20]])
    duplicate = client.post(PREFIX + "/evaluations/distribution", json=body)
    assert duplicate.status_code == 200 and duplicate.json()["batch_jobs"] == jobs


def test_reviewed_batch_can_start_fire_only_development_fid_without_a_reference(client):
    login(client)
    batch(client)
    batch(client, "reference-synthetic", "fds_openvdb_volume")
    endpoint = PREFIX + "/evaluations/distribution"
    data = {
        "real_run": "reference-real",
        "synthetic_run": "reference-synthetic",
        "positive_only": True,
        "views": ["whole", "flame"],
    }
    assert client.post(endpoint, json={**data, "intent": "acceptance"}).status_code == 400
    response = client.post(endpoint, json=data)
    assert response.status_code == 200, response.text
    assert len(response.json()["batch_jobs"]) == 2
    snapshot = response.json()["payload"]["evaluation_snapshot"]
    assert snapshot["real_run_name"] == "reference-real" and snapshot["intent"] == "calibration"
    assert snapshot["positive_only"] is True
    assert snapshot["counts"] == {"real": 2, "synthetic": 2}
    assert client.get(PREFIX + "/references").json() == []


def test_fid_tuned_filter_requires_recorded_production_job(client):
    login(client)
    batch(client)
    batch(client, "reference-synthetic", "fds_openvdb_volume")
    ref = create(client).json()
    endpoint = PREFIX + "/evaluations/distribution"
    body = {
        "reference_id": ref["id"],
        "synthetic_run": "reference-synthetic",
        "synthetic_mode": "tuned",
        "views": ["whole"],
    }
    assert client.post(endpoint, json=body).status_code == 400
    with client.factory() as db:
        db.add(
            Job(
                id="tuned-production",
                project_id="ai07",
                idempotency_key="test-tuned-production",
                kind="synthesis",
                status="succeeded",
                payload={"plan": {"calibrated_from": {"trial_id": "trial"}}},
                result={"run_id": "reference-synthetic"},
            )
        )
        db.commit()
    modes = client.get(PREFIX + "/evaluations/capabilities").json()["synthetic_modes"]
    assert modes["reference-synthetic"] == "tuned"
    response = client.post(endpoint, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["payload"]["evaluation_snapshot"]["synthetic_mode"] == "tuned"


def test_reference_detects_tampering_before_scene_link(client):
    login(client)
    batch(client)
    ref = create(client).json()
    save_scene(client)
    with client.factory() as db:
        stored = db.get(RealReference, ref["id"])
        root = client.test_root / "artifacts" / stored.snapshot["artifact_path"]
    (root / "images/000000.png").write_bytes(b"TEST_TAMPERED_BYTES")
    assert (
        client.post(
            PREFIX + "/scenes/room/reference",
            json={"reference_id": ref["id"], "expected_revision": 1},
        ).status_code
        == 400
    )


def test_raw_job_cannot_forge_reference_provenance(client):
    from fire_modeling.config import SceneConfig

    login(client)
    response = client.post(
        PREFIX + "/jobs",
        json={
            "config": SceneConfig(width=64, height=64).to_dict(),
            "route": "preview",
            "count": 1,
            "enhance": False,
            "idempotency_key": "forged-reference",
            "real_reference": {"id": "forged-id", "sha256": "forged-hash"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["payload"]["real_reference"] is None
