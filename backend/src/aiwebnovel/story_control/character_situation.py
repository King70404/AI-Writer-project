"""P1-02 character traits and the read-only "situation at a story event" query.

Zero model requests. Situation items are the author-owned character state intervals
(``State``) of story control, including those adopted from F03 extraction, so there is one
authority for "what holds for this character when". The summary cuts them by *story time*
(the P1-01 event partial order), never by the chapter that narrates an event, so a
flashback never sees a later injury, loan or change of stance. Whenever the order between a
record and the asked event is not recorded, the item is returned as "unknown" with a reason
instead of being guessed, and a kind with nothing recorded is listed as unknown, never
filled in.

``CharacterSituationService.character_situation_at`` is the entry point later context
assembly (P1-04) and choice exploration (P1-05) are meant to call; this task does not wire
it into any generation request.
"""

import builtins
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from aiwebnovel.story_control.character_situation_models import (
    SITUATION_KINDS,
    TARGETED_KINDS,
    TRAIT_FIELDS,
    CharacterSituation,
    CharacterTraits,
    GrowthNodeView,
    SituationEntry,
    SituationExclusions,
    SituationQuery,
    StateEvidenceView,
    TraitField,
    TraitsDocument,
    TraitsHistory,
    TraitsRevision,
    TraitsView,
)
from aiwebnovel.story_control.knowledge_models import KnowledgeAtQuery
from aiwebnovel.story_control.models import (
    Event,
    State,
    StateAttribute,
    StoryControlInvalid,
)
from aiwebnovel.story_control.service import BookLayout, StoryControlService
from aiwebnovel.story_control.story_time import StoryOrder


class CharacterTraitsRepository(Protocol):
    def get(self, project_id: str, character_id: str) -> CharacterTraits | None: ...

    def history(self, project_id: str, character_id: str) -> builtins.list[TraitsRevision]: ...

    def save(
        self,
        item: CharacterTraits,
        expected_version: int,
        validate: Callable[[], None],
    ) -> CharacterTraits: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _unfilled(traits: CharacterTraits | None) -> list[TraitField]:
    if traits is None:
        return list(TRAIT_FIELDS)
    return [name for name in TRAIT_FIELDS if not getattr(traits, name).strip()]


def interval_timing(
    order: StoryOrder,
    events: dict[str, Event],
    start: str | None,
    end: str | None,
    cutoff: str,
) -> str:
    """``in_effect``, ``not_yet``, ``ended`` or a Chinese reason why it is unknown.

    ``events`` holds the current (not archived) events only. The interval is closed at its
    start and open at its end: at the healing event the injury has ended and the healed
    state has begun.
    """
    if end is not None and end in events and order.at_or_before(end, cutoff):
        return "ended"
    if start is None:
        return "开始时点未记录，无法判断此时是否生效"
    if start not in events:
        return "开始事件已归档或不存在，无法判断"
    relation = order.compare(start, cutoff)
    if relation == "after":
        return "not_yet"
    if relation == "unknown":
        return "开始事件与所问时点的故事先后未知"
    if end is None:
        return "in_effect"
    if end not in events:
        return "结束事件已归档或不存在，无法判断是否仍然生效"
    if order.compare(end, cutoff) == "after":
        return "in_effect"
    return "结束事件与所问时点的故事先后未知"


class CharacterSituationService:
    def __init__(self, repository: CharacterTraitsRepository, control: StoryControlService) -> None:
        self._repository = repository
        self._control = control

    # ------------------------------------------------------------------ traits

    def traits(self, project_id: str, character_id: str) -> TraitsView:
        self._control._require_characters(project_id, (character_id,))
        traits = self._repository.get(project_id, character_id)
        return TraitsView(
            project_id=project_id,
            character_id=character_id,
            traits=traits,
            unfilled=_unfilled(traits),
        )

    def save_traits(
        self,
        project_id: str,
        character_id: str,
        data: TraitsDocument,
        expected_version: int,
    ) -> CharacterTraits:
        """Create (``expected_version`` 0) or append a complete traits revision."""
        self._control._require_characters(project_id, (character_id,))
        previous = self._repository.get(project_id, character_id)
        now = _now()
        item = CharacterTraits.model_validate(
            {
                **data.model_dump(),
                "id": character_id,
                "revision_id": str(uuid4()),
                "project_id": project_id,
                "version": expected_version + 1,
                "created_at": now if previous is None else previous.created_at,
                "updated_at": now,
            }
        )
        old_anchors = (
            set()
            if previous is None
            else {node.event_id for node in previous.growth_nodes if node.event_id}
        )

        def validate() -> None:
            events = {event.id: event for event in self._control.list_events(project_id)}
            for node in item.growth_nodes:
                if node.event_id is None:
                    continue
                event = events.get(node.event_id)
                if event is None or (event.archived and node.event_id not in old_anchors):
                    raise StoryControlInvalid

        validate()
        return self._repository.save(item, expected_version, validate)

    def traits_history(self, project_id: str, character_id: str) -> TraitsHistory:
        self._control._require_characters(project_id, (character_id,))
        return TraitsHistory(
            project_id=project_id,
            character_id=character_id,
            revisions=self._repository.history(project_id, character_id),
        )

    # ------------------------------------------------------------------ the query

    @staticmethod
    def _evidence(layout: BookLayout, state: State) -> list[StateEvidenceView]:
        views = []
        for evidence in state.evidence:
            chapter = layout.chapter(evidence.chapter_id)
            views.append(
                StateEvidenceView(
                    evidence=evidence,
                    chapter_title=None if chapter is None else chapter.title,
                    stale=chapter is None
                    or chapter.current_revision_id != evidence.chapter_revision_id,
                )
            )
        return views

    def character_situation_at(self, project_id: str, query: SituationQuery) -> CharacterSituation:
        """Every situation item in effect for one character at one story event; read-only.

        An item whose start is missing, or whose start or end is unordered against the asked
        event, is returned with ``timing="unknown"`` and a reason. Withdrawn items, items on
        another branch, items not yet begun and items already ended are left out and counted.
        """
        control = self._control
        control._require_characters(project_id, (query.character_id,))
        layout = control._layout(project_id)
        all_events = {item.id: item for item in control.list_events(project_id)}
        events = {key: item for key, item in all_events.items() if not item.archived}
        cutoff = events.get(query.at_event_id)
        if cutoff is None:
            raise StoryControlInvalid
        branch = query.branch_id
        if cutoff.branch_id is not None:
            if branch is not None and branch != cutoff.branch_id:
                raise StoryControlInvalid
            branch = cutoff.branch_id
        order = StoryOrder(events.values())
        names = {item.character_id: item.name for item in control.character_options(project_id)}
        facts, _ = control._memory.project_facts(project_id)
        confirmed = {item.id for item in facts if item.status == "confirmed" and not item.stale}
        excluded = {"not_yet": 0, "ended": 0, "withdrawn": 0, "other_branch": 0}

        def classify(state: State, count: bool) -> str | None:
            """None when left out; otherwise "in_effect" or an unknown reason."""

            def drop(reason: str) -> None:
                if count:
                    excluded[reason] += 1

            if state.archived:
                drop("withdrawn")
                return None
            anchors = [
                all_events.get(item)
                for item in (state.start_event_id, state.end_event_id)
                if item is not None
            ]
            if (state.branch_id is not None and state.branch_id != branch) or any(
                item is not None and item.branch_id not in (None, branch) for item in anchors
            ):
                drop("other_branch")
                return None
            verdict = interval_timing(
                order, events, state.start_event_id, state.end_event_id, cutoff.id
            )
            if verdict in ("not_yet", "ended"):
                drop(verdict)
                return None
            return verdict

        def entry(state: State, verdict: str) -> SituationEntry:
            evidence = self._evidence(layout, state)
            invalid_facts = [item for item in state.fact_ids if item not in confirmed]
            problems: list[str] = []
            if any(item.stale for item in evidence):
                problems.append("证据所在正文已修改，证据待复核")
            if invalid_facts:
                problems.append("关联事实已失效或待确认，请重新核对")
            if not state.evidence and not state.fact_ids:
                problems.append("未附原文证据")
            for anchor in (state.start_event_id, state.end_event_id):
                if anchor is not None and anchor not in events:
                    problems.append("起止事件已归档或不存在，请重新核对")
            return SituationEntry(
                state=state,
                timing="in_effect" if verdict == "in_effect" else "unknown",
                unknown_reason=None if verdict == "in_effect" else verdict,
                target_name=None
                if state.target_character_id is None
                else names.get(state.target_character_id),
                evidence=evidence,
                evidence_stale=any(item.stale for item in evidence),
                invalid_fact_ids=invalid_facts,
                problems=problems,
            )

        own: list[SituationEntry] = []
        about: list[SituationEntry] = []
        for state in control.list_states(project_id):
            if state.character_id == query.character_id:
                verdict = classify(state, True)
                if verdict is not None:
                    own.append(entry(state, verdict))
            elif state.target_character_id == query.character_id and (
                state.attribute in TARGETED_KINDS
            ):
                verdict = classify(state, False)
                if verdict is not None:
                    about.append(entry(state, verdict))
        own = self._annotate(order, own)
        present: set[StateAttribute] = {item.state.attribute for item in own}
        if "identity" in present:
            present.add("status")
        traits = self._repository.get(project_id, query.character_id)
        knowledge = None
        if control.knowledge_service is not None:
            knowledge = control.knowledge_service.knowledge_at(
                project_id,
                KnowledgeAtQuery(
                    holder="character",
                    character_id=query.character_id,
                    at_event_id=cutoff.id,
                    branch_id=branch,
                ),
            )
        return CharacterSituation(
            project_id=project_id,
            character_id=query.character_id,
            at_event_id=cutoff.id,
            branch_id=branch,
            traits=traits,
            unfilled_traits=_unfilled(traits),
            growth_nodes=self._growth(order, events, all_events, traits, cutoff.id, branch),
            entries=own,
            about=about,
            missing_kinds=[kind for kind in SITUATION_KINDS if kind not in present],
            excluded=SituationExclusions(**excluded),
            knowledge=knowledge,
        )

    @staticmethod
    def _annotate(order: StoryOrder, entries: Iterable[SituationEntry]) -> list[SituationEntry]:
        """Mark the latest known choice and flag same items with conflicting values."""
        listed = list(entries)
        choices = [
            item
            for item in listed
            if item.state.attribute == "choice" and item.timing == "in_effect"
        ]

        def later_exists(item: SituationEntry) -> bool:
            start = item.state.start_event_id
            return any(
                other is not item
                and start is not None
                and other.state.start_event_id is not None
                and order.compare(start, other.state.start_event_id) == "before"
                for other in choices
            )

        latest = {item.state.id for item in choices if not later_exists(item)}
        result = []
        for item in listed:
            problems = list(item.problems)
            is_latest = item.state.id in latest
            if is_latest and len(latest) > 1:
                problems.append("与其他选择的故事先后未知，无法确定哪一个是最近选择")
            key = (
                item.state.attribute,
                item.state.label,
                item.state.holding,
                item.state.target_character_id,
            )
            if item.state.attribute != "choice" and any(
                other is not item
                and other.state.value != item.state.value
                and (
                    other.state.attribute,
                    other.state.label,
                    other.state.holding,
                    other.state.target_character_id,
                )
                == key
                for other in listed
            ):
                problems.append("同一项此时有多个不同的值，请补充起止事件或核对")
            result.append(
                item.model_copy(
                    update={"latest": is_latest and len(latest) == 1, "problems": problems}
                )
            )
        return result

    @staticmethod
    def _growth(
        order: StoryOrder,
        events: dict[str, Event],
        all_events: dict[str, Event],
        traits: CharacterTraits | None,
        cutoff: str,
        branch: str | None,
    ) -> list[GrowthNodeView]:
        if traits is None:
            return []
        views = []
        for node in traits.growth_nodes:
            anchor = None if node.event_id is None else all_events.get(node.event_id)
            if anchor is not None and anchor.branch_id not in (None, branch):
                continue
            verdict = interval_timing(order, events, node.event_id, None, cutoff)
            if verdict == "in_effect":
                views.append(GrowthNodeView(node=node, timing="reached", unknown_reason=None))
            elif verdict == "not_yet":
                views.append(GrowthNodeView(node=node, timing="not_yet", unknown_reason=None))
            else:
                views.append(GrowthNodeView(node=node, timing="unknown", unknown_reason=verdict))
        return views
