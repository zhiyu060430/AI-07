-- AI-07 runtime database contract.
-- Generated from platform_api/db.py by tools/design/export_runtime_contract.py.
-- Generated at 2026-12-10T11:29:59+00:00.
-- The runtime schema is a logical metadata model; foreign keys are checked
-- by the application, not by database constraints.

CREATE TABLE web_event (
	id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	actor VARCHAR NOT NULL, 
	action VARCHAR NOT NULL, 
	detail JSON NOT NULL, 
	created FLOAT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_web_event_project_id ON web_event (project_id);

CREATE TABLE web_experiment (
	id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	kind VARCHAR NOT NULL, 
	result JSON NOT NULL, 
	created FLOAT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_web_experiment_project_id ON web_experiment (project_id);

CREATE TABLE web_job (
	id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	idempotency_key VARCHAR NOT NULL, 
	kind VARCHAR NOT NULL, 
	status VARCHAR NOT NULL, 
	stage VARCHAR NOT NULL, 
	payload JSON NOT NULL, 
	result JSON NOT NULL, 
	log TEXT NOT NULL, 
	cancel_requested BOOLEAN NOT NULL, 
	lease VARCHAR NOT NULL, 
	updated FLOAT NOT NULL, 
	created FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (project_id, idempotency_key)
);
CREATE INDEX ix_web_job_claim ON web_job (created) WHERE status = 'queued' AND cancel_requested IS false;
CREATE INDEX ix_web_job_project_id ON web_job (project_id);

CREATE TABLE web_label_link (
	run_id VARCHAR NOT NULL, 
	value JSON NOT NULL, 
	PRIMARY KEY (run_id)
);

CREATE TABLE web_member (
	project_id VARCHAR NOT NULL, 
	user_id VARCHAR NOT NULL, 
	PRIMARY KEY (project_id, user_id)
);

CREATE TABLE web_project (
	id VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	owner_id VARCHAR NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE web_real_reference (
	id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	run_id VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	purpose VARCHAR NOT NULL, 
	snapshot JSON NOT NULL, 
	created FLOAT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_web_real_reference_project_id ON web_real_reference (project_id);

CREATE TABLE web_reference_binding (
	scene_id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	reference_id VARCHAR NOT NULL, 
	snapshot JSON NOT NULL, 
	PRIMARY KEY (scene_id)
);
CREATE INDEX ix_web_reference_binding_project_id ON web_reference_binding (project_id);

CREATE TABLE web_run (
	id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	relative_path VARCHAR NOT NULL, 
	route VARCHAR NOT NULL, 
	created FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (relative_path)
);
CREATE INDEX ix_web_run_project_id ON web_run (project_id);

CREATE TABLE web_scene (
	id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	config JSON NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_web_scene_project_id ON web_scene (project_id);

CREATE TABLE web_session (
	token_hash VARCHAR NOT NULL, 
	user_id VARCHAR NOT NULL, 
	expires FLOAT NOT NULL, 
	PRIMARY KEY (token_hash)
);

CREATE TABLE web_setting (
	key VARCHAR NOT NULL, 
	value JSON NOT NULL, 
	PRIMARY KEY (key)
);

CREATE TABLE web_user (
	id VARCHAR NOT NULL, 
	username VARCHAR NOT NULL, 
	password_hash VARCHAR NOT NULL, 
	role VARCHAR NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (username)
);

CREATE TABLE web_version (
	id VARCHAR NOT NULL, 
	project_id VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	run_id VARCHAR NOT NULL, 
	status VARCHAR NOT NULL, 
	result JSON NOT NULL, 
	created FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (project_id, name)
);
CREATE INDEX ix_web_version_project_id ON web_version (project_id);
