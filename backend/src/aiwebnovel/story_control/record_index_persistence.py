"""P1-08 derived record index tables and their incremental, resumable maintenance.

Both authoritative revision tables are append-only (triggers refuse UPDATE and DELETE), so a
revision's SQLite ``rowid`` only grows. The index remembers, per project, the last rowid it
applied from each table (its watermark). Building is replaying revisions above the
watermarks in rowid order in bounded batches: an interrupted batch rolls back with its
watermark, a paused build resumes where it stopped, and a reset replays from zero. Once
an index is verified ("ready") every authoritative write applies its own new revision in the
same transaction, so a ready index never lags; reads still check the watermarks and fall
back to recomputing from revisions if it ever does.
"""

import json
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    and_,
    delete,
    func,
    insert,
    literal_column,
    select,
    text,
    tuple_,
    update,
)
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.sql.elements import ColumnClause

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.story_control.persistence import StoryControlRevisionRecord
from aiwebnovel.story_control.record_extract import (
    INDEXED_CONTROL_KINDS,
    entry_of,
    parse_record,
)
from aiwebnovel.story_control.record_index_models import (
    Entry,
    IndexAction,
    IndexPageQuery,
    IndexState,
    IndexStatus,
    RecordIndexConflict,
    RecordKind,
    SourceRef,
)
from aiwebnovel.story_memory.persistence import StoryMemoryRevisionRecord

_STATUSES = "'building','paused','built','ready','failed','stale'"


class StoryRecordIndexRecord(Base):
    __tablename__ = "story_record_index"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('fact','event','state','thread','goal')", name="ck_story_record_index_kind"
        ),
        Index("ix_story_record_index_seq", "project_id", "kind", "seq"),
    )
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    revision_id: Mapped[str] = mapped_column(String(60), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    chapter_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    volume_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    character_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    start_event_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    end_event_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    scene_key: Mapped[str | None] = mapped_column(String(60), nullable=True)
    scene_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    branch_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class StoryRecordSourceRecord(Base):
    __tablename__ = "story_record_sources"
    __table_args__ = (
        Index("ix_story_record_sources_target", "project_id", "target_type", "target_id"),
        Index("ix_story_record_sources_entity", "project_id", "kind", "entity_id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(60), nullable=False)
    target_type: Mapped[str] = mapped_column(String(10), nullable=False)
    target_id: Mapped[str] = mapped_column(String(60), nullable=False)
    revision_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)


class StoryIndexStateRecord(Base):
    __tablename__ = "story_index_states"
    __table_args__ = (
        CheckConstraint(f"status IN ({_STATUSES})", name="ck_story_index_state_status"),
        CheckConstraint("version > 0", name="ck_story_index_state_version"),
    )
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    memory_watermark: Mapped[int] = mapped_column(Integer, nullable=False)
    control_watermark: Mapped[int] = mapped_column(Integer, nullable=False)
    processed_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    mismatches: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    updated_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    verified_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(80), nullable=True)


_INDEX = cast(Table, StoryRecordIndexRecord.__table__)
_SOURCES = cast(Table, StoryRecordSourceRecord.__table__)
_STATE = cast(Table, StoryIndexStateRecord.__table__)
_MEMORY = StoryMemoryRevisionRecord
_CONTROL = StoryControlRevisionRecord
_MEMORY_ROWID: ColumnClause[int] = literal_column("story_memory_revisions.rowid")
_CONTROL_ROWID: ColumnClause[int] = literal_column("story_control_revisions.rowid")

# Every summary column except the project (not needed by readers; decoding it per row cost
# more than the rest of the row on large books).
_ENTRY_COLUMNS = [column for column in _INDEX.c if column.name != "project_id"]
_SOURCE_COLUMNS = [column for column in _SOURCES.c if column.name != "project_id"]
_PAGE_COLUMNS = (
    *("entity_id", "version", "revision_id", "seq"),
    *("chapter_id", "status", "archived", "title"),
)
_CHUNK = 500


def _cited(role: str | None, condition: str) -> str:
    """EXISTS: the record cites a chapter (optionally in one role) satisfying ``condition``."""
    role_sql = "" if role is None else f" AND s.role = '{role}'"
    return (
        "EXISTS (SELECT 1 FROM story_record_sources s JOIN pos q ON q.chapter_id = s.target_id "
        "WHERE s.project_id = i.project_id AND s.kind = i.kind AND s.entity_id = i.entity_id "
        f"AND s.target_type = 'chapter'{role_sql} AND {condition})"
    )


def _page_sql(query: IndexPageQuery) -> tuple[str, str, str, dict[str, Any]]:
    """Joins, filters and the verdict (1 match, 0 no, NULL unknown) for one page query.

    Mirrors ``RecordIndexService.records``: chapter places come from the book order
    (``pos``), a state's narrated time from its start/end events' chapters, a thread's
    from its setup/payoff citations, and story time from the precomputed ``rel`` codes.
    Only fixed SQL fragments are interpolated; every value is a bound parameter.
    """
    kind = query.kind
    params: dict[str, Any] = {
        "chapters": json.dumps(query.positions),
        "relations": json.dumps(query.relations or {}),
        "low": query.low,
        "high": query.high,
        "point": query.point,
        "volume": query.volume_id,
        "status": query.status,
        "character": query.character_id,
    }
    joins = ["LEFT JOIN pos p ON p.chapter_id = i.chapter_id"]
    if kind == "state":
        joins += [
            "LEFT JOIN story_record_index se ON se.project_id = i.project_id "
            "AND se.kind = 'event' AND se.entity_id = i.start_event_id",
            "LEFT JOIN pos sp ON sp.chapter_id = se.chapter_id",
            "LEFT JOIN story_record_index ee ON ee.project_id = i.project_id "
            "AND ee.kind = 'event' AND ee.entity_id = i.end_event_id",
            "LEFT JOIN pos ep ON ep.chapter_id = ee.chapter_id",
        ]
    if query.relations is not None:
        if kind == "event":
            joins.append("LEFT JOIN rel r ON r.event_id = i.entity_id")
        else:
            joins += [
                "LEFT JOIN rel sr ON sr.event_id = i.start_event_id",
                "LEFT JOIN rel er ON er.event_id = i.end_event_id",
            ]
    where: list[str] = []
    if query.status is not None:
        where.append("i.status = :status")
    if query.archived == "exclude":
        where.append("i.archived = 0")
    elif query.archived == "only":
        where.append("i.archived = 1")
    if query.character_id is not None:
        where.append(
            "i.character_id = :character"
            if kind == "state"
            else "EXISTS (SELECT 1 FROM story_record_sources c WHERE c.project_id = i.project_id "
            "AND c.kind = i.kind AND c.entity_id = i.entity_id AND c.target_type = 'character' "
            "AND c.target_id = :character)"
        )
    if query.low is not None:
        between = "BETWEEN :low AND :high"
        if kind in ("fact", "event"):
            where.append(f"p.idx {between}")
        elif kind == "state":
            where.append(f"sp.idx {between}")
        else:
            where.append(_cited(None, f"q.idx {between}"))
    verdict = "1"
    if query.point is not None:
        if kind in ("fact", "event"):
            verdict = "CASE WHEN p.idx IS NULL THEN NULL WHEN p.idx <= :point THEN 1 ELSE 0 END"
        elif kind == "state":
            verdict = (
                "CASE WHEN sp.idx IS NULL THEN NULL WHEN sp.idx > :point THEN 0 "
                "WHEN i.end_event_id IS NULL THEN 1 WHEN ep.idx IS NULL THEN NULL "
                "WHEN ep.idx > :point THEN 1 ELSE 0 END"
            )
        elif kind == "thread":
            verdict = (
                f"CASE WHEN {_cited('setup', 'q.idx <= :point')} "
                f"AND NOT {_cited('payoff', 'q.idx <= :point')} THEN 1 ELSE 0 END"
            )
        else:
            verdict = "CASE WHEN i.volume_id IS NULL OR i.volume_id = :volume THEN 1 ELSE 0 END"
    elif query.relations is not None:
        if kind == "event":
            verdict = (
                "CASE WHEN i.archived THEN 0 WHEN r.code IS NULL OR r.code = 'unknown' THEN NULL "
                "WHEN r.code IN ('before', 'same') THEN 1 ELSE 0 END"
            )
        else:
            verdict = (
                "CASE WHEN er.code IN ('before', 'same') THEN 0 "
                "WHEN sr.code IS NULL OR sr.code = 'unknown' THEN NULL "
                "WHEN sr.code = 'after' THEN 0 WHEN i.end_event_id IS NULL THEN 1 "
                "WHEN er.code = 'after' THEN 1 ELSE NULL END"
            )
    return " ".join(joins), "".join(f" AND {item}" for item in where), verdict, params


# A raw revision row: (table, rowid, kind, entity_id, version, payload).
RawRow = tuple[str, int, str, str, int, dict[str, Any]]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _entry_columns(project: ProjectId, entry: Entry) -> dict[str, Any]:
    return {
        "project_id": project,
        "kind": entry.kind,
        "entity_id": entry.entity_id,
        "version": entry.version,
        "revision_id": entry.revision_id,
        "seq": entry.seq,
        "chapter_id": entry.chapter_id,
        "volume_id": entry.volume_id,
        "status": entry.status,
        "archived": entry.archived,
        "title": entry.title,
        "character_id": entry.character_id,
        "start_event_id": entry.start_event_id,
        "end_event_id": entry.end_event_id,
        "scene_key": entry.scene_key,
        "scene_step": entry.scene_step,
        "branch_id": entry.branch_id,
        "updated_at": entry.updated_at,
    }


def _entry_from_row(row: Any, sources: tuple[SourceRef, ...] = ()) -> Entry:
    return Entry(
        kind=row.kind,
        entity_id=row.entity_id,
        version=row.version,
        revision_id=row.revision_id,
        seq=row.seq,
        chapter_id=row.chapter_id,
        volume_id=row.volume_id,
        status=row.status,
        archived=bool(row.archived),
        title=row.title,
        character_id=row.character_id,
        start_event_id=row.start_event_id,
        end_event_id=row.end_event_id,
        scene_key=row.scene_key,
        scene_step=row.scene_step,
        branch_id=row.branch_id,
        updated_at=row.updated_at,
        sources=sources,
    )


class SqlAlchemyRecordIndexStore:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _require_project(self, project_id: str) -> ProjectId:
        identifier = ProjectId.parse(project_id)
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise ProjectNotFound(identifier)
        return identifier

    # ------------------------------------------------------------- raw revisions

    @staticmethod
    def _max_rowids(session: Session, project: ProjectId) -> tuple[int, int]:
        memory = session.scalar(
            select(func.max(_MEMORY_ROWID)).where(_MEMORY.project_id == project)
        )
        control = session.scalar(
            select(func.max(_CONTROL_ROWID)).where(_CONTROL.project_id == project)
        )
        return int(memory or 0), int(control or 0)

    @staticmethod
    def _pending_count(session: Session, project: ProjectId, memory: int, control: int) -> int:
        first = session.scalar(
            select(func.count())
            .select_from(_MEMORY)
            .where(_MEMORY.project_id == project, memory < _MEMORY_ROWID)
        )
        second = session.scalar(
            select(func.count())
            .select_from(_CONTROL)
            .where(_CONTROL.project_id == project, control < _CONTROL_ROWID)
        )
        return int(first or 0) + int(second or 0)

    @staticmethod
    def _raw_after(
        session: Session, project: ProjectId, memory: int, control: int, limit: int | None
    ) -> list[RawRow]:
        rows: list[RawRow] = []
        query = (
            select(_MEMORY_ROWID, _MEMORY.entity_id, _MEMORY.version, _MEMORY.payload)
            .where(_MEMORY.project_id == project, memory < _MEMORY_ROWID)
            .order_by(_MEMORY_ROWID)
        )
        if limit is not None:
            query = query.limit(limit)
        for rowid, entity, version, payload in session.execute(query):
            rows.append(("memory", int(rowid), str(payload.get("kind")), entity, version, payload))
        remaining = None if limit is None else limit - len(rows)
        if remaining is not None and remaining <= 0:
            return rows
        query = (
            select(
                _CONTROL_ROWID,
                _CONTROL.kind,
                _CONTROL.entity_id,
                _CONTROL.version,
                _CONTROL.payload,
            )
            .where(_CONTROL.project_id == project, control < _CONTROL_ROWID)
            .order_by(_CONTROL_ROWID)
        )
        if remaining is not None:
            query = query.limit(remaining)
        for rowid, kind, entity, version, payload in session.execute(query):
            rows.append(("control", int(rowid), kind, entity, version, payload))
        return rows

    def raw_latest(self, project_id: str, kinds: Iterable[RecordKind] | None = None) -> list[Entry]:
        """Recompute expected entries from the authoritative revisions (no index read)."""
        project = self._require_project(project_id)
        with self._sessions() as session:
            return self._raw_latest(session, project, kinds)

    @staticmethod
    def _raw_latest(
        session: Session, project: ProjectId, kinds: Iterable[RecordKind] | None = None
    ) -> list[Entry]:
        wanted = set(kinds) if kinds is not None else {"fact", *INDEXED_CONTROL_KINDS}
        control_kinds = sorted(wanted & INDEXED_CONTROL_KINDS)
        entries: list[Entry] = []
        if "fact" not in wanted:
            return entries + SqlAlchemyRecordIndexStore._raw_control(
                session, project, control_kinds
            )
        latest = (
            select(
                _MEMORY.entity_id,
                func.max(_MEMORY.version).label("version"),
                func.min(_MEMORY_ROWID).label("first"),
            )
            .where(_MEMORY.project_id == project)
            .group_by(_MEMORY.entity_id)
            .subquery()
        )
        for payload, first in session.execute(
            select(_MEMORY.payload, latest.c.first).join(
                latest,
                and_(
                    _MEMORY.entity_id == latest.c.entity_id,
                    _MEMORY.version == latest.c.version,
                ),
            )
        ):
            if payload.get("kind") == "fact":
                entries.append(entry_of(parse_record("fact", payload), int(first)))
        return entries + SqlAlchemyRecordIndexStore._raw_control(session, project, control_kinds)

    @staticmethod
    def _raw_control(session: Session, project: ProjectId, kinds: list[str]) -> list[Entry]:
        entries: list[Entry] = []
        if not kinds:
            return entries
        latest = (
            select(
                _CONTROL.kind,
                _CONTROL.entity_id,
                func.max(_CONTROL.version).label("version"),
                func.min(_CONTROL_ROWID).label("first"),
            )
            .where(
                _CONTROL.project_id == project,
                _CONTROL.kind.in_(kinds),
            )
            .group_by(_CONTROL.kind, _CONTROL.entity_id)
            .subquery()
        )
        for kind, payload, first in session.execute(
            select(_CONTROL.kind, _CONTROL.payload, latest.c.first).join(
                latest,
                and_(
                    _CONTROL.kind == latest.c.kind,
                    _CONTROL.entity_id == latest.c.entity_id,
                    _CONTROL.version == latest.c.version,
                ),
            )
        ):
            if not payload.get("retracted"):
                entries.append(entry_of(parse_record(kind, payload), int(first)))
        return entries

    def payloads(
        self, project_id: str, kind: RecordKind, keys: Sequence[tuple[str, int]]
    ) -> dict[str, dict[str, Any]]:
        """The authoritative payload of each (entity, version) on one page."""
        if not keys:
            return {}
        project = self._require_project(project_id)
        with self._sessions() as session:
            if kind == "fact":
                rows = session.execute(
                    select(_MEMORY.entity_id, _MEMORY.payload).where(
                        _MEMORY.project_id == project,
                        tuple_(_MEMORY.entity_id, _MEMORY.version).in_(list(keys)),
                    )
                )
            else:
                rows = session.execute(
                    select(_CONTROL.entity_id, _CONTROL.payload).where(
                        _CONTROL.project_id == project,
                        _CONTROL.kind == kind,
                        tuple_(_CONTROL.entity_id, _CONTROL.version).in_(list(keys)),
                    )
                )
            return {entity: payload for entity, payload in rows}

    # ------------------------------------------------------------- index reads

    def entries(self, project_id: str, kind: RecordKind) -> list[Entry]:
        project = self._require_project(project_id)
        with self._sessions() as session:
            rows = session.execute(
                select(*_ENTRY_COLUMNS)
                .where(_INDEX.c.project_id == project, _INDEX.c.kind == kind)
                .order_by(_INDEX.c.seq)
            ).all()
        return [_entry_from_row(row) for row in rows]

    def sources(
        self, project_id: str, kind: RecordKind | None = None, target_type: str | None = None
    ) -> dict[tuple[str, str], tuple[SourceRef, ...]]:
        project = self._require_project(project_id)
        query = select(*_SOURCE_COLUMNS).where(_SOURCES.c.project_id == project)
        if kind is not None:
            query = query.where(_SOURCES.c.kind == kind)
        if target_type is not None:
            query = query.where(_SOURCES.c.target_type == target_type)
        grouped: dict[tuple[str, str], list[SourceRef]] = {}
        with self._sessions() as session:
            for row in session.execute(query.order_by(_SOURCES.c.id)):
                grouped.setdefault((row.kind, row.entity_id), []).append(
                    SourceRef(row.target_type, row.target_id, row.revision_id, row.role)
                )
        return {key: tuple(value) for key, value in grouped.items()}

    def summaries(
        self, project_id: str, keys: Iterable[tuple[str, str]]
    ) -> dict[tuple[str, str], Entry]:
        """Index summaries of the given (kind, entity) records only (P1-08 source pages)."""
        project = self._require_project(project_id)
        by_kind: dict[str, list[str]] = {}
        for kind, entity in sorted(set(keys)):
            by_kind.setdefault(kind, []).append(entity)
        result: dict[tuple[str, str], Entry] = {}
        with self._sessions() as session:
            for kind, entities in by_kind.items():
                for start in range(0, len(entities), _CHUNK):
                    rows = session.execute(
                        select(*_ENTRY_COLUMNS).where(
                            _INDEX.c.project_id == project,
                            _INDEX.c.kind == kind,
                            _INDEX.c.entity_id.in_(entities[start : start + _CHUNK]),
                        )
                    )
                    for row in rows:
                        result[(row.kind, row.entity_id)] = _entry_from_row(row)
        return result

    def page(self, project_id: str, query: IndexPageQuery) -> tuple[list[Entry], int, int]:
        """Filter, count and page one record kind in SQL (P1-08).

        Returns at most ``limit + 1`` matching summaries after the cursor in ``seq``
        order (the extra one tells the caller there is a next page), the number of
        matches and the number whose place relative to the point is unknown. The
        verdicts mirror ``RecordIndexService``'s recomputing path exactly.
        """
        project = self._require_project(project_id)
        joins, where, verdict, params = _page_sql(query)
        params.update(project=str(project), kind=query.kind)
        base = (
            "WITH pos(chapter_id, idx) AS MATERIALIZED ("
            "SELECT key, value FROM json_each(:chapters)), "
            "rel(event_id, code) AS MATERIALIZED (SELECT key, value FROM json_each(:relations)) "
            f"SELECT {{columns}} FROM story_record_index i {joins} "
            f"WHERE i.project_id = :project AND i.kind = :kind {where}"
        )
        counts = base.format(
            columns=f"COALESCE(SUM(({verdict}) = 1), 0), COALESCE(SUM(({verdict}) IS NULL), 0)"
        )
        rows = (
            base.format(columns=", ".join(f"i.{name}" for name in _PAGE_COLUMNS))
            + f" AND ({verdict}) = 1 AND i.seq > :after ORDER BY i.seq LIMIT :limit"
        )
        with self._sessions() as session:
            total, unknown = session.execute(text(counts), params).one()
            page = session.execute(
                text(rows), {**params, "after": query.after, "limit": query.limit + 1}
            ).all()
        entries = [
            Entry(
                kind=query.kind,
                entity_id=row.entity_id,
                version=row.version,
                revision_id=row.revision_id,
                seq=row.seq,
                chapter_id=row.chapter_id,
                status=row.status,
                archived=bool(row.archived),
                title=row.title,
            )
            for row in page
        ]
        return entries, int(total), int(unknown)

    def order_events(self, project_id: str) -> list[Entry]:
        """Every indexed event with only what story-time ordering reads (P1-08)."""
        project = self._require_project(project_id)
        references = self.sources(project_id, "event", "event")
        with self._sessions() as session:
            rows = session.execute(
                select(
                    _INDEX.c.entity_id,
                    _INDEX.c.version,
                    _INDEX.c.revision_id,
                    _INDEX.c.seq,
                    _INDEX.c.chapter_id,
                    _INDEX.c.archived,
                    _INDEX.c.scene_key,
                    _INDEX.c.scene_step,
                )
                .where(_INDEX.c.project_id == project, _INDEX.c.kind == "event")
                .order_by(_INDEX.c.seq)
            ).all()
        return [
            Entry(
                kind="event",
                entity_id=row.entity_id,
                version=row.version,
                revision_id=row.revision_id,
                seq=row.seq,
                chapter_id=row.chapter_id,
                archived=bool(row.archived),
                scene_key=row.scene_key,
                scene_step=row.scene_step,
                sources=references.get(("event", row.entity_id), ()),
            )
            for row in rows
        ]

    def citing(
        self, project_id: str, target_type: str, target_ids: Iterable[str]
    ) -> list[tuple[str, str, SourceRef]]:
        """(kind, entity, reference) for every indexed reference to one of the targets."""
        project = self._require_project(project_id)
        targets = sorted(set(target_ids))
        if not targets:
            return []
        with self._sessions() as session:
            rows = session.execute(
                select(_SOURCES)
                .where(
                    _SOURCES.c.project_id == project,
                    _SOURCES.c.target_type == target_type,
                    _SOURCES.c.target_id.in_(targets),
                )
                .order_by(_SOURCES.c.id)
            )
            return [
                (
                    row.kind,
                    row.entity_id,
                    SourceRef(row.target_type, row.target_id, row.revision_id, row.role),
                )
                for row in rows
            ]

    def usable(self, project_id: str) -> tuple[bool, IndexStatus]:
        """True only for a verified index that has applied every revision of the project."""
        project = self._require_project(project_id)
        with self._sessions() as session:
            state = session.execute(select(_STATE).where(_STATE.c.project_id == project)).first()
            if state is None:
                return False, "missing"
            if state.status != "ready":
                return False, state.status
            memory, control = self._max_rowids(session, project)
            return (
                memory <= state.memory_watermark and control <= state.control_watermark,
                "ready",
            )

    # ------------------------------------------------------------- maintenance

    @staticmethod
    def _apply(session: Session, project: ProjectId, rows: Iterable[RawRow]) -> int:
        applied = 0
        for _table, rowid, kind, entity, version, payload in rows:
            if kind != "fact" and kind not in INDEXED_CONTROL_KINDS:
                continue
            key = and_(
                _INDEX.c.project_id == project,
                _INDEX.c.kind == kind,
                _INDEX.c.entity_id == entity,
            )
            current = session.execute(select(_INDEX.c.version, _INDEX.c.seq).where(key)).first()
            if current is not None and current.version >= version:
                continue
            session.execute(
                delete(_SOURCES).where(
                    _SOURCES.c.project_id == project,
                    _SOURCES.c.kind == kind,
                    _SOURCES.c.entity_id == entity,
                )
            )
            if current is not None:
                session.execute(delete(_INDEX).where(key))
            if payload.get("retracted"):
                applied += 1
                continue
            entry = entry_of(parse_record(kind, payload), rowid if current is None else current.seq)
            session.execute(insert(_INDEX).values(**_entry_columns(project, entry)))
            if entry.sources:
                session.execute(
                    insert(_SOURCES),
                    [
                        {
                            "project_id": project,
                            "kind": kind,
                            "entity_id": entity,
                            "target_type": source.target_type,
                            "target_id": source.target_id,
                            "revision_id": source.revision_id,
                            "role": source.role,
                        }
                        for source in entry.sources
                    ],
                )
            applied += 1
        return applied

    def _catch_up(
        self, session: Session, project: ProjectId, state: Any, limit: int | None
    ) -> tuple[int, int, int]:
        rows = self._raw_after(
            session, project, state.memory_watermark, state.control_watermark, limit
        )
        self._apply(session, project, rows)
        memory = max([state.memory_watermark, *(row[1] for row in rows if row[0] == "memory")])
        control = max([state.control_watermark, *(row[1] for row in rows if row[0] == "control")])
        return memory, control, len(rows)

    def after_write(self, session: Session, project_id: str) -> None:
        """Called by an authoritative repository inside its write transaction.

        Only a ready index is maintained here; any other status is caught up by the next
        build step. A failure never blocks the author's write: the index alone is rolled
        back to a savepoint and marked stale, and reads fall back to the revisions.
        """
        project = ProjectId.parse(project_id)
        session.flush()
        state = session.execute(select(_STATE).where(_STATE.c.project_id == project)).first()
        if state is None or state.status != "ready":
            return
        session.execute(text("SAVEPOINT story_record_index"))
        try:
            memory, control, count = self._catch_up(session, project, state, None)
            session.execute(
                update(_STATE)
                .where(_STATE.c.project_id == project)
                .values(
                    memory_watermark=memory,
                    control_watermark=control,
                    processed_rows=state.processed_rows + count,
                    updated_at=_now(),
                )
            )
            session.execute(text("RELEASE story_record_index"))
        except Exception as error:  # noqa: BLE001 - the derived index must not block writes.
            session.execute(text("ROLLBACK TO story_record_index"))
            session.execute(text("RELEASE story_record_index"))
            session.execute(
                update(_STATE)
                .where(_STATE.c.project_id == project)
                .values(
                    status="stale",
                    version=state.version + 1,
                    updated_at=_now(),
                    last_error=type(error).__name__[:80],
                )
            )

    def state(self, project_id: str) -> IndexState:
        project = self._require_project(project_id)
        with self._sessions() as session:
            return self._state(session, project)

    def _state(self, session: Session, project: ProjectId) -> IndexState:
        row = session.execute(select(_STATE).where(_STATE.c.project_id == project)).first()
        entries = session.scalar(
            select(func.count()).select_from(_INDEX).where(_INDEX.c.project_id == project)
        )
        sources = session.scalar(
            select(func.count()).select_from(_SOURCES).where(_SOURCES.c.project_id == project)
        )
        memory = 0 if row is None else row.memory_watermark
        control = 0 if row is None else row.control_watermark
        return IndexState(
            project_id=str(project),
            status="missing" if row is None else row.status,
            version=0 if row is None else row.version,
            memory_watermark=memory,
            control_watermark=control,
            pending_rows=self._pending_count(session, project, memory, control),
            processed_rows=0 if row is None else row.processed_rows,
            entries=int(entries or 0),
            sources=int(sources or 0),
            mismatches=0 if row is None else row.mismatches,
            started_at=None if row is None else row.started_at,
            updated_at=None if row is None else row.updated_at,
            verified_at=None if row is None else row.verified_at,
            last_error=None if row is None else row.last_error,
        )

    def act(
        self,
        project_id: str,
        action: IndexAction,
        expected_version: int,
        batch_size: int,
        compare: Callable[[list[Entry], list[Entry]], int],
    ) -> IndexState:
        """One index action under the writer lock; the version guards concurrent operators."""
        project = self._require_project(project_id)
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = session.execute(select(_STATE).where(_STATE.c.project_id == project)).first()
            version = 0 if row is None else row.version
            status: IndexStatus = "missing" if row is None else row.status
            if version != expected_version:
                raise RecordIndexConflict
            now = _now()
            values: dict[str, Any] = {"version": version + 1, "updated_at": now}
            if action == "start":
                if status == "building":
                    raise RecordIndexConflict
                values.update(status="building", last_error=None)
                if row is None:
                    values.update(started_at=now)
            elif action == "reset":
                session.execute(delete(_SOURCES).where(_SOURCES.c.project_id == project))
                session.execute(delete(_INDEX).where(_INDEX.c.project_id == project))
                values.update(
                    status="building",
                    memory_watermark=0,
                    control_watermark=0,
                    processed_rows=0,
                    mismatches=0,
                    started_at=now,
                    verified_at=None,
                    last_error=None,
                )
            elif action == "pause":
                if status != "building":
                    raise RecordIndexConflict
                values.update(status="paused")
            elif action == "step":
                if status != "building" or row is None:
                    raise RecordIndexConflict
                memory, control, count = self._catch_up(session, project, row, batch_size)
                pending = self._pending_count(session, project, memory, control)
                values.update(
                    memory_watermark=memory,
                    control_watermark=control,
                    processed_rows=row.processed_rows + count,
                    status="building" if pending else "built",
                )
            else:  # verify
                if status not in ("built", "ready", "failed", "stale") or row is None:
                    raise RecordIndexConflict
                memory, control, count = self._catch_up(session, project, row, None)
                session.flush()
                indexed = [
                    _entry_from_row(item, sources)
                    for item, sources in self._index_with_sources(session, project)
                ]
                mismatches = compare(indexed, self._raw_latest(session, project))
                values.update(
                    memory_watermark=memory,
                    control_watermark=control,
                    processed_rows=row.processed_rows + count,
                    status="ready" if mismatches == 0 else "failed",
                    mismatches=mismatches,
                    verified_at=now if mismatches == 0 else None,
                    last_error=None if mismatches == 0 else "IndexMismatch",
                )
            if row is None:
                defaults: dict[str, Any] = {
                    "project_id": project,
                    "memory_watermark": 0,
                    "control_watermark": 0,
                    "processed_rows": 0,
                    "mismatches": 0,
                }
                session.execute(insert(_STATE).values(**{**defaults, **values}))
            else:
                session.execute(
                    update(_STATE).where(_STATE.c.project_id == project).values(**values)
                )
            session.commit()
            return self._state(session, project)

    @staticmethod
    def _index_with_sources(
        session: Session, project: ProjectId
    ) -> list[tuple[Any, tuple[SourceRef, ...]]]:
        grouped: dict[tuple[str, str], list[SourceRef]] = {}
        for row in session.execute(
            select(_SOURCES).where(_SOURCES.c.project_id == project).order_by(_SOURCES.c.id)
        ):
            grouped.setdefault((row.kind, row.entity_id), []).append(
                SourceRef(row.target_type, row.target_id, row.revision_id, row.role)
            )
        rows = session.execute(select(_INDEX).where(_INDEX.c.project_id == project)).all()
        return [(row, tuple(grouped.get((row.kind, row.entity_id), ()))) for row in rows]
