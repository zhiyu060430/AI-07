"""AI-07 数据访问层接口定义（Python 3.12 / typing.Protocol）。

设计约束：
1. 所有仓储方法都必须显式接收 project_id，禁止跨项目读写。
2. 接口只表达领域语义，不暴露 SQL、游标或连接对象。
3. 写方法要么幂等（带 idempotency_key），要么带版本/租约围栏（generation）。
4. 事务边界由 UnitOfWork 统一管理，仓储内部不自行 commit。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, Sequence
from uuid import UUID


# ---------------------------------------------------------------------------
# 领域对象（与数据库表一一对应，仅列接口需要的字段）
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Project:
    id: UUID
    name: str
    owner_id: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Job:
    id: UUID
    project_id: UUID
    scene_id: UUID | None
    model_id: UUID | None
    worker_id: UUID | None
    idempotency_key: str
    status: str
    config_snapshot: dict
    lease_generation: int
    lease_until: datetime | None
    created_by: UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Sample:
    id: UUID
    project_id: UUID
    job_id: UUID | None
    source_id: UUID
    image_artifact_id: UUID
    mask_artifact_id: UUID | None
    parent_sample_id: UUID | None
    group_id: str
    source_kind: str
    width: int
    height: int
    metadata: dict


@dataclass(frozen=True, slots=True)
class DatasetVersion:
    id: UUID
    project_id: UUID
    version: str
    state: str
    manifest_sha256: str | None
    parent_version_id: UUID | None


@dataclass(frozen=True, slots=True)
class VersionSample:
    id: UUID
    project_id: UUID
    version_id: UUID
    sample_id: UUID
    annotation_revision_id: UUID
    review_id: UUID
    quality_id: UUID
    split: str
    group_id: str
    image_sha256: str
    labels_sha256: str


# ---------------------------------------------------------------------------
# 异常契约
# ---------------------------------------------------------------------------
class RepositoryError(Exception):
    """仓储层错误基类。"""


class NotFound(RepositoryError):
    """按主键/业务键未查到记录，或记录不属于该项目。"""


class Conflict(RepositoryError):
    """唯一键冲突、状态机非法迁移或幂等键重复。"""


class LeaseLost(RepositoryError):
    """租约代数不匹配，说明任务已被其他 Worker 接管。"""


# ---------------------------------------------------------------------------
# DAO-01 项目仓储
# ---------------------------------------------------------------------------
class ProjectRepository(Protocol):
    def get(self, project_id: UUID) -> Project | None:
        """按主键读取项目；不存在返回 None（不区分“无权限”与“不存在”）。"""

    def get_for_update(self, project_id: UUID) -> Project:
        """在事务内加行锁读取项目，用于成员变更与归档。"""

    def list_by_owner(self, owner_id: UUID, limit: int, offset: int) -> Sequence[Project]:
        """按负责人分页列出项目，按 created_at 倒序。"""

    def create(self, project: Project) -> Project:
        """创建项目；id 由应用生成，owner_id 必须已存在。"""

    def add_member(self, project_id: UUID, user_id: UUID, role: str) -> None:
        """新增或更新项目成员角色；role ∈ {admin, builder, reviewer}。"""

    def member_role(self, project_id: UUID, user_id: UUID) -> str | None:
        """返回成员角色；非成员返回 None，供授权层拒绝访问。"""


# ---------------------------------------------------------------------------
# DAO-02 任务仓储（队列 + 租约 + 幂等）
# ---------------------------------------------------------------------------
class JobRepository(Protocol):
    def create(self, job: Job) -> Job:
        """创建任务；同一 (project_id, idempotency_key) 重复提交返回 Conflict。"""

    def get(self, project_id: UUID, job_id: UUID) -> Job | None:
        """按 (project_id, id) 读取，强制项目隔离。"""

    def find_by_idempotency(self, project_id: UUID, key: str) -> Job | None:
        """按幂等键查找既有任务，用于客户端重试。"""

    def claim_next(self, worker_id: UUID, now: datetime, lease_seconds: int) -> Job | None:
        """原子领取一个 queued 任务：SELECT ... FOR UPDATE SKIP LOCKED，
        写入 worker_id、lease_generation+1、lease_until，状态转 running。"""

    def renew_lease(self, job_id: UUID, generation: int, until: datetime) -> bool:
        """续租；仅当 lease_generation 匹配时成功，否则返回 False（租约已失效）。"""

    def request_cancel(self, project_id: UUID, job_id: UUID, actor_id: UUID) -> bool:
        """置 cancel_requested=true；已终态返回 False。"""

    def finish(self, job_id: UUID, generation: int, status: str, error: dict | None) -> None:
        """按租约代数结单；代数不匹配抛 LeaseLost，防止过期 Worker 覆盖结果。"""

    def list_by_project(self, project_id: UUID, statuses: Sequence[str],
                        limit: int, offset: int) -> Sequence[Job]:
        """按状态集合分页查询，按 created_at 倒序。"""


# ---------------------------------------------------------------------------
# DAO-03 样本仓储
# ---------------------------------------------------------------------------
class SampleRepository(Protocol):
    def add(self, sample: Sample) -> Sample:
        """新增样本；图像产物必须存在且属于同一项目。"""

    def get(self, project_id: UUID, sample_id: UUID) -> Sample | None:
        """按 (project_id, id) 读取样本。"""

    def list_by_group(self, project_id: UUID, group_id: str) -> Sequence[Sample]:
        """按事件分组列出样本，用于近重复与泄漏检查。"""

    def list_reviewable(self, project_id: UUID, limit: int, offset: int) -> Sequence[Sample]:
        """列出有待审核标签修订且未被驳回的样本（分页）。"""

    def find_by_image_sha(self, project_id: UUID, sha256: str) -> Sequence[Sample]:
        """按图像哈希查重，防止同图重复入版。"""

    def set_parent(self, project_id: UUID, sample_id: UUID, parent_id: UUID) -> None:
        """设置父样本，用于增强/合成派生链；禁止形成环。"""


# ---------------------------------------------------------------------------
# DAO-04 数据集版本仓储（附加，覆盖冻结与发布）
# ---------------------------------------------------------------------------
class VersionRepository(Protocol):
    def create_draft(self, version: DatasetVersion) -> DatasetVersion:
        """创建 draft 版本；同一项目内 version 号唯一。"""

    def add_item(self, version_id: UUID, item: VersionSample) -> None:
        """冻结一个样本项；要求审核 approved、质检 passed、来源允许再分发。"""

    def get_with_items(self, project_id: UUID, version_id: UUID) -> DatasetVersion:
        """读取版本及其冻结样本项，用于导出。"""

    def transition(self, version_id: UUID, expected: str, target: str) -> bool:
        """按期望状态做 CAS 迁移：draft→dvc_pending→published / failed。"""

    def list_published(self, project_id: UUID) -> Sequence[DatasetVersion]:
        """列出已发布版本，按 created_at 倒序。"""


# ---------------------------------------------------------------------------
# 工作单元：唯一的事务与连接边界
# ---------------------------------------------------------------------------
class UnitOfWork(Protocol):
    projects: ProjectRepository
    jobs: JobRepository
    samples: SampleRepository
    versions: VersionRepository

    def __enter__(self) -> "UnitOfWork": ...

    def __exit__(self, exc_type, exc, tb) -> None: ...

    def commit(self) -> None:
        """提交事务；由应用服务调用，仓储不调用。"""

    def rollback(self) -> None:
        """回滚事务。"""