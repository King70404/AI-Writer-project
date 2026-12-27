"""Chapter draft rows. Every transition, adoption included, is one ``BEGIN IMMEDIATE`` write."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from aiwebnovel.ai_writing.chapter_draft_editor import (
    change,
    layout,
    mark_dependencies,
    pending_ids,
    segment_hash,
)
from aiwebnovel.ai_writing.chapter_draft_messages import freeze
from aiwebnovel.ai_writing.chapter_draft_models import (
    MAX_DRAFTS_PER_CHAPTER,
    AdoptChapterDraft,
    ChapterDraft,
    ChapterDraftConflict,
    ChapterDraftInvalid,
    ChapterDraftNotFound,
    ChapterDraftQuotaExhausted,
    ChapterDraftStale,
    DraftFailure,
    DraftReceipt,
    DraftSegment,
    DraftStatus,
    SegmentAction,
    has_quota,
    segment_text,
    step_upper,
)
from aiwebnovel.db.base import Base
from aiwebnovel.db.source_versions import sources_current
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.novel_structure.entities import ChapterAggregate
from aiwebnovel.novel_structure.identifiers import ChapterId
from aiwebnovel.novel_structure.persistence.workflow_transaction import (
    adopt_workflow_content,
    load_workflow_chapter,
)
from aiwebnovel.project.identifiers import ProjectId


class ChapterDraftRecord(Base):
    __tablename__ = "chapter_drafts"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_chapter_draft_version"),
        Index("ix_chapter_draft_chapter", "chapter_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_id: Mapped[ChapterId] = mapped_column(
        PrefixedUlidType(ChapterId), ForeignKey("chapters.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _changed(draft: ChapterDraft, **changes: object) -> ChapterDraft:
    return ChapterDraft.model_validate({**draft.model_dump(), **changes, "updated_at": _now()})


def _source_warning(session: Session, chapter_id: ChapterId, draft: ChapterDraft) -> str | None:
    refs = draft.context.dependencies or []
    if not {"story_memory", "previous_chapter", "scene_goal"}.intersection(
        draft.context.included_sources
    ).issubset({ref[0] for ref in refs}):
        return "旧稿未记录完整来源，无法核实。请保留对照并重新准备。"
    goal_refs = [ref for ref in refs if ref[0] == "scene_goal"]
    if goal_refs and not sources_current(session, chapter_id, goal_refs):
        return "本步目标场景已修改或删除，基于旧目标的段落需要重新核对。请按新目标重新准备。"
    if not sources_current(session, chapter_id, refs):
        return "前文章节或已确认事实发生变化，所有基于该上下文的段落都需核对。请重新准备。"
    return None


def _check_head(session: Session, chapter: ChapterAggregate, draft: ChapterDraft) -> None:
    if (
        _source_warning(session, chapter.chapter.id, draft)
        or str(chapter.head.revision_id) != draft.current_revision_id
        or int(chapter.chapter.concurrency_version) != draft.current_version
    ):
        raise ChapterDraftStale


AdoptionListener = Callable[[Session, dict[str, Any]], None]


class SqlAlchemyChapterDraftStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._sessions = session_factory
        # P3-05: called inside the adoption transaction with the adopted segments the
        # author edited (candidate vs adopted text, located), so evidence is atomic.
        self.adoption_listeners: list[AdoptionListener] = []

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[Session]:
        with self._sessions() as session:
            try:
                if write:
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                yield session
                if write:
                    session.commit()
            except BaseException:
                session.rollback()
                raise

    @staticmethod
    def _record(session: Session, chapter_id: str, draft_id: str) -> ChapterDraftRecord:
        # The chapter loads only inside an active project, so its project scopes the draft.
        chapter = load_workflow_chapter(session, chapter_id)
        record = session.scalar(
            select(ChapterDraftRecord).where(
                ChapterDraftRecord.id == draft_id,
                ChapterDraftRecord.chapter_id == chapter.chapter.id,
                ChapterDraftRecord.project_id == chapter.chapter.project_id,
            )
        )
        if record is None:
            raise ChapterDraftNotFound
        return record

    @staticmethod
    def _write(record: ChapterDraftRecord, draft: ChapterDraft) -> tuple[ChapterDraft, int]:
        record.payload = draft.model_dump(mode="json")
        record.version += 1
        return draft, record.version

    # ------------------------------------------------------------------ reads

    def get(self, chapter_id: str, draft_id: str) -> tuple[ChapterDraft, int]:
        with self._transaction() as session:
            record = self._record(session, chapter_id, draft_id)
            draft = ChapterDraft.model_validate(record.payload)
            warning = _source_warning(session, record.chapter_id, draft)
            return draft.model_copy(update={"source_warning": warning}), record.version

    def list_recent(self, chapter_id: str, limit: int) -> tuple[tuple[ChapterDraft, int], ...]:
        with self._transaction() as session:
            chapter = load_workflow_chapter(session, chapter_id)
            records = session.scalars(
                select(ChapterDraftRecord)
                .where(
                    ChapterDraftRecord.chapter_id == chapter.chapter.id,
                    ChapterDraftRecord.project_id == chapter.chapter.project_id,
                )
                .order_by(ChapterDraftRecord.created_at.desc(), ChapterDraftRecord.id.desc())
                .limit(limit)
            ).all()
            return tuple(
                (ChapterDraft.model_validate(record.payload), record.version) for record in records
            )

    # ------------------------------------------------------------------ preparation

    def create(self, draft: ChapterDraft) -> tuple[ChapterDraft, int]:
        with self._transaction(write=True) as session:
            chapter = load_workflow_chapter(session, draft.chapter_id)
            _check_head(session, chapter, draft)
            count = session.scalar(
                select(func.count())
                .select_from(ChapterDraftRecord)
                .where(ChapterDraftRecord.chapter_id == chapter.chapter.id)
            )
            if int(count or 0) >= MAX_DRAFTS_PER_CHAPTER:
                raise ChapterDraftInvalid
            project_id = str(chapter.chapter.project_id)
            draft = _changed(draft, project_id=project_id)
            if draft.writing_job_id is not None:
                self._bind_job(session, draft)
            session.add(
                ChapterDraftRecord(
                    id=draft.id,
                    project_id=chapter.chapter.project_id,
                    chapter_id=chapter.chapter.id,
                    created_at=draft.created_at,
                    version=1,
                    payload=draft.model_dump(mode="json"),
                )
            )
            return draft, 1

    @staticmethod
    def _bind_job(session: Session, draft: ChapterDraft) -> None:
        """Bind the draft as the job's current step, exactly like a bound workflow run."""
        from aiwebnovel.writing_jobs.transaction import bind_current_step

        assert draft.writing_job_id is not None
        if not bind_current_step(
            session, draft.id, draft.writing_job_id, draft.project_id, draft.chapter_id
        ):
            raise ChapterDraftConflict

    # ------------------------------------------------------------------ sending

    def claim(
        self, chapter_id: str, draft_id: str, expected_version: int | None
    ) -> tuple[ChapterDraft, int, DraftStatus]:
        """Reserve one request (and the job quota when bound) before anything is sent."""
        from aiwebnovel.writing_jobs.transaction import claim as claim_job

        with self._transaction(write=True) as session:
            record = self._record(session, chapter_id, draft_id)
            if expected_version is not None and record.version != expected_version:
                raise ChapterDraftConflict
            draft = ChapterDraft.model_validate(record.payload)
            if draft.status not in ("ready", "failed") or any(
                s.suggestion is not None for s in draft.segments
            ):
                raise ChapterDraftConflict
            if not has_quota(draft):
                raise ChapterDraftQuotaExhausted
            # The draft continues a known revision; a hand edit stops the old dependency.
            _check_head(session, load_workflow_chapter(session, chapter_id), draft)
            claim_job(session, draft.id, step_upper(draft))
            previous = draft.status
            claimed, version = self._write(
                record,
                _changed(
                    draft,
                    status="running",
                    attempts=draft.attempts + 1,
                    last_error=None,
                    requests=[*draft.requests, freeze(draft, draft.attempts + 1)],
                ),
            )
            return claimed, version, previous

    def finish(
        self, chapter_id: str, draft_id: str, segment: DraftSegment, reply: str | None = None
    ) -> ChapterDraft:
        from aiwebnovel.writing_jobs.transaction import settle

        with self._transaction(write=True) as session:
            record = self._record(session, chapter_id, draft_id)
            draft = ChapterDraft.model_validate(record.payload)
            if draft.status != "running":
                raise ChapterDraftConflict
            settle(session, draft.id, segment.characters)
            items = draft.segments.copy()
            order = layout(draft)
            if draft.rewrite_index is None:
                items.append(segment)
                order.append(segment.index)
            else:
                index = draft.rewrite_index
                items[index] = items[index].model_copy(
                    update={
                        "suggestion": segment.text,
                        "suggestion_attempt": segment.attempt,
                    }
                )
            updated = _changed(
                draft,
                segments=items,
                segment_order=order,
                requests=[
                    *draft.requests[:-1],
                    draft.requests[-1].model_copy(
                        update={"reply": segment.text if reply is None else reply}
                    ),
                ],
                rewrite_index=None,
                rewrite_instruction="",
                generated_characters=draft.generated_characters + segment.characters,
            )
            updated = _changed(updated, status="ready" if has_quota(updated) else "exhausted")
            return self._write(record, updated)[0]

    def bind_target(self, chapter_id: str, draft_id: str, target_id: str) -> None:
        """Remember the review target frozen from the draft's output; text is untouched."""
        with self._transaction(write=True) as session:
            record = self._record(session, chapter_id, draft_id)
            draft = ChapterDraft.model_validate(record.payload)
            if draft.review_target_id == target_id:
                return
            if draft.review_target_id is not None:
                raise ChapterDraftConflict
            self._write(record, _changed(draft, review_target_id=target_id))

    def fail(self, chapter_id: str, draft_id: str, failure: DraftFailure) -> ChapterDraft:
        """Stop the draft; the request may have been billed, so its quota stays used."""
        from aiwebnovel.writing_jobs.transaction import settle

        with self._transaction(write=True) as session:
            record = self._record(session, chapter_id, draft_id)
            draft = ChapterDraft.model_validate(record.payload)
            settle(session, draft.id, None)
            updated = _changed(
                draft,
                status="failed",
                failures=[*draft.failures, failure],
                last_error=failure.error,
            )
            return self._write(record, updated)[0]

    def release_unsent(
        self, chapter_id: str, draft_id: str, previous: DraftStatus, error: str
    ) -> ChapterDraft:
        """Refused locally before sending: the request is returned, nothing was charged."""
        from aiwebnovel.writing_jobs.transaction import settle

        with self._transaction(write=True) as session:
            record = self._record(session, chapter_id, draft_id)
            draft = ChapterDraft.model_validate(record.payload)
            settle(session, draft.id, None, unsent=True)
            updated = _changed(
                draft,
                status=previous,
                attempts=draft.attempts - 1,
                requests=draft.requests[:-1],
                last_error=error,
            )
            return self._write(record, updated)[0]

    def recover_interrupted(self) -> None:
        """A send interrupted by a restart is failed, never resent automatically."""
        from aiwebnovel.writing_jobs.transaction import settle

        with self._transaction(write=True) as session:
            for record in session.scalars(
                select(ChapterDraftRecord).where(
                    func.json_extract(ChapterDraftRecord.payload, "$.status") == "running"
                )
            ):
                draft = ChapterDraft.model_validate(record.payload)
                settle(session, draft.id, None)
                failure = DraftFailure(
                    attempt=max(1, draft.attempts), error="AIProviderInterrupted", at=_now()
                )
                self._write(
                    record,
                    _changed(
                        draft,
                        status="failed",
                        failures=[*draft.failures, failure],
                        last_error=failure.error,
                    ),
                )

    # ------------------------------------------------------------------ adoption

    def adopt(
        self,
        chapter_id: str,
        draft_id: str,
        confirmation: AdoptChapterDraft,
    ) -> tuple[ChapterDraft, int]:
        with self._transaction(write=True) as session:
            record = self._record(session, chapter_id, draft_id)
            draft = ChapterDraft.model_validate(record.payload)
            idempotency_key = confirmation.idempotency_key
            # Check the entire operation before replaying its original receipt, even
            # after later edits. Never reinterpret the original "all" on retry.
            receipt = next(
                (item for item in draft.receipts if item.idempotency_key == idempotency_key),
                None,
            )
            if receipt is not None:
                if confirmation != receipt.confirmation:
                    raise ChapterDraftConflict
                return draft, record.version
            if (
                draft.status == "running"
                or draft.rewrite_index is not None
                or confirmation.project_id != draft.project_id
                or confirmation.chapter_id != chapter_id
                or confirmation.draft_id != draft_id
                or confirmation.expected_version != record.version
                or confirmation.expected_revision_id != draft.current_revision_id
            ):
                raise ChapterDraftConflict
            chosen = confirmation.segment_indexes
            if not chosen or chosen != [i for i in pending_ids(draft) if i in chosen]:
                raise ChapterDraftInvalid
            if confirmation.segment_hashes != [
                segment_hash(draft.segments[i]) for i in chosen
            ] or any(s.suggestion is not None for s in draft.segments):
                raise ChapterDraftConflict
            chapter = load_workflow_chapter(session, chapter_id)
            # A hand edit since the draft's revision refuses adoption; the draft is kept.
            _check_head(session, chapter, draft)
            # The author's edit is adopted instead of the model's original text.
            texts = [segment_text(draft.segments[index]) for index in chosen]
            content = str(chapter.current_revision.content)
            offset = len(content) + (2 if content else 0)
            content += ("\n\n" if content else "") + "\n\n".join(texts)
            result = adopt_workflow_content(session, chapter, content, draft.current_version)
            revision_id = str(result.head.revision_id)
            version = int(result.chapter.concurrency_version)
            edited = []
            for index, text in zip(chosen, texts, strict=True):
                item = draft.segments[index]
                if item.edited_text is not None and item.edited_text != item.text:
                    edited.append(
                        {
                            "index": index,
                            "candidate": item.text,
                            "adopted": text,
                            "offset": offset,
                            "model": item.model,
                            "edited_at": item.edited_at,
                        }
                    )
                offset += len(text) + 2
            if edited:
                for listener in self.adoption_listeners:
                    listener(
                        session,
                        {
                            "project_id": draft.project_id,
                            "chapter_id": chapter_id,
                            "draft_id": draft_id,
                            "revision_id": revision_id,
                            "mode": draft.mode,
                            "scene": draft.action_brief,
                            "team_task_id": draft.team_task_id,
                            "segments": edited,
                        },
                    )
            segments = [
                item.model_copy(update={"status": "adopted", "adopted_revision_id": revision_id})
                if item.index in chosen
                else item
                for item in draft.segments
            ]
            updated = _changed(
                draft,
                segments=[item.model_dump() for item in segments],
                receipts=[
                    *(item.model_dump() for item in draft.receipts),
                    DraftReceipt(
                        idempotency_key=idempotency_key,
                        segment_indexes=chosen,
                        revision_id=revision_id,
                        version=version,
                        adopted_at=_now(),
                        confirmation=confirmation,
                    ).model_dump(),
                ],
                current_revision_id=revision_id,
                current_version=version,
            )
            return self._write(record, mark_dependencies(draft, updated))

    # ------------------------------------------------------------------ author changes

    def change_segment(
        self,
        chapter_id: str,
        draft_id: str,
        index: int,
        expected_version: int,
        action: SegmentAction,
        text: str | None,
        split_at: int | None,
    ) -> tuple[ChapterDraft, int]:
        """Edit, discard or restore one segment; quota already used is never returned."""
        with self._transaction(write=True) as session:
            record = self._record(session, chapter_id, draft_id)
            if record.version != expected_version:
                raise ChapterDraftConflict
            draft = ChapterDraft.model_validate(record.payload)
            if draft.status == "running":
                raise ChapterDraftConflict
            edited = change(draft, index, action, text, split_at, _now())
            return self._write(record, _changed(edited))
