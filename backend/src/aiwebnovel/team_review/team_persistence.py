"""P2-02 storage: team tasks and per-role attempts.

Every change runs under ``BEGIN IMMEDIATE`` in one short transaction: the caller's
function sees copies of the current rows, changes them and the store writes back what
changed. Model requests never run inside these transactions. Rows are never deleted and
their identities never change (database triggers).
"""

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from sqlalchemy import JSON, ForeignKey, Index, Integer, String, UniqueConstraint, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.novel_structure.identifiers import ChapterId
from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.team_review.team_models import (
    MAX_TASKS_PER_CHAPTER,
    TeamTaskConflict,
    TeamTaskInvalid,
    TeamTaskNotFound,
)

T = TypeVar("T")


class TeamTaskRecord(Base):
    __tablename__ = "team_tasks"
    __table_args__ = (
        UniqueConstraint("chapter_id", "idempotency_key", name="uq_team_task_key"),
        Index("ix_team_task_chapter", "chapter_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_id: Mapped[ChapterId] = mapped_column(
        PrefixedUlidType(ChapterId), ForeignKey("chapters.id", ondelete="RESTRICT"), nullable=False
    )
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(15), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class TeamRoleAttemptRecord(Base):
    __tablename__ = "team_role_attempts"
    __table_args__ = (
        UniqueConstraint("task_id", "role_key", "sequence", name="uq_team_role_attempt_seq"),
        UniqueConstraint("task_id", "send_key", name="uq_team_role_attempt_send_key"),
        Index("ix_team_role_attempt_task", "task_id", "role_key"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("team_tasks.id", ondelete="RESTRICT"), nullable=False
    )
    role_key: Mapped[str] = mapped_column(String(30), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    send_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


@dataclass
class TaskRow:
    id: str
    project_id: str
    chapter_id: str
    mode: str
    status: str
    version: int
    idempotency_key: str
    created_at: str
    updated_at: str
    payload: dict[str, Any]


@dataclass
class AttemptRow:
    id: str
    task_id: str
    role_key: str
    sequence: int
    status: str
    version: int
    send_key: str | None
    created_at: str
    updated_at: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JobState:
    project_id: str
    status: str
    chapter_ids: tuple[str, ...]


JobReader = Callable[[str], JobState | None]


def _task(record: TeamTaskRecord) -> TaskRow:
    return TaskRow(
        record.id,
        str(record.project_id),
        str(record.chapter_id),
        record.mode,
        record.status,
        record.version,
        record.idempotency_key,
        record.created_at,
        record.updated_at,
        copy.deepcopy(record.payload),
    )


def _attempt(record: TeamRoleAttemptRecord) -> AttemptRow:
    return AttemptRow(
        record.id,
        record.task_id,
        record.role_key,
        record.sequence,
        record.status,
        record.version,
        record.send_key,
        record.created_at,
        record.updated_at,
        copy.deepcopy(record.payload),
    )


def _job(session: Session, job_id: str) -> JobState | None:
    from aiwebnovel.writing_jobs.persistence import WritingJobRecord

    row = session.get(WritingJobRecord, job_id)
    if row is None:
        return None
    return JobState(row.project_id, row.status, tuple(row.chapter_ids))


class SqlAlchemyTeamTaskStore:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _visible(self, project_id: str) -> bool:
        return self._projects.get_project(GetProjectQuery(project_id)) is not None

    def _require_project(self, project_id: str) -> None:
        if not self._visible(project_id):
            raise ProjectNotFound(ProjectId.parse(project_id))

    def _attempts(self, session: Session, task_id: str) -> list[AttemptRow]:
        rows = session.scalars(
            select(TeamRoleAttemptRecord)
            .where(TeamRoleAttemptRecord.task_id == task_id)
            .order_by(TeamRoleAttemptRecord.role_key, TeamRoleAttemptRecord.sequence)
        ).all()
        return [_attempt(row) for row in rows]

    def _record(self, session: Session, chapter_id: str, task_id: str) -> TeamTaskRecord:
        record = session.get(TeamTaskRecord, task_id)
        if record is None or str(record.chapter_id) != chapter_id:
            raise TeamTaskNotFound
        return record

    def job(self, job_id: str) -> JobState | None:
        with self._sessions() as session:
            return _job(session, job_id)

    def get(self, chapter_id: str, task_id: str) -> tuple[TaskRow, list[AttemptRow]]:
        with self._sessions() as session:
            record = self._record(session, chapter_id, task_id)
            self._require_project(str(record.project_id))
            return _task(record), self._attempts(session, task_id)

    def list_recent(
        self, project_id: str, chapter_id: str, limit: int
    ) -> list[tuple[TaskRow, list[AttemptRow]]]:
        self._require_project(project_id)
        with self._sessions() as session:
            records = session.scalars(
                select(TeamTaskRecord)
                .where(TeamTaskRecord.chapter_id == ChapterId.parse(chapter_id))
                .order_by(TeamTaskRecord.created_at.desc(), TeamTaskRecord.id.desc())
                .limit(limit)
            ).all()
            return [(_task(record), self._attempts(session, record.id)) for record in records]

    def create(
        self, task: TaskRow, attempts_allowed: Callable[[JobReader], None]
    ) -> tuple[TaskRow, bool]:
        """Insert ``task`` once per (chapter, idempotency key); returns (task, created)."""
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._require_project(task.project_id)
            chapter = ChapterId.parse(task.chapter_id)
            existing = session.scalar(
                select(TeamTaskRecord).where(
                    TeamTaskRecord.chapter_id == chapter,
                    TeamTaskRecord.idempotency_key == task.idempotency_key,
                )
            )
            if existing is not None:
                session.rollback()
                if existing.payload.get("request_digest") != task.payload.get("request_digest"):
                    raise TeamTaskConflict(("同一幂等键已用于另一个团队任务",))
                return _task(existing), False
            total = session.scalar(
                select(func.count())
                .select_from(TeamTaskRecord)
                .where(TeamTaskRecord.chapter_id == chapter)
            )
            if (total or 0) >= MAX_TASKS_PER_CHAPTER:
                raise TeamTaskInvalid
            attempts_allowed(lambda job_id: _job(session, job_id))
            session.add(
                TeamTaskRecord(
                    id=task.id,
                    project_id=ProjectId.parse(task.project_id),
                    chapter_id=chapter,
                    mode=task.mode,
                    status=task.status,
                    version=task.version,
                    idempotency_key=task.idempotency_key,
                    created_at=task.created_at,
                    updated_at=task.updated_at,
                    payload=task.payload,
                )
            )
            session.commit()
        return task, True

    def mutate(
        self,
        chapter_id: str,
        task_id: str,
        change: Callable[[TaskRow, list[AttemptRow], JobReader], T],
    ) -> tuple[T, TaskRow, list[AttemptRow]]:
        """Run ``change`` on copies of the rows while holding the writer lock."""
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            record = self._record(session, chapter_id, task_id)
            self._require_project(str(record.project_id))
            task = _task(record)
            before = self._attempts(session, task_id)
            attempts = copy.deepcopy(before)
            result = change(task, attempts, lambda job_id: _job(session, job_id))
            if task != _task(record):
                record.status = task.status
                record.version = task.version
                record.updated_at = task.updated_at
                record.payload = task.payload
            known = {row.id: row for row in before}
            for row in attempts:
                previous = known.get(row.id)
                if previous is None:
                    session.add(
                        TeamRoleAttemptRecord(
                            id=row.id,
                            task_id=task_id,
                            role_key=row.role_key,
                            sequence=row.sequence,
                            status=row.status,
                            version=row.version,
                            send_key=row.send_key,
                            created_at=row.created_at,
                            updated_at=row.updated_at,
                            payload=row.payload,
                        )
                    )
                elif row != previous:
                    stored = session.get(TeamRoleAttemptRecord, row.id)
                    assert stored is not None
                    stored.status = row.status
                    stored.version = row.version
                    stored.send_key = row.send_key
                    stored.updated_at = row.updated_at
                    stored.payload = row.payload
            session.commit()
            return result, task, attempts

    def running(self) -> list[tuple[str, str]]:
        """(chapter_id, task_id) of every task with a request marked in flight."""
        with self._sessions() as session:
            rows = session.execute(
                select(TeamTaskRecord.chapter_id, TeamTaskRecord.id)
                .join(TeamRoleAttemptRecord, TeamRoleAttemptRecord.task_id == TeamTaskRecord.id)
                .where(TeamRoleAttemptRecord.status == "running")
                .distinct()
            ).all()
            return [(str(chapter), task) for chapter, task in rows]
