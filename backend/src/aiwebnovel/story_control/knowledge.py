"""P1-01 knowledge and belief records plus the read-only "who knows what, when" query.

Zero model requests. Characters are cut by *story time* (the event partial order in
``story_time``), the reader by *narrative order* (chapter position), and author plans are
never treated as story knowledge. When the order between a record and the asked moment is
not recorded, the answer is "unknown" rather than a guess, so a flashback told in a later
chapter never inherits what the character only learns later in story time.

``KnowledgeService.knowledge_at`` is the public entry point later context assembly
(P1-02/P1-04) is meant to call; this task does not wire it into any generation request.
"""

import builtins
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from aiwebnovel.story_control.knowledge_models import (
    MAX_PROPOSITIONS,
    MAX_STANCES,
    Alignment,
    EvidenceView,
    KnowledgeAtQuery,
    KnowledgeBoard,
    KnowledgeEntry,
    KnowledgeExclusions,
    KnowledgeHistory,
    KnowledgeInvalid,
    KnowledgeItem,
    KnowledgeKind,
    KnowledgeNotFound,
    KnowledgeRevision,
    KnowledgeSnapshot,
    Proposition,
    PropositionDocument,
    PropositionView,
    Stance,
    StanceDocument,
    StanceView,
)
from aiwebnovel.story_control.models import Event
from aiwebnovel.story_control.service import Layout, StoryControlService
from aiwebnovel.story_control.story_time import StoryOrder


class KnowledgeRepository(Protocol):
    def list(self, project_id: str) -> tuple[KnowledgeItem, ...]: ...

    def history(
        self, project_id: str, kind: str, entity_id: str
    ) -> builtins.list[KnowledgeRevision]: ...

    def save(
        self,
        item: KnowledgeItem,
        expected_version: int,
        validate: Callable[[tuple[KnowledgeItem, ...]], None],
    ) -> KnowledgeItem: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _of[T](items: Iterable[KnowledgeItem], kind: type[T]) -> list[T]:
    return [item for item in items if isinstance(item, kind)]


_POSITIVE = frozenset({"believes", "asserts"})
_NEGATIVE = frozenset({"disbelieves", "knows_false"})


def alignment(attitude: str, truth: str) -> Alignment:
    """How a stance relates to the author's objective truth (a lie told vs. a false belief)."""
    if attitude not in _POSITIVE | _NEGATIVE:
        return "not_applicable"
    if truth == "unknown":
        return "truth_unknown"
    holds_true = attitude in _POSITIVE
    return "matches_truth" if holds_true == (truth == "true") else "contradicts_truth"


class KnowledgeService:
    def __init__(self, repository: KnowledgeRepository, control: StoryControlService) -> None:
        self._repository = repository
        self._control = control

    # ------------------------------------------------------------------ helpers

    def _items(self, project_id: str) -> tuple[KnowledgeItem, ...]:
        return self._repository.list(project_id)

    def _confirmed_facts(self, project_id: str) -> set[str]:
        facts, _ = self._control._memory.project_facts(project_id)
        return {item.id for item in facts if item.status == "confirmed" and not item.stale}

    def _save[T: (Proposition, Stance)](
        self,
        project_id: str,
        entity_id: str | None,
        kind: type[T],
        expected_version: int,
        document: dict[str, object],
        validate: Callable[[tuple[KnowledgeItem, ...], T | None, T], None],
        limit: int,
        create_id: str | None = None,
    ) -> T:
        def previous_of(items: Iterable[KnowledgeItem]) -> T | None:
            current = next((item for item in _of(items, kind) if item.id == entity_id), None)
            if entity_id is not None and current is None:
                raise KnowledgeNotFound
            return current

        if (entity_id is None) != (expected_version == 0):
            raise KnowledgeInvalid
        previous = previous_of(self._items(project_id))
        now = _now()
        item = kind.model_validate(
            {
                **document,
                "id": entity_id or create_id or str(uuid4()),
                "revision_id": str(uuid4()),
                "project_id": project_id,
                "version": expected_version + 1,
                "created_at": now if previous is None else previous.created_at,
                "updated_at": now,
            }
        )

        def checked(items: tuple[KnowledgeItem, ...]) -> None:
            current = previous_of(items)
            if current is None and len(_of(items, kind)) >= limit:
                raise KnowledgeInvalid
            validate(items, current, item)

        checked(self._items(project_id))
        saved = self._repository.save(item, expected_version, checked)
        assert isinstance(saved, kind)
        return saved

    # ------------------------------------------------------------------ writes

    def _validate_proposition(
        self,
        items: tuple[KnowledgeItem, ...],
        previous: Proposition | None,
        proposition: Proposition,
    ) -> None:
        known = {item.id for item in _of(items, Proposition)}
        if proposition.id in proposition.contradicts_ids or any(
            item not in known for item in proposition.contradicts_ids
        ):
            raise KnowledgeInvalid
        changed_fact = previous is None or previous.fact_id != proposition.fact_id
        if (
            proposition.fact_id is not None
            and changed_fact
            and proposition.fact_id not in self._confirmed_facts(proposition.project_id)
        ):
            raise KnowledgeInvalid

    def save_proposition(
        self,
        project_id: str,
        proposition_id: str | None,
        data: PropositionDocument,
        expected_version: int,
        create_id: str | None = None,
    ) -> Proposition:
        # P1-07 closure adoption creates under a deterministic id, so a repeated adoption
        # can never write the same record twice (the id is refused once taken).
        if create_id is not None and proposition_id is not None:
            raise KnowledgeInvalid
        return self._save(
            project_id,
            proposition_id,
            Proposition,
            expected_version,
            data.model_dump(),
            self._validate_proposition,
            MAX_PROPOSITIONS,
            create_id,
        )

    def _validate_stance(
        self, items: tuple[KnowledgeItem, ...], previous: Stance | None, stance: Stance
    ) -> None:
        control = self._control
        project_id = stance.project_id
        layout = control._layout(project_id)
        propositions = {item.id: item for item in _of(items, Proposition)}
        proposition = propositions.get(stance.proposition_id)
        if proposition is None or (stance.status == "active" and proposition.status != "active"):
            raise KnowledgeInvalid
        control._require_characters(
            project_id,
            [
                item
                for item in (stance.character_id, stance.source_character_id)
                if item is not None
            ],
        )
        events = {item.id: item for item in control.list_events(project_id)}
        anchors = [item for item in (stance.start_event_id, stance.end_event_id) if item]
        if any(item not in events for item in anchors):
            raise KnowledgeInvalid
        unchanged_anchors = previous is not None and (
            previous.start_event_id,
            previous.end_event_id,
        ) == (stance.start_event_id, stance.end_event_id)
        if not unchanged_anchors and any(events[item].archived for item in anchors):
            raise KnowledgeInvalid
        if any(events[item].branch_id not in (None, stance.branch_id) for item in anchors):
            raise KnowledgeInvalid
        if stance.start_event_id is not None and stance.end_event_id is not None:
            order = StoryOrder(events.values())
            if order.at_or_before(stance.end_event_id, stance.start_event_id):
                raise KnowledgeInvalid
        for chapter_id in (stance.start_chapter_id, stance.end_chapter_id):
            control._require_chapter(layout, chapter_id)
        if (
            stance.start_chapter_id is not None
            and stance.end_chapter_id is not None
            and layout.index(stance.end_chapter_id) <= layout.index(stance.start_chapter_id)
        ):
            raise KnowledgeInvalid
        old = set() if previous is None else set(previous.evidence)
        for evidence in stance.evidence:
            if evidence not in old:
                control._require_evidence(
                    layout, evidence.chapter_id, evidence.chapter_revision_id, evidence.quote
                )

    def save_stance(
        self,
        project_id: str,
        stance_id: str | None,
        data: StanceDocument,
        expected_version: int,
        create_id: str | None = None,
    ) -> Stance:
        # P1-07 closure adoption creates under a deterministic id, so a repeated adoption
        # can never write the same record twice (the id is refused once taken).
        if create_id is not None and stance_id is not None:
            raise KnowledgeInvalid
        return self._save(
            project_id,
            stance_id,
            Stance,
            expected_version,
            data.model_dump(),
            self._validate_stance,
            MAX_STANCES,
            create_id,
        )

    # ------------------------------------------------------------------ reads

    def history(self, project_id: str, kind: KnowledgeKind, entity_id: str) -> KnowledgeHistory:
        return KnowledgeHistory(
            project_id=project_id,
            kind=kind,
            entity_id=entity_id,
            revisions=self._repository.history(project_id, kind, entity_id),
        )

    @staticmethod
    def _evidence_views(layout: Layout, stance: Stance) -> list[EvidenceView]:
        views = []
        for evidence in stance.evidence:
            chapter = layout.chapter(evidence.chapter_id)
            views.append(
                EvidenceView(
                    evidence=evidence,
                    chapter_title=None if chapter is None else chapter.title,
                    stale=chapter is None
                    or chapter.current_revision_id != evidence.chapter_revision_id,
                )
            )
        return views

    def board(self, project_id: str) -> KnowledgeBoard:
        items = self._items(project_id)
        layout = self._control._layout(project_id)
        events = {item.id: item for item in self._control.list_events(project_id)}
        propositions = _of(items, Proposition)
        stances = _of(items, Stance)
        by_proposition = {item.id: item for item in propositions}
        confirmed = self._confirmed_facts(project_id)
        stance_views = []
        for stance in stances:
            evidence = self._evidence_views(layout, stance)
            problems: list[str] = []
            proposition = by_proposition.get(stance.proposition_id)
            if proposition is not None and proposition.status == "withdrawn":
                problems.append("所依据的命题已撤销，此条不再生效")
            if stance.holder == "character" and stance.start_event_id is None:
                problems.append("获知时点未知，按故事时间查询时只能标为“未知”")
            for anchor in (stance.start_event_id, stance.end_event_id):
                if anchor is not None and (anchor not in events or events[anchor].archived):
                    problems.append("起止事件已归档或不存在，请重新核对")
            for chapter_id in (stance.start_chapter_id, stance.end_chapter_id):
                if chapter_id is not None and layout.chapter(chapter_id) is None:
                    problems.append("定位章节已不存在，请重新核对")
            if any(item.stale for item in evidence):
                problems.append("证据所在正文已修改，证据待复核")
            start_chapter = (
                stance.start_chapter_id
                if stance.start_chapter_id is not None
                else None
                if stance.start_event_id is None or stance.start_event_id not in events
                else events[stance.start_event_id].chapter_id
            )
            chapter = layout.chapter(start_chapter)
            stance_views.append(
                StanceView(
                    stance=stance,
                    evidence=evidence,
                    evidence_stale=any(item.stale for item in evidence),
                    start_narrative_position=None
                    if chapter is None
                    else [layout.volume_position(chapter.volume_id), chapter.position],
                    problems=problems,
                )
            )
        return KnowledgeBoard(
            project_id=project_id,
            propositions=[
                PropositionView(
                    proposition=item,
                    fact_invalid=item.fact_id is not None and item.fact_id not in confirmed,
                    stance_count=sum(stance.proposition_id == item.id for stance in stances),
                )
                for item in propositions
            ],
            stances=stance_views,
        )

    # ------------------------------------------------------------------ the query

    def knowledge_at(self, project_id: str, query: KnowledgeAtQuery) -> KnowledgeSnapshot:
        """What ``query.holder`` knows/believes at one moment; read-only, no model call.

        Characters are cut at a story event by story time; the reader at a chapter (or the
        chapter that narrates an event) by narrative order; author plans are returned as
        plans. An unordered or missing anchor yields ``timing="unknown"``, never a guess.
        """
        items = self._items(project_id)
        layout = self._control._layout(project_id)
        all_events = {item.id: item for item in self._control.list_events(project_id)}
        events = {key: item for key, item in all_events.items() if not item.archived}
        if query.character_id is not None:
            self._control._require_characters(project_id, (query.character_id,))
        branch = query.branch_id
        cutoff: Event | None = None
        if query.at_event_id is not None:
            cutoff = events.get(query.at_event_id)
            if cutoff is None:
                raise KnowledgeInvalid
            if cutoff.branch_id is not None:
                if branch is not None and branch != cutoff.branch_id:
                    raise KnowledgeInvalid
                branch = cutoff.branch_id
            if query.holder == "reader" and layout.chapter(cutoff.chapter_id) is None:
                raise KnowledgeInvalid  # The reader only meets narrated events.
        if query.at_chapter_id is not None:
            self._control._require_chapter(layout, query.at_chapter_id)
        order = StoryOrder(events.values())
        propositions = {item.id: item for item in _of(items, Proposition)}
        excluded = {"not_yet": 0, "ended": 0, "withdrawn": 0, "other_branch": 0}
        kept: list[tuple[Stance, Proposition, str | None]] = []
        for stance in _of(items, Stance):
            if stance.holder != query.holder or stance.character_id != query.character_id:
                continue
            proposition = propositions.get(stance.proposition_id)
            if (
                proposition is None
                or stance.status == "withdrawn"
                or proposition.status == "withdrawn"
            ):
                excluded["withdrawn"] += 1
                continue
            anchors = [
                all_events.get(item)
                for item in (stance.start_event_id, stance.end_event_id)
                if item is not None
            ]
            if (stance.branch_id is not None and stance.branch_id != branch) or any(
                item is not None and item.branch_id not in (None, branch) for item in anchors
            ):
                excluded["other_branch"] += 1
                continue
            if query.holder == "author":
                kept.append((stance, proposition, None))
                continue
            if query.holder == "character":
                assert cutoff is not None
                verdict = self._story_timing(order, events, stance, cutoff.id)
            else:
                verdict = self._reader_timing(layout, stance, query, cutoff)
            if verdict in ("not_yet", "ended"):
                excluded[verdict] += 1
                continue
            kept.append((stance, proposition, None if verdict == "in_effect" else verdict))
        present = {proposition.id for _, proposition, _ in kept}
        entries = []
        for stance, proposition, reason in kept:
            contradicted = sorted(
                other
                for other in present
                if other != proposition.id
                and (
                    other in proposition.contradicts_ids
                    or proposition.id in propositions[other].contradicts_ids
                )
            )
            entries.append(
                KnowledgeEntry(
                    stance=stance,
                    proposition=proposition,
                    timing="in_effect" if reason is None else "unknown",
                    unknown_reason=reason,
                    alignment=alignment(stance.attitude, proposition.truth),
                    contradicted_by=contradicted,
                    evidence_stale=any(item.stale for item in self._evidence_views(layout, stance)),
                )
            )
        return KnowledgeSnapshot(
            project_id=project_id,
            holder=query.holder,
            character_id=query.character_id,
            at_event_id=query.at_event_id,
            at_chapter_id=query.at_chapter_id,
            branch_id=branch,
            entries=entries,
            excluded=KnowledgeExclusions(**excluded),
        )

    @staticmethod
    def _story_timing(
        order: StoryOrder, events: dict[str, Event], stance: Stance, cutoff: str
    ) -> str:
        """``in_effect``, ``not_yet``, ``ended`` or a Chinese reason why it is unknown."""
        start, end = stance.start_event_id, stance.end_event_id
        if end is not None and end in events and order.at_or_before(end, cutoff):
            return "ended"
        if start is None:
            return "获知时点未记录，无法判断此时是否已知"
        if start not in events:
            return "获知事件已归档或不存在，无法判断"
        relation = order.compare(start, cutoff)
        if relation == "after":
            return "not_yet"
        if relation == "unknown":
            return "获知事件与所问时点的故事先后未知"
        if end is None:
            return "in_effect"
        if end not in events:
            return "结束事件已归档或不存在，无法判断是否仍然有效"
        if order.compare(end, cutoff) == "after":
            return "in_effect"
        return "结束事件与所问时点的故事先后未知"

    @staticmethod
    def _reader_timing(
        layout: Layout,
        stance: Stance,
        query: KnowledgeAtQuery,
        cutoff: Event | None,
    ) -> str:
        """Reader knowledge follows reading order: chapter position, never story time."""
        if cutoff is not None:
            assert cutoff.chapter_id is not None
            at, inside = layout.index(cutoff.chapter_id), True
        else:
            assert query.at_chapter_id is not None
            # Asked "after reading this chapter": everything shown in it counts.
            at, inside = layout.index(query.at_chapter_id), False

        def position(chapter_id: str | None) -> int | None:
            chapter = layout.chapter(chapter_id)
            return None if chapter is None else layout.index(chapter.chapter_id)

        start, end = position(stance.start_chapter_id), position(stance.end_chapter_id)
        if end is not None and (end < at or (end == at and not inside)):
            return "ended"
        if stance.start_chapter_id is None:
            return "读者获知的章节未记录，无法判断"
        if start is None:
            return "读者获知的章节已不存在，无法判断"
        if start > at:
            return "not_yet"
        if start == at and inside:
            return "与所问事件在同一章，章内先后未记录"
        if end is not None and end == at:
            return "撤回发生在所问事件所在章，章内先后未记录"
        return "in_effect"
