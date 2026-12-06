"""Summarize the coverage observed in base FDS renders before expanding a batch."""

from collections import Counter, defaultdict

from .annotations import candidate_touches_edge, largest_box_fraction
from .synthesis_contracts import AERIAL_COVERAGE, AERIAL_VIEWS, physical_case_signature


SCENE_LABELS = {
    "aerial": "无人机远景小火",
    "indoor": "室内近中景与遮挡",
    "multiple": "室外多火点",
    "outdoor": "室外常规明火",
}
AREA_BANDS = ("<1%", "1–<10%", "10–<30%", "≥30%")
AERIAL_BAND_NAMES = {"tiny": "极小火", "small": "小火"}
GROUND_LABELS = {"grass_and_soil": "草地与裸土", "weathered_pavement": "旧铺装地面"}


def candidate_width_at_640(sample):
    if not sample["boxes"]:
        return None
    x1, _, x2, _ = max(sample["boxes"], key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    return (x2 - x1) * 640 / max(sample["width"], sample["height"])


def fire_source_count(editor):
    return 1 + sum(bool(item.get("ignition")) for item in editor.get("placements") or [])


def scene_kind(scene_type, viewpoint, target, multiple):
    if scene_type == "indoor":
        return "indoor"
    if scene_type != "outdoor":
        return None
    if target == "separate_fires":
        return "multiple"
    if target in ("aerial_small", "aerial_coverage"):
        return "aerial"
    if multiple:
        return "multiple"
    if viewpoint in AERIAL_VIEWS:
        return "aerial"
    return "outdoor"


def scene_coverage(plan, samples, quality):
    sources = {source["id"]: source for source in plan["sources"]}
    if not sources:
        return []
    item_sources = {item["sample_id"]: item["source_id"] for item in plan["items"]}
    default_source = next(iter(sources)) if len(sources) == 1 else None
    guide = plan.get("guided_preview") or plan.get("guided_from") or {}
    groups = defaultdict(list)
    from .volume import FDS_RENDER_ROUTES

    for sample in samples:
        if sample.get("parent_id") is not None or sample.get("source") not in FDS_RENDER_ROUTES:
            continue
        source_id = (
            sample.get("source_simulation_id")
            or item_sources.get(sample["sample_id"])
            or default_source
        )
        source = sources.get(source_id)
        if source is None:
            continue
        config = source["config"]
        editor = config.get("editor_scene") or {}
        viewpoint = sample["scene_editor"]["viewpoint"]
        kind = scene_kind(
            config.get("scene_type"), viewpoint, guide.get("target"), fire_source_count(editor) > 1
        )
        if kind:
            groups[kind].append((sample, source, editor))
    return [summarize(kind, groups[kind], quality) for kind in SCENE_LABELS if groups[kind]]


def summarize(kind, rows, quality):
    issues = []

    def note(stage, text):
        issues.append({"stage": stage, "text": text})

    sources = {source["id"]: source for _, source, _ in rows}
    conditions = len({physical_case_signature(source) for source in sources.values()})
    settings = Counter()
    sizes = dict.fromkeys(AREA_BANDS, 0)
    aerial_bands = {
        f"{AERIAL_BAND_NAMES[key]} {low}–<{high} px": (low, high)
        for key, (_, low, high) in AERIAL_COVERAGE.items()
    }
    aerial_sizes = dict.fromkeys(aerial_bands, 0)
    views, backgrounds, fire_sources = set(), set(), set()
    for sample, _, editor in rows:
        count = fire_source_count(editor)
        fire_sources.add(count)
        result = quality.get(sample["sample_id"]) or {}
        if result.get("structural_pass") is False:
            settings["structural_fail"] += 1
            settings["blank"] += "blank_render" in result.get("errors", [])
            continue
        boxes, width, height = sample["boxes"], sample["width"], sample["height"]
        if not boxes:
            settings["no_boxes"] += 1
            continue
        if candidate_touches_edge(boxes, width, height):
            settings["edge"] += 1
            continue
        settings["usable"] += 1
        settings["multiple_boxes"] += len(boxes) >= 2
        settings["fewer_than_sources"] += len(boxes) < count
        views.add(sample["scene_editor"]["viewpoint"])
        ground = (sample.get("render_profile") or {}).get("ground_surface")
        backgrounds.add(GROUND_LABELS.get(ground, "场景原地面"))
        fraction = largest_box_fraction(boxes, width, height)
        band = sum(fraction >= threshold for threshold in (0.01, 0.10, 0.30))
        sizes[AREA_BANDS[band]] += 1
        if kind == "aerial":
            pixels = candidate_width_at_640(sample)
            for label, (low, high) in aerial_bands.items():
                aerial_sizes[label] += low <= pixels < high

    if conditions == 1:
        note("仿真", "只有一个 FDS 工况。扩批前可补不同火源规模、场景布置或环境条件的工况。")
    if kind == "indoor" and not any(e.get("structures") or e.get("placements") for _, _, e in rows):
        note("仿真", "当前工况未配置额外实体。需要遮挡样本时，先布置遮挡物并重新求解。")
    if kind == "multiple" and max(fire_sources) < 2:
        note("仿真", "当前工况只有一个设定火源。需要多火点样本时，先布置多个独立火源并重新求解。")
    if settings["structural_fail"]:
        note("合成", "检查结构异常样图的渲染输出，再重新生成样图。")
    if settings["no_boxes"] or settings["edge"]:
        note("合成", "复核无框或触边样图。火焰出画先调整机位或焦距，火焰可见但无框时检查候选掩膜。")
    if kind == "aerial":
        missing = AERIAL_VIEWS.keys() - views
        if missing:
            note("合成", "缺少带有效候选框的" + "、".join(sorted(missing)) + "样图。")
        if 0 in aerial_sizes.values():
            note("合成", "调整机位距离或焦距，补齐缺少的无人机小火尺度。")
    elif len(views) < 2:
        note("合成", "补一个明显不同的机位，以核对取景和火焰可见范围。")
    if kind == "indoor":
        note("合成", "并排复核无遮挡与部分遮挡的样图，候选框应贴合实际可见火焰。")
    if kind == "multiple" and settings["fewer_than_sources"]:
        count = settings["fewer_than_sources"]
        note(
            "合成",
            f"{count} 张样图的候选框少于设定火源。先对照不同机位和时刻，再核对掩膜是否把相邻火点合框。",
        )
    if kind == "outdoor" and len(backgrounds) == 1:
        note(
            "合成",
            "当前样图只记录了一种地面设置。按场景需要补合适的背景，检查地面边缘和道具是否入镜。",
        )
    if (
        kind in ("indoor", "outdoor")
        and settings["usable"]
        and (not (sizes["1–<10%"] or sizes["10–<30%"]) or sizes["≥30%"] * 2 > settings["usable"])
    ):
        note("合成", "有效样图的火焰尺寸偏向单端。用另一档机位距离补充画面占比，再复核候选框。")
    return {
        "scene": SCENE_LABELS[kind],
        "samples": len(rows),
        "usable": settings["usable"],
        "conditions": conditions,
        "views": sorted(views),
        "area_bands": sizes,
        "width_bands": aerial_sizes if kind == "aerial" else {},
        "ground_surfaces": sorted(backgrounds) if kind == "outdoor" else [],
        "fire_sources": sorted(fire_sources) if kind == "multiple" else [],
        "multiple_boxes": settings["multiple_boxes"],
        "no_boxes": settings["no_boxes"],
        "edge": settings["edge"],
        "structural_fail": settings["structural_fail"],
        "blank": settings["blank"],
        "issues": issues,
    }
