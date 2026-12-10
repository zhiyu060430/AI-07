# SE2026-AI-07 面向应急消防领域的火焰数据集仿真构建系统

用 **FDS 物理仿真 + Blender 渲染 + Stable Diffusion 增强**，构建可标注、可质检、可版本化、可导出的火焰数据集，缓解真实火焰数据稀缺、标注成本高的问题。

**[打开工作台](http://localhost:3302)** · [仿真与合成](http://localhost:3302/#simulation) · [API 文档](http://localhost:3302/docs) · [Label Studio](http://localhost:8084) · [历史交付资料](docs/legacy-ai07/README.md)

## 核心要点

| 维度 | 内容 |
|---|---|
| AI 点 | 物理仿真（CFD + 燃烧模型）+ 生成式 AI（Diffusion/GAN）数据增强；本项目落地为 FDS + SD1.5 |
| SE 点 | 数据标注平台、数据集管理、质量评估、版本控制 |
| 核心功能 | 火焰物理仿真（FDS/Blender）、生成式数据合成（多场景/多天气/多视角）、自动候选标注与质量筛选、数据集版本管理与导出 |
| 技术栈 | Blender + FDS + Stable Diffusion + Label Studio + DVC + Web 平台（Vue3 / FastAPI / PostgreSQL / Docker Compose） |
| 工程实践 | 数据管道、文件即契约、SHA-256 校验、任务队列与租约、标注规范、质量门禁、可复现发布 |
| 验收指标 | 合成数据与真实数据分布相似度（FID）、下游检测模型提升幅度（mAP A/B）；需独立真实数据验证 |
| 价值 | 降低真实火焰采集风险与成本，补充场景、天气、视角多样性，减少重复标注 |

## 数据链路

```text
3D 场景/参数
  → FDS 求解（HRR、温度、烟炱、HRRPUV）
  → 三维场交接（NPZ / OpenVDB）
  → Blender 体积渲染（默认 Mantaflow 驱动，OpenVDB 可选）
  → SD1.5 受控增强（背景/火焰区域）
  → 候选框/掩码 + 自动质检
  → 人工审核 / Label Studio
  → DVC + Git 版本冻结
  → COCO / YOLO 导出
  → FID 分布评价 + 检测 A/B
```

核心原则：**预览不等于 FDS，自动通过不等于人工通过，未审核样本不能发布，失败任务不能显示成功。**

## 快速启动

### Windows 首次安装

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -InstallDocker -Project ai07-realistic-fire -Port 3302 -ApiPort 8094 -LabelPort 8084
```

首次需要联网；脚本会安装/启动 Docker Desktop，准备 FDS、Blender、场景资产和镜像；GPU 模式再准备 SD/ControlNet/YOLO/FID 权重。首次进入网页自行创建管理员，**没有默认密码**。

### 后续启动 / GPU / 重建 / 停止

```powershell
# 普通启动
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Project ai07-realistic-fire -Port 3302 -ApiPort 8094 -LabelPort 8084

# GPU 模式：扩散增强、YOLO 训练、FID
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Gpu -Project ai07-realistic-fire -Port 3302 -ApiPort 8094 -LabelPort 8084

# 更新源码后重建镜像
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Rebuild -Project ai07-realistic-fire -Port 3302 -ApiPort 8094 -LabelPort 8084

# 停止（保留账户和数据）
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Action Stop -Project ai07-realistic-fire
```

- Workbench：<http://localhost:3302>
- API 文档：<http://localhost:3302/docs>（登录后）
- Label Studio：<http://localhost:8084>
- CPU 模式支持仿真、渲染、预览和审核；GPU 模式额外支持扩散增强、训练与评价。
- `-Gpu` 设置会持久化到该项目；没有 `-Cpu` 反向开关。
- `-Project` 同时决定镜像名和数据卷名；换项目名即得到独立实例，端口冲突时同步调整三个端口。
- 若 Docker/WSL2 提示重启 Windows，重启后再次执行同一命令。

### Linux

```sh
sudo sh start.sh --install-docker --project ai07-realistic-fire --port 3302 --api-port 8094 --label-port 8084
# GPU 追加 --gpu；停止：sh start.sh --action stop --project ai07-realistic-fire
```

### 备份 / 恢复

```powershell
.\start.ps1 -Action Backup -Project ai07-realistic-fire
.\start.ps1 -Action Restore -Project ai07-realistic-fire -Backup <name.tar>
```

备份包含数据库、账户、Label Studio、模型、artifacts 和凭据，请通过受控渠道传输。详见[容器独立部署与云迁移](docs/容器独立部署与云迁移.md)。

## 页面与能力

| 页面 | 内容 |
|---|---|
| 工作台 | 样本/审核/增强/真实数据统计、近期样本、HRR 曲线 |
| 仿真与合成 | 场景模板、FDS 参数、复用物理场批量合成、自动调参 |
| 3D 场景编辑 | 模型、燃烧物、结构、相机、灯光、真实参照绑定，提交 FDS |
| 任务中心 | 阶段、日志、取消/重试、MP4/帧序列、产物入口 |
| 样本与标注 | 候选框编辑、连续审核、Label Studio 同步、批量检测 |
| 版本与导出 | 审核门禁、同源组划分、DVC 快照、COCO/YOLO 下载 |
| 效果评价 | FID 分布、物理误差、火焰走势、检测 A/B |

## 目录结构

```text
platform_api/    FastAPI、权限、任务队列、Worker、评价入口
fire_modeling/   FDS、体积场、Blender 适配、增强、数据集、评价
web/             Vue3 工作台
scene-editor/    3D 场景编辑器（React）
integrations/    FirePhantom 参考实现
docker/          平台、FDS、Blender、GPU 镜像
scripts/         启动、资产下载、备份恢复、迁移
artifacts/       任务产物、版本仓库、导出包（运行时生成）
```

## 开发与测试

```powershell
# 首次：创建本地环境（也可用 uv / requirements-dev.lock）
python -m venv .venv
.\.venv\Scripts\pip.exe install -e ".[web,test,simulation]"

# 测试与构建
.\.venv\Scripts\python.exe -m pytest -q
npm --prefix web run build
npm --prefix web test
```

算法 CLI：`python -m fire_modeling doctor`、`prepare`、`generate`、`review`、`publish`、`export`、`distribution`、`physical-error`、`detection-metrics`、`train-yolo-pair`。详见[算法建模说明](docs/算法建模说明.md)。

## 当前边界

- 预览路线是程序化视觉，不是 FDS；只有 `physics + Blender + 体积场` 才是物理链路。
- 默认渲染后端是 `fds_guided_mantaflow`（FDS 场驱动 Mantaflow）；OpenVDB 体积渲染需显式配置。
- 燃烧仍是丙烷等效燃料 + 包围盒近似，光学映射未做实验标定；渲染亮度不能当作温度测量。
- 雨雪中只有雨进入 FDS；雪主要是视觉条件。
- 扩散增强是训练候选，不是 CFD 真值，必须重新人工审核。
- FID、5% 物理误差、mAP 相对提升等验收指标仍需独立真实数据；没有证据时不填写成绩。

## 文档

- [需求规格说明书 V1.8](SRS.md)
- [软件设计说明书 V2.1（当前实现）](docs/design/软件设计说明书.md)
- [运行时 API 清单](docs/design/api-current.md) · [OpenAPI](docs/design/openapi.current.json) · [运行 ER 数据](docs/design/er-current.json) · [运行 DDL](docs/design/schema.current.sql)
- [历史目标设计规格说明书](docs/design/软件设计规格说明书.md)
- [统一火焰链路](docs/统一火焰链路.md)
- [FDS 时序与训练数据链路](docs/FDS时序与训练数据链路.md)
- [受控合成实现与验证](docs/受控合成实现与验证.md)
- [合成审核与评价闭环](docs/合成审核与评价闭环.md)
- [平台测试计划与报告](docs/平台测试计划与报告.md)
