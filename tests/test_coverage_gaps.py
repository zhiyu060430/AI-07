"""Unit tests covering Mantaflow scene helpers, controlled augmentation, batch detection,
Blender adapter, and scene version selection."""

from __future__ import annotations

import builtins
import json
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
from PIL import Image

from fire_modeling import (
    batch_detection,
    blender_adapter,
    controlled_augmentation,
    fds_mantaflow_scene,
)
from fire_modeling.config import SceneConfig
from fire_modeling.io import sha256, write_json
from platform_api import scene_versions


class _Socket:
    def __init__(self, default_value=None):
        self.default_value = default_value


class _SocketMap:
    def __init__(self, initial=None):
        self._items = {k: _Socket(v) for k, v in (initial or {}).items()}

    def __getitem__(self, key):
        if key not in self._items:
            self._items[key] = _Socket(0.0)
        return self._items[key]

    def get(self, key, default=None):
        return self._items.get(key, default)


class _Node:
    def __init__(self, kind: str):
        self.kind = kind
        self.name = kind
        self.inputs = _SocketMap(
            {
                "Roughness": 0.5,
                "Value": 0.0,
                "Color": (0.0, 0.0, 0.0, 1.0),
                "Base Color": (0.0, 0.0, 0.0, 1.0),
                "Emission Color": (0.0, 0.0, 0.0, 1.0),
                "Emission Strength": 0.0,
            }
        )
        self.outputs = _SocketMap()
        self.image = None
        self.attribute_name = ""
        self.interpolation_type = ""
        self.clamp = False
        self.operation = ""
        self.aov_name = ""


class _NodeCollection:
    def __init__(self):
        self._nodes = {
            "Principled BSDF": _Node("Principled BSDF"),
            "Material Output": _Node("Material Output"),
        }

    def get(self, name):
        return self._nodes.get(name)

    def new(self, kind):
        node = _Node(kind)
        self._nodes[f"{kind}_{len(self._nodes)}"] = node
        return node

    def clear(self):
        self._nodes.clear()


class _LinkCollection:
    def __init__(self):
        self.links = []

    def new(self, src, dst):
        self.links.append((src, dst))


class _FakeMaterial:
    def __init__(self, name):
        self.name = name
        self.use_nodes = False
        self.node_tree = SimpleNamespace(nodes=_NodeCollection(), links=_LinkCollection())


class _FakeObject:
    def __init__(self, name, data=None):
        self.name = name
        self.data = data or SimpleNamespace(materials=[])
        self.location = (0.0, 0.0, 0.0)
        self.hide_render = False
        self.show_instancer_for_render = True
        self.show_instancer_for_viewport = True
        self.visible_shadow = True
        self.modifiers = SimpleNamespace(
            new=lambda _n, _t: SimpleNamespace(
                fluid_type="",
                effector_settings=SimpleNamespace(effector_type="", surface_distance=0.1),
            )
        )
        self.particle_systems = []


def _fake_bpy():
    objects = []
    materials = []
    meshes = []

    class _ObjOps:
        @staticmethod
        def particle_system_add():
            active = bpy.context.active_object
            ps = SimpleNamespace(
                settings=SimpleNamespace(effector_weights=SimpleNamespace(gravity=1.0, wind=0.0))
            )
            active.particle_systems.append(ps)

    class _MeshOps:
        @staticmethod
        def primitive_cube_add(location=(0, 0, 0), scale=(1, 1, 1)):
            obj = _FakeObject(f"cube_{len(objects)}")
            obj.location = location
            obj.scale = scale
            objects.append(obj)
            bpy.context.active_object = obj

    bpy = SimpleNamespace(
        data=SimpleNamespace(
            materials=SimpleNamespace(
                new=lambda name: materials.append(_FakeMaterial(name)) or materials[-1]
            ),
            images=SimpleNamespace(load=lambda path: SimpleNamespace(filepath=path)),
            meshes=SimpleNamespace(
                new=lambda name: (
                    meshes.append(SimpleNamespace(name=name, materials=[])) or meshes[-1]
                )
            ),
            objects=SimpleNamespace(
                new=lambda name, mesh: objects.append(_FakeObject(name, mesh)) or objects[-1]
            ),
        ),
        ops=SimpleNamespace(object=_ObjOps, mesh=_MeshOps),
        context=SimpleNamespace(
            active_object=None,
            view_layer=SimpleNamespace(objects=SimpleNamespace(active=None)),
        ),
    )
    scene = SimpleNamespace(
        collection=SimpleNamespace(objects=SimpleNamespace(link=lambda obj: objects.append(obj)))
    )
    return bpy, scene


def test_fds_mantaflow_scene_helpers(tmp_path, monkeypatch):
    bpy, scene = _fake_bpy()
    tex = tmp_path / "wall.png"
    Image.new("RGB", (8, 8), (120, 100, 90)).save(tex)

    surfaces = []
    mat_tex = fds_mantaflow_scene._textured_material(
        bpy, "wall", (0.5, 0.5, 0.5), str(tex), surfaces
    )
    mat_plain = fds_mantaflow_scene._textured_material(bpy, "floor", (0.3, 0.3, 0.3), "", surfaces)
    assert mat_tex.use_nodes and mat_plain.use_nodes
    assert len(surfaces) == 2

    snow_obj = _FakeObject("snow_cap")
    fds_mantaflow_scene._apply_weather_surface("rain", surfaces, [snow_obj])
    assert surfaces[0]["roughness"].default_value == pytest.approx(0.14)
    assert snow_obj.hide_render is True

    fds_mantaflow_scene._apply_weather_surface("snow", surfaces, [snow_obj])
    assert surfaces[0]["roughness"].default_value == pytest.approx(0.78)
    assert snow_obj.hide_render is False

    gas = fds_mantaflow_scene._gas_material(bpy, (0.2, 0.2, 0.2))
    smoke = fds_mantaflow_scene._ceiling_smoke_material(bpy, 0.8)
    assert gas.use_nodes and smoke.use_nodes

    collider = _FakeObject("wall")
    fds_mantaflow_scene._add_fluid_collider(collider)

    fake_bmesh = SimpleNamespace(
        new=lambda: SimpleNamespace(to_mesh=lambda _m: None, free=lambda: None),
        ops=SimpleNamespace(
            create_icosphere=lambda *_a, **_k: None, create_cone=lambda *_a, **_k: None
        ),
    )
    orig_import = builtins.__import__

    def _import_bmesh(name, *args, **kwargs):
        if name == "bmesh":
            return fake_bmesh
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _import_bmesh)
    assert fds_mantaflow_scene._ember_particles(bpy, scene, [], 2, 28) == []
    embers = fds_mantaflow_scene._ember_particles(
        bpy, scene, [{"location": (1.0, 1.0, 0.2)}], 2, 28
    )
    assert len(embers) == 1
    assert (
        fds_mantaflow_scene._precipitation_particles(bpy, scene, "clear", (4, 4, 3), [0, 0], 28)
        is None
    )
    assert (
        fds_mantaflow_scene._precipitation_particles(bpy, scene, "rain", (4, 4, 3), [1, 0], 28)
        is not None
    )
    assert (
        fds_mantaflow_scene._precipitation_particles(bpy, scene, "snow", (4, 4, 3), [0, 1], 28)
        is not None
    )

    center, size = fds_mantaflow_scene._compute_gas_domain_bounds([], (4.0, 4.0, 3.0))
    assert center == (2.0, 2.0, 1.5)
    assert size[2] == pytest.approx(2.55)
    center2, size2 = fds_mantaflow_scene._compute_gas_domain_bounds(
        [{"location": (1.5, 2.0, 0.2)}, {"location": (2.5, 2.0, 0.2)}], (6.0, 6.0, 4.0)
    )
    assert center2[0] == pytest.approx(2.075)
    assert size2[0] >= 1.2


def test_match_emitter_to_fuels_and_surface_emitter(monkeypatch):
    emitter = {"bounds_m": [1.0, 2.0, 1.0, 2.0, 0.0, 1.2], "location": [1.5, 1.5, 0.2]}
    assert fds_mantaflow_scene._match_emitter_to_fuels(emitter, []) == []
    assert (
        fds_mantaflow_scene._match_emitter_to_fuels({}, [{"lo": (0, 0, 0), "hi": (1, 1, 1)}]) == []
    )

    fuels = [
        {"name": "far", "lo": (5.0, 5.0, 0.0), "hi": (6.0, 6.0, 1.0)},
        {"name": "partial", "lo": (0.2, 1.2, 0.0), "hi": (1.5, 1.8, 0.6)},
        {"name": "core", "lo": (1.1, 1.1, 0.0), "hi": (1.9, 1.9, 0.5)},
    ]
    matched = fds_mantaflow_scene._match_emitter_to_fuels(emitter, fuels)
    assert [f["name"] for f in matched] == ["core", "partial"]

    removed = []
    created_objs = []

    class _FakeMesh:
        def __init__(self, name="m"):
            self.name = name

        def copy(self):
            return _FakeMesh(f"{self.name}_copy")

        def transform(self, _mat):
            return None

    class _FakeBM:
        def __init__(self):
            self.verts = []

        def from_mesh(self, _mesh):
            self.verts.append(1)

        def to_mesh(self, _mesh):
            return None

        def free(self):
            return None

    fake_bmesh = SimpleNamespace(new=lambda: _FakeBM())
    orig_import = builtins.__import__

    def _import_bmesh(name, *args, **kwargs):
        if name == "bmesh":
            return fake_bmesh
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _import_bmesh)
    fake_bpy = SimpleNamespace(
        context=SimpleNamespace(view_layer=SimpleNamespace(update=lambda: None)),
        data=SimpleNamespace(
            meshes=SimpleNamespace(
                new=lambda name: _FakeMesh(name),
                remove=lambda mesh: removed.append(mesh.name),
            ),
            objects=SimpleNamespace(new=lambda name, mesh: SimpleNamespace(name=name, data=mesh)),
        ),
    )
    fake_scene = SimpleNamespace(
        collection=SimpleNamespace(
            objects=SimpleNamespace(link=lambda obj: created_objs.append(obj))
        )
    )

    assert (
        fds_mantaflow_scene._create_surface_emitter_object(
            fake_bpy,
            fake_scene,
            "empty_flow",
            [{"meshes": [SimpleNamespace(type="LIGHT", data=None)]}],
        )
        is None
    )
    flow_obj = fds_mantaflow_scene._create_surface_emitter_object(
        fake_bpy,
        fake_scene,
        "fuel_flow",
        [{"meshes": [SimpleNamespace(type="MESH", data=_FakeMesh("src"), matrix_world="I")]}],
    )
    assert flow_obj is not None and flow_obj.hide_render is True
    assert removed == ["src_copy"]
    assert len(created_objs) == 1


def test_controlled_augmentation_helpers(tmp_path):
    assert controlled_augmentation.depth_model_variant(tmp_path) is None
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "diffusion_pytorch_model.safetensors").write_text("x", encoding="utf-8")
    assert controlled_augmentation.depth_model_variant(tmp_path) == "default"
    (tmp_path / "diffusion_pytorch_model.fp16.safetensors").write_text("x", encoding="utf-8")
    assert controlled_augmentation.depth_model_variant(tmp_path) == "fp16"

    orig = Image.new("RGB", (64, 64), (20, 30, 40))
    gen = Image.new("RGB", (64, 64), (240, 100, 20))
    mask = Image.new("L", (64, 64), 0)
    for y in range(20, 44):
        for x in range(20, 44):
            mask.putpixel((x, y), 255)

    with pytest.raises(ValueError, match="未知增强模式"):
        controlled_augmentation.edit_region(mask, "invalid")

    bg_img, bg_mask, bg_meta = controlled_augmentation.constrain(orig, gen, mask, "background")
    assert bg_meta["outside_edit_region_unchanged"] is True
    assert bg_meta["label_policy"] == "inherited_candidate_requires_review"
    assert bg_img.size == (64, 64) and bg_mask.size == (64, 64)

    fl_img, fl_mask, fl_meta = controlled_augmentation.constrain(orig, gen, mask, "flame")
    assert fl_meta["outside_edit_region_unchanged"] is True
    assert fl_meta["label_policy"] == "warm_color_candidate_recomputed_requires_review"
    assert np.asarray(fl_mask).sum() > 0 and fl_img.size == (64, 64)

    with pytest.raises(ValueError, match="火焰掩码为空"):
        controlled_augmentation.constrain(orig, gen, Image.new("L", (64, 64), 0), "flame")

    cold_gen = Image.new("RGB", (64, 64), (10, 20, 200))
    with pytest.raises(ValueError, match="火焰候选轮廓不足或漂移"):
        controlled_augmentation.constrain(orig, cold_gen, mask, "flame")


def test_batch_detection_inputs_and_validate_report(tmp_path):
    weights = tmp_path / "best.pt"
    weights.write_bytes(b"weights")
    batch = tmp_path / "batch"
    (batch / "images").mkdir(parents=True)
    img_path = batch / "images/s1.png"
    Image.new("RGB", (32, 32), (10, 10, 10)).save(img_path)
    img_sha = sha256(img_path)
    write_json(
        batch / "manifest.json",
        {
            "status": "imported_pending_review",
            "samples": [
                {
                    "sample_id": "s1",
                    "source": "real",
                    "image": "images/s1.png",
                    "sha256": img_sha,
                    "width": 32,
                    "height": 32,
                }
            ],
        },
    )
    req = {
        "run_id": "r1",
        "model_job_id": "mj1",
        "model_group": "g1",
        "weights_path": "best.pt",
        "batch_path": "batch",
        "model_sha256": sha256(weights),
        "manifest_sha256": sha256(batch / "manifest.json"),
        "threshold": 0.25,
        "imgsz": 640,
        "sample_ids": ["s1"],
    }
    m, b, samples = batch_detection.inputs(tmp_path, req)
    assert m == weights.resolve() and b == batch.resolve() and len(samples) == 1

    with pytest.raises(ValueError, match="检测模型文件已改变"):
        batch_detection.inputs(tmp_path, {**req, "model_sha256": "bad"})
    with pytest.raises(ValueError, match="真实批次清单已改变"):
        batch_detection.inputs(tmp_path, {**req, "manifest_sha256": "bad"})
    with pytest.raises(ValueError, match="抽样记录与真实批次清单不一致"):
        batch_detection.inputs(tmp_path, {**req, "sample_ids": ["missing"]})

    job_root = tmp_path / "job"
    job_root.mkdir()
    report = {
        "run_id": "r1",
        "model_job_id": "mj1",
        "model_group": "g1",
        "model_sha256": req["model_sha256"],
        "manifest_sha256": req["manifest_sha256"],
        "threshold": 0.25,
        "imgsz": 640,
        "detected_images": 1,
        "samples": [{"sample_id": "s1", "detections": [{"xyxy": [1, 2, 10, 12], "score": 0.8}]}],
    }
    write_json(job_root / batch_detection.REPORT, report)
    batch_detection.validate_report(tmp_path, req, job_root)

    write_json(job_root / batch_detection.REPORT, {**report, "detected_images": 0})
    with pytest.raises(ValueError, match="检测报告计数不一致"):
        batch_detection.validate_report(tmp_path, req, job_root)

    write_json(
        job_root / batch_detection.REPORT,
        {
            **report,
            "samples": [
                {"sample_id": "s1", "detections": [{"xyxy": [0, 0, 99, 99], "score": 0.8}]}
            ],
        },
    )
    with pytest.raises(ValueError, match="预测框超出真实图片范围"):
        batch_detection.validate_report(tmp_path, req, job_root)

    write_json(job_root / batch_detection.REPORT, {**report, "run_id": "other"})
    with pytest.raises(ValueError, match="检测报告来源与作业不一致"):
        batch_detection.validate_report(tmp_path, req, job_root)

    write_json(
        job_root / batch_detection.REPORT,
        {
            **report,
            "samples": [
                {"sample_id": "s1", "detections": [{"xyxy": [1, 2, 10, 12], "score": 0.05}]}
            ],
        },
    )
    with pytest.raises(ValueError, match="预测框置信度不合法"):
        batch_detection.validate_report(tmp_path, req, job_root)


def test_blender_adapter_render_with_mock_subprocess(tmp_path, monkeypatch):
    cfg = SceneConfig()
    with pytest.raises(RuntimeError, match="Blender not found"):
        blender_adapter.render_with_extras(
            cfg,
            tmp_path / "missing",
            "nonexistent-blender-exe",
            seed=1,
            angle=0.0,
            weather="clear",
            strength=1.0,
            positive=True,
        )

    fake_exe = tmp_path / "blender"
    fake_exe.write_text("", encoding="utf-8")

    def _fail_run(*_a, **_k):
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(blender_adapter.subprocess, "run", _fail_run)
    with pytest.raises(RuntimeError, match="Blender rendering failed"):
        blender_adapter.render_with_extras(
            cfg,
            tmp_path / "fail_out",
            str(fake_exe),
            seed=1,
            angle=0.0,
            weather="clear",
            strength=1.0,
            positive=True,
        )

    out_dir = tmp_path / "ok_out"

    def _ok_run(cmd, **_k):
        job = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
        d = Path(job["output"])
        Image.new("RGB", (16, 16), (255, 128, 0)).save(d / "rgb.png")
        Image.new("L", (16, 16), 255).save(d / "mask.png")
        Image.new("L", (16, 16), 128).save(d / "smoke_mask.png")
        write_json(d / "render.json", {"ok": True})
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(blender_adapter.subprocess, "run", _ok_run)
    rgb, mask, smoke, meta = blender_adapter.render_with_extras(
        cfg,
        out_dir,
        str(fake_exe),
        seed=1,
        angle=0.0,
        weather="clear",
        strength=1.0,
        positive=True,
    )
    assert (
        rgb.size == (16, 16) and mask.size == (16, 16) and smoke is not None and meta["ok"] is True
    )

    rgb2, mask2 = blender_adapter.render(
        cfg,
        tmp_path / "ok_out2",
        str(fake_exe),
        seed=2,
        angle=0.5,
        weather="rain",
        strength=0.5,
        positive=False,
    )
    assert rgb2.size == (16, 16) and mask2.size == (16, 16)


def test_scene_versions_helpers():
    assert scene_versions.split_preview([], "physics") == {"split_error": "暂无审核通过的样本"}
    assert "split_error" in scene_versions.split_preview(
        [{"sample_id": "s1", "group_id": "g1"}], "real"
    )
    real_samples = [{"sample_id": f"s{i}", "group_id": f"g{i}"} for i in range(10)]
    res = scene_versions.split_preview(real_samples, "real")
    assert "splits" in res and sum(res["splits"].values()) == 10

    assert (
        scene_versions.sample_scene(
            {"route": "real", "real_scene": "negative", "boxes": [], "width": 100, "height": 100}
        )
        == "negative"
    )
    assert (
        scene_versions.sample_scene(
            {
                "route": "real",
                "real_scene": "aerial",
                "boxes": [[0, 0, 2, 2]],
                "width": 100,
                "height": 100,
            }
        )
        == "aerial"
    )
    assert (
        scene_versions.sample_scene(
            {
                "route": "real",
                "real_scene": "multiple",
                "boxes": [[0, 0, 10, 10]],
                "width": 100,
                "height": 100,
            }
        )
        is None
    )
    assert (
        scene_versions.sample_scene(
            {
                "route": "physics",
                "expected_fire": False,
                "boxes": [],
                "scene_type": "outdoor",
                "review_status": "approved",
            }
        )
        == "negative"
    )


def test_video_encode_script_with_fake_bpy(tmp_path, monkeypatch):
    import importlib
    import sys

    spec_path = tmp_path / "video_spec.json"
    write_json(
        spec_path,
        {
            "fps": 10,
            "width": 320,
            "height": 240,
            "output": str(tmp_path / "out.mp4"),
            "root": str(tmp_path),
            "frames": [
                {"time_s": 0.0, "file": "f0.png"},
                {"time_s": 0.5, "file": "f1.png"},
            ],
        },
    )
    strips = []
    seq_ed = SimpleNamespace(
        strips=SimpleNamespace(
            new_image=lambda name, path, channel, frame_start: (
                strips.append(
                    SimpleNamespace(name=name, path=path, channel=channel, frame_start=frame_start)
                )
                or strips[-1]
            )
        )
    )
    fake_scene = SimpleNamespace(
        sequence_editor_create=lambda: None,
        sequence_editor=seq_ed,
        render=SimpleNamespace(
            resolution_x=0,
            resolution_y=0,
            resolution_percentage=0,
            fps=0,
            image_settings=SimpleNamespace(file_format=""),
            ffmpeg=SimpleNamespace(format="", codec="", constant_rate_factor=""),
            filepath="",
        ),
        view_settings=SimpleNamespace(view_transform=""),
        frame_start=0,
        frame_end=0,
    )
    rendered = []
    fake_bpy = SimpleNamespace(
        context=SimpleNamespace(scene=fake_scene),
        ops=SimpleNamespace(
            render=SimpleNamespace(render=lambda animation=False: rendered.append(animation))
        ),
    )
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setattr(sys, "argv", ["blender", "--", str(spec_path)])
    if "fire_modeling.video_encode" in sys.modules:
        importlib.reload(sys.modules["fire_modeling.video_encode"])
    else:
        import fire_modeling.video_encode  # noqa: F401
    assert rendered == [True]
    assert len(strips) == 2


def test_workflow_enhance_flow(tmp_path, monkeypatch):
    from fire_modeling import workflow

    src = tmp_path / "src"
    (src / "images").mkdir(parents=True)
    (src / "masks").mkdir(parents=True)
    img_p = src / "images/s1.png"
    mask_p = src / "masks/s1.png"
    Image.new("RGB", (32, 32), (10, 20, 30)).save(img_p)
    Image.new("L", (32, 32), 255).save(mask_p)
    write_json(
        src / "manifest.json",
        {
            "status": "success_candidates_only",
            "config": {"scene_type": "outdoor"},
            "stages": [],
            "samples": [
                {
                    "sample_id": "s1",
                    "image": "images/s1.png",
                    "mask": "masks/s1.png",
                    "sha256": sha256(img_p),
                    "expected_fire": True,
                    "seed": 1,
                    "weather": "fog",
                }
            ],
        },
    )

    class _FakeEnhancer:
        def __init__(self, *_a, **_k):
            pass

        def run(self, orig, _seed, **_k):
            return orig.copy(), {"strength": 0.4}

    monkeypatch.setattr(workflow, "DiffusionEnhancer", _FakeEnhancer)
    monkeypatch.setattr(workflow, "inspect_run", lambda *_a, **_k: {"ok": True})
    out = tmp_path / "out"
    workflow.enhance(src, out, "model_dir", "cpu")
    out_manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert out_manifest["status"] == "success_candidates_only"
    assert any(s.get("source") == "diffusion" for s in out_manifest["samples"])

    class _RejectEnhancer:
        def __init__(self, *_a, **_k):
            pass

        def run(self, *_a, **_k):
            raise workflow.SafetyRejected("nsfw")

    monkeypatch.setattr(workflow, "DiffusionEnhancer", _RejectEnhancer)
    with pytest.raises(RuntimeError, match="SD候选均被排除"):
        workflow.enhance(src, tmp_path / "out_rejected", "model_dir", "cpu")

    write_json(src / "manifest.json", {"status": "failed", "samples": []})
    with pytest.raises(ValueError, match="Source render did not complete"):
        workflow.enhance(src, tmp_path / "out_bad", "model_dir", "cpu")

    write_json(
        src / "manifest.json",
        {
            "status": "success_candidates_only",
            "samples": [{"sample_id": "s1", "image": "images/s1.png", "sha256": "mismatch"}],
        },
    )
    with pytest.raises(ValueError, match="Source image checksum mismatch"):
        workflow.enhance(src, tmp_path / "out_sha", "model_dir", "cpu")


def test_enhancement_and_workflow_simulate_helpers(tmp_path, monkeypatch):
    from fire_modeling import enhancement, simulation, volume, workflow

    img = Image.new("RGB", (32, 32), (100, 120, 140))
    out_img, meta = enhancement.photometric(img, seed=7)
    assert out_img.size == (32, 32)
    assert meta["method"] == "classical_photometric_not_diffusion"

    empty_dir = tmp_path / "empty_model"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="Model directory has no model files"):
        enhancement.weight_fingerprint(empty_dir)
    (empty_dir / "config.json").write_text("{}", encoding="utf-8")
    fp = enhancement.weight_fingerprint(empty_dir)
    assert "config.json" in fp

    sim_out = tmp_path / "sim_out"
    hrr_csv = sim_out / "hrr.csv"

    def _fake_run_fds(_cfg, root, _name):
        root.mkdir(parents=True, exist_ok=True)
        hrr_csv.write_text("Time,HRR\n0,0\n1,100\n", encoding="utf-8")
        return hrr_csv

    def _fake_export_volume(root, _frames):
        (root / "volume").mkdir(parents=True, exist_ok=True)
        write_json(root / "volume/volume.json", {"frames": []})

    monkeypatch.setattr(workflow, "run_fds", _fake_run_fds)
    monkeypatch.setattr(volume, "export_volume", _fake_export_volume)
    monkeypatch.setattr(simulation, "export_simulation", lambda _root: None)

    workflow.simulate(SceneConfig(), sim_out)
    handoff = json.loads((sim_out / "handoff.json").read_text(encoding="utf-8"))
    assert handoff["status"] == "success"
    assert handoff["hrr_csv"] == "hrr.csv"

    import sys

    cfg_path = tmp_path / "cfg.json"
    write_json(cfg_path, SceneConfig().to_dict())
    called = []
    monkeypatch.setattr(workflow, "simulate", lambda c, p: called.append(("sim", p)))
    monkeypatch.setattr(workflow, "run_pipeline", lambda *a, **k: called.append(("render", a[1])))
    monkeypatch.setattr(
        sys, "argv", ["wf", "simulate", "--config", str(cfg_path), "--root", str(tmp_path / "r1")]
    )
    workflow.main()
    monkeypatch.setattr(
        sys, "argv", ["wf", "render", "--config", str(cfg_path), "--root", str(tmp_path / "r1")]
    )
    workflow.main()
    assert [c[0] for c in called] == ["sim", "render"]
