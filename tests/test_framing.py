"""Focal recommendations preserve frame provenance and keep trials out of training runs."""

from PIL import Image
import pytest

from fire_modeling.editor_contract import resolved_scene, upstream
from fire_modeling.framing import focal_candidates, rank_trials, target_fraction
from fire_modeling.io import sha256, write_json
from platform_api.db import Job
from test_platform import login
from test_real_references import batch, create, save_scene


def test_estimate_and_rank_only_complete_and_improved_candidates():
    estimate, samples = focal_candidates(0.033, 0.0673, 1)
    assert estimate == pytest.approx(0.7, abs=0.001)
    assert samples == [0.6, 0.7, 0.8]
    assert focal_candidates(0.001, 0.5, 1)[1] == [0.5, 0.6, 0.7]
    real = [
        {"width": 100, "height": 100, "group_id": "a", "boxes": [[5, 5, 15, 15]]},
        {"width": 100, "height": 100, "group_id": "a", "boxes": [[5, 5, 15, 15]]},
        {"width": 100, "height": 100, "group_id": "b", "boxes": [[5, 5, 25, 25]]},
    ]
    assert target_fraction(real) == (0.025, 3, 2)
    trials = [
        {"width": 100, "height": 100, "sample_id": str(i), "render_profile": {}, "boxes": boxes}
        for i, boxes in enumerate(([], [[0, 0, 10, 10]], [[5, 5, 25, 22]], [[5, 5, 40, 40]]))
    ]
    ranked, best = rank_trials(trials, 0.033, 0.0673)
    assert best["sample_id"] == "2"
    assert all(row["fraction"] is None for row in ranked[-2:])
    assert rank_trials(trials, 0.033, 0.033)[1] is None


def test_framing_job_pins_frame_and_does_not_register_dataset(client):
    login(client)
    prefix = "/api/projects/ai07"
    batch(client)
    reference = create(client).json()["id"]
    saved = save_scene(client)
    source = client.post(
        prefix + "/scene-editor/generate",
        json={
            "scene_id": saved["id"],
            "scene_revision": 1,
            "generation": {"engine": "fds", "frame_count": 4},
            "idempotency_key": "source-for-framing",
        },
    ).json()
    jobs = client.test_root / "artifacts/platform/jobs"
    root = jobs / source["id"] / "physics"
    frames = [
        {"time_s": i, "file": f"{i}.npz", "sha256": str(i) * 64, "max_hrrpuv_kw_m3": 20}
        for i in (1, 2, 3)
    ]
    write_json(root / "volume/volume.json", {"frames": frames})
    write_json(
        root / "handoff.json",
        {
            "config": source["payload"]["config"],
            "volume_sha256": sha256(root / "volume/volume.json"),
        },
    )
    with client.factory.begin() as db:
        db.get(Job, source["id"]).status = "succeeded"
    inputs = {"source_ids": [source["id"]], "options": {"time_count": 2, "modes": []}}
    planned = client.post(prefix + "/synthesis/preview", json=inputs).json()
    baseline = client.post(
        prefix + "/synthesis",
        json={
            **inputs,
            "plan_hash": planned["plan_hash"],
            "idempotency_key": "baseline-for-framing",
        },
    ).json()
    id = baseline["payload"]["plan"]["items"][0]["sample_id"]
    image = jobs / baseline["id"] / "render/images/base.png"
    image.parent.mkdir(parents=True)
    Image.new("RGB", (64, 64), "red").save(image)
    write_json(
        image.parent.parent / "manifest.json",
        {
            "plan_hash": baseline["payload"]["plan_hash"],
            "samples": [
                {
                    "sample_id": id,
                    "image": "images/base.png",
                    "sha256": sha256(image),
                    "width": 64,
                    "height": 64,
                    "source": "fds_openvdb_volume",
                    "boxes": [[6, 7, 25, 29]],
                    "render_profile": {},
                }
            ],
        },
    )
    with client.factory.begin() as db:
        db.get(Job, baseline["id"]).status = "succeeded"
    submitted = client.post(
        prefix + "/synthesis/framing-trial",
        json={"reference_id": reference, "baseline_job_id": baseline["id"], "sample_id": id},
    )
    assert submitted.status_code == 200, submitted.text
    trial = submitted.json()
    plan = trial["payload"]["plan"]
    assert len(plan["items"]) == 3 and not trial["payload"]["enhance"]
    assert {item["field"]["sha256"] for item in plan["items"]} == {"1" * 64}
    assert len({item["render_profile"]["focal_scale"] for item in plan["items"]}) == 3
    assert plan["framing_trial"]["reference_groups"] == 1
    rows = []
    render = jobs / trial["id"] / "render"
    render.mkdir(parents=True)
    for i, item in enumerate(plan["items"]):
        file = render / f"{i}.png"
        Image.new("RGB", (64, 64), (i * 40, 80, 0)).save(file)
        rows.append(
            {
                "sample_id": item["sample_id"],
                "parent_id": None,
                "image": file.name,
                "sha256": sha256(file),
                "width": 64,
                "height": 64,
                "boxes": [[4, 4, 13, 14]],
                "source": "fds_openvdb_volume",
                "render_profile": item["render_profile"],
                "weather": "clear",
                "mask": file.name,
                "depth": file.name,
                "scene_editor": {"viewpoint": "侧视"},
                "control_hashes": {},
                "physical_volume": {"time_s": 1},
            }
        )
    write_json(
        render / "manifest.json",
        {
            "plan_hash": trial["payload"]["plan_hash"],
            "samples": rows,
            "status": "success_candidates_only",
        },
    )
    headers = {"x-worker-key": (client.test_root / ".cache/platform/worker.key").read_text()}
    claim = client.post("/api/internal/claim", headers=headers).json()
    assert claim["id"] == trial["id"]
    finished = client.post(
        "/api/internal/jobs/" + trial["id"],
        headers=headers,
        json={"lease": claim["lease"], "status": "succeeded"},
    )
    assert finished.status_code == 200, finished.text
    report = client.get(prefix + "/synthesis/jobs/" + trial["id"] + "/result").json()
    assert report["framing_trial"]["best"]["fraction"] == 90 / 4096
    assert report["run_id"] is None


@pytest.mark.parametrize("boxes", [[], [[4, 4, 13, 14]]])
def test_guided_preview_only_registers_confirmed_batch(client, boxes):
    login(client)
    prefix = "/api/projects/ai07"
    synthesis = prefix + "/synthesis"
    scene = save_scene(client)
    source = client.post(
        prefix + "/scene-editor/generate",
        json={
            "scene_id": scene["id"],
            "scene_revision": 1,
            "generation": {"engine": "fds", "frame_count": 4},
            "idempotency_key": "source-for-guided",
        },
    ).json()
    jobs = client.test_root / "artifacts/platform/jobs"
    physics = jobs / source["id"] / "physics"
    frames = [
        {"time_s": i, "file": f"{i}.npz", "sha256": str(i) * 64, "max_hrrpuv_kw_m3": 20}
        for i in (1, 2)
    ]
    write_json(physics / "volume/volume.json", {"frames": frames})
    config = source["payload"]["config"]
    editor_scene, spec = resolved_scene(config["editor_scene"])
    models = upstream().normalize_placements(
        spec, editor_scene["placements"], editor_scene["origin_fuel"]
    )
    editor_manifest = {
        "models": [
            {
                "asset_id": model["asset_id"],
                "sha256": sha256(model["asset_path"]) if model["asset_path"] else None,
            }
            for model in models
        ]
    }
    editor_file = physics / "editor-scene.json"
    hrr = physics / "hrr.csv"
    hrr.write_text("time,hrr\n1,20\n", encoding="utf-8")
    handoff = {
        "config": config,
        "volume_sha256": sha256(physics / "volume/volume.json"),
        "hrr_csv": hrr.name,
        "sha256": sha256(hrr),
        "editor_manifest": editor_file.name,
    }
    with client.factory.begin() as db:
        db.get(Job, source["id"]).status = "succeeded"
    inputs = {
        "source_id": source["id"],
        "target": "small_flame",
        "idempotency_key": "guided-preview",
    }
    write_json(editor_file, {"models": [{"asset_id": "obsolete", "sha256": None}]})
    write_json(physics / "handoff.json", {**handoff, "editor_sha256": sha256(editor_file)})
    rejected = client.post(synthesis + "/guide/preview", json=inputs)
    assert rejected.status_code == 400 and "重新计算" in rejected.json()["detail"]
    write_json(editor_file, editor_manifest)
    write_json(physics / "handoff.json", {**handoff, "editor_sha256": sha256(editor_file)})
    response = client.post(synthesis + "/guide/preview", json=inputs)
    assert response.status_code == 200, response.text
    trial = response.json()
    plan = trial["payload"]["plan"]
    assert plan["counts"]["raw"] == 1 and plan["guided_preview"]["batch_count"] == 2
    assert plan["options"]["profile"]["focal_scale"] == 0.7 and not trial["payload"]["enhance"]
    confirmation = {"preview_id": trial["id"]}
    assert client.post(synthesis + "/guide/confirm", json=confirmation).status_code == 400

    headers = {"x-worker-key": (client.test_root / ".cache/platform/worker.key").read_text()}

    def finish(job):
        render = jobs / job["id"] / "render"
        render.mkdir(parents=True)
        image = render / "fire.png"
        Image.new("RGB", (64, 64), "red").save(image)
        rows = [
            {
                "sample_id": item["sample_id"],
                "parent_id": None,
                "image": image.name,
                "sha256": sha256(image),
                "width": 64,
                "height": 64,
                "boxes": boxes,
                "source": "fds_openvdb_volume",
                "weather": item["weather"],
                "mask": image.name,
                "depth": image.name,
                "depth_m": image.name,
                "scene_editor": {"viewpoint": "侧视"},
                "control_hashes": {},
                "physical_volume": {"time_s": item["field"]["time_s"]},
            }
            for item in job["payload"]["plan"]["items"]
        ]
        write_json(
            render / "manifest.json",
            {
                "plan_hash": job["payload"]["plan_hash"],
                "samples": rows,
                "status": "success_candidates_only",
            },
        )
        claim = client.post("/api/internal/claim", headers=headers).json()
        assert claim["id"] == job["id"]
        done = client.post(
            "/api/internal/jobs/" + job["id"],
            headers=headers,
            json={"lease": claim["lease"], "status": "succeeded"},
        )
        assert done.status_code == 200, done.text
        return client.get(synthesis + "/jobs/" + job["id"] + "/result").json()

    result = finish(trial)
    assert result["run_id"] is None
    assert client.get(result["samples"][0]["image"]).status_code == 200
    assert (
        client.post(
            synthesis + "/jobs/" + trial["id"] + "/enhance", json={"mode": "flame"}
        ).status_code
        == 400
    )
    response = client.post(synthesis + "/guide/confirm", json=confirmation)
    if not boxes:
        assert response.status_code == 400
        return
    assert response.status_code == 200, response.text
    batch_job = response.json()
    batch_plan = batch_job["payload"]["plan"]
    assert batch_plan["options"]["profile"] == plan["options"]["profile"]
    assert batch_plan["counts"]["raw"] == 2 and batch_plan["counts"]["requested_augmented"] == 0
    assert plan["items"][0] in batch_plan["items"]
    assert (
        client.post(synthesis + "/guide/confirm", json=confirmation).json()["id"] == batch_job["id"]
    )
    assert finish(batch_job)["run_id"] == batch_job["id"]
