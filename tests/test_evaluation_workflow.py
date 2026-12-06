"""Evaluation gates use deliberate test fixtures, never simulated acceptance scores."""

import pytest
from PIL import Image
from fire_modeling.io import read_json, write_json, sha256
from fire_modeling.evaluation_data import (
    freeze_reviewed,
    prepare_detector_pair,
    detector_inputs,
    validate_pair_report,
)
from fire_modeling.evaluation_data import select_synthetic_inputs
from fire_modeling.dataset import review


def version(root, source="real", splits=("train", "val", "test")):
    rows = []
    for i, split in enumerate(splits):
        path = root / f"images/{i}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 64), ((i * 50 + 3) % 256, 50 if source == "real" else 90, 8)).save(
            path
        )
        rows.append(
            {
                "sample_id": f"x{i}",
                "source": source,
                "image": f"images/{i}.png",
                "sha256": sha256(path),
                "width": 64,
                "height": 64,
                "boxes": [[3, 4, 15, 16]],
                "annotation_status": "approved",
                "group_id": f"{source}_{i}",
                "split": split,
            }
        )
    write_json(root / "version.json", {"samples": rows})
    write_json(root / "checksums.json", {"version.json": sha256(root / "version.json")})
    return rows


def test_reviewed_snapshot_filters_and_freezes(tmp_path):
    root = tmp_path / "run"
    rows = version(root)
    rows.append({**rows[0], "sample_id": "enh", "source": "diffusion", "image": "images/enh.png"})
    Image.new("RGB", (64, 64), "orange").save(root / "images/enh.png")
    rows[-1]["sha256"] = sha256(root / "images/enh.png")
    write_json(root / "manifest.json", {"status": "success_candidates_only", "samples": rows})
    with pytest.raises(ValueError, match="人工审核"):
        freeze_reviewed(root, tmp_path / "empty")
    for r in rows:
        review(root, r["sample_id"], "test-reviewer")
    snapshot = freeze_reviewed(root, tmp_path / "frozen", "raw")
    assert len(snapshot["samples"]) == 3
    review(root, "x0", "test-reviewer", "rejected")
    assert len(read_json(tmp_path / "frozen/snapshot.json")["samples"]) == 3
    with pytest.raises(ValueError, match="至少"):
        freeze_reviewed(root, tmp_path / "few", "enhanced")
    (root / "images/1.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="结构"):
        freeze_reviewed(root, tmp_path / "changed")


def test_selected_scene_can_merge_reviewed_samples_with_reused_ids(tmp_path):
    from fire_modeling.dataset import merge_runs, publish

    roots = [tmp_path / "left", tmp_path / "right"]
    for root, source in zip(roots, ("real", "blender"), strict=True):
        samples = version(root, source)
        write_json(
            root / "manifest.json", {"status": "success_candidates_only", "samples": samples}
        )
        review(root, "x0", "tester")
        review(root, "x1", "tester")
    merged = tmp_path / "merged"
    merge_runs(roots, merged, selections={roots[0]: ("left", {"x0"}), roots[1]: ("right", {"x0"})})
    frozen = publish(merged, tmp_path / "frozen", "test-scene")
    assert [s["sample_id"] for s in frozen["samples"]] == ["left_x0", "right_x0"]
    assert [s["group_id"] for s in frozen["samples"]] == ["real_0", "blender_0"]
    assert all(s["source_sample_id"] == "x0" for s in frozen["samples"])


def test_synthetic_training_export_has_no_empty_validation_files(tmp_path):
    from fire_modeling.dataset import export_version, publish

    root = tmp_path / "synthesis"
    samples = version(root, "blender", ("train", "test"))
    write_json(root / "manifest.json", {"status": "success_candidates_only", "samples": samples})
    for sample in samples:
        review(root, sample["sample_id"], "tester")
    frozen = tmp_path / "frozen"
    report = publish(root, frozen, "synthetic-train")
    assert all(s["split"] == "train" for s in report["samples"])
    exported = tmp_path / "exported"
    export_version(frozen, exported)
    assert not (exported / "data.yaml").exists()
    assert not (exported / "coco_val.json").exists()
    assert len((exported / "train.txt").read_text().splitlines()) == 2


def test_real_version_preview_fills_all_splits_without_splitting_source_groups():
    from fire_modeling.dataset import version_assignments
    from platform_api.scene_versions import split_preview

    samples = [
        {"sample_id": f"{group}-{i}", "group_id": group}
        for group in ("a", "b", "c")
        for i in (1, 2)
    ]
    assert "split_error" in split_preview(samples[:4], "real")
    decisions = version_assignments(samples, require_all=True)
    assert set(decisions.values()) == {"train", "val", "test"}
    assert all(decisions[f"{group}-1"] == decisions[f"{group}-2"] for group in ("a", "b", "c"))
    assert split_preview(samples, "physics")["splits"] == {"train": 6, "val": 0, "test": 0}


def test_outdoor_scene_release_uses_visible_reviewed_instances():
    from platform_api.scene_versions import sample_scene

    sample = {
        "route": "physics",
        "scene_type": "outdoor",
        "review_status": "approved",
        "boxes": [[0, 0, 10, 10]],
        "fire_source_count": 2,
    }
    assert sample_scene(sample) is None
    assert sample_scene({**sample, "review_status": "pending"}) == "multiple"
    angled = {**sample, "scene_editor": {"viewpoint": "斜俯视"}}
    assert sample_scene({**angled, "review_status": "pending"}) == "multiple"
    assert sample_scene(angled, "aerial_coverage") == "aerial"
    assert sample_scene({**angled, "scene_type": "indoor"}) == "indoor"
    assert sample_scene({**sample, "fire_source_count": 1}) == "outdoor"
    assert (
        sample_scene(
            {**sample, "fire_source_count": 1, "boxes": sample["boxes"] + [[12, 12, 20, 20]]}
        )
        == "multiple"
    )


def test_mixed_assignment_keeps_synthetic_and_its_group_out_of_holdout():
    from fire_modeling.dataset import version_assignments

    samples = [{"sample_id": str(i), "group_id": str(i), "source": "real"} for i in range(10)]
    samples.append({"sample_id": "synthetic", "group_id": "2", "source": "blender"})
    result = version_assignments(samples, require_all=True)
    assert result["synthetic"] == result["2"] == "train"
    assert set(result.values()) == {"train", "val", "test"}


def test_fid_reads_the_reviewed_frozen_synthetic_version(tmp_path):
    from fire_modeling.evaluation_data import freeze_fid_version

    root = tmp_path / "version"
    rows = version(root, "blender", ("train", "train"))
    frozen = freeze_fid_version(root, tmp_path / "fid", "raw", True)
    assert frozen["source_manifest_sha256"] == sha256(root / "version.json")
    assert [s["sha256"] for s in frozen["samples"]] == [s["sha256"] for s in rows]
    assert all((tmp_path / "fid" / s["image"]).is_file() for s in frozen["samples"])


def test_fid_accepts_a_reviewed_version_with_multiple_renderers(tmp_path):
    from fire_modeling.evaluation_data import fid_version_samples, freeze_fid_version

    root = tmp_path / "version"
    rows = version(root, "fds_openvdb_volume", ("train",) * 4)
    rows[1]["source"] = "original_mantaflow_not_fds"
    rows[2]["source"] = "fds_hrr_driven_mantaflow_proxy"
    rows[3]["source"] = "diffusion"
    write_json(root / "version.json", {"samples": rows})
    write_json(root / "checksums.json", {"version.json": sha256(root / "version.json")})

    assert fid_version_samples(read_json(root / "version.json")) == rows
    assert len(freeze_fid_version(root, tmp_path / "full", "all", True)["samples"]) == 4
    assert len(freeze_fid_version(root, tmp_path / "raw", "raw", True)["samples"]) == 3
    real = tmp_path / "real"
    version(real)
    _, synthetic, _ = detector_inputs(real, root)
    assert [row["source"] for row in synthetic] == [row["source"] for row in rows]

    rows[1]["source"] = "real"
    with pytest.raises(ValueError, match="合成版本"):
        fid_version_samples({"samples": rows})
    rows[1]["source"] = "procedural"
    write_json(root / "version.json", {"samples": rows})
    write_json(root / "checksums.json", {"version.json": sha256(root / "version.json")})
    with pytest.raises(ValueError, match="非渲染样本"):
        detector_inputs(real, root)


def test_detector_pair_preserves_real_holdout_and_rejects_group_leak(tmp_path):
    a = tmp_path / "real"
    b = tmp_path / "synthetic"
    version(a)
    rows = version(b, "diffusion", ("train",))
    spec, lineage = prepare_detector_pair(
        a, b, tmp_path / "prepared", tmp_path / "weights.pt", {"epochs": 1}
    )
    assert lineage["counts"] == {"train": 1, "val": 1, "test": 1, "synthetic_train": 1}
    assert (tmp_path / "prepared/baseline_test.txt").read_text(encoding="utf-8") == (
        tmp_path / "prepared/augmented_test.txt"
    ).read_text(encoding="utf-8")
    assert (
        len((tmp_path / "prepared/augmented_train.txt").read_text(encoding="utf-8").splitlines())
        == 2
    )
    rows[0]["group_id"] = "real_2"
    write_json(b / "version.json", {"samples": rows})
    write_json(b / "checksums.json", {"version.json": sha256(b / "version.json")})
    with pytest.raises(ValueError, match="泄漏"):
        detector_inputs(a, b)
    (a / "images/0.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="改变"):
        detector_inputs(a, b)


def test_detection_report_preserves_negative_delta_and_budget_gate():
    r = {
        "groups": {
            name: {"mAP50": n, "mAP50_95": n, "precision": n, "recall": n, "train_iterations": 5}
            for name, n in [("baseline", 0.5), ("augmented", 0.4)]
        },
        "comparable_training_iterations": True,
    }
    assert validate_pair_report(r)["mAP50"] == pytest.approx(-10)
    r["groups"]["augmented"]["train_iterations"] = 6
    with pytest.raises(ValueError, match="预算"):
        validate_pair_report(r)


def test_operating_point_is_calibrated_on_baseline_and_reports_small_fire():
    from fire_modeling.evaluation import baseline_operating_threshold, operating_metrics

    development = [(1, 1, [(0.7, True, True), (0.10, False, False)])]
    threshold = baseline_operating_threshold(development)
    assert threshold == 0.7
    result = operating_metrics(
        [(2, 1, [(0.9, True, False), (0.65, True, True)]), (0, 0, [(0.8, False, False)])], threshold
    )
    assert (result["tp"], result["fp"], result["fn"]) == (1, 1, 1)
    assert result["tiny"] == {"matched": 0, "total": 1, "recall": 0}
    assert result["negative_image_false_positive_rate"] == 1
    assert operating_metrics(development, threshold)["negative_image_false_positive_rate"] is None


def test_training_selection_keeps_only_the_chosen_reviewed_derivatives():
    raw = {"sample_id": "raw", "source": "fds_openvdb_volume"}
    background = {
        "sample_id": "bg",
        "source": "diffusion",
        "parent_id": "raw",
        "enhancement": {"mode": "background"},
    }
    flame = {
        "sample_id": "flame",
        "source": "diffusion",
        "parent_id": "raw",
        "enhancement": {"mode": "flame"},
    }
    orphan = {**background, "sample_id": "orphan", "parent_id": "absent"}
    rows = [raw, background, flame, orphan]
    assert select_synthetic_inputs(rows, "raw") == [raw]
    assert select_synthetic_inputs(rows, "background") == [raw, background]
    assert select_synthetic_inputs(rows, "flame") == [raw, flame]
    with pytest.raises(ValueError, match="配对"):
        select_synthetic_inputs([raw, orphan], "background")


def test_low_real_budget_and_controlled_mixture_keep_equal_exposures(tmp_path):
    real = tmp_path / "real"
    synthetic = tmp_path / "synthetic"
    rows = version(real, splits=("train",) * 8 + ("val", "test"))
    rows[1]["group_id"] = rows[0]["group_id"]
    write_json(real / "version.json", {"samples": rows})
    write_json(real / "checksums.json", {"version.json": sha256(real / "version.json")})
    version(synthetic, "diffusion", ("train",))
    parameters = {
        "epochs": 1,
        "seed": 42,
        "real_fraction": 0.25,
        "synthetic_fraction": 0.1,
        "evaluation_split": "val",
    }
    target = tmp_path / "prepared"
    spec, lineage = prepare_detector_pair(
        real, synthetic, target, tmp_path / "weights.pt", parameters
    )
    assert spec["evaluation_split"] == "val"
    assert len(lineage["real_training_groups"]) == 2
    assert lineage["exposures_per_epoch"] == {
        "baseline": {"real": 10, "synthetic": 0},
        "augmented": {"real": 9, "synthetic": 1},
    }
    a = (target / "baseline_train.txt").read_text(encoding="utf-8").splitlines()
    b = (target / "augmented_train.txt").read_text(encoding="utf-8").splitlines()
    assert len(a) == len(b) == 10 and b[:-1] == a[:-1] and "synthetic_train" in b[-1]
    assert (target / "baseline_val.txt").read_bytes() == (target / "augmented_val.txt").read_bytes()


def test_group_coverage_visits_distinct_frames_before_reusing_any():
    from fire_modeling.evaluation_data import PAIR_SAMPLING, grouped_exposures

    rows = [{"group_id": group} for group in ("a", "b", "b", "b", "c", "c")]
    samples = grouped_exposures(rows, list(range(len(rows))), 8, 42, PAIR_SAMPLING)
    assert {rows[i]["group_id"] for i in samples[:3]} == {"a", "b", "c"}
    assert len(set(samples[:6])) == 6
    assert samples[6:] == samples[:2]


def test_additive_comparison_keeps_all_real_images_with_equal_updates(tmp_path):
    from fire_modeling.evaluation_data import PAIR_SAMPLING

    real = tmp_path / "real"
    synthetic = tmp_path / "synthetic"
    version(real, splits=("train",) * 4 + ("val", "test"))
    version(synthetic, "blender", ("train", "train"))
    target = tmp_path / "prepared"
    _, lineage = prepare_detector_pair(
        real,
        synthetic,
        target,
        tmp_path / "weights.pt",
        {
            "epochs": 1,
            "seed": 42,
            "sampling_policy": PAIR_SAMPLING,
            "synthetic_pool": "all_reviewed",
            "budget_strategy": "retain_real_equal_updates",
        },
    )
    a = (target / "baseline_train.txt").read_text(encoding="utf-8").splitlines()
    b = (target / "augmented_train.txt").read_text(encoding="utf-8").splitlines()
    assert len(a) == len(b) == 6 and len(set(a)) == 4 and set(a) == set(b[:4])
    assert lineage["exposures_per_epoch"]["augmented"] == {"real": 4, "synthetic": 2}


def test_reviewed_synthetic_pool_includes_all_conditions_with_real_holdout(tmp_path):
    real = tmp_path / "real"
    synthetic = tmp_path / "synthetic"
    version(real, splits=("train",) * 8 + ("val", "test"))
    rows = version(synthetic, "blender", ("train", "train", "test"))
    rows[0]["group_id"] = rows[1]["group_id"] = "still_air"
    rows[2]["group_id"] = "crosswind"
    write_json(synthetic / "version.json", {"samples": rows})
    write_json(synthetic / "checksums.json", {"version.json": sha256(synthetic / "version.json")})
    parameters = {
        "epochs": 1,
        "seed": 42,
        "synthetic_fraction": 0.3,
        "synthetic_pool": "all_reviewed",
    }
    target = tmp_path / "prepared"
    _, lineage = prepare_detector_pair(real, synthetic, target, tmp_path / "weights.pt", parameters)
    assert lineage["counts"]["synthetic_train"] == 3
    assert sum(g["exposures"] for g in lineage["synthetic_groups"]) == 3
    assert {g["group_id"] for g in lineage["synthetic_groups"] if g["unique"]} == {
        "still_air",
        "crosswind",
    }
    assert (target / "baseline_test.txt").read_bytes() == (
        target / "augmented_test.txt"
    ).read_bytes()
    augmented_train = (target / "augmented_train.txt").read_text(encoding="utf-8")
    assert augmented_train.count("synthetic_train_000002.png") >= 1
    with pytest.raises(ValueError, match="无法覆盖"):
        prepare_detector_pair(
            real,
            synthetic,
            tmp_path / "too_few",
            tmp_path / "weights.pt",
            {**parameters, "synthetic_fraction": 0.1},
        )
    rows[2]["group_id"] = "real_9"
    write_json(synthetic / "version.json", {"samples": rows})
    write_json(synthetic / "checksums.json", {"version.json": sha256(synthetic / "version.json")})
    with pytest.raises(ValueError, match="泄漏"):
        detector_inputs(real, synthetic, all_reviewed=True)


def test_learning_uses_frozen_versions_and_records_model_lineage(tmp_path, monkeypatch):
    from fire_modeling import learning

    job = tmp_path / "job"
    a = job / "inputs/real"
    b = job / "inputs/synthetic"
    version(a)
    version(b, "diffusion")
    weights = tmp_path / "models/yolo11n.pt"
    weights.parent.mkdir()
    weights.write_bytes(b"unit-fixture-not-a-model")
    request = {
        "real_version": "a" * 24,
        "synthetic_version": "b" * 24,
        "real_version_sha256": sha256(a / "version.json"),
        "synthetic_version_sha256": sha256(b / "version.json"),
        "weights": "yolo11n.pt",
        "weights_sha256": sha256(weights),
        "parameters": {"epochs": 1},
    }
    write_json(job / "learning-request.json", request)

    def fixture(spec, output):
        assert read_json(spec)["weights"] == str(weights)
        return {
            "groups": {
                name: {
                    "mAP50": n,
                    "mAP50_95": n,
                    "precision": n,
                    "recall": n,
                    "train_iterations": 2,
                }
                for name, n in [("baseline", 0.2), ("augmented", 0.3)]
            },
            "comparable_training_iterations": True,
            "weights_sha256": sha256(weights),
        }

    monkeypatch.setattr(learning, "paired_yolo_experiment", fixture)
    r = learning.run(job, weights.parent)
    assert r["delta_pp"]["mAP50"] == pytest.approx(10)
    assert r["lineage"]["group_checked"] and r["real_version"] == request["real_version"]
    weights.write_bytes(b"changed")
    with pytest.raises(ValueError, match="权重"):
        learning.run(job, weights.parent)
