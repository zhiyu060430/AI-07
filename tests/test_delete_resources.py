"""Delete endpoints for scenes, sample runs, and dataset versions."""

import json
import uuid

from platform_api import app as web
from platform_api.db import Job, Run, Version


def login_admin(client):
    res = client.post(
        "/api/setup",
        json={"username": "admin_del", "password": "test-only-long-password"},
    )
    assert res.status_code == 200
    return res.json()


def test_delete_scene_and_active_job_guard(client):
    login_admin(client)
    created = client.post("/api/projects/ai07/scene-editor/templates/corridor").json()
    scene_id = created["id"]
    job_id = f"job-active-{uuid.uuid4().hex[:8]}"

    with web.Session() as db:
        db.add(
            Job(
                id=job_id,
                project_id="ai07",
                idempotency_key=job_id,
                kind="video",
                status="running",
                stage="running",
                payload={"scene_id": scene_id},
            )
        )
        db.commit()

    blocked = client.delete(f"/api/projects/ai07/scenes/{scene_id}")
    assert blocked.status_code == 409

    with web.Session() as db:
        job = db.get(Job, job_id)
        job.status = "succeeded"
        db.commit()

    deleted = client.delete(f"/api/projects/ai07/scenes/{scene_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    scenes = client.get("/api/projects/ai07/scenes").json()
    assert all(row["id"] != scene_id for row in scenes)


def test_delete_version_and_run_with_reference_guard(client):
    login_admin(client)
    suffix = uuid.uuid4().hex[:8]
    run_id = f"run-del-{suffix}"
    rel_path = f"artifacts/platform/runs/{run_id}"
    run_dir = web.ROOT / rel_path
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "manifest.json").write_text(json.dumps({"samples": []}), encoding="utf-8")

    version_id = f"ver-del-{suffix}"
    archive = web.ROOT / f"artifacts/platform/archives/{version_id}.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(b"PK\x03\x04test")

    with web.Session() as db:
        db.add(
            Run(
                id=run_id,
                project_id="ai07",
                name="待删批次",
                relative_path=rel_path,
                route="physics",
            )
        )
        db.add(
            Version(
                id=version_id,
                project_id="ai07",
                name=f"v-del-{suffix}",
                run_id=run_id,
                status="published",
                result={"source_run_ids": [run_id]},
            )
        )
        db.commit()

    blocked_run = client.delete(f"/api/runs/{run_id}")
    assert blocked_run.status_code == 409

    del_ver = client.delete(f"/api/versions/{version_id}")
    assert del_ver.status_code == 200
    assert not archive.exists()

    del_run = client.delete(f"/api/runs/{run_id}")
    assert del_run.status_code == 200
    assert not run_dir.exists()
