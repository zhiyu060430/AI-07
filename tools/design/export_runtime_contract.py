"""Export the runtime API and database contract from the current source tree.

The generated files are the implementation baseline:

- ``docs/design/openapi.current.json``: FastAPI OpenAPI document.
- ``docs/design/schema.current.sql``: PostgreSQL DDL compiled from ORM metadata.
- ``docs/design/er-current.json``: current entities, columns and logical relations.
- ``docs/design/api-current.md``: readable route inventory grouped by domain.

Run from the repository root:

    python tools/design/export_runtime_contract.py
"""

from __future__ import annotations

import fnmatch
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.schema import CreateIndex, CreateTable  # noqa: E402

from platform_api.app import app  # noqa: E402
from platform_api.db import Base  # noqa: E402

OUT = ROOT / "docs" / "design"

# Readable grouping for the runtime inventory. First matching rule wins.
GROUPS = [
    (
        "认证、初始化与项目权限",
        "会话、首个管理员初始化、自助注册、项目与成员。",
        (
            "/api/auth",
            "/api/setup",
            "/api/login",
            "/api/register",
            "/api/logout",
            "/api/projects",
            "/api/projects/*/users",
        ),
    ),
    (
        "场景、模板与场景资产",
        "场景修订保存、三维编辑器目录与预览、模板实例化、网格建议、调参建议与 GLB 资产。",
        (
            "/api/projects/*/scenes",
            "/api/projects/*/scenes/*",
            "/api/projects/*/scene-editor",
            "/api/projects/*/scene-editor/*",
            "/api/projects/*/scene-assets",
            "/api/projects/*/scene-assets/*",
        ),
    ),
    (
        "仿真、视频与外部引擎",
        "FDS 输入预览与提交、物理场帧、固定机位视频、FirePhantom 状态与跳转。",
        (
            "/api/simulation-engines",
            "/api/integrations/firephantom*",
            "/api/projects/*/simulations*",
            "/api/projects/*/simulation-videos*",
            "/api/simulations/*",
            "/api/simulation-videos/*",
        ),
    ),
    (
        "任务中心与 Worker",
        "任务提交、列表、修订轮询、取消/重试，以及 Worker 领取与回报协议。",
        (
            "/api/projects/*/jobs*",
            "/api/jobs/*",
            "/api/internal/*",
        ),
    ),
    (
        "受控合成、扩散增强与批量校准",
        "合成能力与预览、引导式预览、增强、帧测试、自动调参试渲染与复核后批量合成。",
        ("/api/projects/*/synthesis*",),
    ),
    (
        "审核、质检与真实参照",
        "样本审核、结构质检、真实场景归类、Label Studio 同步、审核计时、真实参照冻结与场景绑定。",
        (
            "/api/runs/*",
            "/api/projects/*/references*",
            "/api/projects/*/scenes/*/reference",
            "/api/projects/*/timing",
            "/api/label-studio/*",
        ),
    ),
    (
        "真实数据导入",
        "COCO/YOLO 压缩包导入，支持 init/chunk/complete/abort 的可恢复分块上传。",
        ("/api/projects/*/import-coco*",),
    ),
    (
        "版本、发布与导出",
        "研究快照创建、发布状态查询、下载与删除。",
        ("/api/projects/*/versions*", "/api/versions/*"),
    ),
    (
        "评价、检测与实验",
        "FID/颜色分布、检测 A/B 对照、评价能力、检测模型列表、批量推理与历史实验。",
        (
            "/api/projects/*/evaluations*",
            "/api/projects/*/detection*",
            "/api/projects/*/experiments*",
            "/api/projects/*/workflow",
        ),
    ),
    (
        "工作台聚合与样本检索",
        "工作台首页统计、运行曲线与项目样本列表。",
        ("/api/projects/*/overview", "/api/projects/*/samples"),
    ),
    (
        "设置、审计、工程与文档",
        "运行设置、Label Studio 凭据、操作审计、工程状态、文档目录、健康与指标。",
        (
            "/api/settings*",
            "/api/projects/*/events",
            "/api/projects/*/engineering",
            "/api/documents",
            "/api/health",
            "/metrics",
        ),
    ),
]

RELATIONS = [
    ("web_user", "web_session", "1:N", "user_id"),
    ("web_project", "web_member", "1:N", "project_id"),
    ("web_user", "web_member", "1:N", "user_id"),
    ("web_project", "web_scene", "1:N", "project_id"),
    ("web_project", "web_job", "1:N", "project_id"),
    ("web_project", "web_run", "1:N", "project_id"),
    ("web_project", "web_version", "1:N", "project_id"),
    ("web_project", "web_experiment", "1:N", "project_id"),
    ("web_project", "web_event", "1:N", "project_id"),
    ("web_run", "web_label_link", "1:0..1", "run_id"),
    ("web_project", "web_real_reference", "1:N", "project_id"),
    ("web_run", "web_real_reference", "1:N", "run_id"),
    ("web_scene", "web_reference_binding", "1:0..1", "scene_id"),
    ("web_real_reference", "web_reference_binding", "1:N", "reference_id"),
]


def group_for(path: str) -> int:
    matches = [
        (len(pattern), index)
        for index, (_, _, patterns) in enumerate(GROUPS)
        for pattern in patterns
        if fnmatch.fnmatchcase(path, pattern)
    ]
    if matches:
        return max(matches)[1]
    return len(GROUPS) - 1


def database_contract() -> str:
    dialect = postgresql.dialect()
    lines = [
        "-- AI-07 runtime database contract.",
        "-- Generated from platform_api/db.py by tools/design/export_runtime_contract.py.",
        f"-- Generated at {datetime.now(timezone.utc).isoformat(timespec='seconds')}.",
        "-- The runtime schema is a logical metadata model; foreign keys are checked",
        "-- by the application, not by database constraints.",
        "",
    ]
    for table in Base.metadata.sorted_tables:
        lines.append(str(CreateTable(table).compile(dialect=dialect)).strip() + ";")
        for index in sorted(table.indexes, key=lambda item: item.name):
            lines.append(str(CreateIndex(index).compile(dialect=dialect)).strip() + ";")
        lines.append("")
    return "\n".join(lines)


def entity_contract() -> dict:
    entities = []
    for table in Base.metadata.sorted_tables:
        entities.append(
            {
                "table": table.name,
                "columns": [
                    {
                        "name": column.name,
                        "type": str(column.type),
                        "nullable": bool(column.nullable),
                        "primary_key": bool(column.primary_key),
                    }
                    for column in table.columns
                ],
            }
        )
    return {
        "schema_version": "ai07.runtime-er.v1",
        "source": "platform_api/db.py",
        "entities": entities,
        "relations": [
            {"from": a, "to": b, "cardinality": card, "logical_key": key}
            for a, b, card, key in RELATIONS
        ],
        "notes": [
            "The runtime database stores JSON snapshots for samples, reviews, quality and versions.",
            "Foreign keys are logical: application code enforces project scope and reference integrity.",
            "The target 24-table ER design remains in er-global-relations.json and schema.design.sql.",
        ],
    }


def api_inventory(spec: dict) -> str:
    paths = spec["paths"]
    buckets: list[list[tuple[str, str]]] = [[] for _ in GROUPS]
    for path in sorted(paths):
        index = group_for(path)
        for method in sorted(paths[path]):
            buckets[index].append((method.upper(), path))
    operations = sum(len(items) for items in buckets)
    lines = [
        "# AI-07 运行时 API 清单",
        "",
        "> 本文件由 `tools/design/export_runtime_contract.py` 从 FastAPI 应用自动生成，"
        "不要手工编辑。机器可读契约见 `openapi.current.json`，运行态以 `/docs` 与 "
        "`/openapi.json` 为准。",
        "",
        f"- 路径数：{len(paths)}",
        f"- 操作数：{operations}",
        "- 认证：浏览器使用 `ai07_session` HttpOnly Cookie；Worker 使用 `x-worker-key`。",
        "- 异步：提交类接口返回 Job 视图，客户端轮询任务或 `/jobs/revision`。",
        "- 幂等：任务提交带项目内唯一 `idempotency_key`。",
        '- 错误体：`{"detail": "可读中文原因"}`；状态码语义见 SDD 5.1。',
        "",
        "## 分组清单",
        "",
    ]
    for (title, description, _), items in zip(GROUPS, buckets):
        lines += [f"### {title}", "", description, ""]
        if not items:
            lines += ["（当前无运行接口）", ""]
            continue
        lines += ["| 方法 | 路径 |", "|---|---|"]
        lines += [f"| {method} | `{path}` |" for method, path in items]
        lines.append("")
    lines += [
        "## 关键请求字段",
        "",
        "以下字段由路由实现读取；未声明的字段会被忽略或拒绝，具体以源码校验为准。",
        "",
        "| 接口 | 关键字段 |",
        "|---|---|",
        "| `POST /api/projects/{project}/references` | `run_id`、`name`、`purpose=calibration|holdout`、"
        "`sample_ids[]`、`conditions{scenario,fuel,lighting,weather,wind_direction,"
        "wind_m_s,temperature_c,humidity_pct}`、`note` |",
        "| `POST /api/projects/{project}/scenes/{id}/reference` | `expected_revision`、"
        "`reference_id`（传 `null` 解除绑定） |",
        "| `POST /api/projects/{project}/synthesis/batch-calibration` | `idempotency_key`、"
        "`source_id`、`reference_id` 或 `run_id` 二选一、`production_count=3..12` |",
        "| `POST /api/projects/{project}/synthesis/batch-calibration/{id}/confirm` | "
        "`candidate`（试渲染方案键） |",
        "| `POST /api/projects/{project}/detection/jobs` | `run_id`、`model_job_id`、"
        "`model_group=baseline|augmented`、`threshold=0.01..0.99` |",
        "| `POST /api/projects/{project}/evaluations/distribution` | `real_run` 或 "
        "`reference_id`、`synthetic_run` 或 `synthetic_version`、`synthetic_mode`、"
        "`metric=fid|color-js`、`dims=64|192|768|2048`、`intent` |",
        "| `POST /api/projects/{project}/evaluations/detector-comparisons` | "
        "`real_version`、`synthetic_version`、`preview`、`real_fraction`、"
        "`synthetic_fraction`、`evaluation_split`、`synthetic_selection`、`epochs`、"
        "`batch`、`imgsz`、`seed`、`weights` |",
        "| `PUT /api/projects/{project}/import-coco/chunks/{upload_id}/{chunk_index}` | "
        "分块二进制正文；`complete` 触发合并与导入，`DELETE` 中止并清理 |",
        "",
        "## 生成与复核",
        "",
        "```bash",
        "python tools/design/export_runtime_contract.py",
        "```",
        "",
        "生成后运行 `python tools/design/verify_design.py` 校验目标设计图集；运行态接口"
        "变化由 `tests/test_platform.py` 和 FastAPI `/docs` 回归。",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    spec = app.openapi()
    (OUT / "openapi.current.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (OUT / "schema.current.sql").write_text(database_contract(), encoding="utf-8")
    (OUT / "er-current.json").write_text(
        json.dumps(entity_contract(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (OUT / "api-current.md").write_text(api_inventory(spec), encoding="utf-8")
    print(
        json.dumps(
            {
                "paths": len(spec["paths"]),
                "operations": sum(len(v) for v in spec["paths"].values()),
                "tables": len(Base.metadata.tables),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
