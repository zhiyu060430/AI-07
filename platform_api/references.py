"""Frozen reviewed real references, scene bindings and provenance helpers."""

from copy import deepcopy
import math

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select

from .db import RealReference, ReferenceBinding, Scene, Run
from .dependencies import application, current_user, db_session
from .services import uid, audit, root_for, sample_views
from fire_modeling.evaluation_data import freeze_reviewed
from fire_modeling.io import read_json, write_json, sha256, resolve_artifact
from fire_modeling.synthesis_contracts import fingerprint

router = APIRouter(prefix="/api/projects/{project}")
CONDITIONS = {
    "scenario": ("text", None, None),
    "fuel": ("text", None, None),
    "lighting": ("text", None, None),
    "weather": ("text", None, None),
    "wind_direction": ("text", None, None),
    "wind_m_s": ("number", 0, 15),
    "temperature_c": ("number", -30, 60),
    "humidity_pct": ("number", 0, 100),
}


def conditions(raw):
    if not isinstance(raw, dict) or set(raw) - set(CONDITIONS):
        raise ValueError("真实条件字段不合法")
    result = {}
    for key, (kind, lo, hi) in CONDITIONS.items():
        item = raw.get(key, {"provenance": "unknown", "value": None})
        if not isinstance(item, dict) or set(item) - {"provenance", "value", "note"}:
            raise ValueError("条件需包含数值、来源和备注")
        provenance = item.get("provenance", "unknown")
        value = item.get("value")
        note = item.get("note", "")
        if provenance not in {"unknown", "measured", "provided", "estimated"}:
            raise ValueError("条件来源不合法")
        if not isinstance(note, str) or len(note) > 300:
            raise ValueError("条件备注过长")
        if provenance == "unknown":
            if value not in (None, ""):
                raise ValueError("未知条件不能携带默认数值")
            value = None
        else:
            if kind == "number" and (
                type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi
            ):
                raise ValueError("真实条件数值越界：" + key)
            if kind == "text" and (
                not isinstance(value, str) or not value.strip() or len(value) > 80
            ):
                raise ValueError("请填写有效条件：" + key)
            if not note.strip():
                raise ValueError("已知或估计条件需注明资料、测量或估计依据：" + key)
        result[key] = {"value": value, "provenance": provenance, "note": note}
    return result


def owned(db, project, id, user):
    web = application()
    row = web.scoped(db, RealReference, str(id), user)
    if row.project_id != project:
        raise HTTPException(404, "真实参照不存在")
    return row


def load_snapshot(row):
    web = application()
    root = resolve_artifact(web.ROOT / "artifacts", row.snapshot["artifact_path"])
    if sha256(root / "snapshot.json") != row.snapshot["sha256"]:
        raise ValueError("真实参照快照已改变")
    snapshot = read_json(root / "snapshot.json")
    for sample in snapshot["samples"]:
        if sha256(resolve_artifact(root, sample["image"])) != sample["sha256"]:
            raise ValueError("真实参照图片已改变")
    return root, snapshot


def view(row):
    return {
        "id": row.id,
        "name": row.name,
        "run_id": row.run_id,
        "purpose": row.purpose,
        "created": row.created,
        **{k: v for k, v in row.snapshot.items() if k != "artifact_path"},
    }


@router.get("/references")
def listing(project: str, user=Depends(current_user), db=Depends(db_session)):
    application().access(db, user, project)
    return [
        view(r)
        for r in db.scalars(
            select(RealReference)
            .where(RealReference.project_id == project)
            .order_by(RealReference.created.desc())
        )
    ]


@router.post("/references")
def create(project: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, {"product", "architect", "tester"})
    run = web.scoped(db, Run, str(data.get("run_id", "")), user)
    if run.project_id != project or run.route != "real":
        raise ValueError("请选择同项目真实批次")
    name = data.get("name", "")
    purpose = data.get("purpose", "calibration")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ValueError("参照名称需为1至80字")
    if purpose not in {"calibration", "holdout"}:
        raise ValueError("请选择调参或独立验收用途")
    facts = conditions(data.get("conditions", {}))
    ids = data.get("sample_ids")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 500
        or any(not isinstance(x, str) for x in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("请选择1至500张不同真实样本")
    note = data.get("note", "")
    if not isinstance(note, str) or len(note) > 1000:
        raise ValueError("参照备注过长")
    from .integrations import review_lock

    with review_lock:
        samples = {s["sample_id"]: s for s in sample_views(run)}
        chosen = [samples.get(id) for id in ids]
        if any(not s or s["review_status"] != "approved" or not s["boxes"] for s in chosen):
            raise ValueError("真实参照只接收已审核的有火样本；无火样本单独评价")
        if any(not s.get("group_id") for s in chosen):
            raise ValueError("请先补齐事件来源组")
        groups = {s["group_id"] for s in chosen}
        hashes = {s["sha256"] for s in chosen}
        for other in db.scalars(
            select(RealReference).where(
                RealReference.project_id == project, RealReference.purpose != purpose
            )
        ):
            if groups & set(other.snapshot["groups"]) or hashes & set(
                other.snapshot["image_sha256"]
            ):
                raise ValueError("事件来源或图片已用于另一用途，不能同时作为调参与独立验收参照")
        id = uid()
        relative = "platform/references/" + id
        root = web.ROOT / "artifacts" / relative
        frozen = freeze_reviewed(root_for(run), root, sample_ids=ids, fire_only=True)
        frozen.update(
            reference_id=id, purpose=purpose, conditions=facts, note=note, group_ids=sorted(groups)
        )
        write_json(root / "snapshot.json", frozen)
        row = RealReference(
            id=id,
            project_id=project,
            run_id=run.id,
            name=name.strip(),
            purpose=purpose,
            snapshot={
                "artifact_path": relative,
                "sha256": sha256(root / "snapshot.json"),
                "count": len(ids),
                "groups": sorted(groups),
                "image_sha256": sorted(hashes),
                "conditions": facts,
                "note": note,
            },
        )
        db.add(row)
        audit(
            db,
            project,
            user.username,
            "冻结真实参照",
            reference=id,
            count=len(ids),
            purpose=purpose,
        )
        db.commit()
    return view(row)


@router.get("/references/{id}")
def detail(project: str, id: str, user=Depends(current_user), db=Depends(db_session)):
    row = owned(db, project, id, user)
    _, snapshot = load_snapshot(row)
    return {
        **view(row),
        "samples": [
            {
                "sample_id": s["sample_id"],
                "group_id": s["group_id"],
                "boxes": s["boxes"],
                "url": f"/api/projects/{project}/references/{id}/images/{s['sample_id']}",
            }
            for s in snapshot["samples"]
        ],
    }


@router.get("/references/{id}/images/{sample_id}")
def image(
    project: str, id: str, sample_id: str, user=Depends(current_user), db=Depends(db_session)
):
    row = owned(db, project, id, user)
    root, snapshot = load_snapshot(row)
    sample = next((s for s in snapshot["samples"] if s["sample_id"] == sample_id), None)
    if not sample:
        raise HTTPException(404, "参照样本不存在")
    return FileResponse(resolve_artifact(root, sample["image"]), media_type="image/png")


def scene_row(db, project, id, user):
    web = application()
    row = web.scoped(db, Scene, id, user)
    if row.project_id != project:
        raise HTTPException(404, "场景不存在")
    return row


def binding_view(db, scene):
    binding = db.get(ReferenceBinding, scene.id)
    if not binding:
        return None
    reference = db.get(RealReference, binding.reference_id)
    return {
        "reference": view(reference),
        "scene_revision": binding.snapshot["scene_revision"],
        "scene_config_sha256": binding.snapshot["scene_config_sha256"],
        "stale": fingerprint(scene.config) != binding.snapshot["scene_config_sha256"],
    }


@router.get("/scenes/{id}/reference")
def scene_reference(project: str, id: str, user=Depends(current_user), db=Depends(db_session)):
    return binding_view(db, scene_row(db, project, id, user))


@router.post("/scenes/{id}/reference")
def bind(project: str, id: str, data: dict, user=Depends(current_user), db=Depends(db_session)):
    web = application()
    web.access(db, user, project, True, web.BUILDERS)
    scene = scene_row(db, project, id, user)
    revision = (scene.config.get("editor_scene") or {}).get("revision")
    if revision is None or data.get("expected_revision") != revision:
        raise HTTPException(409, "请保存并重新载入当前场景后关联参照")
    binding = db.get(ReferenceBinding, id)
    if data.get("reference_id") is None:
        if binding:
            db.delete(binding)
        audit(db, project, user.username, "取消场景参照关联", scene=id)
        db.commit()
        return None
    reference = owned(db, project, data["reference_id"], user)
    if reference.purpose != "calibration":
        raise ValueError("独立验收参照不能用于编辑器调参")
    load_snapshot(reference)
    value = {
        "scene_revision": revision,
        "scene_config_sha256": fingerprint(scene.config),
        "config": deepcopy(scene.config),
        "reference_sha256": reference.snapshot["sha256"],
    }
    if binding:
        binding.reference_id = reference.id
        binding.snapshot = value
    else:
        db.add(
            ReferenceBinding(
                scene_id=id, project_id=project, reference_id=reference.id, snapshot=value
            )
        )
    audit(
        db,
        project,
        user.username,
        "关联真实参照与场景",
        scene=id,
        reference=reference.id,
        revision=revision,
    )
    db.commit()
    return binding_view(db, scene)


def capture_binding(db, scene):
    binding = db.get(ReferenceBinding, scene.id)
    if not binding:
        return None
    if fingerprint(scene.config) != binding.snapshot["scene_config_sha256"]:
        raise HTTPException(409, "场景版本已改变，请在真实参照面板重新关联后提交")
    reference = db.get(RealReference, binding.reference_id)
    load_snapshot(reference)
    return {
        "id": reference.id,
        "name": reference.name,
        "purpose": reference.purpose,
        "sha256": reference.snapshot["sha256"],
        "scene_revision": binding.snapshot["scene_revision"],
        "scene_config_sha256": binding.snapshot["scene_config_sha256"],
    }


def freeze_flame_crops(snapshot_root, output, padding=0.15):
    """One largest reviewed fire per image; same pixel rule for both domains."""
    from PIL import Image

    snapshot = read_json(snapshot_root / "snapshot.json")
    records = []
    output.mkdir(parents=True, exist_ok=False)
    (output / "images").mkdir()
    for sample in snapshot["samples"]:
        if not sample["boxes"]:
            continue
        source = resolve_artifact(snapshot_root, sample["image"])
        if sha256(source) != sample["sha256"]:
            raise ValueError("裁剪来源已改变")
        a, b, c, d = max(sample["boxes"], key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
        with Image.open(source) as image:
            w, h = image.size
            px = (c - a) * padding
            py = (d - b) * padding
            box = [
                max(0, math.floor(a - px)),
                max(0, math.floor(b - py)),
                min(w, math.ceil(c + px)),
                min(h, math.ceil(d + py)),
            ]
            file = output / "images" / f"{len(records):06d}.png"
            image.crop(box).convert("RGB").save(file)
        records.append(
            {
                "sample_id": sample["sample_id"],
                "group_id": sample.get("group_id"),
                "source_sha256": sample["sha256"],
                "image": "images/" + file.name,
                "crop_xyxy": box,
                "sha256": sha256(file),
            }
        )
    if len(records) < 2:
        raise ValueError("火焰区域对比每组至少需要2张已审核的有火图片")
    result = {
        "policy": "largest_reviewed_box_per_image",
        "padding_fraction": padding,
        "samples": records,
    }
    write_json(output / "snapshot.json", result)
    return result
