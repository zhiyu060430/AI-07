-- =====================================================================
-- AI-07 火焰数据集建模平台 · 数据库建表脚本（PostgreSQL 16）
-- 目标设计基线：schema.design.sql（24 表 / 30 联系）
-- 本脚本在原有 DDL 基础上补齐：表与字段注释、外键列索引、CHECK 约束
-- 执行顺序即依赖顺序；UUID 由应用生成，不依赖数据库扩展。
-- =====================================================================

-- ---------------------------------------------------------------------
-- user_account · 用户账户
-- 平台登录主体。邮箱唯一，口令仅保存哈希；停用账户保留历史审计。
-- ---------------------------------------------------------------------
CREATE TABLE user_account (
  id uuid PRIMARY KEY,
  email text NOT NULL UNIQUE,
  password_hash text NOT NULL,
  disabled boolean NOT NULL DEFAULT false
);

COMMENT ON TABLE user_account IS '用户账户：平台登录主体。邮箱唯一，口令仅保存哈希；停用账户保留历史审计。';
COMMENT ON COLUMN user_account.id IS '用户主键';
COMMENT ON COLUMN user_account.email IS '登录邮箱';
COMMENT ON COLUMN user_account.password_hash IS '口令哈希';
COMMENT ON COLUMN user_account.disabled IS '是否停用';

-- ---------------------------------------------------------------------
-- project · 项目
-- 数据隔离与授权根。全部业务表以 project_id 做项目隔离。
-- ---------------------------------------------------------------------
CREATE TABLE project (
  id uuid PRIMARY KEY,
  name text NOT NULL,
  owner_id uuid NOT NULL REFERENCES user_account(id),
  created_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE project IS '项目：数据隔离与授权根。全部业务表以 project_id 做项目隔离。';
COMMENT ON COLUMN project.id IS '主键标识';
COMMENT ON COLUMN project.name IS '名称';
COMMENT ON COLUMN project.owner_id IS '项目负责人（用户）';
COMMENT ON COLUMN project.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- project_member · 项目成员
-- 用户在项目内的角色映射，角色限定为 admin/builder/reviewer。
-- ---------------------------------------------------------------------
CREATE TABLE project_member (
  project_id uuid NOT NULL REFERENCES project(id),
  user_id uuid NOT NULL REFERENCES user_account(id),
  role text NOT NULL CHECK(role IN ('admin','builder','reviewer')),
  PRIMARY KEY(project_id,user_id)
);

COMMENT ON TABLE project_member IS '项目成员：用户在项目内的角色映射，角色限定为 admin/builder/reviewer。';
COMMENT ON COLUMN project_member.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN project_member.user_id IS '用户标识';
COMMENT ON COLUMN project_member.role IS '项目角色：admin/builder/reviewer';

-- ---------------------------------------------------------------------
-- source_record · 数据来源
-- 真实或公开数据的来源、许可、再分发许可与 PII 评估记录。
-- ---------------------------------------------------------------------
CREATE TABLE source_record (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  uri text NOT NULL,
  license_id text NOT NULL,
  redistribution_allowed boolean NOT NULL DEFAULT false,
  pii_assessment jsonb NOT NULL,
  ethics_record_uri text,
  source_sha256 text,
  UNIQUE(project_id,id)
);

COMMENT ON TABLE source_record IS '数据来源：真实或公开数据的来源、许可、再分发许可与 PII 评估记录。';
COMMENT ON COLUMN source_record.id IS '主键标识';
COMMENT ON COLUMN source_record.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN source_record.uri IS '来源地址或存储 URI';
COMMENT ON COLUMN source_record.license_id IS '许可证标识';
COMMENT ON COLUMN source_record.redistribution_allowed IS '是否允许再分发';
COMMENT ON COLUMN source_record.pii_assessment IS 'PII 评估结论（JSON）';
COMMENT ON COLUMN source_record.ethics_record_uri IS '伦理审查记录地址';
COMMENT ON COLUMN source_record.source_sha256 IS '来源内容 SHA-256';

-- ---------------------------------------------------------------------
-- model_asset · 模型资产
-- 基础模型或权重资产的版本、内容哈希与存储位置。
-- ---------------------------------------------------------------------
CREATE TABLE model_asset (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  source_id uuid NOT NULL,
  name text NOT NULL,
  revision text NOT NULL,
  sha256 text NOT NULL,
  storage_uri text NOT NULL,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,source_id) REFERENCES source_record(project_id,id)
);

COMMENT ON TABLE model_asset IS '模型资产：基础模型或权重资产的版本、内容哈希与存储位置。';
COMMENT ON COLUMN model_asset.id IS '主键标识';
COMMENT ON COLUMN model_asset.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN model_asset.source_id IS '数据来源标识';
COMMENT ON COLUMN model_asset.name IS '名称';
COMMENT ON COLUMN model_asset.revision IS '修订号';
COMMENT ON COLUMN model_asset.sha256 IS '内容 SHA-256';
COMMENT ON COLUMN model_asset.storage_uri IS '对象存储位置';

-- ---------------------------------------------------------------------
-- scene_config · 场景配置
-- FDS/Blender 场景参数的可冻结修订版本，配置本体为 JSON。
-- ---------------------------------------------------------------------
CREATE TABLE scene_config (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  name text NOT NULL,
  config jsonb NOT NULL,
  config_sha256 text NOT NULL,
  revision integer NOT NULL,
  UNIQUE(project_id,name,revision),
  UNIQUE(project_id,id)
);

COMMENT ON TABLE scene_config IS '场景配置：FDS/Blender 场景参数的可冻结修订版本，配置本体为 JSON。';
COMMENT ON COLUMN scene_config.id IS '主键标识';
COMMENT ON COLUMN scene_config.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN scene_config.name IS '名称';
COMMENT ON COLUMN scene_config.config IS '配置正文（JSON）';
COMMENT ON COLUMN scene_config.config_sha256 IS '配置内容哈希';
COMMENT ON COLUMN scene_config.revision IS '修订号';

-- ---------------------------------------------------------------------
-- worker_node · 计算节点
-- 注册的算法 Worker 及其能力声明、心跳与停用状态。
-- ---------------------------------------------------------------------
CREATE TABLE worker_node (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  service_user_id uuid NOT NULL REFERENCES user_account(id),
  capabilities jsonb NOT NULL,
  last_heartbeat timestamptz,
  disabled boolean NOT NULL DEFAULT false,
  UNIQUE(project_id,id)
);

COMMENT ON TABLE worker_node IS '计算节点：注册的算法 Worker 及其能力声明、心跳与停用状态。';
COMMENT ON COLUMN worker_node.id IS '主键标识';
COMMENT ON COLUMN worker_node.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN worker_node.service_user_id IS 'Worker 服务账户';
COMMENT ON COLUMN worker_node.capabilities IS '能力声明（JSON）';
COMMENT ON COLUMN worker_node.last_heartbeat IS '最近心跳时间';
COMMENT ON COLUMN worker_node.disabled IS '是否停用';

-- ---------------------------------------------------------------------
-- job · 任务
-- 一次建模/仿真/渲染/增强作业，含幂等键、状态机、租约与预算上限。
-- ---------------------------------------------------------------------
CREATE TABLE job (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  scene_id uuid,
  model_id uuid,
  worker_id uuid,
  idempotency_key text NOT NULL,
  status text NOT NULL,
  config_snapshot jsonb NOT NULL,
  lease_generation integer NOT NULL DEFAULT 0,
  lease_until timestamptz,
  heartbeat_at timestamptz,
  cancel_requested boolean NOT NULL DEFAULT false,
  budget_limits jsonb NOT NULL,
  created_by uuid NOT NULL REFERENCES user_account(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,scene_id) REFERENCES scene_config(project_id,id),
  FOREIGN KEY(project_id,model_id) REFERENCES model_asset(project_id,id),
  FOREIGN KEY(project_id,worker_id) REFERENCES worker_node(project_id,id),
  CHECK(status IN ('queued','running','retry_wait','succeeded','failed','cancel_requested','cancelled')),
  UNIQUE(project_id,idempotency_key)
);

COMMENT ON TABLE job IS '任务：一次建模/仿真/渲染/增强作业，含幂等键、状态机、租约与预算上限。';
COMMENT ON COLUMN job.id IS '主键标识';
COMMENT ON COLUMN job.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN job.scene_id IS '场景配置标识';
COMMENT ON COLUMN job.model_id IS '模型资产标识';
COMMENT ON COLUMN job.worker_id IS '执行节点标识';
COMMENT ON COLUMN job.idempotency_key IS '幂等键';
COMMENT ON COLUMN job.status IS '任务状态机：queued/running/retry_wait/succeeded/failed/cancel_requested/cancelled';
COMMENT ON COLUMN job.config_snapshot IS '任务配置快照（JSON）';
COMMENT ON COLUMN job.lease_generation IS '租约代数（防过期回调）';
COMMENT ON COLUMN job.lease_until IS '租约到期时间';
COMMENT ON COLUMN job.heartbeat_at IS '执行心跳时间';
COMMENT ON COLUMN job.cancel_requested IS '是否请求取消';
COMMENT ON COLUMN job.budget_limits IS '预算上限（JSON）';
COMMENT ON COLUMN job.created_by IS '创建人';
COMMENT ON COLUMN job.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- job_stage · 任务阶段
-- 任务内的阶段与尝试记录，保存镜像摘要、随机种子与输入输出清单哈希。
-- ---------------------------------------------------------------------
CREATE TABLE job_stage (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  job_id uuid NOT NULL,
  name text NOT NULL,
  attempt integer NOT NULL CHECK(attempt>0),
  status text NOT NULL,
  image_digest text NOT NULL,
  seed bigint,
  input_manifest_sha text NOT NULL,
  output_manifest_sha text,
  log_uri text,
  started_at timestamptz,
  finished_at timestamptz,
  error jsonb,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,job_id) REFERENCES job(project_id,id),
  UNIQUE(project_id,job_id,name,attempt)
);

COMMENT ON TABLE job_stage IS '任务阶段：任务内的阶段与尝试记录，保存镜像摘要、随机种子与输入输出清单哈希。';
COMMENT ON COLUMN job_stage.id IS '主键标识';
COMMENT ON COLUMN job_stage.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN job_stage.job_id IS '所属任务标识';
COMMENT ON COLUMN job_stage.name IS '阶段名：fds/blender/enhance/quality/export 等';
COMMENT ON COLUMN job_stage.attempt IS '尝试序号（从 1 起）';
COMMENT ON COLUMN job_stage.status IS '状态';
COMMENT ON COLUMN job_stage.image_digest IS '运行镜像摘要';
COMMENT ON COLUMN job_stage.seed IS '随机种子';
COMMENT ON COLUMN job_stage.input_manifest_sha IS '输入清单哈希';
COMMENT ON COLUMN job_stage.output_manifest_sha IS '输出清单哈希';
COMMENT ON COLUMN job_stage.log_uri IS '日志地址';
COMMENT ON COLUMN job_stage.started_at IS '开始时间';
COMMENT ON COLUMN job_stage.finished_at IS '结束时间';
COMMENT ON COLUMN job_stage.error IS '错误详情（JSON）';

-- ---------------------------------------------------------------------
-- artifact · 产物
-- 内容寻址文件（图像、视频、日志、导出包），以 SHA-256 与存储 URI 标识。
-- ---------------------------------------------------------------------
CREATE TABLE artifact (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  job_id uuid,
  kind text NOT NULL,
  sha256 text NOT NULL,
  storage_uri text NOT NULL,
  bytes bigint NOT NULL CHECK(bytes>=0),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,job_id) REFERENCES job(project_id,id)
);

COMMENT ON TABLE artifact IS '产物：内容寻址文件（图像、视频、日志、导出包），以 SHA-256 与存储 URI 标识。';
COMMENT ON COLUMN artifact.id IS '主键标识';
COMMENT ON COLUMN artifact.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN artifact.job_id IS '所属任务标识';
COMMENT ON COLUMN artifact.kind IS '产物类别：image/video/log/manifest/export 等';
COMMENT ON COLUMN artifact.sha256 IS '内容 SHA-256';
COMMENT ON COLUMN artifact.storage_uri IS '对象存储位置';
COMMENT ON COLUMN artifact.bytes IS '文件字节数';
COMMENT ON COLUMN artifact.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- sample · 样本
-- 数据集样本。记录来源类别、父样本、事件分组与尺寸，是标注与版本的锚点。
-- ---------------------------------------------------------------------
CREATE TABLE sample (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  job_id uuid,
  source_id uuid NOT NULL,
  image_artifact_id uuid NOT NULL,
  mask_artifact_id uuid,
  parent_sample_id uuid,
  group_id text NOT NULL,
  source_kind text NOT NULL,
  width integer NOT NULL CHECK(width>0),
  height integer NOT NULL CHECK(height>0),
  metadata jsonb NOT NULL,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,job_id) REFERENCES job(project_id,id),
  FOREIGN KEY(project_id,source_id) REFERENCES source_record(project_id,id),
  FOREIGN KEY(project_id,image_artifact_id) REFERENCES artifact(project_id,id),
  FOREIGN KEY(project_id,mask_artifact_id) REFERENCES artifact(project_id,id),
  FOREIGN KEY(project_id,parent_sample_id) REFERENCES sample(project_id,id),
  CHECK(source_kind IN ('real','fds_visual_proxy','visual_negative','diffusion','preview'))
);

COMMENT ON TABLE sample IS '样本：数据集样本。记录来源类别、父样本、事件分组与尺寸，是标注与版本的锚点。';
COMMENT ON COLUMN sample.id IS '主键标识';
COMMENT ON COLUMN sample.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN sample.job_id IS '所属任务标识';
COMMENT ON COLUMN sample.source_id IS '数据来源标识';
COMMENT ON COLUMN sample.image_artifact_id IS '图像产物标识';
COMMENT ON COLUMN sample.mask_artifact_id IS '掩膜产物标识';
COMMENT ON COLUMN sample.parent_sample_id IS '父样本标识（增强/派生）';
COMMENT ON COLUMN sample.group_id IS '事件分组标识（防泄漏）';
COMMENT ON COLUMN sample.source_kind IS '来源类别：real/fds_visual_proxy/visual_negative/diffusion/preview';
COMMENT ON COLUMN sample.width IS '宽度（像素）';
COMMENT ON COLUMN sample.height IS '高度（像素）';
COMMENT ON COLUMN sample.metadata IS '扩展元数据（JSON）';

-- ---------------------------------------------------------------------
-- annotation_revision · 标签修订
-- 样本标注的不可变修订，绑定图像与标签哈希，可关联 Label Studio 标注。
-- ---------------------------------------------------------------------
CREATE TABLE annotation_revision (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  sample_id uuid NOT NULL,
  revision integer NOT NULL CHECK(revision>0),
  origin text NOT NULL,
  image_sha256 text NOT NULL,
  labels_sha256 text NOT NULL,
  label_studio_annotation_id text,
  external_modified_at timestamptz,
  author_id uuid REFERENCES user_account(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,sample_id) REFERENCES sample(project_id,id),
  UNIQUE(project_id,sample_id,revision),
  UNIQUE(project_id,sample_id,id)
);

COMMENT ON TABLE annotation_revision IS '标签修订：样本标注的不可变修订，绑定图像与标签哈希，可关联 Label Studio 标注。';
COMMENT ON COLUMN annotation_revision.id IS '主键标识';
COMMENT ON COLUMN annotation_revision.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN annotation_revision.sample_id IS '样本标识';
COMMENT ON COLUMN annotation_revision.revision IS '同一样本的标注修订序号';
COMMENT ON COLUMN annotation_revision.origin IS '标注来源：human/label_studio/import';
COMMENT ON COLUMN annotation_revision.image_sha256 IS '送审图像哈希';
COMMENT ON COLUMN annotation_revision.labels_sha256 IS '标签内容哈希';
COMMENT ON COLUMN annotation_revision.label_studio_annotation_id IS 'Label Studio 标注标识';
COMMENT ON COLUMN annotation_revision.external_modified_at IS '外部标注修改时间';
COMMENT ON COLUMN annotation_revision.author_id IS '标注作者';
COMMENT ON COLUMN annotation_revision.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- label_box · 标注框
-- 单个火焰标注框的像素坐标，类别固定为 fire。
-- ---------------------------------------------------------------------
CREATE TABLE label_box (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  annotation_revision_id uuid NOT NULL,
  class_name text NOT NULL CHECK(class_name='fire'),
  x0 double precision NOT NULL,
  y0 double precision NOT NULL,
  x1 double precision NOT NULL,
  y1 double precision NOT NULL,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,annotation_revision_id) REFERENCES annotation_revision(project_id,id),
  CHECK(x0>=0 AND y0>=0 AND x1>x0 AND y1>y0)
);

COMMENT ON TABLE label_box IS '标注框：单个火焰标注框的像素坐标，类别固定为 fire。';
COMMENT ON COLUMN label_box.id IS '主键标识';
COMMENT ON COLUMN label_box.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN label_box.annotation_revision_id IS '标注修订标识';
COMMENT ON COLUMN label_box.class_name IS '类别名，固定为 fire';
COMMENT ON COLUMN label_box.x0 IS '左上角 x 坐标';
COMMENT ON COLUMN label_box.y0 IS '左上角 y 坐标';
COMMENT ON COLUMN label_box.x1 IS '右下角 x 坐标';
COMMENT ON COLUMN label_box.y1 IS '右下角 y 坐标';

-- ---------------------------------------------------------------------
-- review_decision · 审核决定
-- 人工审核结论（通过/驳回），绑定送审图像哈希，防止旧图复用。
-- ---------------------------------------------------------------------
CREATE TABLE review_decision (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  sample_id uuid NOT NULL,
  annotation_revision_id uuid NOT NULL,
  reviewer_id uuid NOT NULL REFERENCES user_account(id),
  decision text NOT NULL CHECK(decision IN ('approved','rejected')),
  image_sha256 text NOT NULL,
  reason text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,sample_id) REFERENCES sample(project_id,id),
  FOREIGN KEY(project_id,annotation_revision_id) REFERENCES annotation_revision(project_id,id),
  FOREIGN KEY(project_id,sample_id,annotation_revision_id) REFERENCES annotation_revision(project_id,sample_id,id),
  UNIQUE(project_id,sample_id,annotation_revision_id,id)
);

COMMENT ON TABLE review_decision IS '审核决定：人工审核结论（通过/驳回），绑定送审图像哈希，防止旧图复用。';
COMMENT ON COLUMN review_decision.id IS '主键标识';
COMMENT ON COLUMN review_decision.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN review_decision.sample_id IS '样本标识';
COMMENT ON COLUMN review_decision.annotation_revision_id IS '标注修订标识';
COMMENT ON COLUMN review_decision.reviewer_id IS '审核人';
COMMENT ON COLUMN review_decision.decision IS '审核结论：approved/rejected';
COMMENT ON COLUMN review_decision.image_sha256 IS '送审图像哈希';
COMMENT ON COLUMN review_decision.reason IS '审核意见';
COMMENT ON COLUMN review_decision.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- quality_result · 质量结果
-- 按规则版本计算的质检结果与指标明细。
-- ---------------------------------------------------------------------
CREATE TABLE quality_result (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  sample_id uuid NOT NULL,
  annotation_revision_id uuid,
  rule_version text NOT NULL,
  passed boolean NOT NULL,
  metrics jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,sample_id) REFERENCES sample(project_id,id),
  FOREIGN KEY(project_id,annotation_revision_id) REFERENCES annotation_revision(project_id,id),
  FOREIGN KEY(project_id,sample_id,annotation_revision_id) REFERENCES annotation_revision(project_id,sample_id,id),
  UNIQUE(project_id,sample_id,annotation_revision_id,id)
);

COMMENT ON TABLE quality_result IS '质量结果：按规则版本计算的质检结果与指标明细。';
COMMENT ON COLUMN quality_result.id IS '主键标识';
COMMENT ON COLUMN quality_result.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN quality_result.sample_id IS '样本标识';
COMMENT ON COLUMN quality_result.annotation_revision_id IS '标注修订标识';
COMMENT ON COLUMN quality_result.rule_version IS '质检规则版本';
COMMENT ON COLUMN quality_result.passed IS '是否通过质检';
COMMENT ON COLUMN quality_result.metrics IS '质检指标（JSON）';
COMMENT ON COLUMN quality_result.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- dataset_version · 数据集版本
-- 可发布的数据集版本，含状态机、清单哈希、DVC 与代码提交。
-- ---------------------------------------------------------------------
CREATE TABLE dataset_version (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  version text NOT NULL,
  state text NOT NULL,
  manifest_sha256 text,
  dvc_commit text,
  code_commit text,
  parent_version_id uuid,
  release_error jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,parent_version_id) REFERENCES dataset_version(project_id,id),
  CHECK(state IN ('draft','dvc_pending','published','failed')),
  UNIQUE(project_id,version)
);

COMMENT ON TABLE dataset_version IS '数据集版本：可发布的数据集版本，含状态机、清单哈希、DVC 与代码提交。';
COMMENT ON COLUMN dataset_version.id IS '主键标识';
COMMENT ON COLUMN dataset_version.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN dataset_version.version IS '项目内唯一的版本号';
COMMENT ON COLUMN dataset_version.state IS '版本状态机：draft/dvc_pending/published/failed';
COMMENT ON COLUMN dataset_version.manifest_sha256 IS '版本清单哈希';
COMMENT ON COLUMN dataset_version.dvc_commit IS 'DVC 提交标识';
COMMENT ON COLUMN dataset_version.code_commit IS '代码提交标识';
COMMENT ON COLUMN dataset_version.parent_version_id IS '父版本标识';
COMMENT ON COLUMN dataset_version.release_error IS '发布失败详情（JSON）';
COMMENT ON COLUMN dataset_version.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- version_sample · 版本样本项
-- 版本内冻结的样本项，锁定标注、审核、质量与划分，防止读取最新标签。
-- ---------------------------------------------------------------------
CREATE TABLE version_sample (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  version_id uuid NOT NULL,
  sample_id uuid NOT NULL,
  annotation_revision_id uuid NOT NULL,
  review_id uuid NOT NULL,
  quality_id uuid NOT NULL,
  split text NOT NULL CHECK(split IN ('train','val','test')),
  group_id text NOT NULL,
  image_sha256 text NOT NULL,
  labels_sha256 text NOT NULL,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,version_id) REFERENCES dataset_version(project_id,id),
  FOREIGN KEY(project_id,sample_id) REFERENCES sample(project_id,id),
  UNIQUE(project_id,version_id,sample_id),
  FOREIGN KEY(project_id,sample_id,annotation_revision_id) REFERENCES annotation_revision(project_id,sample_id,id),
  FOREIGN KEY(project_id,sample_id,annotation_revision_id,review_id) REFERENCES review_decision(project_id,sample_id,annotation_revision_id,id),
  FOREIGN KEY(project_id,sample_id,annotation_revision_id,quality_id) REFERENCES quality_result(project_id,sample_id,annotation_revision_id,id)
);

COMMENT ON TABLE version_sample IS '版本样本项：版本内冻结的样本项，锁定标注、审核、质量与划分，防止读取最新标签。';
COMMENT ON COLUMN version_sample.id IS '主键标识';
COMMENT ON COLUMN version_sample.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN version_sample.version_id IS '数据集版本标识';
COMMENT ON COLUMN version_sample.sample_id IS '样本标识';
COMMENT ON COLUMN version_sample.annotation_revision_id IS '标注修订标识';
COMMENT ON COLUMN version_sample.review_id IS '审核决定标识';
COMMENT ON COLUMN version_sample.quality_id IS '质检结果标识';
COMMENT ON COLUMN version_sample.split IS '数据划分：train/val/test';
COMMENT ON COLUMN version_sample.group_id IS '事件分组标识（防泄漏）';
COMMENT ON COLUMN version_sample.image_sha256 IS '送审图像哈希';
COMMENT ON COLUMN version_sample.labels_sha256 IS '标签内容哈希';

-- ---------------------------------------------------------------------
-- export_record · 导出记录
-- COCO/YOLO 导出记录与清单哈希，指向导出产物。
-- ---------------------------------------------------------------------
CREATE TABLE export_record (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  version_id uuid NOT NULL,
  artifact_id uuid NOT NULL,
  format text NOT NULL CHECK(format IN ('coco','yolo')),
  manifest_sha256 text NOT NULL,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,version_id) REFERENCES dataset_version(project_id,id),
  FOREIGN KEY(project_id,artifact_id) REFERENCES artifact(project_id,id)
);

COMMENT ON TABLE export_record IS '导出记录：COCO/YOLO 导出记录与清单哈希，指向导出产物。';
COMMENT ON COLUMN export_record.id IS '主键标识';
COMMENT ON COLUMN export_record.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN export_record.version_id IS '数据集版本标识';
COMMENT ON COLUMN export_record.artifact_id IS '产物标识';
COMMENT ON COLUMN export_record.format IS '导出格式：coco/yolo';
COMMENT ON COLUMN export_record.manifest_sha256 IS '版本清单哈希';

-- ---------------------------------------------------------------------
-- experiment · 评价实验
-- 物理误差、FID、检测对照或视觉复核实验的定义与参照。
-- ---------------------------------------------------------------------
CREATE TABLE experiment (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  model_id uuid,
  kind text NOT NULL CHECK(kind IN ('physical','fid','detection_pair','visual_review')),
  config jsonb NOT NULL,
  reference_uri text,
  reference_sha256 text,
  status text NOT NULL,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,model_id) REFERENCES model_asset(project_id,id)
);

COMMENT ON TABLE experiment IS '评价实验：物理误差、FID、检测对照或视觉复核实验的定义与参照。';
COMMENT ON COLUMN experiment.id IS '主键标识';
COMMENT ON COLUMN experiment.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN experiment.model_id IS '模型资产标识';
COMMENT ON COLUMN experiment.kind IS '实验类别：physical/fid/detection_pair/visual_review';
COMMENT ON COLUMN experiment.config IS '配置正文（JSON）';
COMMENT ON COLUMN experiment.reference_uri IS '参照数据地址';
COMMENT ON COLUMN experiment.reference_sha256 IS '参照数据哈希';
COMMENT ON COLUMN experiment.status IS '状态';

-- ---------------------------------------------------------------------
-- experiment_arm · 实验组
-- 实验内的一组训练/验证/测试版本、种子与预算/实际用量。
-- ---------------------------------------------------------------------
CREATE TABLE experiment_arm (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  experiment_id uuid NOT NULL,
  train_version_id uuid,
  val_version_id uuid,
  test_version_id uuid,
  name text NOT NULL,
  seed bigint,
  initial_weight_sha256 text,
  training_budget jsonb,
  actual_usage jsonb,
  UNIQUE(project_id,experiment_id,name),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,experiment_id) REFERENCES experiment(project_id,id),
  FOREIGN KEY(project_id,train_version_id) REFERENCES dataset_version(project_id,id),
  FOREIGN KEY(project_id,val_version_id) REFERENCES dataset_version(project_id,id),
  FOREIGN KEY(project_id,test_version_id) REFERENCES dataset_version(project_id,id),
  UNIQUE(project_id,experiment_id,id)
);

COMMENT ON TABLE experiment_arm IS '实验组：实验内的一组训练/验证/测试版本、种子与预算/实际用量。';
COMMENT ON COLUMN experiment_arm.id IS '主键标识';
COMMENT ON COLUMN experiment_arm.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN experiment_arm.experiment_id IS '实验标识';
COMMENT ON COLUMN experiment_arm.train_version_id IS '训练集版本';
COMMENT ON COLUMN experiment_arm.val_version_id IS '验证集版本';
COMMENT ON COLUMN experiment_arm.test_version_id IS '测试集版本';
COMMENT ON COLUMN experiment_arm.name IS '名称';
COMMENT ON COLUMN experiment_arm.seed IS '随机种子';
COMMENT ON COLUMN experiment_arm.initial_weight_sha256 IS '初始权重哈希';
COMMENT ON COLUMN experiment_arm.training_budget IS '训练预算（JSON）';
COMMENT ON COLUMN experiment_arm.actual_usage IS '实际用量（JSON）';

-- ---------------------------------------------------------------------
-- metric_result · 指标结果
-- 指标名称、数值、单位、口径定义与证据产物。
-- ---------------------------------------------------------------------
CREATE TABLE metric_result (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  experiment_id uuid NOT NULL,
  arm_id uuid,
  name text NOT NULL,
  value double precision,
  unit text NOT NULL,
  definition jsonb NOT NULL,
  evidence_artifact_id uuid,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,experiment_id) REFERENCES experiment(project_id,id),
  FOREIGN KEY(project_id,arm_id) REFERENCES experiment_arm(project_id,id),
  FOREIGN KEY(project_id,evidence_artifact_id) REFERENCES artifact(project_id,id),
  FOREIGN KEY(project_id,experiment_id,arm_id) REFERENCES experiment_arm(project_id,experiment_id,id)
);

COMMENT ON TABLE metric_result IS '指标结果：指标名称、数值、单位、口径定义与证据产物。';
COMMENT ON COLUMN metric_result.id IS '主键标识';
COMMENT ON COLUMN metric_result.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN metric_result.experiment_id IS '实验标识';
COMMENT ON COLUMN metric_result.arm_id IS '实验组标识';
COMMENT ON COLUMN metric_result.name IS '名称';
COMMENT ON COLUMN metric_result.value IS '指标数值';
COMMENT ON COLUMN metric_result.unit IS '指标单位，如 FID、AP50、℃';
COMMENT ON COLUMN metric_result.definition IS '指标口径定义（JSON）';
COMMENT ON COLUMN metric_result.evidence_artifact_id IS '证据产物标识';

-- ---------------------------------------------------------------------
-- budget_usage · 成本记录
-- 任务资源计量与价格快照，金额以人民币计。
-- ---------------------------------------------------------------------
CREATE TABLE budget_usage (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  job_id uuid,
  kind text NOT NULL,
  quantity numeric NOT NULL CHECK(quantity>=0),
  unit text NOT NULL,
  price_snapshot jsonb NOT NULL,
  amount_cny numeric NOT NULL CHECK(amount_cny>=0),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,job_id) REFERENCES job(project_id,id)
);

COMMENT ON TABLE budget_usage IS '成本记录：任务资源计量与价格快照，金额以人民币计。';
COMMENT ON COLUMN budget_usage.id IS '主键标识';
COMMENT ON COLUMN budget_usage.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN budget_usage.job_id IS '所属任务标识';
COMMENT ON COLUMN budget_usage.kind IS '成本类型：gpu_minute/storage/request 等';
COMMENT ON COLUMN budget_usage.quantity IS '资源用量';
COMMENT ON COLUMN budget_usage.unit IS '计量单位';
COMMENT ON COLUMN budget_usage.price_snapshot IS '单价快照（JSON）';
COMMENT ON COLUMN budget_usage.amount_cny IS '金额（人民币元）';
COMMENT ON COLUMN budget_usage.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- audit_event · 审计事件
-- 追加式操作审计，记录操作者、动作、对象与结果。
-- ---------------------------------------------------------------------
CREATE TABLE audit_event (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  actor_id uuid REFERENCES user_account(id),
  action text NOT NULL,
  object_type text NOT NULL,
  object_id uuid,
  result jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,id)
);

COMMENT ON TABLE audit_event IS '审计事件：追加式操作审计，记录操作者、动作、对象与结果。';
COMMENT ON COLUMN audit_event.id IS '主键标识';
COMMENT ON COLUMN audit_event.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN audit_event.actor_id IS '操作者';
COMMENT ON COLUMN audit_event.action IS '动作标识，如 review.approve、version.publish';
COMMENT ON COLUMN audit_event.object_type IS '被操作对象类型';
COMMENT ON COLUMN audit_event.object_id IS '对象标识';
COMMENT ON COLUMN audit_event.result IS '操作结果（JSON）';
COMMENT ON COLUMN audit_event.created_at IS '创建时间';

-- ---------------------------------------------------------------------
-- delivery_evidence · 交付证据
-- 需求条目与验收产物的对应关系及验证人、验证时间。
-- ---------------------------------------------------------------------
CREATE TABLE delivery_evidence (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project(id),
  artifact_id uuid NOT NULL,
  requirement_id text NOT NULL,
  status text NOT NULL,
  verified_by uuid REFERENCES user_account(id),
  verified_at timestamptz,
  UNIQUE(project_id,id),
  FOREIGN KEY(project_id,artifact_id) REFERENCES artifact(project_id,id)
);

COMMENT ON TABLE delivery_evidence IS '交付证据：需求条目与验收产物的对应关系及验证人、验证时间。';
COMMENT ON COLUMN delivery_evidence.id IS '主键标识';
COMMENT ON COLUMN delivery_evidence.project_id IS '所属项目标识（项目隔离）';
COMMENT ON COLUMN delivery_evidence.artifact_id IS '产物标识';
COMMENT ON COLUMN delivery_evidence.requirement_id IS '需求编号';
COMMENT ON COLUMN delivery_evidence.status IS '证据状态：pending/passed/failed';
COMMENT ON COLUMN delivery_evidence.verified_by IS '验证人';
COMMENT ON COLUMN delivery_evidence.verified_at IS '验证时间';

-- ---------------------------------------------------------------------
-- 索引：主键/唯一约束由 PostgreSQL 自动建立；以下为查询路径索引。
-- ---------------------------------------------------------------------
CREATE INDEX job_claim_idx ON job(created_at) WHERE status = 'queued' AND cancel_requested IS FALSE;
CREATE INDEX sample_filter_idx ON sample(project_id, source_kind, group_id);
CREATE INDEX audit_time_idx ON audit_event(project_id, created_at);
CREATE INDEX project_owner_idx ON project(owner_id);
CREATE INDEX project_member_user_idx ON project_member(user_id);
CREATE INDEX source_record_project_idx ON source_record(project_id);
CREATE INDEX model_asset_project_idx ON model_asset(project_id, name);
CREATE INDEX scene_config_project_idx ON scene_config(project_id, name, revision DESC);
CREATE INDEX worker_node_project_idx ON worker_node(project_id, last_heartbeat DESC);
CREATE INDEX job_project_status_idx ON job(project_id, status, created_at DESC);
CREATE INDEX job_worker_lease_idx ON job(worker_id, lease_until);
CREATE INDEX job_stage_job_idx ON job_stage(project_id, job_id, name, attempt);
CREATE INDEX artifact_job_idx ON artifact(project_id, job_id);
CREATE INDEX artifact_sha_idx ON artifact(project_id, sha256);
CREATE INDEX sample_job_idx ON sample(project_id, job_id);
CREATE INDEX sample_group_idx ON sample(project_id, group_id);
CREATE INDEX sample_parent_idx ON sample(parent_sample_id);
CREATE INDEX annotation_revision_sample_idx ON annotation_revision(project_id, sample_id, revision DESC);
CREATE INDEX label_box_revision_idx ON label_box(annotation_revision_id);
CREATE INDEX review_sample_idx ON review_decision(project_id, sample_id, created_at DESC);
CREATE INDEX quality_sample_idx ON quality_result(project_id, sample_id, created_at DESC);
CREATE INDEX dataset_version_project_idx ON dataset_version(project_id, state, created_at DESC);
CREATE INDEX version_sample_version_idx ON version_sample(version_id, split);
CREATE INDEX version_sample_sample_idx ON version_sample(sample_id);
CREATE INDEX export_record_version_idx ON export_record(version_id);
CREATE INDEX experiment_project_idx ON experiment(project_id, kind, status);
CREATE INDEX experiment_arm_experiment_idx ON experiment_arm(experiment_id);
CREATE INDEX metric_result_arm_idx ON metric_result(arm_id, name);
CREATE INDEX budget_usage_job_idx ON budget_usage(job_id, created_at);
CREATE INDEX delivery_evidence_req_idx ON delivery_evidence(project_id, requirement_id);

-- ---------------------------------------------------------------------
-- 应用层与触发器不变量（部署前必须落实，详见文档 3.5 节）
-- 1. label_box 必须落在 sample.width/height 内；review.image_sha256 必须等于当前图像哈希。
-- 2. version_sample 仅接受 approved 审核 + passed 质检 + 允许再分发的来源。
-- 3. published 版本的标注/审核快照不可修改。
-- 4. 同一 (version_id, group_id) 只能落入一个 split，跨版本检测父样本/事件泄漏。
-- 5. audit_event 对运行角色只允许 INSERT；上传下载均校验项目授权。
-- 6. 发布前必须完成 DVC 成功与独立备份校验。
-- 7. 项目归属与服务账户成员关系由授权服务强制校验。
-- 8. lease_generation 围栏过期回调；禁止执行任务配置中的 shell 文本。
-- ---------------------------------------------------------------------
