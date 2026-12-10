"""AI-07 PostgreSQL 仓储实现骨架（psycopg 3）。

说明：
- 本文件是接口的参考实现，用于固化 SQL 与事务契约，不包含部署配置。
- 所有 SQL 以 project_id 作为第一过滤条件，禁止跨项目访问。
- 仓储不 commit；提交与回滚由 PgUnitOfWork 负责。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Sequence
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .interfaces import (
    Conflict,
    DatasetVersion,
    Job,
    LeaseLost,
    NotFound,
    Project,
    Sample,
    VersionSample,
)

JOB_COLS = """id, project_id, scene_id, model_id, worker_id, idempotency_key,
             status, config_snapshot, lease_generation, lease_until, created_by, created_at"""
SAMPLE_COLS = """id, project_id, job_id, source_id, image_artifact_id, mask_artifact_id,
                parent_sample_id, group_id, source_kind, width, height, metadata"""
VERSION_COLS = "id, project_id, version, state, manifest_sha256, parent_version_id"


def _project(row: dict[str, Any]) -> Project:
    return Project(**{k: row[k] for k in Project.__dataclass_fields__})


def _job(row: dict[str, Any]) -> Job:
    return Job(**{k: row[k] for k in Job.__dataclass_fields__})


def _sample(row: dict[str, Any]) -> Sample:
    return Sample(**{k: row[k] for k in Sample.__dataclass_fields__})


def _version(row: dict[str, Any]) -> DatasetVersion:
    return DatasetVersion(**{k: row[k] for k in DatasetVersion.__dataclass_fields__})


class _Repo:
    def __init__(self, conn: psycopg.Connection):
        self._conn = conn

    def _one(self, sql: str, params: Sequence[Any]) -> dict | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def _all(self, sql: str, params: Sequence[Any]) -> list[dict]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()


class PgProjectRepository(_Repo):
    def get(self, project_id: UUID) -> Project | None:
        row = self._one("SELECT id, name, owner_id, created_at FROM project WHERE id = %s", (project_id,))
        return _project(row) if row else None

    def get_for_update(self, project_id: UUID) -> Project:
        row = self._one(
            "SELECT id, name, owner_id, created_at FROM project WHERE id = %s FOR UPDATE",
            (project_id,),
        )
        if row is None:
            raise NotFound(f"project {project_id}")
        return _project(row)

    def list_by_owner(self, owner_id: UUID, limit: int, offset: int) -> Sequence[Project]:
        rows = self._all(
            """SELECT id, name, owner_id, created_at
               FROM project WHERE owner_id = %s
               ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
            (owner_id, limit, offset),
        )
        return [_project(r) for r in rows]

    def create(self, project: Project) -> Project:
        row = self._one(
            """INSERT INTO project (id, name, owner_id, created_at)
               VALUES (%s, %s, %s, COALESCE(%s, now()))
               RETURNING id, name, owner_id, created_at""",
            (project.id, project.name, project.owner_id, project.created_at),
        )
        return _project(row)  # type: ignore[arg-type]

    def add_member(self, project_id: UUID, user_id: UUID, role: str) -> None:
        self._one(
            """INSERT INTO project_member (project_id, user_id, role)
               VALUES (%s, %s, %s)
               ON CONFLICT (project_id, user_id)
               DO UPDATE SET role = EXCLUDED.role
               RETURNING project_id""",
            (project_id, user_id, role),
        )

    def member_role(self, project_id: UUID, user_id: UUID) -> str | None:
        row = self._one(
            "SELECT role FROM project_member WHERE project_id = %s AND user_id = %s",
            (project_id, user_id),
        )
        return row["role"] if row else None


class PgJobRepository(_Repo):
    def create(self, job: Job) -> Job:
        row = self._one(
            f"""INSERT INTO job (id, project_id, scene_id, model_id, worker_id,
                                 idempotency_key, status, config_snapshot, lease_generation,
                                 lease_until, created_by, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, NULL, %s, COALESCE(%s, now()))
                ON CONFLICT (project_id, idempotency_key) DO NOTHING
                RETURNING {JOB_COLS}""",
            (job.id, job.project_id, job.scene_id, job.model_id, job.worker_id,
             job.idempotency_key, job.status, job.config_snapshot, job.created_by, job.created_at),
        )
        if row is None:
            raise Conflict(f"duplicate idempotency_key {job.idempotency_key}")
        return _job(row)

    def get(self, project_id: UUID, job_id: UUID) -> Job | None:
        row = self._one(
            f"SELECT {JOB_COLS} FROM job WHERE project_id = %s AND id = %s",
            (project_id, job_id),
        )
        return _job(row) if row else None

    def find_by_idempotency(self, project_id: UUID, key: str) -> Job | None:
        row = self._one(
            f"SELECT {JOB_COLS} FROM job WHERE project_id = %s AND idempotency_key = %s",
            (project_id, key),
        )
        return _job(row) if row else None

    def claim_next(self, worker_id: UUID, now: datetime, lease_seconds: int) -> Job | None:
        row = self._one(
            f"""WITH candidate AS (
                    SELECT id FROM job
                    WHERE status = 'queued' AND cancel_requested IS FALSE
                    ORDER BY created_at, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE job AS j
                SET worker_id = %s,
                    status = 'running',
                    lease_generation = j.lease_generation + 1,
                    lease_until = %s + make_interval(secs => %s),
                    heartbeat_at = %s
                FROM candidate AS c
                WHERE j.id = c.id
                RETURNING {JOB_COLS}""",
            (worker_id, now, lease_seconds, now),
        )
        return _job(row) if row else None

    def renew_lease(self, job_id: UUID, generation: int, until: datetime) -> bool:
        row = self._one(
            """UPDATE job SET lease_until = %s, heartbeat_at = now()
               WHERE id = %s AND lease_generation = %s AND status = 'running'
               RETURNING id""",
            (until, job_id, generation),
        )
        return row is not None

    def request_cancel(self, project_id: UUID, job_id: UUID, actor_id: UUID) -> bool:
        row = self._one(
            """UPDATE job SET cancel_requested = TRUE
               WHERE project_id = %s AND id = %s
                 AND status IN ('queued', 'running', 'retry_wait')
               RETURNING id""",
            (project_id, job_id),
        )
        return row is not None

    def finish(self, job_id: UUID, generation: int, status: str, error: dict | None) -> None:
        row = self._one(
            """UPDATE job
               SET status = %s, error = %s, lease_until = NULL, heartbeat_at = now()
               WHERE id = %s AND lease_generation = %s AND status = 'running'
               RETURNING id""",
            (status, error if error is not None else None, job_id, generation),
        )
        if row is None:
            raise LeaseLost(f"job {job_id} generation {generation} is stale")

    def list_by_project(self, project_id: UUID, statuses: Sequence[str],
                        limit: int, offset: int) -> Sequence[Job]:
        rows = self._all(
            f"""SELECT {JOB_COLS} FROM job
                WHERE project_id = %s AND status = ANY(%s)
                ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
            (project_id, list(statuses), limit, offset),
        )
        return [_job(r) for r in rows]


class PgSampleRepository(_Repo):
    def add(self, sample: Sample) -> Sample:
        row = self._one(
            f"""INSERT INTO sample ({SAMPLE_COLS})
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING {SAMPLE_COLS}""",
            (sample.id, sample.project_id, sample.job_id, sample.source_id,
             sample.image_artifact_id, sample.mask_artifact_id, sample.parent_sample_id,
             sample.group_id, sample.source_kind, sample.width, sample.height, sample.metadata),
        )
        return _sample(row)  # type: ignore[arg-type]

    def get(self, project_id: UUID, sample_id: UUID) -> Sample | None:
        row = self._one(
            f"SELECT {SAMPLE_COLS} FROM sample WHERE project_id = %s AND id = %s",
            (project_id, sample_id),
        )
        return _sample(row) if row else None

    def list_by_group(self, project_id: UUID, group_id: str) -> Sequence[Sample]:
        rows = self._all(
            f"""SELECT {SAMPLE_COLS} FROM sample
                WHERE project_id = %s AND group_id = %s
                ORDER BY id""",
            (project_id, group_id),
        )
        return [_sample(r) for r in rows]

    def list_reviewable(self, project_id: UUID, limit: int, offset: int) -> Sequence[Sample]:
        rows = self._all(
            f"""SELECT {SAMPLE_COLS} FROM sample AS s
                WHERE s.project_id = %s
                  AND EXISTS (
                      SELECT 1 FROM annotation_revision AS ar
                      WHERE ar.project_id = s.project_id AND ar.sample_id = s.id
                        AND ar.revision = (
                            SELECT MAX(revision) FROM annotation_revision AS x
                            WHERE x.project_id = s.project_id AND x.sample_id = s.id))
                  AND NOT EXISTS (
                      SELECT 1 FROM review_decision AS rd
                      WHERE rd.project_id = s.project_id AND rd.sample_id = s.id
                        AND rd.decision = 'rejected')
                ORDER BY s.id LIMIT %s OFFSET %s""",
            (project_id, limit, offset),
        )
        return [_sample(r) for r in rows]

    def find_by_image_sha(self, project_id: UUID, sha256: str) -> Sequence[Sample]:
        rows = self._all(
            f"""SELECT {SAMPLE_COLS} FROM sample AS s
                JOIN artifact AS a ON a.project_id = s.project_id AND a.id = s.image_artifact_id
                WHERE s.project_id = %s AND a.sha256 = %s
                ORDER BY s.id""",
            (project_id, sha256),
        )
        return [_sample(r) for r in rows]

    def set_parent(self, project_id: UUID, sample_id: UUID, parent_id: UUID) -> None:
        if sample_id == parent_id:
            raise Conflict("sample cannot be its own parent")
        row = self._one(
            """UPDATE sample SET parent_sample_id = %s
               WHERE project_id = %s AND id = %s
                 AND NOT EXISTS (
                     WITH RECURSIVE chain AS (
                         SELECT id, parent_sample_id FROM sample
                         WHERE project_id = %s AND id = %s
                         UNION ALL
                         SELECT s.id, s.parent_sample_id FROM sample AS s
                         JOIN chain ON s.id = chain.parent_sample_id
                         WHERE s.project_id = %s)
                     SELECT 1 FROM chain WHERE id = %s)
               RETURNING id""",
            (parent_id, project_id, sample_id, project_id, parent_id, project_id, sample_id),
        )
        if row is None:
            raise Conflict("cycle detected or sample missing")


class PgVersionRepository(_Repo):
    def create_draft(self, version: DatasetVersion) -> DatasetVersion:
        row = self._one(
            f"""INSERT INTO dataset_version
                (id, project_id, version, state, manifest_sha256, parent_version_id, created_at)
                VALUES (%s, %s, %s, 'draft', %s, %s, now())
                ON CONFLICT (project_id, version) DO NOTHING
                RETURNING {VERSION_COLS}""",
            (version.id, version.project_id, version.version,
             version.manifest_sha256, version.parent_version_id),
        )
        if row is None:
            raise Conflict(f"version {version.version} exists")
        return _version(row)

    def add_item(self, version_id: UUID, item: VersionSample) -> None:
        row = self._one(
            """INSERT INTO version_sample
               (id, project_id, version_id, sample_id, annotation_revision_id,
                review_id, quality_id, split, group_id, image_sha256, labels_sha256)
               SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
               WHERE EXISTS (
                   SELECT 1 FROM review_decision AS rd
                   JOIN quality_result AS qr
                     ON qr.project_id = rd.project_id AND qr.sample_id = rd.sample_id
                    AND qr.annotation_revision_id = rd.annotation_revision_id
                    AND qr.id = %s
                   WHERE rd.project_id = %s AND rd.id = %s
                     AND rd.decision = 'approved' AND qr.passed IS TRUE)
               RETURNING id""",
            (item.id, item.project_id, version_id, item.sample_id, item.annotation_revision_id,
             item.review_id, item.quality_id, item.split, item.group_id,
             item.image_sha256, item.labels_sha256, item.quality_id, item.project_id, item.review_id),
        )
        if row is None:
            raise Conflict("item requires approved review and passed quality")

    def get_with_items(self, project_id: UUID, version_id: UUID) -> DatasetVersion:
        row = self._one(
            f"SELECT {VERSION_COLS} FROM dataset_version WHERE project_id = %s AND id = %s",
            (project_id, version_id),
        )
        if row is None:
            raise NotFound(f"version {version_id}")
        return _version(row)

    def transition(self, version_id: UUID, expected: str, target: str) -> bool:
        row = self._one(
            """UPDATE dataset_version SET state = %s
               WHERE id = %s AND state = %s
               RETURNING id""",
            (target, version_id, expected),
        )
        return row is not None

    def list_published(self, project_id: UUID) -> Sequence[DatasetVersion]:
        rows = self._all(
            f"""SELECT {VERSION_COLS} FROM dataset_version
                WHERE project_id = %s AND state = 'published'
                ORDER BY created_at DESC, id DESC""",
            (project_id,),
        )
        return [_version(r) for r in rows]


class PgUnitOfWork:
    """工作单元：一个连接、一个事务、四个仓储。"""

    def __init__(self, dsn: str, *, statement_timeout_ms: int = 30_000):
        self._dsn = dsn
        self._timeout = statement_timeout_ms
        self._conn: psycopg.Connection | None = None

    def __enter__(self) -> "PgUnitOfWork":
        self._conn = psycopg.connect(self._dsn, row_factory=dict_row)
        with self._conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = %s", (self._timeout,))
        self.projects = PgProjectRepository(self._conn)
        self.jobs = PgJobRepository(self._conn)
        self.samples = PgSampleRepository(self._conn)
        self.versions = PgVersionRepository(self._conn)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._conn.close()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()