"""F05 extension: a bounded, author-confirmed whole-chapter candidate draft (``chapter_draft``).

Preparation freezes the chapter's saved revision, the labelled writing context and the quota
without any model request. Each explicit send generates at most the number of segments the
author confirmed, one metered request at a time, and stops at the first failure, refusal or
exhausted quota; nothing is retried automatically. Earlier segments of this draft reach the
next request only as "本次候选稿" context, never as facts and never in any other task.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from aiwebnovel.ai_writing.application.context import ChapterWritingContextBuilder
from aiwebnovel.ai_writing.application.models import GeneratedText, SelectionManifest
from aiwebnovel.ai_writing.application.selection import SelectionVerifier
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot, WorkflowProvider
from aiwebnovel.ai_writing.chapter_draft_editor import layout, segment_hash
from aiwebnovel.ai_writing.chapter_draft_messages import messages, thaw
from aiwebnovel.ai_writing.chapter_draft_models import (
    EVIDENCE_LIMIT,
    MAX_SEGMENT_EDIT_CHARACTERS,
    SEGMENT_MIN_CHARACTERS,
    AdoptChapterDraft,
    ChapterDraft,
    ChapterDraftConflict,
    ChapterDraftConsentRequired,
    ChapterDraftInvalid,
    ChapterDraftSummary,
    ChapterDraftView,
    DraftFailure,
    DraftSegment,
    DraftStatus,
    FrozenContext,
    SegmentAction,
    has_quota,
    remaining,
    step_upper,
)
from aiwebnovel.ai_writing.errors import AIContextChanged, AIProviderUnavailable
from aiwebnovel.ai_writing.scene_goal import SceneTargetRecord
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.application.queries import GetChapterContentQuery
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.novel_structure.identifiers import ChapterId
from aiwebnovel.story_memory.models import snapshot_model
from aiwebnovel.usage.attribution import usage_attribution
from aiwebnovel.usage.budget import BudgetRefused, SendEstimate

Estimator = Callable[..., SendEstimate]


class ChapterDraftStore(Protocol):
    def get(self, chapter_id: str, draft_id: str) -> tuple[ChapterDraft, int]: ...

    def list_recent(self, chapter_id: str, limit: int) -> tuple[tuple[ChapterDraft, int], ...]: ...

    def create(self, draft: ChapterDraft) -> tuple[ChapterDraft, int]: ...

    def claim(
        self, chapter_id: str, draft_id: str, expected_version: int | None
    ) -> tuple[ChapterDraft, int, DraftStatus]: ...

    def finish(self, chapter_id: str, draft_id: str, segment: DraftSegment) -> ChapterDraft: ...

    def fail(self, chapter_id: str, draft_id: str, failure: DraftFailure) -> ChapterDraft: ...

    def release_unsent(
        self, chapter_id: str, draft_id: str, previous: DraftStatus, error: str
    ) -> ChapterDraft: ...

    def recover_interrupted(self) -> None: ...

    def adopt(
        self,
        chapter_id: str,
        draft_id: str,
        confirmation: AdoptChapterDraft,
    ) -> tuple[ChapterDraft, int]: ...

    def change_segment(
        self,
        chapter_id: str,
        draft_id: str,
        index: int,
        expected_version: int,
        action: SegmentAction,
        text: str | None,
        split_at: int | None,
    ) -> tuple[ChapterDraft, int]: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _count(text: str) -> int:
    return sum(not character.isspace() for character in text)


def _view(draft: ChapterDraft, version: int) -> ChapterDraftView:
    requests, characters = remaining(draft)
    data = draft.model_dump(exclude={"context", "base_version"})
    return ChapterDraftView.model_validate(
        {
            **data,
            "version": version,
            "segment_order": layout(draft),
            "segment_hashes": [segment_hash(item) for item in draft.segments],
            "request_context": "小说上下文:\n" + draft.context.text,
            "remaining_requests": requests,
            "remaining_characters": characters,
            "can_send": not draft.source_warning
            and draft.status in ("ready", "failed")
            and has_quota(draft)
            and not any(s.suggestion is not None for s in draft.segments),
            "included_sources": draft.context.included_sources,
            "omitted_sources": draft.context.omitted_sources,
            "method_notes": draft.context.method_notes,
            "context_truncated": draft.context.truncated,
            "selection": draft.context.selection,
            "next_request_preview": "\n\n".join(
                f"[{item.role}]\n{item.content}" for item in messages(draft)
            ),
        }
    )


def _summary(draft: ChapterDraft, version: int) -> ChapterDraftSummary:
    return ChapterDraftSummary(
        id=draft.id,
        version=version,
        status=draft.status,
        segments=len(draft.segments),
        adopted=sum(item.status == "adopted" for item in draft.segments),
        discarded=sum(item.status == "discarded" for item in draft.segments),
        edited=sum(item.edited_text is not None for item in draft.segments),
        generated_characters=draft.generated_characters,
        writing_job_id=draft.writing_job_id,
        scene_target=draft.scene_target,
        created_at=draft.created_at,
    )


class ChapterDraftService:
    def __init__(
        self,
        store: ChapterDraftStore,
        context_builder: ChapterWritingContextBuilder,
        structure: NovelStructureQueryService,
        provider: WorkflowProvider,
        model_reader: Callable[[str | None], ModelSnapshot],
        estimator: Estimator,
    ) -> None:
        self._store = store
        self._context_builder = context_builder
        self._structure = structure
        self._provider = provider
        self._models = model_reader
        self._estimator = estimator
        self.selection_verifier: SelectionVerifier | None = None

    # ------------------------------------------------------------------ preparation

    def prepare(
        self,
        chapter_id: str,
        *,
        profile_id: str,
        instruction: str = "",
        max_segments: int = 10,
        max_output_characters: int = 3000,
        writing_job_id: str | None = None,
        scene_id: str | None = None,
        scene_version: str | None = None,
        story_event_id: str | None = None,
        branch_id: str | None = None,
    ) -> ChapterDraftView:
        """Freeze the chapter's saved revision, context and quota; never calls a model."""
        chapter_id = str(ChapterId.parse(chapter_id))
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", profile_id) or (scene_id is None) != (
            scene_version is None
        ):
            raise ChapterDraftInvalid
        before = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        context = self._context_builder.build(
            chapter_id,
            scene_id,
            scene_version,
            story_event_id=story_event_id,
            branch_id=branch_id,
        )
        after = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        if before.current_revision_id != after.current_revision_id:
            raise AIContextChanged
        manifest = asdict(context.manifest)
        now = _now()
        draft = ChapterDraft(
            id=str(uuid4()),
            project_id="",  # Filled from the chapter inside the creating transaction.
            chapter_id=chapter_id,
            status="ready",
            model=snapshot_model(self._models(profile_id)),
            instruction=instruction,
            max_segments=max_segments,
            max_output_characters=max_output_characters,
            attempts=0,
            generated_characters=0,
            base_revision_id=before.current_revision_id,
            base_version=before.concurrency_version,
            current_revision_id=before.current_revision_id,
            current_version=before.concurrency_version,
            context=FrozenContext(
                dependencies=[
                    [item.source, key, rev]
                    for item in context.manifest.sources
                    if item.source in ("previous_chapter", "story_memory", "scene_goal")
                    and item.omitted_reason is None
                    for key, rev in item.references
                ],
                text=context.text,
                sha256=hashlib.sha256(context.text.encode()).hexdigest(),
                included_sources=list(manifest["included_sources"]),
                omitted_sources=list(manifest["omitted_sources"]),
                method_notes=[
                    item.omitted_reason or item.reason
                    for item in context.manifest.sources
                    if item.source == "writing_rules"
                ],
                truncated=bool(manifest["truncated"]),
                character_count=int(manifest["character_count"]),
                selection=manifest.get("selection"),
            ),
            writing_job_id=writing_job_id,
            scene_target=SceneTargetRecord.of(context.scene_target),
            created_at=now,
            updated_at=now,
        )
        return _view(*self._store.create(draft))

    def get(self, chapter_id: str, draft_id: str) -> ChapterDraftView:
        return _view(*self._store.get(str(ChapterId.parse(chapter_id)), draft_id))

    def list_drafts(self, chapter_id: str) -> list[ChapterDraftSummary]:
        return [
            _summary(item, version)
            for item, version in self._store.list_recent(str(ChapterId.parse(chapter_id)), 20)
        ]

    def estimate(self, chapter_id: str, draft_id: str) -> SendEstimate:
        """Conservative cost of the next segment request; sends nothing."""
        chapter_id = str(ChapterId.parse(chapter_id))
        draft, _ = self._store.get(chapter_id, draft_id)
        return self._estimator(
            chapter_id=chapter_id,
            project_id=None,
            task_id=draft.id,
            profile_id=str(draft.model["id"]),
            messages=messages(draft),
        )

    # ------------------------------------------------------------------ explicit send

    @staticmethod
    def _model(draft: ChapterDraft) -> ModelSnapshot:
        return ModelSnapshot(
            id=str(draft.model["id"]),
            name=str(draft.model["name"]),
            kind=str(draft.model["kind"]),
            base_url=str(draft.model["base_url"]),
            model=str(draft.model["model"]),
            max_output_tokens=int(draft.model["max_output_tokens"]),
        )

    def _one(self, chapter_id: str, draft_id: str, expected_version: int | None) -> ChapterDraft:
        draft, _, previous = self._store.claim(chapter_id, draft_id, expected_version)
        limit = step_upper(draft)
        model = self._model(draft)
        try:
            with usage_attribution("chapter_draft", draft.id, chapter_id=chapter_id):
                generated = self._provider(model.id, thaw(draft, draft.requests[-1]), limit, model)
        except BudgetRefused:
            # Refused locally before sending: the request is returned, nothing was charged.
            self._store.release_unsent(chapter_id, draft_id, previous, "BudgetRefused")
            raise
        except Exception as error:
            # No exception text or provider response is kept: either may contain secrets.
            code = (
                type(error).__name__ if isinstance(error, DomainError) else "AIProviderUnavailable"
            )
            self._store.fail(
                chapter_id,
                draft_id,
                DraftFailure(attempt=draft.attempts, error=code, at=_now()),
            )
            if isinstance(error, DomainError):
                raise
            raise AIProviderUnavailable from None
        text = generated.text if type(generated) is GeneratedText else ""
        count = _count(text)
        minimum = 1 if draft.rewrite_index is not None else SEGMENT_MIN_CHARACTERS
        if not minimum <= count <= limit or len(text) > MAX_SEGMENT_EDIT_CHARACTERS:
            # The wrong-length reply is kept as evidence; the draft stops here.
            return self._store.fail(
                chapter_id,
                draft_id,
                DraftFailure(
                    attempt=draft.attempts,
                    error="ChapterDraftOutputInvalid",
                    evidence=text[:EVIDENCE_LIMIT],
                    evidence_truncated=len(text) > EVIDENCE_LIMIT,
                    at=_now(),
                ),
            )
        return self._store.finish(
            chapter_id,
            draft_id,
            DraftSegment(
                index=len(draft.segments),
                attempt=draft.attempts,
                text=text,
                characters=count,
                model=generated.model,
            ),
        )

    def send(
        self,
        chapter_id: str,
        draft_id: str,
        expected_version: int,
        cloud_consent: bool,
        segments: int = 1,
    ) -> ChapterDraftView:
        """Generate up to ``segments`` segments in order; stop at the first problem."""
        chapter_id = str(ChapterId.parse(chapter_id))
        draft, version = self._store.get(chapter_id, draft_id)
        if version != expected_version:
            raise ChapterDraftConflict
        if draft.model["kind"] == "cloud" and not cloud_consent:
            raise ChapterDraftConsentRequired
        if draft.rewrite_index is not None and segments != 1:
            raise ChapterDraftInvalid
        if self.selection_verifier is not None and draft.context.selection is not None:
            # P1-04: each selected record must still be the frozen version.
            self.selection_verifier(
                chapter_id, SelectionManifest.from_payload(draft.context.selection)
            )
        produced = 0
        expected = expected_version
        while produced < segments:
            try:
                draft = self._one(chapter_id, draft_id, expected)
            except DomainError:
                # Refusal, stale chapter or provider failure: the failure is recorded on the
                # draft; segments already produced by this send are kept for the author.
                if produced == 0:
                    raise
                break
            # A claim and a successful finish advance one version each. Never
            # continue this batch on another page's intervening author changes.
            expected += 2
            if draft.status != "ready":
                break  # Failed (evidence kept, no automatic retry) or quota exhausted.
            produced += 1
        return self.get(chapter_id, draft_id)

    # ------------------------------------------------------------------ adoption

    def adopt(
        self,
        chapter_id: str,
        draft_id: str,
        confirmation: AdoptChapterDraft,
    ) -> ChapterDraftView:
        chapter_id = str(ChapterId.parse(chapter_id))
        return _view(*self._store.adopt(chapter_id, draft_id, confirmation))

    # ------------------------------------------------------------------ author changes

    def change_segment(
        self,
        chapter_id: str,
        draft_id: str,
        index: int,
        expected_version: int,
        action: SegmentAction,
        text: str | None = None,
        split_at: int | None = None,
    ) -> ChapterDraftView:
        """Edit, discard or restore one pending segment; no model request, no chapter write."""
        chapter_id = str(ChapterId.parse(chapter_id))
        return _view(
            *self._store.change_segment(
                chapter_id, draft_id, index, expected_version, action, text, split_at
            )
        )

    def recover_interrupted(self) -> None:
        """Call once during exclusive application startup, never per request."""
        self._store.recover_interrupted()
