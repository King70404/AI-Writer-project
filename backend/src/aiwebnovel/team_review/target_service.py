"""P2-01 review targets: freeze what is reviewed, and say whether it is still the draft.

Building a target reads each source through its owning service (stepwise runs and chapter
drafts) or a read-only adapter (external handoffs) and never calls a model, never writes
manuscript text and never changes a candidate. A target is frozen only while its baseline
(the chapter revision the candidate continues or replaces) is the saved revision and every
piece is still pending; adopted, discarded or merged pieces cannot be reviewed as drafts.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from aiwebnovel.ai_writing.application.workflow_models import WorkflowRun
from aiwebnovel.ai_writing.chapter_draft_editor import layout, segment_hash
from aiwebnovel.ai_writing.chapter_draft_models import ChapterDraft, segment_text
from aiwebnovel.ai_writing.scene_goal import SceneTargetRecord
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.application.models import ChapterContentSnapshot
from aiwebnovel.team_review.target_models import (
    CONTEXT_AFTER,
    CONTEXT_BEFORE,
    KIND_LABELS,
    MAX_TARGET_CHARACTERS,
    PIECE_SEPARATOR,
    FreezeTarget,
    ReviewTarget,
    ReviewTargetChanged,
    ReviewTargetInvalid,
    ReviewTargetList,
    ReviewTargetNotFound,
    ReviewTargetView,
    TargetContext,
    TargetKind,
    TargetOption,
    TargetOptions,
    TargetPiece,
    TargetSelection,
    TargetSource,
    fingerprint,
    non_whitespace,
    sha256,
)
from aiwebnovel.team_review.target_sources import HandoffSnapshot

_GUARDED = ("story_memory", "previous_chapter", "scene_goal")
LIST_LIMIT = 50


class TargetRepository(Protocol):
    def get(self, project_id: str, chapter_id: str, target_id: str) -> ReviewTarget: ...

    def list(self, project_id: str, chapter_id: str, limit: int) -> list[ReviewTarget]: ...

    def add(
        self, target: ReviewTarget, validate: Callable[[], None]
    ) -> tuple[ReviewTarget, bool]: ...


@dataclass(slots=True)
class _Piece:
    key: str
    label: str
    origin: Literal["manuscript", "model", "author_edit", "external"]
    version: str
    text: str
    source_offset: int | None = None
    paragraph_base: int = 0


@dataclass(slots=True)
class _Built:
    kind: TargetKind
    label: str
    source_id: str | None
    item_ids: list[str]
    baseline_revision_id: str
    baseline_version: int
    pieces: list[_Piece]
    context: TargetContext
    range_utf16: tuple[int, int] | None = None
    truncated: bool = False
    selection: TargetSelection | None = None
    protected: list[str] = field(default_factory=list)
    protection_note: str = ""
    scene_target: SceneTargetRecord | None = None
    sources: list[TargetSource] = field(default_factory=list)
    method_notes: list[str] = field(default_factory=list)
    selection_manifest: dict[str, Any] | None = None
    generated_by: list[str] = field(default_factory=list)
    # Reasons the target cannot be reviewed as the current draft.
    problems: list[str] = field(default_factory=list)
    dependency_note: str | None = None

    def text(self) -> str:
        return PIECE_SEPARATOR.join(piece.text for piece in self.pieces)

    def fingerprint(self) -> str:
        return fingerprint(
            {
                "kind": self.kind,
                "source_id": self.source_id,
                "baseline": self.baseline_revision_id,
                "range": list(self.range_utf16) if self.range_utf16 else None,
                "pieces": [[p.key, p.version, sha256(p.text)] for p in self.pieces],
                "selection": None if self.selection is None else self.selection.model_dump(),
                "protected": self.protected,
                "scene": None if self.scene_target is None else self.scene_target.scene_version,
            }
        )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _utf16_to_index(text: str, offset: int) -> int:
    """Code point index of a UTF-16 offset; refuses an offset inside a surrogate pair."""
    units = 0
    for index, character in enumerate(text):
        if units == offset:
            return index
        units += 2 if ord(character) > 0xFFFF else 1
        if units > offset:
            raise ReviewTargetInvalid
    if units == offset:
        return len(text)
    raise ReviewTargetInvalid


def _context(content: str, start: int, end: int, original: str | None = None) -> TargetContext:
    before_from = max(0, start - CONTEXT_BEFORE)
    after_to = min(len(content), end + CONTEXT_AFTER)
    return TargetContext(
        before=content[before_from:start],
        before_truncated=before_from > 0,
        after=content[end:after_to],
        after_truncated=after_to < len(content),
        original=original,
    )


def _paragraphs_before(content: str, offset: int) -> int:
    return sum(1 for line in content[:offset].split("\n")[:-1] if line.strip())


def _status_label(status: str) -> str:
    return {"adopted": "已采用", "discarded": "已丢弃", "merged": "已合并到其他段"}.get(
        status, status
    )


class ReviewTargetService:
    def __init__(
        self,
        repository: TargetRepository,
        chapter_reader: Callable[[str], ChapterContentSnapshot],
        run_reader: Callable[[str, str], WorkflowRun],
        run_lister: Callable[[str], Sequence[WorkflowRun]],
        draft_reader: Callable[[str, str], tuple[ChapterDraft, int]],
        draft_lister: Callable[[str, int], Sequence[tuple[ChapterDraft, int]]],
        handoff_reader: Callable[[str], list[HandoffSnapshot]],
        dependency_checker: Callable[[str, Iterable[tuple[str, str, str]]], bool],
    ) -> None:
        self._repository = repository
        self._chapter = chapter_reader
        self._run = run_reader
        self._runs = run_lister
        self._draft = draft_reader
        self._drafts = draft_lister
        self._handoffs = handoff_reader
        self._dependencies_current = dependency_checker

    # ------------------------------------------------------------------ building

    def _baseline(self, built: _Built, chapter: ChapterContentSnapshot) -> None:
        if chapter.current_revision_id != built.baseline_revision_id:
            built.problems.append(
                "正文已在候选准备后修改或已采用其他内容，候选所接续的基线不是当前正文"
            )

    def _manuscript(
        self, chapter: ChapterContentSnapshot, start: int | None, end: int | None
    ) -> _Built:
        content = chapter.content
        if (start is None) != (end is None):
            raise ReviewTargetInvalid
        truncated = False
        if start is None or end is None:
            first, last = max(0, len(content) - MAX_TARGET_CHARACTERS), len(content)
            truncated = first > 0
            utf16 = None
        else:
            if end <= start:
                raise ReviewTargetInvalid
            first, last = _utf16_to_index(content, start), _utf16_to_index(content, end)
            utf16 = (start, end)
            if last - first > MAX_TARGET_CHARACTERS:
                raise ReviewTargetInvalid
        text = content[first:last]
        if not text.strip():
            raise ReviewTargetInvalid
        whole = utf16 is None and not truncated
        return _Built(
            kind="manuscript",
            label="已保存正文"
            + ("(全文)" if whole else "(末尾 24000 字)" if truncated else "(选定范围)"),
            source_id=None,
            item_ids=[],
            baseline_revision_id=chapter.current_revision_id,
            baseline_version=chapter.concurrency_version,
            pieces=[
                _Piece(
                    "chapter",
                    "已保存正文",
                    "manuscript",
                    chapter.current_revision_id,
                    text,
                    first,
                    _paragraphs_before(content, first),
                )
            ],
            context=_context(content, first, last),
            range_utf16=utf16 if utf16 is not None else None,
            truncated=truncated,
        )

    @staticmethod
    def _run_sources(run: WorkflowRun) -> tuple[list[TargetSource], list[tuple[str, str, str]]]:
        manifest = run.context.manifest
        sources = [
            TargetSource(
                name=item.source,
                included=item.omitted_reason is None,
                references=[[key, rev] for key, rev in item.references][:200],
                note=(item.omitted_reason or item.reason)[:500],
            )
            for item in manifest.sources
        ][:100]
        refs = [
            (item.source, key, rev)
            for item in manifest.sources
            if item.source in _GUARDED and item.omitted_reason is None
            for key, rev in item.references
        ]
        return sources, refs

    def _run_dependency_note(
        self, run: WorkflowRun, refs: list[tuple[str, str, str]]
    ) -> str | None:
        manifest = run.context.manifest
        if (
            not set(_GUARDED)
            .intersection(manifest.included_sources)
            .issubset({kind for kind, _, _ in refs})
        ):
            return "候选未记录完整来源，无法核实所依据的前文与事实"
        if not self._dependencies_current(run.chapter_id, refs):
            return "候选所依据的前文章节、已确认事实或本场目标已变化，采用前需核对"
        return None

    def _from_run(
        self, chapter: ChapterContentSnapshot, run: WorkflowRun, item_ids: list[str]
    ) -> _Built:
        rewrite = run.operation == "rewrite"
        candidates = sorted(run.candidates, key=lambda item: item.sequence)
        by_id = {item.candidate_id: item for item in candidates}
        if item_ids:
            if len(set(item_ids)) != len(item_ids) or any(i not in by_id for i in item_ids):
                raise ReviewTargetInvalid
            chosen = [by_id[i] for i in item_ids]
        else:
            chosen = [item for item in candidates if item.status == "pending"]
            if not chosen:
                raise ReviewTargetChanged(["该任务没有待采用的候选"])
        if rewrite and len(chosen) != 1:
            raise ReviewTargetInvalid
        problems: list[str] = []
        pieces = []
        for item in chosen:
            if item.status != "pending":
                problems.append(f"第 {item.sequence} 个候选{_status_label(item.status)}")
            edit = item.latest_edit
            pieces.append(
                _Piece(
                    f"candidate:{item.candidate_id}",
                    f"第 {item.sequence} 个候选" + ("(作者修改版)" if edit else ""),
                    "author_edit" if edit else "model",
                    edit.edit_id if edit else "original",
                    edit.text if edit else item.text,
                )
            )
        sources, refs = self._run_sources(run)
        content = chapter.content
        selection = None
        protected: list[str] = []
        note = ""
        if rewrite:
            assert run.selection_start is not None and run.selection_end is not None
            original = run.selected_text
            same = chapter.current_revision_id == run.current_revision_id
            try:
                first = _utf16_to_index(content, run.selection_start) if same else 0
                last = _utf16_to_index(content, run.selection_end) if same else 0
            except ReviewTargetInvalid:
                first = last = 0
            selection = TargetSelection(
                start_utf16=run.selection_start,
                end_utf16=run.selection_end,
                start=first,
                end=last,
                mode=run.rewrite_mode,
                instruction=run.instruction[:4000],
            )
            context = (
                _context(content, first, last, original)
                if same and content[first:last] == original
                else TargetContext(
                    before="",
                    before_truncated=False,
                    after="",
                    after_truncated=False,
                    original=original,
                )
            )
            protected = [run.protected_text] if run.protected_text else []
            note = "只替换选区;选区外正文须逐字不变" + (
                "，候选须原样保留受保护片段" if protected else ""
            )
            label = "选区新稿"
        else:
            context = _context(content, len(content), len(content))
            label = f"逐段候选({len(pieces)} 段)"
        built = _Built(
            kind="selection_rewrite" if rewrite else "segment_candidate",
            label=label,
            source_id=run.run_id,
            item_ids=[item.candidate_id for item in chosen],
            baseline_revision_id=run.current_revision_id,
            baseline_version=run.current_version,
            pieces=pieces,
            context=context,
            selection=selection,
            protected=protected,
            protection_note=note,
            scene_target=SceneTargetRecord.of(run.scene_target),
            sources=sources,
            method_notes=[],
            selection_manifest=(
                None
                if run.context.manifest.selection is None
                else _plain(run.context.manifest.selection)
            ),
            generated_by=sorted({item.model for item in chosen})[:20],
            problems=problems,
            dependency_note=self._run_dependency_note(run, refs),
        )
        self._baseline(built, chapter)
        return built

    def _from_draft(
        self, chapter: ChapterContentSnapshot, draft: ChapterDraft, item_ids: list[str]
    ) -> _Built:
        order = layout(draft)
        if item_ids:
            try:
                indexes = [int(value) for value in item_ids]
            except ValueError:
                raise ReviewTargetInvalid from None
            if len(set(indexes)) != len(indexes) or any(i not in order for i in indexes):
                raise ReviewTargetInvalid
            # Keep the draft's own layout order, whatever order the request listed.
            indexes = [i for i in order if i in set(indexes)]
        else:
            indexes = [
                i
                for i in order
                if draft.segments[i].status == "pending" and draft.segments[i].suggestion is None
            ]
            if not indexes:
                raise ReviewTargetChanged(["该整章候选稿没有待采用的段落"])
        problems: list[str] = []
        pieces = []
        for position, index in enumerate(indexes, start=1):
            segment = draft.segments[index]
            if segment.status != "pending":
                problems.append(f"第 {index + 1} 段{_status_label(segment.status)}")
            edited = segment.edited_text is not None
            pieces.append(
                _Piece(
                    f"segment:{index}",
                    f"第 {position} 段(稿内编号 {index + 1}"
                    + ("，作者修改" if edited else "")
                    + ")",
                    "author_edit" if edited else "model",
                    segment_hash(segment),
                    segment_text(segment),
                )
            )
        content = chapter.content
        context = draft.context
        built = _Built(
            kind="chapter_draft",
            label=f"整章候选稿({len(pieces)} 段)",
            source_id=draft.id,
            item_ids=[str(i) for i in indexes],
            baseline_revision_id=draft.current_revision_id,
            baseline_version=draft.current_version,
            pieces=pieces,
            context=_context(content, len(content), len(content)),
            protection_note=(
                "本稿已采用的段落已在正文中，不在审稿范围"
                if any(item.status == "adopted" for item in draft.segments)
                else ""
            ),
            scene_target=draft.scene_target,
            sources=[
                TargetSource(
                    name=name,
                    included=True,
                    references=[
                        [key, rev]
                        for kind, key, rev in (context.dependencies or [])
                        if kind == name
                    ][:200],
                )
                for name in context.included_sources[:50]
            ]
            + [TargetSource(name=name, included=False) for name in context.omitted_sources[:50]],
            method_notes=list(context.method_notes)[:100],
            selection_manifest=context.selection,
            generated_by=sorted({draft.segments[i].model for i in indexes})[:20],
            problems=problems,
            dependency_note=draft.source_warning,
        )
        self._baseline(built, chapter)
        return built

    def _from_handoff(
        self, chapter: ChapterContentSnapshot, handoff: HandoffSnapshot, item_ids: list[str]
    ) -> _Built:
        if len(item_ids) != 1:
            raise ReviewTargetInvalid
        candidate = next((c for c in handoff.candidates if c.id == item_ids[0]), None)
        if candidate is None:
            raise ReviewTargetInvalid
        selection = handoff.context.get("selection") or {}
        sources = [
            TargetSource(
                name=str(item.get("kind", "")),
                included=True,
                references=[[str(item.get("revision_id", "")), str(item.get("version", ""))]],
            )
            for item in handoff.context.get("sources") or ()
            if isinstance(item, dict)
        ][:100]
        if selection.get("include_manuscript"):
            sources.insert(
                0,
                TargetSource(
                    name="manuscript",
                    included=True,
                    references=[[handoff.chapter_id, handoff.base_revision]],
                ),
            )
        content = chapter.content
        built = _Built(
            kind="external_candidate",
            label="外部交回候选",
            source_id=handoff.id,
            item_ids=[candidate.id],
            baseline_revision_id=handoff.base_revision,
            baseline_version=handoff.base_version,
            pieces=[
                _Piece(
                    f"external:{candidate.id}",
                    "外部交回候选",
                    "external",
                    sha256(candidate.text),
                    candidate.text,
                )
            ],
            context=_context(content, len(content), len(content)),
            sources=sources,
            problems=["外部候选已采用"] if candidate.adopted else [],
            dependency_note=(
                "交接包冻结的资料或正文已变化，采用前需重新核对" if handoff.needs_recheck else None
            ),
        )
        self._baseline(built, chapter)
        return built

    def _build(
        self,
        chapter: ChapterContentSnapshot,
        kind: str,
        source_id: str | None,
        item_ids: list[str],
        start: int | None,
        end: int | None,
    ) -> _Built:
        if kind == "manuscript":
            if source_id is not None or item_ids:
                raise ReviewTargetInvalid
            return self._manuscript(chapter, start, end)
        if source_id is None or start is not None or end is not None:
            raise ReviewTargetInvalid
        try:
            if kind in ("segment_candidate", "selection_rewrite"):
                run = self._run(chapter.chapter_id, source_id)
                if (run.operation == "rewrite") != (kind == "selection_rewrite"):
                    raise ReviewTargetInvalid
                return self._from_run(chapter, run, item_ids)
            if kind == "chapter_draft":
                draft, _ = self._draft(chapter.chapter_id, source_id)
                return self._from_draft(chapter, draft, item_ids)
        except (ReviewTargetInvalid, ReviewTargetChanged):
            raise
        except DomainError:
            raise ReviewTargetNotFound from None
        if kind == "external_candidate":
            handoff = next(
                (item for item in self._handoffs(chapter.chapter_id) if item.id == source_id),
                None,
            )
            if handoff is None:
                raise ReviewTargetNotFound
            return self._from_handoff(chapter, handoff, item_ids)
        raise ReviewTargetInvalid

    @staticmethod
    def _compose(built: _Built) -> tuple[str, list[TargetPiece]]:
        text = built.text()
        if not text.strip() or len(text) > MAX_TARGET_CHARACTERS or len(built.pieces) > 100:
            raise ReviewTargetInvalid
        pieces = []
        offset = 0
        for piece in built.pieces:
            pieces.append(
                TargetPiece(
                    key=piece.key,
                    label=piece.label,
                    origin=piece.origin,
                    version=piece.version,
                    sha256=sha256(piece.text),
                    start=offset,
                    end=offset + len(piece.text),
                    source_offset=piece.source_offset,
                    paragraph_base=piece.paragraph_base,
                )
            )
            offset += len(piece.text) + len(PIECE_SEPARATOR)
        return text, pieces

    def _snapshot(self, chapter: ChapterContentSnapshot, built: _Built) -> ReviewTarget:
        text, pieces = self._compose(built)
        return ReviewTarget(
            id=str(uuid4()),
            project_id=chapter.project_id,
            chapter_id=chapter.chapter_id,
            kind=built.kind,
            label=built.label,
            source_id=built.source_id,
            item_ids=built.item_ids,
            range_start_utf16=None if built.range_utf16 is None else built.range_utf16[0],
            range_end_utf16=None if built.range_utf16 is None else built.range_utf16[1],
            baseline_revision_id=built.baseline_revision_id,
            baseline_version=built.baseline_version,
            text=text,
            truncated=built.truncated,
            characters=non_whitespace(text),
            pieces=pieces,
            context=built.context,
            selection=built.selection,
            protected=built.protected,
            protection_note=built.protection_note,
            scene_target=built.scene_target,
            sources=built.sources,
            method_notes=built.method_notes,
            selection_manifest=built.selection_manifest,
            generated_by=built.generated_by,
            fingerprint=built.fingerprint(),
            created_at=_now(),
        )

    # ------------------------------------------------------------------ public

    def options(self, chapter_id: str) -> TargetOptions:
        """What can be reviewed now; reading never freezes anything or calls a model."""
        chapter = self._chapter(chapter_id)
        built: list[_Built] = []
        if chapter.content.strip():
            built.append(self._manuscript(chapter, None, None))
        for run in self._runs(chapter_id):
            pending = [item for item in run.candidates if item.status == "pending"]
            if not pending:
                continue
            if run.operation == "rewrite":
                for item in sorted(pending, key=lambda c: c.sequence):
                    built.append(self._from_run(chapter, run, [item.candidate_id]))
            else:
                built.append(self._from_run(chapter, run, []))
        for draft, _ in self._drafts(chapter_id, 50):
            if any(s.status == "pending" and s.suggestion is None for s in draft.segments):
                full, _ = self._draft(chapter_id, draft.id)
                built.append(self._from_draft(chapter, full, []))
        for handoff in self._handoffs(chapter_id):
            for candidate in handoff.candidates:
                if not candidate.adopted:
                    built.append(self._from_handoff(chapter, handoff, [candidate.id]))
        items = []
        for entry in built:
            text = entry.text()
            items.append(
                TargetOption(
                    kind=entry.kind,
                    label=entry.label,
                    source_id=entry.source_id,
                    item_ids=entry.item_ids,
                    baseline_revision_id=entry.baseline_revision_id,
                    fingerprint=entry.fingerprint(),
                    characters=non_whitespace(text),
                    pieces=len(entry.pieces),
                    preview=text[:80],
                    problems=entry.problems,
                    dependency_note=entry.dependency_note,
                )
            )
        return TargetOptions(
            chapter_id=chapter.chapter_id, revision_id=chapter.current_revision_id, items=items
        )

    def freeze(self, chapter_id: str, request: FreezeTarget) -> tuple[ReviewTargetView, bool]:
        chapter = self._chapter(chapter_id)
        if chapter.current_revision_id != request.expected_revision_id:
            raise ReviewTargetChanged(["正文已变化，请刷新后核对"])
        built = self._build(
            chapter,
            request.kind,
            request.source_id,
            list(request.item_ids),
            request.start,
            request.end,
        )
        if built.problems:
            raise ReviewTargetChanged(built.problems)
        target = self._snapshot(chapter, built)
        if (
            request.expected_fingerprint is not None
            and request.expected_fingerprint != target.fingerprint
        ):
            raise ReviewTargetChanged(["候选在你查看后已变化，请刷新后核对"])

        def validate() -> None:
            again = self._chapter(chapter_id)
            rebuilt = self._build(
                again,
                request.kind,
                request.source_id,
                list(request.item_ids),
                request.start,
                request.end,
            )
            if rebuilt.problems or rebuilt.fingerprint() != target.fingerprint:
                raise ReviewTargetChanged(rebuilt.problems or ["候选在冻结时已变化"])

        stored, created = self._repository.add(target, validate)
        return self._view(stored, chapter), created

    def _status(
        self, target: ReviewTarget, chapter: ChapterContentSnapshot
    ) -> tuple[str, list[str], str | None]:
        if target.kind == "manuscript":
            # A saved-text target is the draft only while that revision is the saved one.
            if chapter.current_revision_id != target.baseline_revision_id:
                return "changed", ["正文已修改，旧意见不再是当前正文的结论"], None
            return "current", [], None
        if target.kind == "revision":
            # P2-06: a revised version is the draft exactly while the version it patched is.
            try:
                base = self._repository.get(
                    target.project_id, target.chapter_id, str(target.source_id)
                )
            except DomainError:
                return "changed", ["所返修的版本已不可读取"], None
            status, reasons, note = self._status(base, chapter)
            if status != "current":
                return "changed", [f"所返修的版本已改变: {item}" for item in reasons], note
            return "current", [], note
        try:
            built = self._build(
                chapter, target.kind, target.source_id, list(target.item_ids), None, None
            )
        except ReviewTargetChanged as error:
            return "changed", list(error.reasons), None
        except (ReviewTargetNotFound, ReviewTargetInvalid):
            return "changed", ["候选来源已不存在或无法读取"], None
        reasons = list(built.problems)
        if not reasons and built.fingerprint() != target.fingerprint:
            old = {piece.key: piece for piece in target.pieces}
            now = [(piece.key, sha256(piece.text), piece.label) for piece in built.pieces]
            for key, digest, label in now:
                if key in old and old[key].sha256 != digest:
                    reasons.append(f"{label}的有效文本已修改")
            if [key for key, _, _ in now] != [piece.key for piece in target.pieces]:
                reasons.append("候选段落的组成或顺序已改变")
            if not reasons:
                reasons.append("候选、保护范围或本场目标已改变")
        return ("changed" if reasons else "current"), reasons, built.dependency_note

    def _view(self, target: ReviewTarget, chapter: ChapterContentSnapshot) -> ReviewTargetView:
        status, reasons, note = self._status(target, chapter)
        return ReviewTargetView.model_validate(
            {
                **target.model_dump(),
                "status": status,
                "reasons": reasons,
                "dependency_note": note,
            }
        )

    def freeze_revision(
        self,
        chapter_id: str,
        base_id: str,
        revision_id: str,
        label: str,
        text: str,
        spans: Sequence[tuple[int, int, int]],
    ) -> ReviewTargetView:
        """P2-06: freeze a revision round's patched text as a new target (no model call).

        ``spans`` are the patches as (start, end, new length) in the base text, sorted and
        disjoint; pieces keep their order and keys, shifted by the patches before them. The
        new target copies the base's baseline, context, protection, scene goal and sources;
        it is current exactly while the base is current, and is never adopted here.
        """
        chapter = self._chapter(chapter_id)
        base = self._repository.get(chapter.project_id, chapter.chapter_id, base_id)
        if self._status(base, chapter)[0] != "current":
            raise ReviewTargetChanged(["所返修的版本已不是当前稿"])
        if not text.strip() or len(text) > MAX_TARGET_CHARACTERS:
            raise ReviewTargetInvalid
        pieces: list[TargetPiece] = []
        for piece in base.pieces:

            def shift(offset: int) -> int:
                return offset + sum(
                    length - (end - start) for start, end, length in spans if end <= offset
                )

            start, end = shift(piece.start), shift(piece.end)
            touched = any(piece.start <= a and b <= piece.end for a, b, _ in spans)
            inner = text[start:end]
            pieces.append(
                piece.model_copy(
                    update={
                        "origin": "revision" if touched else piece.origin,
                        "version": sha256(inner)[:16] if touched else piece.version,
                        "sha256": sha256(inner),
                        "start": start,
                        "end": end,
                        # Patched text is not the saved text: no chapter offsets.
                        "source_offset": None if touched else piece.source_offset,
                    }
                )
            )
        data = {
            "kind": "revision",
            "base": base.id,
            "base_fingerprint": base.fingerprint,
            "revision": revision_id,
            "text": text,
            "pieces": [item.model_dump() for item in pieces],
        }
        target = base.model_copy(
            update={
                "id": str(uuid4()),
                "kind": "revision",
                "label": label[:300],
                "source_id": base.id,
                "item_ids": [revision_id],
                "range_start_utf16": None,
                "range_end_utf16": None,
                "text": text,
                "characters": non_whitespace(text),
                "pieces": pieces,
                "fingerprint": fingerprint(data),
                "created_at": _now(),
            }
        )
        target = ReviewTarget.model_validate(target.model_dump())

        def validate() -> None:
            again = self._chapter(chapter_id)
            if self._status(base, again)[0] != "current":
                raise ReviewTargetChanged(["所返修的版本在冻结时已改变"])

        stored, _ = self._repository.add(target, validate)
        return self._view(stored, chapter)

    def get(self, chapter_id: str, target_id: str) -> ReviewTargetView:
        chapter = self._chapter(chapter_id)
        target = self._repository.get(chapter.project_id, chapter.chapter_id, target_id)
        return self._view(target, chapter)

    def list(self, chapter_id: str) -> ReviewTargetList:
        chapter = self._chapter(chapter_id)
        return ReviewTargetList(
            chapter_id=chapter.chapter_id,
            items=[
                self._view(item, chapter)
                for item in self._repository.list(
                    chapter.project_id, chapter.chapter_id, LIST_LIMIT
                )
            ],
        )


def _plain(value: object) -> dict[str, Any]:
    from dataclasses import asdict, is_dataclass

    assert is_dataclass(value) and not isinstance(value, type)
    return asdict(value)


__all__ = ["KIND_LABELS", "ReviewTargetService"]
