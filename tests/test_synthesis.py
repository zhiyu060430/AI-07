import copy
import numpy as np
import pytest
from PIL import Image, ImageDraw
from fire_modeling.scene_coverage import scene_coverage
from fire_modeling.synthesis_contracts import build_plan, fingerprint
from fire_modeling.controlled_augmentation import constrain
from fire_modeling.io import write_json, sha256, read_json


def source(id="a" * 24):
    from fire_modeling.config import SceneConfig

    c = SceneConfig(width=64, height=64).to_dict()
    c["editor_scene"] = {"viewpoints": ["侧视", "俯视"]}
    return {
        "id": id,
        "scene_id": "room",
        "scene_revision": 1,
        "config": c,
        "volume_manifest_sha256": "f" * 64,
        "frames": [
            {
                "time_s": i,
                "file": f"{i}.npz",
                "sha256": str(i) * 64,
                "max_hrrpuv_kw_m3": 10 if i else 0,
            }
            for i in range(4)
        ],
    }


def test_scene_coverage_uses_base_renders_and_observed_boxes():
    aerial, indoor, multiple, outdoor = [source(name) for name in ("air", "room", "multi", "open")]
    for case in [aerial, multiple, outdoor]:
        case["config"]["scene_type"] = "outdoor"
    indoor["config"]["scene_type"] = "indoor"
    multiple["config"]["editor_scene"]["placements"] = [{"ignition": True}]

    def base(name, view, boxes, origin=None):
        return {
            "sample_id": name,
            "source": "fds_openvdb_volume",
            "source_simulation_id": origin,
            "width": 640,
            "height": 480,
            "boxes": boxes,
            "scene_editor": {"viewpoint": view},
        }

    samples = [
        base("tiny", "斜俯视", [[10, 10, 25, 25]], aerial["id"]),
        base("small", "陡俯视", [[10, 10, 26, 26]], aerial["id"]),
        base("edge", "侧视", [[0, 0, 53, 53]], indoor["id"]),
        base("black", "俯视", [], indoor["id"]),
        base("missing", "俯视", [], indoor["id"]),
        base("one", "侧视", [[40, 60, 90, 160]], multiple["id"]),
        base("large", "侧视", [[10, 10, 600, 400]]),
        {**base("enhanced", "陡俯视", [[10, 10, 30, 30]], aerial["id"]), "parent_id": "tiny"},
    ]
    plan = {
        "sources": [aerial, indoor, multiple, outdoor],
        "items": [{"sample_id": "large", "source_id": outdoor["id"]}],
    }
    air, room, multi, open_flame = scene_coverage(
        plan, samples, {"black": {"structural_pass": False, "errors": ["blank_render"]}}
    )
    assert air["samples"] == 2 and list(air["width_bands"].values()) == [1, 1]
    assert room["usable"] == 0 and room["edge"] == room["blank"] == room["no_boxes"] == 1
    assert any("未配置额外实体" in issue["text"] for issue in room["issues"])
    assert multi["fire_sources"] == [2] and multi["multiple_boxes"] == 0
    assert any("合框" in issue["text"] for issue in multi["issues"])
    assert open_flame["area_bands"]["≥30%"] == 1
    assert any("尺寸" in issue["text"] for issue in open_flame["issues"])


def test_explicit_cartesian_coverage_no_synthetic_time_or_hidden_negatives():
    p = build_plan(
        [source(), source("b" * 24)],
        {
            "weathers": ["clear", "fog"],
            "viewpoints": ["侧视", "俯视"],
            "time_count": 2,
            "modes": ["background", "flame"],
        },
    )
    assert len(p["items"]) == 16 and p["counts"]["requested_augmented"] == 32
    assert len({i["sample_id"] for i in p["items"]}) == 16
    assert {i["field"]["time_s"] for i in p["items"]} == {1, 3}
    assert p["counts"]["new_fds_solves"] == 0
    assert fingerprint(p) == fingerprint(build_plan([source(), source("b" * 24)], p["options"]))
    assert len(build_plan([source()], {"viewpoints": ["第一人称"]})["items"]) == 2
    assert build_plan([source()], {})["options"]["modes"] == []
    with pytest.raises(ValueError, match="不足"):
        build_plan([source()], {"time_count": 4})
    with pytest.raises(ValueError):
        build_plan([source()], {"time_count": float("nan")})
    with pytest.raises(ValueError, match="focal_scale"):
        build_plan([source()], {"profile": {"focal_scale": 0.3}})


def test_aerial_plan_preserves_physics_and_renders_distinct_elevations():
    import math
    from fire_modeling.scene_templates import build_template
    from fire_modeling.synthesis_pipeline import synthesis_camera

    outdoor, _ = build_template("shrubland")
    case = {**source(), "config": outdoor.to_dict()}
    before = copy.deepcopy(case["config"])
    options = {"viewpoints": ["斜俯视", "陡俯视"], "weathers": ["clear", "fog"], "time_count": 1}
    plan = build_plan([case], options)
    batch = build_plan([case], {**options, "time_count": 3})
    assert (plan["counts"]["raw"], batch["counts"]["raw"]) == (4, 12)
    assert all(frame in batch["items"] for frame in plan["items"])
    for label, expected in [("斜俯视", 40), ("陡俯视", 65)]:
        camera, engine_view = synthesis_camera(case["config"], label, options["viewpoints"])
        pose = camera.editor_scene["cameras"][engine_view]
        dx, dy, dz = [
            position - aim for position, aim in zip(pose["location"], pose["target"], strict=True)
        ]
        assert math.degrees(math.atan2(dz, math.hypot(dx, dy))) == pytest.approx(expected, abs=0.01)
    assert case["config"] == before
    wide = build_plan(
        [case],
        {
            **options,
            "profile": {
                "camera_focal_mm": 24,
                "camera_distance_scale": 13.1,
                "ground_surface": "grass_and_soil",
            },
        },
    )
    assert wide["options"]["profile"]["camera_focal_mm"] == 24
    assert wide["options"]["profile"]["ground_surface"] == "grass_and_soil"
    assert wide["items"][0]["sample_id"] != plan["items"][0]["sample_id"]
    with pytest.raises(ValueError, match="仅用于无人机"):
        build_plan([case], {"profile": {"camera_focal_mm": 24}})
    with pytest.raises(ValueError, match="室外工况"):
        build_plan([source()], options)


def test_natural_ground_is_available_for_outdoor_side_views():
    from fire_modeling.scene_templates import build_template

    outdoor, _ = build_template("shrubland")
    options = {"viewpoints": ["侧视"], "profile": {"ground_surface": "grass_and_soil"}}
    plan = build_plan([{**source(), "config": outdoor.to_dict()}], options)
    assert plan["options"]["profile"]["ground_surface"] == "grass_and_soil"
    with pytest.raises(ValueError, match="室外工况"):
        build_plan([source()], options)


def test_guided_multi_fire_keeps_only_views_with_usable_boxes_in_both_weathers():
    from platform_api.synthesis import guided_production

    plan = build_plan(
        [source()], {"viewpoints": ["侧视", "俯视"], "weathers": ["clear", "fog"], "time_count": 1}
    )
    plan["guided_preview"] = {
        "target": "separate_fires",
        "minimum_boxes": 2,
        "production_times": 3,
        "batch_count": 12,
    }
    samples = []
    for item in plan["items"]:
        boxes = [[3, 5, 15, 27], [30, 10, 46, 38]]
        if item["viewpoint"] == "俯视" and item["weather"] == "fog":
            boxes[1][1] = 0
        samples.append({"sample_id": item["sample_id"], "width": 64, "height": 64, "boxes": boxes})
    result = guided_production(plan, samples)
    assert result["viewpoints"] == ["侧视"]
    assert result["batch_count"] == 6
    assert result["excluded"] == {"俯视": "有候选框接触画面边缘"}


def test_aerial_coverage_expands_only_screened_combinations():
    from fire_modeling.synthesis_contracts import aerial_coverage_plan
    from platform_api.synthesis import coverage_production, coverage_report

    first, second = source(), source("b" * 24)
    for case in (first, second):
        case["config"]["scene_type"] = "outdoor"
    second["volume_manifest_sha256"] = "e" * 64
    with pytest.raises(ValueError, match="不能全部相同"):
        aerial_coverage_plan([first, second], 1)
    second["config"]["wind_m_s"] = 2
    preview = aerial_coverage_plan([first, second], 1)
    preview["guided_preview"] = {"target": "aerial_coverage", "production_times": 2}
    assert preview["counts"]["raw"] == 16
    assert len({i["cache_key"] for i in preview["items"]}) == 16
    samples = []
    for item in preview["items"]:
        width = 12 if item["coverage_band"] == "tiny" else 30
        boxes = [[50, 100, 50 + width, 120]]
        if item["weather"] == "fog":
            boxes[0][0] = 0
        samples.append(
            {"sample_id": item["sample_id"], "width": 640, "height": 384, "boxes": boxes}
        )
    outcome = coverage_production(preview, samples)
    assert outcome["batch_count"] == 16 and len(outcome["excluded"]) == 8
    assert coverage_production(preview, samples[:4])["batch_count"] == 0
    expanded = aerial_coverage_plan([first, second], 2, set(outcome["accepted"]))
    assert expanded["counts"]["raw"] == 16 and expanded["counts"]["new_fds_solves"] == 0
    assert {item["weather"] for item in expanded["items"]} == {"clear"}
    assert {item["field"]["time_s"] for item in expanded["items"]} == {1, 3}
    assert coverage_report(preview, samples)["cases"][1]["band_counts"] == {"tiny": 2, "small": 2}
    shifted = aerial_coverage_plan([first, second], 1, vary_framing=True)
    shifted["guided_preview"] = preview["guided_preview"]
    assert {i["render_profile"].get("camera_shift_x", 0) for i in shifted["items"]} == {
        -0.26,
        0,
        0.26,
    }
    centered = []
    for item in shifted["items"]:
        width = 12 if item["coverage_band"] == "tiny" else 30
        centered.append(
            {
                "sample_id": item["sample_id"],
                "width": 640,
                "height": 384,
                "boxes": [[300, 100, 300 + width, 120]],
            }
        )
    assert coverage_production(shifted, centered)["batch_count"] == 0
    centered[0]["boxes"] = [[100, 100, 112, 120]]
    centered[1]["boxes"] = [[500, 100, 512, 120]]
    assert coverage_production(shifted, centered)["batch_count"] == 32


def test_augmentation_region_preserved_and_flame_candidate_recomputed():
    original = Image.new("RGB", (64, 64), (20, 20, 20))
    mask = Image.new("L", (64, 64))
    ImageDraw.Draw(mask).rectangle((25, 20, 35, 45), fill=255)
    generated = Image.new("RGB", (64, 64), (255, 130, 20))
    bg, label, checks = constrain(original, generated, mask, "background")
    assert np.array_equal(
        np.asarray(bg)[np.asarray(mask) > 0], np.asarray(original)[np.asarray(mask) > 0]
    )
    assert checks["outside_edit_region_unchanged"] and np.array_equal(
        np.asarray(label), np.asarray(mask)
    )
    flame, label, checks = constrain(original, generated, mask, "flame")
    assert np.asarray(flame)[0, 0].tolist() == [20, 20, 20]
    assert np.asarray(label).sum() > np.asarray(mask).sum()
    assert "recomputed" in checks["label_policy"] and not checks["physical_ground_truth"]
    with pytest.raises(ValueError):
        constrain(original, Image.new("RGB", (64, 64)), mask, "flame")


def test_render_cache_coverage_validation_and_source_field_integrity(tmp_path, monkeypatch):
    from fire_modeling import synthesis_pipeline as sp
    from fire_modeling.config import SceneConfig

    s = source()
    s["config"] = SceneConfig(width=64, height=64).to_dict()
    s["config"]["editor_scene"] = {"viewpoints": ["侧视"]}
    physics = tmp_path / "physics"
    (physics / "volume").mkdir(parents=True)
    for f in s["frames"]:
        path = physics / "volume" / f["file"]
        path.write_bytes(bytes([int(f["time_s"])]))
        f["sha256"] = sha256(path)
    monkeypatch.setattr(sp, "verify_source", lambda jobs, src: physics)

    # Isolate the engine adapter while exercising real manifests, hashes and masks.
    class Fake:
        calls = 0
        profiles = []

        def render(self, r):
            self.calls += 1
            r.directory.mkdir(parents=True, exist_ok=True)
            self.profiles.append(r.profile)
            Image.new("RGB", (64, 64), (30 + self.calls, 40, 50)).save(r.directory / "rgb.png")
            m = Image.new("L", (64, 64))
            ImageDraw.Draw(m).rectangle((20, 20, 35, 45), fill=255)
            m.save(r.directory / "mask.png")
            Image.new("L", (64, 64), 120).save(r.directory / "depth.png")
            (r.directory / "depth_m.exr").write_bytes(b"test-depth")
            write_json(r.directory / "render.json", {"route": "fds_openvdb_volume"})

    plan = build_plan(
        [s],
        {"modes": [], "profile": {"transfer_mode": "fixed", "focal_scale": 0.7, "exposure": 0.25}},
    )
    root = tmp_path / "job"
    root.mkdir()
    engine = Fake()
    m = sp.render_plan(root, plan, engine)
    assert len(m["samples"]) == 2 and engine.calls == 3
    assert [p["focal_scale"] for p in engine.profiles] == [0.7, 0.7, 0.7]
    assert (
        engine.profiles[1]["exposure"] == engine.profiles[0]["exposure"]
        and "transfer_mode" not in engine.profiles[1]
    )
    assert (
        m["comparisons"][0]["current_box_fraction"]
        == m["comparisons"][0]["baseline_box_fraction"]
        == 16 * 26 / 4096
    )
    sp.render_plan(root, plan, engine)
    assert engine.calls == 4  # only the fixed-frame baseline comparison
    payload = {"plan": plan, "plan_hash": fingerprint(plan), "enhance": False}
    assert sp.validate_synthesis(root, payload)["raw"] == 2
    manifest_path = root / "render/manifest.json"
    base = {"manifest_sha256": sha256(manifest_path), "plan_hash": fingerprint(plan)}
    enhanced = build_plan([s], {**plan["options"], "modes": ["background"]})
    destination = tmp_path / "enhance"
    destination.mkdir()
    sp.reuse_completed_render(root, destination, enhanced, base)
    copied = read_json(destination / "render/manifest.json")
    assert copied["plan_hash"] == fingerprint(enhanced) and copied["base_render"] == base
    assert sha256(destination / "render" / m["samples"][0]["image"]) == m["samples"][0]["sha256"]
    assert read_json(manifest_path)["plan_hash"] == fingerprint(plan)
    trial_root = tmp_path / "trial"
    trial_root.mkdir()
    trial = copy.deepcopy(plan)
    trial["framing_trial"] = {"target": 0.03}
    for item, scale in zip(trial["items"], (0.6, 0.8), strict=True):
        item["render_profile"] = {**trial["options"]["profile"], "focal_scale": scale}
    result = sp.render_plan(trial_root, trial, engine)
    assert [p["focal_scale"] for p in engine.profiles[-2:]] == [0.6, 0.8]
    assert not result["comparisons"] and [
        s["render_profile"]["focal_scale"] for s in result["samples"]
    ] == [0.6, 0.8]
    path = root / "render" / m["samples"][0]["mask"]
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="控制"):
        sp.validate_synthesis(root, payload)
    with pytest.raises(ValueError, match="控制图已改变"):
        sp.reuse_completed_render(root, destination, enhanced, base)
