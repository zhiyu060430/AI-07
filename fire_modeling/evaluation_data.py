"""Immutable reviewed inputs shared by distribution and detector experiments."""

from collections import Counter, defaultdict, deque
import random
import shutil
import math
from .io import read_json, write_json, sha256, resolve_artifact, new_directory
from .quality import inspect_sample
from .annotations import largest_box_fraction, yolo_lines
from .dataset import ready_manifest

PAIR_SAMPLING = "group_coverage_v2"


def dataset_coverage(rows):
    areas = [largest_box_fraction(row["boxes"], row["width"], row["height"]) for row in rows]
    positives = [area for area in areas if area is not None]
    return {
        "groups": len({row["group_id"] for row in rows if row.get("group_id")}),
        "negative": len(areas) - len(positives),
        "scale_counts": [
            sum(area < 0.01 for area in positives),
            sum(0.01 <= area < 0.10 for area in positives),
            sum(0.10 <= area < 0.30 for area in positives),
            sum(area >= 0.30 for area in positives),
        ],
    }


def freeze_reviewed(root, output, selection="all", sample_ids=None, fire_only=False):
    if selection not in {"all", "raw", "enhanced"}:
        raise ValueError("未知评价样本类型")
    m = ready_manifest(root)
    reviews = (
        read_json(root / "reviews.json").get("current", {})
        if (root / "reviews.json").is_file()
        else {}
    )
    chosen = []
    seen = set()
    for s in m["samples"]:
        if sample_ids is not None and s["sample_id"] not in sample_ids:
            continue
        if (
            selection == "raw"
            and s.get("source") == "diffusion"
            or selection == "enhanced"
            and s.get("source") != "diffusion"
        ):
            continue
        r = reviews.get(s["sample_id"])
        if not r or r["decision"] != "approved":
            continue
        if r["image_sha256"] != s["sha256"]:
            raise ValueError("审核与图像来源不一致")
        if fire_only and not r["boxes"]:
            continue
        # Allow a human-confirmed negative; retain duplicate/hash and box gates.
        if (
            s["sha256"] in seen
            or not inspect_sample(root, {**s, "boxes": r["boxes"]})["structural_pass"]
        ):
            raise ValueError("审核样本有结构/重复问题，请修复后评价")
        seen.add(s["sha256"])
        chosen.append({**s, "boxes": r["boxes"], "review": r})
    if sample_ids is not None and {s["sample_id"] for s in chosen} != set(sample_ids):
        raise ValueError("所选样本含未审核、无火或不存在的记录，请重新选择")
    if len(chosen) < (1 if sample_ids is not None else 2):
        raise ValueError("每组至少需要2张人工审核通过的有效图；小样本仅作流程诊断")
    return freeze_fid_rows(root, output, chosen, selection, root / "manifest.json")


def freeze_fid_rows(root, output, chosen, selection, manifest):
    target = new_directory(output)
    for i, s in enumerate(chosen):
        dest = target / "images" / f"{i:06d}.png"
        dest.parent.mkdir(exist_ok=True)
        shutil.copy2(resolve_artifact(root, s["image"]), dest)
        chosen[i] = {**s, "image": dest.relative_to(target).as_posix()}
    result = {
        "schema": "ai07.evaluation-input.v1",
        "source_manifest_sha256": sha256(manifest),
        "selection": selection,
        "samples": chosen,
    }
    write_json(target / "snapshot.json", result)
    return result


def load_version(root):
    for p, h in read_json(root / "checksums.json").items():
        if sha256(resolve_artifact(root, p)) != h:
            raise ValueError("数据版本哈希校验失败")
    v = read_json(root / "version.json")
    for s in v["samples"]:
        if (
            s["annotation_status"] != "approved"
            or sha256(resolve_artifact(root, s["image"])) != s["sha256"]
        ):
            raise ValueError("版本存在未审核或改变的图像")
    return v


RENDERED_SYNTHETIC_SOURCES = {
    "fds_guided_mantaflow",
    "fds_openvdb_volume",
    "blender",
    "diffusion",
    "original_mantaflow_not_fds",
    "fds_hrr_driven_mantaflow_proxy",
}


def fid_version_samples(version):
    sources = RENDERED_SYNTHETIC_SOURCES | {"classical_photometric"}
    rows = version["samples"]
    if any(
        row["source"] not in sources
        or row["split"] != "train"
        or row["annotation_status"] != "approved"
        for row in rows
    ):
        raise ValueError("请选择已审核且符合训练包规范的合成版本")
    return rows


def freeze_fid_version(root, output, selection, fire_only):
    if selection not in ("all", "raw", "enhanced"):
        raise ValueError("未知评价样本类型")
    rows = fid_version_samples(load_version(root))
    chosen = [
        s
        for s in rows
        if (not fire_only or s["boxes"])
        and (selection == "all" or (s["source"] == "diffusion") == (selection == "enhanced"))
    ]
    if len(chosen) < 2 or len({s["sha256"] for s in chosen}) != len(chosen):
        raise ValueError("FID需要至少2张不重复的有效图")
    return freeze_fid_rows(root, output, chosen, selection, root / "version.json")


def detector_inputs(real_root, synthetic_root, *, all_reviewed=False):
    real = load_version(real_root)
    synthetic = load_version(synthetic_root)
    if any(s["source"] != "real" for s in real["samples"]):
        raise ValueError("真实版本不能包含合成数据")
    if not synthetic["samples"] or any(
        s["source"] not in RENDERED_SYNTHETIC_SOURCES for s in synthetic["samples"]
    ):
        raise ValueError("所选合成版本包含非渲染样本或未识别的来源，请选择由已审核渲染图组成的版本")
    splits = {k: [s for s in real["samples"] if s["split"] == k] for k in ("train", "val", "test")}
    syn = (
        synthetic["samples"]
        if all_reviewed
        else [s for s in synthetic["samples"] if s["split"] == "train"]
    )
    if not all(splits.values()) or not syn:
        raise ValueError(
            "真实版本需有独立train/val/test，合成版本需有train；请补充独立来源组后重新发布"
        )
    groups = [{s["group_id"] for s in splits[k]} for k in ("train", "val", "test")]
    if any(groups[i] & groups[j] for i, j in ((0, 1), (0, 2), (1, 2))):
        raise ValueError("真实事件来源组跨集合泄漏")
    held_hashes = {s["sha256"] for s in splits["val"] + splits["test"]}
    held_groups = groups[1] | groups[2]
    if any(
        s["sha256"] in held_hashes or s["group_id"] in held_groups for s in splits["train"] + syn
    ):
        raise ValueError("训练样本与真实留出集存在重复或来源组泄漏")
    if not any(s["boxes"] for s in splits["test"]):
        raise ValueError("真实测试集需包含有火样本")
    return splits, syn, held_hashes


def select_synthetic_inputs(rows, mode):
    if mode == "all":
        return rows
    raw = [row for row in rows if row["source"] != "diffusion"]
    if not raw:
        raise ValueError("所选版本没有已审核的基础渲染训练图")
    if mode == "raw":
        return raw
    if mode not in ("background", "flame"):
        raise ValueError("未知合成训练样本类型")
    parents = {row["sample_id"] for row in raw}
    matching = [
        row
        for row in rows
        if row["source"] == "diffusion"
        and row.get("enhancement", {}).get("mode") == mode
        and row.get("parent_id") in parents
    ]
    if not matching:
        raise ValueError("所选版本没有与已审核基础图配对的指定增强训练图")
    return raw + matching


def select_real_budget(rows, fraction):
    if fraction == 1:
        return rows
    groups = defaultdict(list)
    for row in rows:
        groups[row["group_id"]].append(row)
    strata = defaultdict(list)
    for group, members in groups.items():
        strata[any(row["boxes"] for row in members)].append(group)
    rng = random.Random(20261120)
    selected = set()
    for ids in strata.values():
        ids.sort()
        rng.shuffle(ids)
        selected.update(ids[: math.ceil(len(ids) * fraction)])
    return [row for row in rows if row["group_id"] in selected]


def grouped_exposures(rows, paths, count, seed, policy=None):
    groups = defaultdict(list)
    for row, path in zip(rows, paths, strict=True):
        groups[row["group_id"]].append(path)
    rng = random.Random(seed)
    ids = sorted(groups)
    rng.shuffle(ids)
    if policy == PAIR_SAMPLING:
        for id in ids:
            rng.shuffle(groups[id])
        # Visit each group before taking its next row and exhaust all unique rows before reuse.
        groups_left = deque(groups[id] for id in ids)
        cycle = []
        while groups_left:
            group = groups_left.popleft()
            cycle.append(group.pop())
            if group:
                groups_left.append(group)
        return (cycle * math.ceil(count / len(cycle)))[:count]
    return [rng.choice(groups[ids[i % len(ids)]]) for i in range(count)]


def synthetic_exposure_plan(rows, full_real_count, fraction, seed, policy=None):
    groups = defaultdict(list)
    for index, row in enumerate(rows):
        groups[row["group_id"]].append(index)
    group_ids = sorted(groups)
    if fraction is None:
        indices = list(range(len(rows)))
    else:
        count = max(1, round(max(full_real_count, 10) * fraction))
        if count < len(groups):
            raise ValueError(
                f"每轮有 {count} 次合成曝光，无法覆盖 {len(groups)} 个工况，请提高合成曝光比例或缩小合成批次"
            )
        if policy == PAIR_SAMPLING:
            indices = grouped_exposures(rows, range(len(rows)), count, seed + 1, policy)
        else:
            rng = random.Random(seed + 1)
            rng.shuffle(group_ids)
            for group in group_ids:
                rng.shuffle(groups[group])
            indices = []
            for i in range(count):
                round_index, group_index = divmod(i, len(group_ids))
                candidates = groups[group_ids[group_index]]
                indices.append(candidates[round_index % len(candidates)])
    exposures = defaultdict(list)
    for index in indices:
        exposures[rows[index]["group_id"]].append(index)
    return indices, [
        {
            "group_id": group,
            "available": len(groups[group]),
            "unique": len(set(exposures[group])),
            "exposures": len(exposures[group]),
        }
        for group in sorted(groups)
    ]


def prepare_detector_pair(real_root, synthetic_root, output, weights, parameters):
    """Inputs are immutable DVC versions. Paths are interpreted inside the engine."""
    all_reviewed = parameters.get("synthetic_pool") == "all_reviewed"
    splits, syn, held_hashes = detector_inputs(real_root, synthetic_root, all_reviewed=all_reviewed)
    selection = parameters.get("synthetic_selection", "all")
    syn = select_synthetic_inputs(syn, selection)
    full_real_count = len(splits["train"])
    splits["train"] = select_real_budget(splits["train"], parameters.get("real_fraction", 1))
    target = new_directory(output)
    lists = {k: [] for k in ("train", "val", "test")}
    syn_files = []

    def copy(rows, root, prefix, split):
        paths = []
        for i, s in enumerate(rows):
            name = f"{prefix}_{split}_{i:06d}"
            dest = target / "images" / split / (name + ".png")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(resolve_artifact(root, s["image"]), dest)
            label = target / "labels" / split / (name + ".txt")
            label.parent.mkdir(parents=True, exist_ok=True)
            label.write_text(yolo_lines(s["boxes"], s["width"], s["height"]), encoding="utf-8")
            paths.append(dest.as_posix())
        return paths

    for k, rows in splits.items():
        lists[k] = copy(rows, real_root, "real", k)
    syn_files = copy(syn, synthetic_root, "synthetic", "train")
    baseline, augmented = lists["train"], lists["train"] + syn_files
    mixture = parameters.get("synthetic_fraction")
    policy = parameters.get("sampling_policy")
    exposure = None
    if all_reviewed:
        indices, synthetic_groups = synthetic_exposure_plan(
            syn, full_real_count, mixture, parameters["seed"], policy
        )
    if mixture is not None:
        total = max(full_real_count, 10)
        synthetic_count = max(1, round(total * mixture))
        real_sequence = grouped_exposures(
            splits["train"], baseline, total, parameters["seed"], policy
        )
        synthetic_sequence = (
            [syn_files[i] for i in indices]
            if all_reviewed
            else grouped_exposures(syn, syn_files, synthetic_count, parameters["seed"] + 1)
        )
        baseline = real_sequence
        augmented = real_sequence[: total - synthetic_count] + synthetic_sequence
        exposure = {
            "baseline": {"real": total, "synthetic": 0},
            "augmented": {"real": total - synthetic_count, "synthetic": synthetic_count},
        }
    elif parameters.get("budget_strategy") == "retain_real_equal_updates":
        # Preserve every selected real frame in both arms. The control repeats real
        # frames for the same number of slots as the augmented arm adds synthetic ones.
        extra = grouped_exposures(
            splits["train"], baseline, len(syn_files), parameters["seed"], policy
        )
        baseline = baseline + extra
        exposure = {
            "baseline": {"real": len(baseline), "synthetic": 0},
            "augmented": {"real": len(lists["train"]), "synthetic": len(syn_files)},
        }
    import yaml

    for name, train in (("baseline", baseline), ("augmented", augmented)):
        for split in lists:
            (target / f"{name}_{split}.txt").write_text(
                "\n".join(train if split == "train" else lists[split]) + "\n", encoding="utf-8"
            )
        (target / f"{name}.yaml").write_text(
            yaml.safe_dump(
                {
                    "path": target.as_posix(),
                    "train": f"{name}_train.txt",
                    "val": f"{name}_val.txt",
                    "test": f"{name}_test.txt",
                    "names": {0: "fire"},
                }
            ),
            encoding="utf-8",
        )
    spec = {
        **parameters,
        "weights": str(weights),
        "baseline_yaml": str(target / "baseline.yaml"),
        "augmented_yaml": str(target / "augmented.yaml"),
    }
    write_json(target / "spec.json", spec)
    counts = {**{k: len(v) for k, v in splits.items()}, "synthetic_train": len(syn)}
    lineage = {
        "real_version_sha256": sha256(real_root / "version.json"),
        "synthetic_version_sha256": sha256(synthetic_root / "version.json"),
        "counts": counts,
        "synthetic_image_sources": dict(Counter(row["source"] for row in syn)),
        "group_checked": True,
        "test_image_hashes": sorted(held_hashes),
    }
    if "synthetic_selection" in parameters:
        lineage["synthetic_selection"] = selection
    if all_reviewed:
        lineage.update(synthetic_pool="all_reviewed", synthetic_groups=synthetic_groups)
    if policy == PAIR_SAMPLING:
        lineage["coverage"] = {
            "real_train": dataset_coverage(splits["train"]),
            "synthetic_train": dataset_coverage([syn[i] for i in indices] if all_reviewed else syn),
            "scoring": dataset_coverage(splits[parameters.get("evaluation_split", "test")]),
        }
    if exposure:
        lineage.update(
            epochs=parameters["epochs"],
            exposures_per_epoch=exposure,
            real_training_groups=sorted({row["group_id"] for row in splits["train"]}),
        )
    write_json(target / "lineage.json", lineage)
    return spec, lineage


def validate_pair_report(report):
    groups = report["groups"]
    for name in ("baseline", "augmented"):
        for key in ("mAP50", "mAP50_95", "precision", "recall"):
            x = groups[name][key]
            if not isinstance(x, (int, float)) or not math.isfinite(x) or not 0 <= x <= 1:
                raise ValueError("检测指标不合法")
    if (
        not report.get("comparable_training_iterations")
        or groups["baseline"]["train_iterations"] != groups["augmented"]["train_iterations"]
    ):
        raise ValueError("训练预算不一致，不能标为可比较实验")
    return {
        k: 100 * (groups["augmented"][k] - groups["baseline"][k])
        for k in ("mAP50", "mAP50_95", "precision", "recall")
    }
