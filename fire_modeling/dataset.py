"""Review gates, group-safe splitting and immutable COCO/YOLO snapshots."""

from datetime import datetime, timezone
from pathlib import Path
import hashlib
import re
import shutil

from .annotations import validate_boxes, yolo_lines
from .io import new_directory, read_json, resolve_artifact, sha256, write_json
from .quality import inspect_sample


def ready_manifest(root: Path) -> dict:
    manifest = read_json(root / "manifest.json")
    if manifest.get("status") not in {
        "success_candidates_only",
        "imported_pending_review",
        "merged_pending_review",
    }:
        raise ValueError(
            "Run is not complete; do not review, export tasks or publish running/failed data"
        )
    return manifest


def review(
    root: Path,
    sample_id: str,
    reviewer: str,
    decision="approved",
    boxes=None,
    timing=None,
    scene_type=None,
) -> None:
    if not reviewer.strip() or decision not in {"approved", "rejected"}:
        raise ValueError("Reviewer and valid decision are required")
    manifest = ready_manifest(root)
    sample = next((s for s in manifest["samples"] if s["sample_id"] == sample_id), None)
    if sample is None:
        raise ValueError("Unknown sample ID")
    new_boxes = sample["boxes"] if boxes is None else boxes
    validate_boxes(new_boxes, sample["width"], sample["height"])
    candidate = {**sample, "boxes": new_boxes}
    if decision == "approved" and not inspect_sample(root, candidate)["structural_pass"]:
        raise ValueError("Cannot approve a structurally invalid or changed sample")
    path = root / "reviews.json"
    data = read_json(path) if path.exists() else {"current": {}, "history": []}
    real_scene = (
        data["current"].get(sample_id, {}).get("real_scene") if scene_type is None else scene_type
    )
    if scene_type is not None and (
        sample["source"] != "real"
        or scene_type not in ("", "aerial", "indoor", "multiple", "outdoor", "negative")
    ):
        raise ValueError("真实场景类型不合法")
    revision = {
        "sample_id": sample_id,
        "reviewer": reviewer.strip(),
        "decision": decision,
        "boxes": new_boxes,
        "image_sha256": sample["sha256"],
        "revision": len(data["history"]) + 1,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    if timing and isinstance(timing, dict) and timing.get("mode") in {"scratch", "candidate"}:
        active = timing.get("active_s")
        if isinstance(active, (int, float)) and 0 <= active <= 7200:
            revision["timing"] = {"mode": timing["mode"], "active_s": round(float(active), 1)}
    if real_scene is not None:
        revision["real_scene"] = real_scene
    data["current"][sample_id] = revision
    data["history"].append(revision)
    write_json(path, data)


def set_real_scene_batch(root: Path, sample_ids: list[str], scene_type: str) -> int:
    """Batch-assign `real_scene` for real samples without altering review status or boxes."""
    if scene_type not in ("", "aerial", "indoor", "multiple", "outdoor", "negative"):
        raise ValueError("真实场景类型不合法")
    if not sample_ids:
        raise ValueError("请选择至少一张真实样本")
    manifest = ready_manifest(root)
    by_id = {s["sample_id"]: s for s in manifest["samples"]}
    unique_ids = list(dict.fromkeys(sample_ids))
    for sid in unique_ids:
        sample = by_id.get(sid)
        if sample is None:
            raise ValueError("Unknown sample ID")
        if sample["source"] != "real":
            raise ValueError("仅真实数据样本支持设置真实场景")
    reviews_path = root / "reviews.json"
    if reviews_path.exists():
        data = read_json(reviews_path)
        changed = False
        for sid in unique_ids:
            if sid in data.get("current", {}):
                data["current"][sid]["real_scene"] = scene_type
                changed = True
        if changed:
            write_json(reviews_path, data)
    catalog_path = root / "real-scene-catalog.json"
    catalog = read_json(catalog_path) if catalog_path.is_file() else {}
    samples_map = dict(catalog.get("samples") or {})
    for sid in unique_ids:
        samples_map[sid] = scene_type
    catalog["samples"] = samples_map
    write_json(catalog_path, catalog)
    return len(unique_ids)


def split_groups(samples: list[dict], seed: int = 42, *, require_all=False) -> dict[str, str]:
    assignment = {}
    for group in sorted({s["group_id"] for s in samples}):
        value = int(hashlib.sha256(f"{seed}:{group}".encode()).hexdigest()[:8], 16) / 2**32
        assignment[group] = "train" if value < 0.7 else "val" if value < 0.85 else "test"
    if require_all:
        from collections import Counter

        if len(assignment) < 3:
            raise ValueError(f"真实数据仅有 {len(assignment)} 个独立来源组，三套划分至少需要 3 组")
        sizes = Counter(sample["group_id"] for sample in samples)
        counts = Counter(assignment.values())
        for split in ("train", "val", "test"):
            if counts[split]:
                continue
            donor = min(
                (group for group, current in assignment.items() if counts[current] > 1),
                key=lambda group: (sizes[group], group),
            )
            counts[assignment[donor]] -= 1
            assignment[donor] = split
            counts[split] += 1
    return {s["sample_id"]: assignment[s["group_id"]] for s in samples}


def version_assignments(samples, *, seed=42, training_only=False, require_all=False):
    if training_only:
        return {s["sample_id"]: "train" for s in samples}
    training_groups = {s["group_id"] for s in samples if s.get("source", "real") != "real"}
    independent = [s for s in samples if s["group_id"] not in training_groups]
    assignments = split_groups(independent, seed, require_all=require_all)
    assignments.update(
        {s["sample_id"]: "train" for s in samples if s["group_id"] in training_groups}
    )
    return assignments


def publish(
    root: Path, output: Path, version: str, seed=42, *, training_only=False, require_all=False
) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", version):
        raise ValueError("Unsafe version name")
    manifest = ready_manifest(root)
    reviews = (
        read_json(root / "reviews.json")["current"] if (root / "reviews.json").exists() else {}
    )
    approved = []
    seen = set()
    for sample in manifest["samples"]:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sample["sample_id"]):
            raise ValueError("Unsafe sample ID")
        result = reviews.get(sample["sample_id"])
        if not result or result["decision"] != "approved":
            continue
        if result["image_sha256"] != sample["sha256"]:
            raise ValueError("Review applies to a different image")
        frozen = {
            **sample,
            "boxes": result["boxes"],
            "review": result,
            "annotation_status": "approved",
        }
        check = inspect_sample(root, frozen)
        if not check["structural_pass"]:
            raise ValueError(f"Invalid sample {sample['sample_id']}: {check['errors']}")
        if sample["sha256"] in seen:
            raise ValueError("Exact duplicate samples cannot be published")
        seen.add(sample["sha256"])
        approved.append(frozen)
    if not approved:
        raise ValueError("No manually approved samples; review the images first")
    training_only = training_only or all(s["source"] != "real" for s in approved)
    assignments = version_assignments(
        approved, seed=seed, training_only=training_only, require_all=require_all
    )
    target = new_directory(output)
    for sample in approved:
        relative = f"images/{sample['sample_id']}.png"
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolve_artifact(root, sample["image"]), destination)
        sample["image"] = relative
        if sample.get("smoke_mask"):
            smoke_src = resolve_artifact(root, sample["smoke_mask"])
            if smoke_src.is_file():
                smoke_rel = f"masks_smoke/{sample['sample_id']}.png"
                smoke_dst = target / smoke_rel
                smoke_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(smoke_src, smoke_dst)
                sample["smoke_mask"] = smoke_rel
        sample["split"] = assignments[sample["sample_id"]]
    report = {
        "schema_version": 1,
        "version": version,
        "source_run": str(root.resolve()),
        "source_manifest_sha256": sha256(root / "manifest.json"),
        "samples": approved,
        "counts": {
            split: sum(s["split"] == split for s in approved) for split in ("train", "val", "test")
        },
        "note": "Empty splits are possible with few independent groups. Do not split one source group to fill them.",
    }
    if training_only:
        report["split_policy"] = "training_only"
        report["note"] = (
            "Synthetic training supplement. Validation and test come from a separate real-data version."
        )
    write_json(target / "version.json", report)
    shutil.copy2(root / "manifest.json", target / "source_manifest.json")
    write_json(
        target / "checksums.json",
        {
            str(p.relative_to(target)).replace("\\", "/"): sha256(p)
            for p in sorted(target.rglob("*"))
            if p.is_file()
        },
    )
    return report


def export_version(root: Path, output: Path) -> dict:
    for relative, digest in read_json(root / "checksums.json").items():
        if sha256(resolve_artifact(root, relative)) != digest:
            raise ValueError("Published version content changed")
    version = read_json(root / "version.json")
    if any(s["source"] != "real" and s["split"] != "train" for s in version["samples"]):
        raise ValueError("合成样本只能进入训练集，请从已审核样本重新发布此历史版本")
    target = new_directory(output)
    coco = {"images": [], "annotations": [], "categories": [{"id": 1, "name": "fire"}]}
    physics_labels = []
    aid = 1
    for i, sample in enumerate(version["samples"], 1):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sample["sample_id"]) or sample["split"] not in {
            "train",
            "val",
            "test",
        }:
            raise ValueError("Unsafe sample ID or split")
        path = resolve_artifact(root, sample["image"])
        if sha256(path) != sample["sha256"]:
            raise ValueError("Published image content changed")
        split = sample["split"]
        image_relative = f"images/{split}/{sample['sample_id']}.png"
        destination = target / image_relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
        smoke_relative = None
        if sample.get("smoke_mask"):
            smoke_src = resolve_artifact(root, sample["smoke_mask"])
            if smoke_src.is_file():
                smoke_relative = f"masks_smoke/{split}/{sample['sample_id']}.png"
                smoke_dst = target / smoke_relative
                smoke_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(smoke_src, smoke_dst)
        if sample.get("fds_physics") or smoke_relative or sample.get("smoke_boxes") is not None:
            physics_labels.append(
                {
                    "sample_id": sample["sample_id"],
                    "image": image_relative,
                    "split": split,
                    "source": sample["source"],
                    "fds_physics": sample.get("fds_physics"),
                    "smoke_mask": smoke_relative,
                    "smoke_boxes": sample.get("smoke_boxes", []),
                }
            )
        labels = target / f"labels/{split}/{sample['sample_id']}.txt"
        labels.parent.mkdir(parents=True, exist_ok=True)
        labels.write_text(
            yolo_lines(sample["boxes"], sample["width"], sample["height"]), encoding="utf-8"
        )
        coco["images"].append(
            {
                "id": i,
                "file_name": image_relative,
                "width": sample["width"],
                "height": sample["height"],
                "group_id": sample["group_id"],
                "split": split,
                "source": sample["source"],
            }
        )
        for x0, y0, x1, y1 in sample["boxes"]:
            coco["annotations"].append(
                {
                    "id": aid,
                    "image_id": i,
                    "category_id": 1,
                    "bbox": [x0, y0, x1 - x0, y1 - y0],
                    "area": (x1 - x0) * (y1 - y0),
                    "iscrowd": 0,
                }
            )
            aid += 1
    write_json(target / "coco.json", coco)
    if physics_labels:
        write_json(
            target / "physics_labels.json",
            {
                "schema": "ai07.physics-labels.v1",
                "count": len(physics_labels),
                "samples": physics_labels,
            },
        )
    training_only = version.get("split_policy") == "training_only"
    for split in ("train",) if training_only else ("train", "val", "test"):
        ids = {i["id"] for i in coco["images"] if i["split"] == split}
        write_json(
            target / f"coco_{split}.json",
            {
                **coco,
                "images": [i for i in coco["images"] if i["id"] in ids],
                "annotations": [a for a in coco["annotations"] if a["image_id"] in ids],
            },
        )
        (target / f"images/{split}").mkdir(parents=True, exist_ok=True)
        (target / f"labels/{split}").mkdir(parents=True, exist_ok=True)
    # Resolve split directories from the YAML location after extracting the archive.
    yaml = "train: images/train\nval: images/val\ntest: images/test\nnames:\n  0: fire\n"
    if training_only:
        (target / "train.txt").write_text(
            "".join(image["file_name"] + "\n" for image in coco["images"]), encoding="utf-8"
        )
    else:
        (target / "data.yaml").write_text(yaml, encoding="utf-8")
    write_json(
        target / "dataset_card.json",
        {
            "version": version["version"],
            "counts": version["counts"],
            "sources": sorted({s["source"] for s in version["samples"]}),
            "label_status": "human_reviewed",
            "usage": version["note"]
            if training_only
            else "Research prototype; preview/Mantaflow proxies are not validated FDS field reconstructions.",
            **({"split_policy": "training_only"} if training_only else {}),
            "coordinate_mapping": {
                "COCO": "category_id=1; pixel xywh",
                "YOLO": "class_id=0; normalized cxcywh",
            },
        },
    )
    checksums = {
        str(p.relative_to(target)).replace("\\", "/"): sha256(p)
        for p in sorted(target.rglob("*"))
        if p.is_file()
    }
    write_json(target / "checksums.json", checksums)
    return {"count": len(coco["images"]), "output": str(target), "splits": version["counts"]}


def label_studio_tasks(root: Path, image_base_url: str) -> list[dict]:
    """URL base must expose images with authentication in the eventual platform."""
    manifest = ready_manifest(root)
    tasks = []
    for sample in manifest["samples"]:
        results = []
        for i, (x0, y0, x1, y1) in enumerate(sample["boxes"]):
            w, h = sample["width"], sample["height"]
            results.append(
                {
                    "id": str(i),
                    "from_name": "fire_box",
                    "to_name": "image",
                    "type": "rectanglelabels",
                    "original_width": w,
                    "original_height": h,
                    "image_rotation": 0,
                    "value": {
                        "x": 100 * x0 / w,
                        "y": 100 * y0 / h,
                        "width": 100 * (x1 - x0) / w,
                        "height": 100 * (y1 - y0) / h,
                        "rotation": 0,
                        "rectanglelabels": ["fire"],
                    },
                }
            )
        tasks.append(
            {
                "data": {
                    "image": image_base_url.rstrip("/") + "/" + sample["image"],
                    "sample_id": sample["sample_id"],
                },
                "predictions": [{"model_version": "candidate_not_approved", "result": results}],
            }
        )
    return tasks


def import_label_studio(root: Path, tasks: list[dict], reviewer: str) -> int:
    manifest = ready_manifest(root)
    samples = {s["sample_id"]: s for s in manifest["samples"]}
    pending = []
    for task in tasks:
        sid = task["data"]["sample_id"]
        if sid not in samples:
            raise ValueError("Label Studio export refers to an unknown sample")
        annotations = [a for a in task.get("annotations", []) if not a.get("was_cancelled", False)]
        if len(annotations) != 1:
            raise ValueError(
                "Import exactly one completed human annotation per sample; predictions are not reviews"
            )
        sample = samples[sid]
        w, h = sample["width"], sample["height"]
        boxes = []
        for result in annotations[0]["result"]:
            value = result.get("value", {})
            if (
                result.get("type") != "rectanglelabels"
                or value.get("rectanglelabels") != ["fire"]
                or value.get("rotation", 0) != 0
            ):
                raise ValueError("Only unrotated fire rectangles are supported")
            if result.get("original_width") != w or result.get("original_height") != h:
                raise ValueError("Annotation dimensions differ")
            x, y, bw, bh = [float(value[k]) for k in ("x", "y", "width", "height")]
            boxes.append([x * w / 100, y * h / 100, (x + bw) * w / 100, (y + bh) * h / 100])
        validate_boxes(boxes, w, h)
        pending.append((sid, boxes))
    for sid, boxes in pending:
        review(root, sid, reviewer, boxes=boxes)
    return len(pending)


def import_coco(
    images_root: Path,
    annotations: Path,
    output: Path,
    dataset_id: str,
    source_url: str,
    license_note: str,
) -> dict:
    """Import local authorized real images; existing boxes still require review."""
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]+", dataset_id)
        or not source_url.strip()
        or not license_note.strip()
    ):
        raise ValueError("Safe dataset ID, source and permission note are required")
    from PIL import Image

    coco = read_json(annotations)
    if coco.get("categories") != [{"id": 1, "name": "fire"}]:
        categories = coco.get("categories", [])
        if (
            len(categories) != 1
            or categories[0].get("id") != 1
            or categories[0].get("name") != "fire"
        ):
            raise ValueError("Import expects one COCO fire category with ID 1")
    by_id = {i["id"]: [] for i in coco["images"]}
    if len(by_id) != len(coco["images"]):
        raise ValueError("Duplicate image IDs")
    for annotation in coco["annotations"]:
        if annotation["image_id"] not in by_id or annotation["category_id"] != 1:
            raise ValueError("Unknown image/category in annotation")
        if annotation.get("iscrowd", 0):
            raise ValueError("Crowd boxes are unsupported; resolve them before import")
        x, y, w, h = annotation["bbox"]
        by_id[annotation["image_id"]].append([x, y, x + w, y + h])
    root = new_directory(output)
    samples = []
    for item in coco["images"]:
        sid = f"{dataset_id}_{item['id']}"
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
            raise ValueError("Unsafe image ID")
        source = resolve_artifact(images_root, item["file_name"])
        destination = root / f"images/{sid}.png"
        destination.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as im:
            if im.size != (item["width"], item["height"]):
                raise ValueError("COCO image dimensions differ from file")
            validate_boxes(by_id[item["id"]], *im.size)
            im.convert("RGB").save(destination)
        samples.append(
            {
                "sample_id": sid,
                "image": f"images/{sid}.png",
                "sha256": sha256(destination),
                "width": item["width"],
                "height": item["height"],
                "boxes": by_id[item["id"]],
                "source": "real",
                "source_file_sha256": sha256(source),
                "group_id": f"{dataset_id}:{item.get('group_id', 'entire_import')}",
                "parent_id": None,
                "annotation_status": "pending_review",
                "label_source": "imported_coco_requires_confirmation",
            }
        )
    manifest = {
        "schema_version": 1,
        "status": "imported_pending_review",
        "samples": samples,
        "provenance": {
            "source_url": source_url,
            "license_note": license_note,
            "annotations_sha256": sha256(annotations),
        },
        "note": "Missing event group_id places the entire import in one group to prevent unknown-source leakage.",
    }
    write_json(root / "manifest.json", manifest)
    return {"output": str(root), "samples": len(samples), "status": manifest["status"]}


def import_unlabeled_images(images_root, output, dataset_id, source, license_note):
    """Create pending real samples from a photo archive with no annotations."""
    from PIL import Image, ImageOps

    paths = sorted(
        path
        for path in images_root.rglob("*")
        if path.is_file()
        and path.suffix.lower() in {".jpg", ".jpeg", ".png"}
        and "__MACOSX" not in path.relative_to(images_root).parts
        and not path.name.startswith("._")
    )
    if not paths:
        raise ValueError("图片 ZIP 中未找到 JPG、JPEG 或 PNG")
    root = new_directory(output)
    (root / "images").mkdir()
    samples = []
    for index, path in enumerate(paths, 1):
        sample_id = f"{dataset_id}_{index}"
        relative = f"images/{sample_id}.png"
        destination = root / relative
        try:
            with Image.open(path, formats=["JPEG", "PNG"]) as original:
                if original.width * original.height > 32_000_000:
                    raise ValueError("单张照片超过 3200 万像素")
                image = ImageOps.exif_transpose(original).convert("RGB")
                width, height = image.size
                image.save(destination)
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError(f"无法读取照片 {path.name}") from exc
        samples.append(
            {
                "sample_id": sample_id,
                "image": relative,
                "sha256": sha256(destination),
                "width": width,
                "height": height,
                "boxes": [],
                "source": "real",
                "source_file_sha256": sha256(path),
                "source_file": path.relative_to(images_root).as_posix(),
                "group_id": f"{dataset_id}:entire_import",
                "parent_id": None,
                "annotation_status": "pending_review",
                "label_source": "unlabeled_image_zip",
            }
        )
    manifest = {
        "schema_version": 1,
        "status": "imported_pending_review",
        "samples": samples,
        "provenance": {
            "source_url": source,
            "license_note": license_note,
            "import_format": "image_zip",
        },
        "note": "An unannotated image has unknown fire status until reviewed. The archive has one source group.",
    }
    write_json(root / "manifest.json", manifest)
    return {"output": str(root), "samples": len(samples), "status": manifest["status"]}


def merge_runs(roots: list[Path], output: Path, *, selections=None) -> dict:
    target = new_directory(output)
    samples = []
    seen = set()
    reviews = {"current": {}, "history": []}
    input_metadata = []
    for root in roots:
        manifest = read_json(root / "manifest.json")
        input_metadata.append(
            {
                "run": str(root.resolve()),
                "metadata": {k: v for k, v in manifest.items() if k != "samples"},
            }
        )
        if manifest["status"] == "failed":
            raise ValueError("Do not merge a failed run")
        prior = (
            read_json(root / "reviews.json")
            if (root / "reviews.json").exists()
            else {"current": {}, "history": []}
        )
        for sample in manifest["samples"]:
            sid = sample["sample_id"]
            original_id = sid
            if selections is not None:
                run_id, selected_ids = selections[root]
                if sid not in selected_ids:
                    continue
                sid = run_id + "_" + sid
            if sid in seen or not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
                raise ValueError("Duplicate or unsafe sample ID across runs")
            seen.add(sid)
            updated = {**sample, "source_run": str(root.resolve())}
            if selections is not None:
                updated.update(sample_id=sid, source_run_id=run_id, source_sample_id=original_id)
                if sample.get("parent_id"):
                    updated["parent_id"] = run_id + "_" + sample["parent_id"]
                for key in ("depth", "depth_m", "control_hashes"):
                    updated.pop(key, None)
            for key, folder in (("image", "images"), ("mask", "masks")):
                if not sample.get(key):
                    continue
                relative = f"{folder}/{sid}.png"
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolve_artifact(root, sample[key]), destination)
                updated[key] = relative
            if sha256(target / updated["image"]) != sample["sha256"]:
                raise ValueError("Source image was modified")
            samples.append(updated)
            if original_id in prior["current"]:
                current = {**prior["current"][original_id], "sample_id": sid}
                reviews["current"][sid] = current
                if selections is not None:
                    reviews["history"].append(current)
        if selections is None:
            reviews["history"].extend(prior["history"])
    write_json(
        target / "manifest.json",
        {
            "schema_version": 1,
            "status": "merged_pending_review",
            "samples": samples,
            "source_runs": [str(p.resolve()) for p in roots],
            "source_metadata": input_metadata,
        },
    )
    write_json(target / "reviews.json", reviews)
    return {"output": str(target), "samples": len(samples)}
