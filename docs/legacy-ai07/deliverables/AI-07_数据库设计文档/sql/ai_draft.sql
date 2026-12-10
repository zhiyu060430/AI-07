-- AI 初稿（由 ER 描述直接生成，未经人工审查）
-- 特点：自增主键、单列外键、无注释、无索引、无枚举 CHECK、无复合唯一键

CREATE TABLE user_account (
  id bigserial PRIMARY KEY,
  email text NOT NULL,
  password_hash text NOT NULL,
  disabled boolean NOT NULL
);

CREATE TABLE project (
  id bigserial PRIMARY KEY,
  name text NOT NULL,
  owner_id bigint NOT NULL REFERENCES user_account(id),
  created_at timestamp NOT NULL
);

CREATE TABLE project_member (
  project_id bigint NOT NULL REFERENCES project(id),
  user_id bigint NOT NULL REFERENCES user_account(id),
  role text NOT NULL
);

CREATE TABLE source_record (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  uri text NOT NULL,
  license_id text NOT NULL,
  redistribution_allowed boolean NOT NULL,
  pii_assessment json NOT NULL,
  ethics_record_uri text,
  source_sha256 text
);

CREATE TABLE model_asset (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  source_id bigint NOT NULL REFERENCES source_record(id),
  name text NOT NULL,
  revision text NOT NULL,
  sha256 text NOT NULL,
  storage_uri text NOT NULL
);

CREATE TABLE scene_config (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  name text NOT NULL,
  config json NOT NULL,
  config_sha256 text NOT NULL,
  revision integer NOT NULL
);

CREATE TABLE worker_node (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  service_user_id bigint NOT NULL REFERENCES user_account(id),
  capabilities json NOT NULL,
  last_heartbeat timestamp,
  disabled boolean NOT NULL
);

CREATE TABLE job (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  scene_id bigint REFERENCES scene_config(id),
  model_id bigint REFERENCES model_asset(id),
  worker_id bigint REFERENCES worker_node(id),
  idempotency_key text NOT NULL,
  status text NOT NULL,
  config_snapshot json NOT NULL,
  lease_generation integer NOT NULL,
  lease_until timestamp,
  heartbeat_at timestamp,
  cancel_requested boolean NOT NULL,
  budget_limits json NOT NULL,
  created_by bigint NOT NULL REFERENCES user_account(id),
  created_at timestamp NOT NULL
);

CREATE TABLE job_stage (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  job_id bigint NOT NULL REFERENCES job(id),
  name text NOT NULL,
  attempt integer NOT NULL,
  status text NOT NULL,
  image_digest text NOT NULL,
  seed bigint,
  input_manifest_sha text NOT NULL,
  output_manifest_sha text,
  log_uri text,
  started_at timestamp,
  finished_at timestamp,
  error json
);

CREATE TABLE artifact (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  job_id bigint REFERENCES job(id),
  kind text NOT NULL,
  sha256 text NOT NULL,
  storage_uri text NOT NULL,
  bytes bigint NOT NULL,
  created_at timestamp NOT NULL
);

CREATE TABLE sample (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  job_id bigint REFERENCES job(id),
  source_id bigint NOT NULL REFERENCES source_record(id),
  image_artifact_id bigint NOT NULL REFERENCES artifact(id),
  mask_artifact_id bigint REFERENCES artifact(id),
  parent_sample_id bigint REFERENCES sample(id),
  group_id text NOT NULL,
  source_kind text NOT NULL,
  width integer NOT NULL,
  height integer NOT NULL,
  metadata json NOT NULL
);

CREATE TABLE annotation_revision (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  sample_id bigint NOT NULL REFERENCES sample(id),
  revision integer NOT NULL,
  origin text NOT NULL,
  image_sha256 text NOT NULL,
  labels_sha256 text NOT NULL,
  label_studio_annotation_id text,
  external_modified_at timestamp,
  author_id bigint REFERENCES user_account(id),
  created_at timestamp NOT NULL
);

CREATE TABLE label_box (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  annotation_revision_id bigint NOT NULL REFERENCES annotation_revision(id),
  class_name text NOT NULL,
  x0 double precision NOT NULL,
  y0 double precision NOT NULL,
  x1 double precision NOT NULL,
  y1 double precision NOT NULL
);

CREATE TABLE review_decision (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  sample_id bigint NOT NULL REFERENCES sample(id),
  annotation_revision_id bigint NOT NULL REFERENCES annotation_revision(id),
  reviewer_id bigint NOT NULL REFERENCES user_account(id),
  decision text NOT NULL,
  image_sha256 text NOT NULL,
  reason text,
  created_at timestamp NOT NULL
);

CREATE TABLE quality_result (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  sample_id bigint NOT NULL REFERENCES sample(id),
  annotation_revision_id bigint REFERENCES annotation_revision(id),
  rule_version text NOT NULL,
  passed boolean NOT NULL,
  metrics json NOT NULL,
  created_at timestamp NOT NULL
);

CREATE TABLE dataset_version (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  version text NOT NULL,
  state text NOT NULL,
  manifest_sha256 text,
  dvc_commit text,
  code_commit text,
  parent_version_id bigint REFERENCES dataset_version(id),
  release_error json,
  created_at timestamp NOT NULL
);

CREATE TABLE version_sample (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  version_id bigint NOT NULL REFERENCES dataset_version(id),
  sample_id bigint NOT NULL REFERENCES sample(id),
  annotation_revision_id bigint NOT NULL REFERENCES annotation_revision(id),
  review_id bigint NOT NULL REFERENCES review_decision(id),
  quality_id bigint NOT NULL REFERENCES quality_result(id),
  split text NOT NULL,
  group_id text NOT NULL,
  image_sha256 text NOT NULL,
  labels_sha256 text NOT NULL
);

CREATE TABLE export_record (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  version_id bigint NOT NULL REFERENCES dataset_version(id),
  artifact_id bigint NOT NULL REFERENCES artifact(id),
  format text NOT NULL,
  manifest_sha256 text NOT NULL
);

CREATE TABLE experiment (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  model_id bigint REFERENCES model_asset(id),
  kind text NOT NULL,
  config json NOT NULL,
  reference_uri text,
  reference_sha256 text,
  status text NOT NULL
);

CREATE TABLE experiment_arm (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  experiment_id bigint NOT NULL REFERENCES experiment(id),
  train_version_id bigint REFERENCES dataset_version(id),
  val_version_id bigint REFERENCES dataset_version(id),
  test_version_id bigint REFERENCES dataset_version(id),
  name text NOT NULL,
  seed bigint,
  initial_weight_sha256 text,
  training_budget json,
  actual_usage json
);

CREATE TABLE metric_result (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  experiment_id bigint NOT NULL REFERENCES experiment(id),
  arm_id bigint REFERENCES experiment_arm(id),
  name text NOT NULL,
  value double precision,
  unit text NOT NULL,
  definition json NOT NULL,
  evidence_artifact_id bigint REFERENCES artifact(id)
);

CREATE TABLE budget_usage (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  job_id bigint REFERENCES job(id),
  kind text NOT NULL,
  quantity numeric NOT NULL,
  unit text NOT NULL,
  price_snapshot json NOT NULL,
  amount_cny numeric NOT NULL,
  created_at timestamp NOT NULL
);

CREATE TABLE audit_event (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  actor_id bigint REFERENCES user_account(id),
  action text NOT NULL,
  object_type text NOT NULL,
  object_id bigint,
  result json NOT NULL,
  created_at timestamp NOT NULL
);

CREATE TABLE delivery_evidence (
  id bigserial PRIMARY KEY,
  project_id bigint NOT NULL REFERENCES project(id),
  artifact_id bigint NOT NULL REFERENCES artifact(id),
  requirement_id text NOT NULL,
  status text NOT NULL,
  verified_by bigint REFERENCES user_account(id),
  verified_at timestamp
);
