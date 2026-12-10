# AI-07 运行时 API 清单

> 本文件由 `tools/design/export_runtime_contract.py` 从 FastAPI 应用自动生成，不要手工编辑。机器可读契约见 `openapi.current.json`，运行态以 `/docs` 与 `/openapi.json` 为准。

- 路径数：93
- 操作数：103
- 认证：浏览器使用 `ai07_session` HttpOnly Cookie；Worker 使用 `x-worker-key`。
- 异步：提交类接口返回 Job 视图，客户端轮询任务或 `/jobs/revision`。
- 幂等：任务提交带项目内唯一 `idempotency_key`。
- 错误体：`{"detail": "可读中文原因"}`；状态码语义见 SDD 5.1。

## 分组清单

### 认证、初始化与项目权限

会话、首个管理员初始化、自助注册、项目与成员。

| 方法 | 路径 |
|---|---|
| GET | `/api/auth` |
| POST | `/api/login` |
| POST | `/api/logout` |
| GET | `/api/projects` |
| POST | `/api/projects` |
| GET | `/api/projects/{project}/users` |
| POST | `/api/projects/{project}/users` |
| POST | `/api/register` |
| POST | `/api/setup` |

### 场景、模板与场景资产

场景修订保存、三维编辑器目录与预览、模板实例化、网格建议、调参建议与 GLB 资产。

| 方法 | 路径 |
|---|---|
| POST | `/api/projects/{project}/scene-assets` |
| GET | `/api/projects/{project}/scene-assets/{kind}/{filename}` |
| GET | `/api/projects/{project}/scene-editor/catalog` |
| GET | `/api/projects/{project}/scene-editor/compat/jobs` |
| GET | `/api/projects/{project}/scene-editor/compat/jobs/{id}` |
| GET | `/api/projects/{project}/scene-editor/compat/jobs/{id}/stages` |
| GET | `/api/projects/{project}/scene-editor/compat/jobs/{id}/trajectory` |
| POST | `/api/projects/{project}/scene-editor/compat/jobs/{id}/{action}` |
| POST | `/api/projects/{project}/scene-editor/compat/review-queue` |
| GET | `/api/projects/{project}/scene-editor/compat/samples/{alias}` |
| GET | `/api/projects/{project}/scene-editor/compat/samples/{alias}/files/{name}` |
| POST | `/api/projects/{project}/scene-editor/generate` |
| POST | `/api/projects/{project}/scene-editor/grid-recommendation` |
| POST | `/api/projects/{project}/scene-editor/perturb-fds` |
| POST | `/api/projects/{project}/scene-editor/preview` |
| POST | `/api/projects/{project}/scene-editor/templates/{template_id}` |
| POST | `/api/projects/{project}/scene-editor/tuning-suggestions` |
| GET | `/api/projects/{project}/scenes` |
| POST | `/api/projects/{project}/scenes` |
| DELETE | `/api/projects/{project}/scenes/{id}` |
| PUT | `/api/projects/{project}/scenes/{id}` |

### 仿真、视频与外部引擎

FDS 输入预览与提交、物理场帧、固定机位视频、FirePhantom 状态与跳转。

| 方法 | 路径 |
|---|---|
| GET | `/api/integrations/firephantom` |
| GET | `/api/integrations/firephantom/open` |
| POST | `/api/projects/{project}/simulation-videos` |
| GET | `/api/projects/{project}/simulations` |
| POST | `/api/projects/{project}/simulations` |
| POST | `/api/projects/{project}/simulations/preview-input` |
| GET | `/api/simulation-engines` |
| GET | `/api/simulation-videos/{id}` |
| GET | `/api/simulation-videos/{id}/files/{index}` |
| GET | `/api/simulation-videos/{id}/frames/{video_index}/{frame_index}` |
| GET | `/api/simulations/{id}` |
| GET | `/api/simulations/{id}/fields/{field}/frames/{frame}` |
| GET | `/api/simulations/{id}/input` |

### 任务中心与 Worker

任务提交、列表、修订轮询、取消/重试，以及 Worker 领取与回报协议。

| 方法 | 路径 |
|---|---|
| POST | `/api/internal/claim` |
| POST | `/api/internal/jobs/{id}` |
| POST | `/api/jobs/{id}/{action}` |
| GET | `/api/projects/{project}/jobs` |
| POST | `/api/projects/{project}/jobs` |
| GET | `/api/projects/{project}/jobs/revision` |

### 受控合成、扩散增强与批量校准

合成能力与预览、引导式预览、增强、帧测试、自动调参试渲染与复核后批量合成。

| 方法 | 路径 |
|---|---|
| POST | `/api/projects/{project}/synthesis` |
| POST | `/api/projects/{project}/synthesis/batch-calibration` |
| POST | `/api/projects/{project}/synthesis/batch-calibration/{id}/confirm` |
| GET | `/api/projects/{project}/synthesis/capabilities` |
| POST | `/api/projects/{project}/synthesis/framing-trial` |
| POST | `/api/projects/{project}/synthesis/guide/confirm` |
| POST | `/api/projects/{project}/synthesis/guide/preview` |
| POST | `/api/projects/{project}/synthesis/jobs/{id}/enhance` |
| GET | `/api/projects/{project}/synthesis/jobs/{id}/files/{relative}` |
| GET | `/api/projects/{project}/synthesis/jobs/{id}/result` |
| POST | `/api/projects/{project}/synthesis/preview` |

### 审核、质检与真实参照

样本审核、结构质检、真实场景归类、Label Studio 同步、审核计时、真实参照冻结与场景绑定。

| 方法 | 路径 |
|---|---|
| GET | `/api/label-studio/launch` |
| GET | `/api/projects/{project}/references` |
| POST | `/api/projects/{project}/references` |
| GET | `/api/projects/{project}/references/{id}` |
| GET | `/api/projects/{project}/references/{id}/images/{sample_id}` |
| GET | `/api/projects/{project}/scenes/{id}/reference` |
| POST | `/api/projects/{project}/scenes/{id}/reference` |
| GET | `/api/projects/{project}/timing` |
| DELETE | `/api/runs/{id}` |
| GET | `/api/runs/{id}/label-studio` |
| POST | `/api/runs/{id}/label-studio/{action}` |
| POST | `/api/runs/{id}/quality` |
| POST | `/api/runs/{id}/real-scene` |
| POST | `/api/runs/{id}/review` |
| GET | `/api/runs/{id}/samples/{sample_id}/{kind}` |

### 真实数据导入

COCO/YOLO 压缩包导入，支持 init/chunk/complete/abort 的可恢复分块上传。

| 方法 | 路径 |
|---|---|
| POST | `/api/projects/{project}/import-coco` |
| DELETE | `/api/projects/{project}/import-coco/chunks/{upload_id}` |
| PUT | `/api/projects/{project}/import-coco/chunks/{upload_id}/{chunk_index}` |
| POST | `/api/projects/{project}/import-coco/complete/{upload_id}` |
| POST | `/api/projects/{project}/import-coco/init` |

### 版本、发布与导出

研究快照创建、发布状态查询、下载与删除。

| 方法 | 路径 |
|---|---|
| GET | `/api/projects/{project}/versions` |
| POST | `/api/projects/{project}/versions` |
| DELETE | `/api/versions/{id}` |
| GET | `/api/versions/{id}/download` |

### 评价、检测与实验

FID/颜色分布、检测 A/B 对照、评价能力、检测模型列表、批量推理与历史实验。

| 方法 | 路径 |
|---|---|
| POST | `/api/projects/{project}/detection/jobs` |
| GET | `/api/projects/{project}/detection/jobs/{id}` |
| GET | `/api/projects/{project}/detection/models` |
| GET | `/api/projects/{project}/evaluations/capabilities` |
| POST | `/api/projects/{project}/evaluations/detector-comparisons` |
| POST | `/api/projects/{project}/evaluations/distribution` |
| GET | `/api/projects/{project}/experiments` |
| POST | `/api/projects/{project}/experiments` |
| GET | `/api/projects/{project}/workflow` |

### 工作台聚合与样本检索

工作台首页统计、运行曲线与项目样本列表。

| 方法 | 路径 |
|---|---|
| GET | `/api/projects/{project}/overview` |
| GET | `/api/projects/{project}/samples` |

### 设置、审计、工程与文档

运行设置、Label Studio 凭据、操作审计、工程状态、文档目录、健康与指标。

| 方法 | 路径 |
|---|---|
| GET | `/api/documents` |
| GET | `/api/health` |
| GET | `/api/projects/{project}/engineering` |
| GET | `/api/projects/{project}/events` |
| GET | `/api/settings` |
| POST | `/api/settings/label-studio` |
| GET | `/api/settings/label-studio/credentials` |
| GET | `/metrics` |

## 关键请求字段

以下字段由路由实现读取；未声明的字段会被忽略或拒绝，具体以源码校验为准。

| 接口 | 关键字段 |
|---|---|
| `POST /api/projects/{project}/references` | `run_id`、`name`、`purpose=calibration|holdout`、`sample_ids[]`、`conditions{scenario,fuel,lighting,weather,wind_direction,wind_m_s,temperature_c,humidity_pct}`、`note` |
| `POST /api/projects/{project}/scenes/{id}/reference` | `expected_revision`、`reference_id`（传 `null` 解除绑定） |
| `POST /api/projects/{project}/synthesis/batch-calibration` | `idempotency_key`、`source_id`、`reference_id` 或 `run_id` 二选一、`production_count=3..12` |
| `POST /api/projects/{project}/synthesis/batch-calibration/{id}/confirm` | `candidate`（试渲染方案键） |
| `POST /api/projects/{project}/detection/jobs` | `run_id`、`model_job_id`、`model_group=baseline|augmented`、`threshold=0.01..0.99` |
| `POST /api/projects/{project}/evaluations/distribution` | `real_run` 或 `reference_id`、`synthetic_run` 或 `synthetic_version`、`synthetic_mode`、`metric=fid|color-js`、`dims=64|192|768|2048`、`intent` |
| `POST /api/projects/{project}/evaluations/detector-comparisons` | `real_version`、`synthetic_version`、`preview`、`real_fraction`、`synthetic_fraction`、`evaluation_split`、`synthetic_selection`、`epochs`、`batch`、`imgsz`、`seed`、`weights` |
| `PUT /api/projects/{project}/import-coco/chunks/{upload_id}/{chunk_index}` | 分块二进制正文；`complete` 触发合并与导入，`DELETE` 中止并清理 |

## 生成与复核

```bash
python tools/design/export_runtime_contract.py
```

生成后运行 `python tools/design/verify_design.py` 校验目标设计图集；运行态接口变化由 `tests/test_platform.py` 和 FastAPI `/docs` 回归。
