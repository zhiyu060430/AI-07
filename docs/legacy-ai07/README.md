# AI-07 历史交付资料

- [原设计图集](../design/完整设计图集.drawio)和[单张架构、流程及 ER 图](../design/)保留在原有文档目录。
- [系统架构图](deliverables/SE2026-AI-07_系统架构图.drawio)、[模块划分图](deliverables/SE2026-AI-07_模块划分图.drawio)和[需求规格说明书](deliverables/SE2026-AI-07_需求规格说明书SRS.pdf)收录在交付目录。
- [软件设计说明书](deliverables/pdf/SE2026-AI-07_软件设计说明书.pdf)、[数据库设计与实现 V1.2](deliverables/pdf/SE2026-AI-07_数据库设计与实现_V1.2.pdf)及[代码规范与技术债务报告](deliverables/pdf/SE2026-AI-07_代码规范与技术债务报告.pdf)保留 PDF 交付版。数据库资料同时保留[可编辑原稿、SQL 和配图](deliverables/AI-07_数据库设计文档/)。
- [旧工作记录](notes/)保留旧工作副本中的计划、进展、发现和部署说明。

## 本机迁移数据

新版工作台使用 Docker 项目 `ai07-realistic-fire`。迁入的场景、任务、样本、版本和标注可在 [3302 工作台](http://localhost:3302)查看。

本机的 `artifacts/legacy-local/` 保存原宿主机的实验产物、模型、引擎、研究记录和备份。`backups/` 包含 2026-12-06 的完整备份和清理前的旧 PostgreSQL 快照。2026-10-28 的历史备份保存在 `ai07-realistic-fire_backups` 卷。上述本机数据和备份由磁盘与 Docker 保管。

独立的 `ai07-modeling` 项目继续使用原有数据卷。引用旧宿主机目录的三个容器已切换到 `artifacts/legacy-local/`，其 Compose 配置存放在 `.cache/ai07-modeling/`。
