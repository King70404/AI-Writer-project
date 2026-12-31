"""P1-04 "开新章与跨卷选材": choose the material one prepared request may carry.

Order of work for one request (book, branch, story time point, viewpoint, purpose):

1. Filter: only this book, the main line plus the request's branch, events at or before the
   story time point (never later ones, so a flashback never inherits the future), and only
   what the purpose may see. A writer gets the viewpoint character's and other involved
   characters' beliefs labelled as beliefs, what the reader already knows labelled as
   reader-only, and never an undisclosed truth; a reviewer also gets marked truths.
2. Retrieve candidates by the scene goal, characters and their aliases, places, the chapter
   title and plan, unfinished actions and due plot threads. Retrieval terms and aliases
   match verbatim, so selection works without any semantic service.
3. Keep the narrative previous ending (the chapter before this one in reading order, across
   volumes) apart from story-time causes (events before the time point).
4. Apply the author's pins (always first, refused rather than dropped) and exclusions,
   then a fixed character budget; required or pinned material that does not fit refuses
   preparation with a split-the-scene suggestion instead of being cut silently.

The returned manifest lists every included and omitted item with its reason and source
version; ``verify`` re-checks those versions right before a send. Nothing here calls a model.
"""

import builtins
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from aiwebnovel.ai_writing.application.models import (
    ContextSource,
    SceneTarget,
    SelectionItem,
    SelectionManifest,
)
from aiwebnovel.ai_writing.application.selection import (
    PlanBrief,
    PlanReader,
    SelectionRequest,
    SelectionResult,
)
from aiwebnovel.ai_writing.errors import (
    AISelectionBlocked,
    AISelectionBudgetConflict,
    AISelectionChanged,
)
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.domain.read_scope import read_scope
from aiwebnovel.novel_structure.application.queries import GetChapterContentQuery
from aiwebnovel.story_control.character_situation_models import SituationQuery
from aiwebnovel.story_control.knowledge_models import (
    KnowledgeAtQuery,
    KnowledgeEntry,
    Proposition,
    Stance,
)
from aiwebnovel.story_control.models import (
    EXCLUDABLE_SOURCES,
    Event,
    Goal,
    State,
    StoryControlInvalid,
    Thread,
)
from aiwebnovel.story_control.retrieval_match import (
    MatchResult,
    match_entities,
    match_facts,
)
from aiwebnovel.story_control.retrieval_models import (
    MAX_ENTITIES,
    EntityHistory,
    EntityList,
    EntityRevision,
    EntityView,
    SaveEntity,
    SelectionPreview,
    SelectionPreviewInput,
    SelectionPreviewItem,
    StoryEntity,
    StoryEntityInvalid,
    StoryEntityNotFound,
)
from aiwebnovel.story_control.service import OPEN_THREAD_STATUSES, BookLayout, StoryControlService
from aiwebnovel.story_control.story_time import StoryOrder
from aiwebnovel.story_memory.models import RecallFocus, RecallPinsInvalid, RecallSplitPlan

# Shared budget for selected material besides the previous ending and confirmed facts.
SELECTION_CHARACTER_LIMIT = 8_000
PREVIOUS_TAIL_LIMIT = 8_000
MAX_CAUSES = 12
# P4-02: a long book can carry hundreds of open goals and a thousand open threads. Only the
# ones most related to this chapter and its characters compete for the budget; the rest are
# listed as omitted with this reason, and material that belongs to this very scene (states
# that begin here, direct causes of the time point) is placed before all of them.
MAX_OPEN_GOALS = 12
MAX_OPEN_THREADS = 12
QUERY_TAIL = 8_000

ATTITUDE_LABELS = {
    "aware": "已获知(尚未表态)",
    "asserts": "对他人声称",
    "believes": "相信",
    "doubts": "怀疑",
    "disbelieves": "不相信",
    "knows_false": "已识破(知道不实)",
    "plans": "计划",
}
CHANNEL_LABELS = {
    "witnessed": "亲眼所见",
    "heard": "听闻",
    "told": "被告知",
    "read": "读到",
    "inferred": "推断",
    "narrated": "叙述",
    "planned": "计划",
    "unknown": "途径未记录",
}
TRUTH_LABELS = {"true": "属实", "false": "不实", "unknown": "未定"}
ALIGNMENT_LABELS = {
    "matches_truth": "与真相一致",
    "contradicts_truth": "与真相相反(误信、被骗或谎言)",
    "truth_unknown": "真相未定",
    "not_applicable": "不涉对错",
}
ATTRIBUTE_LABELS = {
    "identity": "身份",
    "injury": "伤势",
    "possession": "持有物",
    "knowledge": "知情范围",
    "other": "其他",
    "relation": "关系",
    "status": "地位",
    "promise": "承诺",
    "ability_cost": "能力代价",
    "location": "所在地点",
    "resource": "资源余量",
    "choice": "最近选择",
    "stance": "立场",
}
HOLDING_LABELS = {"owns": "拥有", "holds": "持有", "lent_out": "借出给", "borrowed": "借自"}
SOURCE_REASONS = {
    "previous_chapter": "叙述顺序上的上文结尾(只表示叙述衔接，不代表故事时间先后)",
    "open_actions": "未完行动:前文计划尚未体现的推进、仍有效的承诺、上一章遗留的未决问题与未兑现伏笔",
    "due_threads": "到期伏笔:预计兑现处已有正文或证据待复核的伏笔",
    "story_causes": "故事时间上在本场时点之前的前因事件(不等于叙述上文)",
    "character_knowledge": "人物在本场时点的有效认知(人物所信，不等于客观事实)",
    "character_situation": "人物在本场时点的处境与内在档案",
    "story_terms": "本次请求提及的名物、地点与人物别名(作者词条)",
}
LEAD_ORDER = (
    "previous_chapter",
    "open_actions",
    "due_threads",
    "story_causes",
    "character_knowledge",
    "character_situation",
    "story_terms",
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(slots=True)
class _Candidate:
    key: str
    kind: str
    title: str
    source: str
    text: str
    reason: str
    priority: int = 0
    required: bool = False
    pinned: bool = False
    # P4-02: belongs to this very scene (a state that begins here, a direct cause): placed
    # before unfinished actions and plot threads so they cannot crowd it out of the budget.
    immediate: bool = False
    # P4-02: relevance used to rank open goals and threads before their caps apply.
    relevance: tuple[int, int] = (0, 0)
    visibility: str = "narrative"
    references: tuple[tuple[str, str], ...] = ()
    matched_terms: tuple[str, ...] = ()


@dataclass(slots=True)
class _Plan:
    """Mutable working state for one selection."""

    candidates: list[_Candidate] = field(default_factory=list)
    omitted: list[SelectionItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    available_propositions: set[str] = field(default_factory=set)

    def omit(
        self,
        key: str,
        kind: str,
        title: str,
        source: str,
        reason: str,
        *,
        references: tuple[tuple[str, str], ...] = (),
        required: bool = False,
        pinned: bool = False,
        visibility: str = "narrative",
    ) -> None:
        self.omitted.append(
            SelectionItem(
                key=key,
                kind=kind,
                title=title[:200],
                decision="omitted",
                reason=reason,
                source=source,
                required=required,
                pinned=pinned,
                visibility=visibility,
                references=references,
            )
        )


class MaterialSelectionService:
    def __init__(
        self,
        repository: "StoryEntityRepository",
        control: StoryControlService,
        plan_reader: PlanReader | None = None,
        scene_goal_reader: (
            Callable[[str, str, str | None], tuple[ContextSource, SceneTarget]] | None
        ) = None,
    ) -> None:
        self._repository = repository
        self._control = control
        self._plans = plan_reader
        self._scene_goal_reader = scene_goal_reader

    # ------------------------------------------------------------------ retrieval terms

    def _entities(self, project_id: str) -> tuple[StoryEntity, ...]:
        return self._repository.list(project_id)

    def _entity_views(self, project_id: str, entities: Iterable[StoryEntity]) -> list[EntityView]:
        listed = list(entities)
        names = {
            item.character_id: item.name for item in self._control.character_options(project_id)
        }
        facts, _ = self._control._memory.project_facts(project_id)
        confirmed = {item.id for item in facts if item.status == "confirmed" and not item.stale}
        active = [item for item in listed if not item.archived]
        views = []
        for item in listed:
            own = {term.casefold() for term in item.terms()}
            shared = sorted(
                {
                    term
                    for other in active
                    if other.id != item.id
                    for term in other.terms()
                    if term.casefold() in own
                }
            )
            views.append(
                EntityView(
                    entity=item,
                    character_name=None
                    if item.character_id is None
                    else names.get(item.character_id),
                    invalid_fact_ids=[fact for fact in item.fact_ids if fact not in confirmed],
                    shared_terms=[] if item.archived else shared,
                )
            )
        return views

    def list_entities(self, project_id: str) -> EntityList:
        return EntityList(
            project_id=project_id,
            entities=self._entity_views(project_id, self._entities(project_id)),
        )

    def entity_view(self, project_id: str, entity: StoryEntity) -> EntityView:
        return next(
            item
            for item in self._entity_views(project_id, (*self._entities(project_id), entity))
            if item.entity.id == entity.id
        )

    def entity_history(self, project_id: str, entity_id: str) -> EntityHistory:
        return EntityHistory(
            project_id=project_id,
            entity_id=entity_id,
            revisions=self._repository.history(project_id, entity_id),
        )

    def save_entity(
        self, project_id: str, entity_id: str | None, data: SaveEntity, expected_version: int
    ) -> StoryEntity:
        """Append a complete term revision; a withdrawal is a revision with a reason."""
        current = {item.id: item for item in self._entities(project_id)}
        previous = None if entity_id is None else current.get(entity_id)
        if entity_id is not None and previous is None:
            raise StoryEntityNotFound
        if previous is None and (expected_version != 0 or data.archived):
            raise StoryEntityInvalid
        now = _now()
        entity = StoryEntity(
            **data.model_dump(),
            id=str(uuid.uuid4()) if previous is None else previous.id,
            revision_id=str(uuid.uuid4()),
            project_id=project_id,
            version=expected_version + 1,
            created_at=now if previous is None else previous.created_at,
            updated_at=now,
        )

        def validate(items: tuple[StoryEntity, ...]) -> None:
            if previous is None and len(items) >= MAX_ENTITIES:
                raise StoryEntityInvalid
            if entity.character_id is not None:
                try:
                    self._control._require_characters(project_id, (entity.character_id,))
                except StoryControlInvalid:
                    raise StoryEntityInvalid from None
            old_facts = set() if previous is None else set(previous.fact_ids)
            new_facts = [item for item in entity.fact_ids if item not in old_facts]
            if new_facts:
                facts, _ = self._control._memory.project_facts(project_id)
                confirmed = {
                    item.id for item in facts if item.status == "confirmed" and not item.stale
                }
                if any(item not in confirmed for item in new_facts):
                    raise StoryEntityInvalid

        validate(tuple(current.values()))
        return self._repository.save(entity, expected_version, validate)

    def validate_keys(self, project_id: str, keys: Iterable[str]) -> None:
        """Pinned/excluded material keys must name existing records of this book."""
        wanted = [item for item in keys if not item.startswith("source:")]
        if not wanted:
            return
        known: set[str] = set()
        for item in self._control._items(project_id):
            kind = getattr(item, "kind", "")
            if kind in ("goal", "thread", "event", "state"):
                known.add(f"{kind}:{item.id}")
        knowledge = self._control.knowledge_service
        if knowledge is not None:
            for record in knowledge._items(project_id):
                known.add(f"{record.kind}:{record.id}")
        known.update(f"entity:{item.id}" for item in self._entities(project_id))
        if any(item not in known for item in wanted):
            raise StoryControlInvalid

    # ------------------------------------------------------------------ focus for recall

    def _query(
        self, chapter_id: str, scene_target: SceneTarget | None, plan: PlanBrief | None
    ) -> tuple[str, str]:
        """(request text without manuscript, manuscript tail). Forbidden reveals never count."""
        chapter = self._control._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        layout = self._control._layout(chapter.project_id)
        snapshot = layout.chapter(chapter_id)
        parts = [] if snapshot is None else [snapshot.title, snapshot.summary]
        if plan is not None:
            parts.append(plan.text)
            if scene_target is not None:
                parts.extend(
                    item.title for item in plan.scenes if item.scene_id == scene_target.scene_id
                )
        if scene_target is not None:
            parts.extend(
                (
                    scene_target.title,
                    scene_target.pov_character_name or "",
                    scene_target.opening_situation,
                    scene_target.action_purpose,
                    scene_target.open_questions,
                    scene_target.end_condition,
                )
            )
        return "\n".join(item for item in parts if item), chapter.content[-QUERY_TAIL:]

    def focus(self, chapter_id: str, scene_target: SceneTarget | None) -> RecallFocus:
        project_id = self._control._chapter_project(chapter_id)
        plan = None if self._plans is None else self._plans(chapter_id)
        request, tail = self._query(chapter_id, scene_target, plan)
        focus, _ = self._focus(project_id, request + "\n" + tail, request)
        return focus

    def _focus(self, project_id: str, query: str, request: str) -> tuple[RecallFocus, MatchResult]:
        names = {
            item.character_id: item.name for item in self._control.character_options(project_id)
        }
        entities = self._entities(project_id)
        result = match_entities(query, entities, names)
        facts, _ = self._control._memory.project_facts(project_id)
        matches = match_facts(
            ((item.id, f"{item.title}\n{item.text}\n{item.quote}") for item in facts),
            result,
            entities,
        )
        # P4-02: facts linked only to a displaced same-name term are the other thing.
        displaced = {entity.id for entity, _term in result.displaced}
        other_things = frozenset(
            fact_id
            for entity in entities
            if entity.id in displaced and not entity.archived
            for fact_id in entity.fact_ids
            if fact_id not in matches
        )
        return (
            RecallFocus(
                {key: (value.score, value.terms) for key, value in matches.items()},
                request,
                other_things,
            ),
            result,
        )

    # ------------------------------------------------------------------ selection

    def select(self, request: SelectionRequest) -> SelectionResult:
        # P4-02: the selection is read-only; whole-book snapshots are read once for it.
        with read_scope():
            return self._select(request)

    def _select(self, request: SelectionRequest) -> SelectionResult:
        chapter_id = request.chapter_id
        control = self._control
        project_id = control._chapter_project(chapter_id)
        layout = control._layout(project_id)
        here = layout.chapter(chapter_id)
        if here is None:
            raise AISelectionBlocked({"reason": "章节不在本书中"})
        index = layout.index(chapter_id)
        writer = request.purpose == "writer"
        # P1-05: a character's action simulation sees only that character's reach.
        solo = request.purpose == "character"
        restricted = request.purpose != "reviewer"
        policy = control.recall_policy(chapter_id)
        # The chapter's pins are chosen for the writer; a simulation never inherits them.
        pinned_keys = tuple([] if policy is None or solo else policy.pinned_items)
        excluded_keys = frozenset([] if policy is None else policy.excluded_items)
        plan = None if self._plans is None else self._plans(chapter_id)
        scene = request.scene_target
        request_text, tail = self._query(chapter_id, scene, plan)
        focus, matches = self._focus(project_id, request_text + "\n" + tail, request_text)
        work = _Plan()
        work.notes.extend(matches.notes)
        names = {item.character_id: item.name for item in control.character_options(project_id)}
        items = control._items(project_id)
        all_events = {item.id: item for item in control.list_events(project_id)}

        # ---- filters: branch and story time point
        branch = request.branch_id
        point: Event | None = None
        time_note = ""
        if request.story_event_id is not None:
            point = all_events.get(request.story_event_id)
            if point is None or point.archived:
                raise AISelectionBlocked({"reason": "指定的故事时点事件不存在或已归档"})
            if point.branch_id is not None:
                if branch is not None and branch != point.branch_id:
                    raise AISelectionBlocked({"reason": "故事时点与所选分支不一致"})
                branch = point.branch_id
            time_note = "作者在准备时指定的故事时点"
        events = {
            key: item
            for key, item in all_events.items()
            if not item.archived and item.branch_id in (None, branch)
        }
        order = StoryOrder(events.values())
        if point is None:
            here_events = [item for item in events.values() if item.chapter_id == chapter_id]
            if scene is not None and any(item.scene_key == scene.scene_id for item in here_events):
                here_events = [item for item in here_events if item.scene_key == scene.scene_id]
            earliest = [
                item
                for item in here_events
                if not any(
                    other.id != item.id and order.compare(other.id, item.id) == "before"
                    for other in here_events
                )
            ]
            groups = {order.group(item.id) for item in earliest}
            if len(groups) == 1 and earliest:
                point = sorted(earliest, key=lambda item: (item.scene_step or 0, item.id))[0]
                time_note = "取本章(本场)关联事件中故事时间最早者作为时点"
            elif earliest:
                time_note = (
                    "本章关联多个故事先后不明的事件，未自动选定时点;人物认知与处境按未知处理"
                )
            else:
                time_note = (
                    "本章尚未关联故事事件，人物此刻的认知、处境与前因无法确定，按未知处理"
                    "(可在时间线为本章添加事件或在准备时指定时点)"
                )

        # ---- involved characters and viewpoint
        viewpoint = scene.pov_character_id if scene is not None else None
        if viewpoint is None and point is not None:
            viewpoint = point.viewpoint_character_id
        if solo:
            viewpoint = request.character_id
            if viewpoint is None or viewpoint not in names:
                raise AISelectionBlocked({"reason": "推演的人物不在本书中"})
        involved: list[str] = []

        def involve(character_id: str | None) -> None:
            if solo and character_id != viewpoint:
                return  # Other characters' private material is never this one's reach.
            if character_id and character_id in names and character_id not in involved:
                involved.append(character_id)

        involve(viewpoint)
        if point is not None:
            for character_id in point.character_ids:
                involve(character_id)
        if plan is not None and scene is not None:
            for brief in plan.scenes:
                if brief.scene_id == scene.scene_id:
                    for character_id in brief.character_ids:
                        involve(character_id)
        for match in matches.matched:
            involve(match.entity.character_id)
        folded_query = (request_text + "\n" + tail).casefold()
        for character_id, name in names.items():
            if len(name) >= 2 and name.casefold() in folded_query:
                involve(character_id)
        term_words = [term for match in matches.matched for term in match.hits]

        def words_in(text: str) -> tuple[str, ...]:
            folded = text.casefold()
            return tuple(dict.fromkeys(term for term in term_words if term.casefold() in folded))

        # ---- narrative previous ending (reading order, across volumes)
        lead: dict[str, ContextSource] = {}
        previous = layout.chapters[index - 1] if index > 0 else None
        nearby: set[str] = set() if previous is None else {previous.chapter_id}
        if solo:
            work.omit(
                "source:previous_chapter",
                "chapter",
                "叙述上的上文结尾",
                "previous_chapter",
                "整段正文无法按人物认知安全切分，推演不默认附带;"
                "需要时请作者把人物亲历的片段写进给定局面",
            )
        elif previous is None:
            work.omit(
                "source:previous_chapter",
                "chapter",
                "叙述上的上文结尾",
                "previous_chapter",
                "全书第一章，没有叙述上的上文",
            )
        elif "source:previous_chapter" in excluded_keys:
            work.omit(
                "source:previous_chapter",
                "chapter",
                previous.title,
                "previous_chapter",
                "作者排除",
                references=((previous.chapter_id, previous.current_revision_id),),
            )
        else:
            # The ending to continue from: the chapter just before in reading order, or the
            # nearest earlier chapter with text when the ones in between are still empty.
            ending, content, skipped = previous, None, []
            for position in range(index - 1, -1, -1):
                earlier = layout.chapters[position]
                read = control._structure.get_chapter_content(
                    GetChapterContentQuery(earlier.chapter_id)
                )
                if read.current_revision_id != earlier.current_revision_id:
                    raise AISelectionChanged({"reason": "上文正文在读取时已改变"})
                if read.content.strip():
                    ending, content = earlier, read
                    break
                skipped.append(earlier.title)
            if content is None:  # nothing before this chapter has text yet
                ending, skipped = previous, []
                content = control._structure.get_chapter_content(
                    GetChapterContentQuery(previous.chapter_id)
                )
            nearby.add(ending.chapter_id)
            crossed = ending.volume_id != here.volume_id
            volume_label = f"第 {layout.volume_position(ending.volume_id)} 卷"
            reason = SOURCE_REASONS["previous_chapter"]
            if ending.chapter_id != previous.chapter_id:
                reason += f";紧邻的《{'》《'.join(skipped[:3])}》尚无正文，取最近有正文的《{ending.title}》结尾"
            if crossed:
                reason += f";跨卷衔接:来自{volume_label}《{ending.title}》"
            flashback = False
            if point is not None:
                later = [
                    item
                    for item in events.values()
                    if item.chapter_id == ending.chapter_id
                    and order.compare(item.id, point.id) == "after"
                ]
                flashback = bool(later)
            if flashback:
                reason += (
                    ";本章故事时点早于上文所述事件(倒叙):上文只用于叙述衔接，"
                    "人物此刻不知道上文之后发生的事"
                )
            body = content.content[-PREVIOUS_TAIL_LIMIT:]
            header = (
                f"{volume_label}《{ending.title}》"
                + ("(跨卷)" if crossed else "")
                + (f"\n摘要: {ending.summary}" if ending.summary else "")
                + ("\n[倒叙提示] 上文所述在故事时间上晚于本场，只作叙述衔接。" if flashback else "")
            )
            text = header + ("\n上文结尾:\n" + body if body.strip() else "\n(上一章正文为空)")
            lead["previous_chapter"] = ContextSource(
                "previous_chapter",
                ((ending.chapter_id, content.current_revision_id),),
                text,
                reason,
                None,
                len(content.content) > PREVIOUS_TAIL_LIMIT,
            )
            work.candidates.append(
                _Candidate(
                    key="source:previous_chapter",
                    kind="chapter",
                    title=f"上文结尾:{volume_label}《{ending.title}》",
                    source="previous_chapter",
                    text="",  # carried whole by the source itself
                    reason=reason,
                    required=True,
                    references=((ending.chapter_id, content.current_revision_id),),
                )
            )

        # ---- unfinished actions
        before_here = {item.chapter_id for item in layout.chapters[:index]}
        involved_names = [
            names[item] for item in involved if item in names and len(names[item]) >= 2
        ]

        def names_in(text: str) -> int:
            return sum(name in text for name in involved_names)

        for goal in control._of(items, Goal):
            if goal.status != "active":
                continue
            for link in goal.links:
                if link.chapter_id in before_here and link.status in ("planned", "deferred"):
                    chapter = layout.chapter(link.chapter_id)
                    status = "计划" if link.status == "planned" else "延后"
                    about = goal.title + link.note
                    relevance = (
                        3 * (link.chapter_id in nearby)
                        + 2 * bool(words_in(about))
                        + 2 * bool(names_in(about))
                        + (goal.volume_id == here.volume_id),
                        layout.index(link.chapter_id),
                    )
                    work.candidates.append(
                        _Candidate(
                            key=f"goal:{goal.id}",
                            kind="goal",
                            title=f"目标《{goal.title}》在《{chapter.title if chapter else '前文'}》的推进",
                            source="open_actions",
                            text=(
                                f"[未完行动] 目标《{goal.title}》在前文《"
                                f"{chapter.title if chapter else '前文'}》计划的推进尚未体现(状态:{status})"
                                + (f":{link.note.strip()}" if link.note.strip() else "")
                            ),
                            reason="前文计划但尚未体现的目标推进(作者计划，不是已发生事实)",
                            priority=2 + bool(words_in(goal.title + link.note)),
                            relevance=relevance,
                            visibility="plan",
                            references=((goal.id, goal.revision_id),),
                            matched_terms=words_in(goal.title + link.note),
                        )
                    )
                    break
        if previous is not None and self._plans is not None:
            previous_plan = self._plans(previous.chapter_id)
            if previous_plan is not None:
                questions = [
                    f"《{item.title}》:{item.open_questions.strip()}"
                    for item in previous_plan.scenes
                    if item.open_questions.strip()
                ]
                if questions:
                    work.candidates.append(
                        _Candidate(
                            key=f"chapter:{previous.chapter_id}",
                            kind="plan",
                            title=f"上一章《{previous.title}》遗留的未决问题",
                            source="open_actions",
                            text="[未完行动] 上一章场景遗留的未决问题(作者计划):"
                            + ";".join(questions),
                            reason="上一章规划中写明的未决问题(作者计划)",
                            priority=3,
                            visibility="plan",
                            references=((previous.chapter_id, previous_plan.revision_id),),
                        )
                    )
        thread_views = {
            thread.id: control._thread_view(layout, thread) for thread in control._of(items, Thread)
        }
        guided = {
            thread_id
            for thread_id, view in thread_views.items()
            if view.thread.status in OPEN_THREAD_STATUSES
            and (
                view.thread.planned_payoff_chapter_id == chapter_id
                or view.thread.planned_payoff_volume_id == here.volume_id
                or view.thread.planned_setup_chapter_id == chapter_id
            )
        }
        for thread_id, view in thread_views.items():
            thread = view.thread
            if thread.status not in ("planted", "advancing") or thread_id in guided:
                continue
            anchored = any(anchor.chapter_id in nearby for anchor in thread.anchors)
            about = thread.title + thread.content
            relevance = (
                4 * bool(view.due)
                + 3 * anchored
                + 2 * bool(words_in(about))
                + 2 * any(item in involved for item in thread.character_ids)
                + (viewpoint is not None and viewpoint in thread.character_ids)
                + bool(names_in(about)),
                max(
                    (
                        layout.index(anchor.chapter_id)
                        for anchor in thread.anchors
                        if layout.chapter(anchor.chapter_id) is not None
                    ),
                    default=-1,
                ),
            )
            if view.due:
                work.candidates.append(
                    _Candidate(
                        key=f"thread:{thread.id}",
                        kind="thread",
                        title=f"伏笔《{thread.title}》",
                        source="due_threads",
                        text=f"[到期伏笔] {thread.title}:{thread.content.strip()}"
                        + f"(提醒:{view.due_reason})",
                        reason=view.due_reason or SOURCE_REASONS["due_threads"],
                        priority=3,
                        relevance=relevance,
                        visibility="plan",
                        references=((thread.id, thread.revision_id),),
                        matched_terms=words_in(thread.title + thread.content),
                    )
                )
            elif (
                anchored
                or words_in(thread.title + thread.content)
                or any(item in involved for item in thread.character_ids)
            ):
                work.candidates.append(
                    _Candidate(
                        key=f"thread:{thread.id}",
                        kind="thread",
                        title=f"伏笔《{thread.title}》",
                        source="open_actions",
                        text=f"[未兑现伏笔] {thread.title}:{thread.content.strip()}",
                        reason="上文刚埋下或推进、仍未兑现的伏笔"
                        if anchored
                        else "与本次请求的人物或名物相关、仍未兑现的伏笔",
                        priority=2 + anchored,
                        relevance=relevance,
                        visibility="plan",
                        references=((thread.id, thread.revision_id),),
                        matched_terms=words_in(thread.title + thread.content),
                    )
                )

        # ---- story-time causes (never events after the time point)
        if point is not None:
            after = unknown = 0
            causes: list[tuple[int, int, Event]] = []
            direct = set(point.after_event_ids) | {
                item.id for item in events.values() if point.id in item.before_event_ids
            }
            for event in events.values():
                if event.id == point.id:
                    continue
                relation = order.compare(event.id, point.id)
                if relation == "after":
                    after += 1
                    continue
                if relation != "before":
                    if relation == "unknown":
                        unknown += 1
                    continue
                matched = words_in(event.title + event.description)
                score = (
                    3 * (event.id in direct)
                    + 2 * any(item in involved for item in event.character_ids)
                    + bool(matched)
                )
                if score == 0:
                    continue
                position = (
                    -1
                    if layout.chapter(event.chapter_id) is None
                    else layout.index(event.chapter_id or "")
                )
                causes.append((score, position, event))
            causes.sort(key=lambda item: (item[0], item[1]), reverse=True)
            for rank, (score, _position, event) in enumerate(causes):
                chapter = layout.chapter(event.chapter_id)
                where = f"(叙述于《{chapter.title}》)" if chapter else "(未叙述或未关联章节)"
                who = "、".join(
                    names.get(item, "") for item in event.character_ids if item in names
                )
                candidate = _Candidate(
                    key=f"event:{event.id}",
                    kind="event",
                    title=f"前因《{event.title}》",
                    source="story_causes",
                    text=f"[故事前因] {event.title}{where}"
                    + (f";人物:{who}" if who else "")
                    + (f";{event.description.strip()}" if event.description.strip() else ""),
                    reason="直接在本场时点之前的事件(本场直接相关，优先保留)"
                    if event.id in (direct)
                    else "故事时间在本场之前、涉及本场人物或名物的事件",
                    priority=score,
                    immediate=event.id in direct,
                    references=((event.id, event.revision_id),),
                    matched_terms=words_in(event.title + event.description),
                )
                if rank >= MAX_CAUSES:
                    work.omit(
                        candidate.key,
                        "event",
                        candidate.title,
                        "story_causes",
                        f"前因只取最相关的 {MAX_CAUSES} 项",
                        references=candidate.references,
                    )
                    continue
                work.candidates.append(candidate)
            if after:
                work.notes.append(f"已排除故事时间在本场时点之后的事件 {after} 项(倒叙不继承未来)")
            if unknown:
                work.notes.append(f"与本场时点先后不明的事件 {unknown} 项未作为前因")

        # ---- knowledge (beliefs per character, what the reader already knows, truths)
        knowledge = control.knowledge_service
        stances_by_id: dict[str, Stance] = {}
        propositions: dict[str, Proposition] = {}
        if knowledge is not None:
            for record in knowledge._items(project_id):
                if isinstance(record, Proposition):
                    propositions[record.id] = record
                elif isinstance(record, Stance):
                    stances_by_id[record.id] = record
        reader_known: dict[str, KnowledgeEntry] = {}
        if knowledge is not None and previous is not None:
            snapshot = knowledge.knowledge_at(
                project_id,
                KnowledgeAtQuery(
                    holder="reader", at_chapter_id=previous.chapter_id, branch_id=branch
                ),
            )
            for entry in snapshot.entries:
                if entry.timing == "in_effect" and entry.stance.attitude in (
                    "aware",
                    "believes",
                    "knows_false",
                ):
                    reader_known[entry.proposition.id] = entry
        held: dict[str, set[str]] = {}
        if knowledge is not None and point is not None:
            for character_id in involved:
                snapshot = knowledge.knowledge_at(
                    project_id,
                    KnowledgeAtQuery(
                        holder="character",
                        character_id=character_id,
                        at_event_id=point.id,
                        branch_id=branch,
                    ),
                )
                name = names.get(character_id, "人物")
                pov = character_id == viewpoint
                for entry in snapshot.entries:
                    proposition, stance = entry.proposition, entry.stance
                    held.setdefault(proposition.id, set()).add(character_id)
                    shared = proposition.id in reader_known or viewpoint in held.get(
                        proposition.id, set()
                    )
                    if (
                        writer
                        and not pov
                        and not shared
                        and (viewpoint is not None or proposition.truth == "true")
                    ):
                        # The writer follows the viewpoint: another character's private
                        # knowledge the reader has not been shown could reveal it early.
                        work.omit(
                            f"stance:{stance.id}",
                            "stance",
                            f"{name}的私下认知",
                            "character_knowledge",
                            "非视角人物的私下认知，读者尚未获知，不交给主笔(防止提前揭露)",
                            references=(
                                (stance.id, stance.revision_id),
                                (proposition.id, proposition.revision_id),
                            ),
                            visibility="character",
                        )
                        continue
                    attitude = ATTITUDE_LABELS.get(stance.attitude, stance.attitude)
                    channel = CHANNEL_LABELS.get(stance.channel, stance.channel)
                    timing = (
                        "" if entry.timing == "in_effect" else f";时点不明:{entry.unknown_reason}"
                    )
                    text = (
                        f"[人物认知·{name}{'·视角人物' if pov else ''}] {name}{attitude}:"
                        f"{proposition.text}(获知途径:{channel}{timing};这是人物所信，不等于客观事实)"
                    )
                    visibility = "character"
                    if request.purpose == "reviewer":
                        disclosed = (
                            "" if proposition.id in reader_known else ";读者尚未获知，正文不得泄露"
                        )
                        text += (
                            f"【客观真相:{TRUTH_LABELS[proposition.truth]};"
                            f"{ALIGNMENT_LABELS[entry.alignment]}{disclosed}】"
                        )
                    work.candidates.append(
                        _Candidate(
                            key=f"stance:{stance.id}",
                            kind="stance",
                            title=f"{name}{attitude}:{proposition.text[:40]}",
                            source="character_knowledge",
                            text=text,
                            reason=(
                                "视角人物在本场时点的有效认知(必需)"
                                if pov and entry.timing == "in_effect"
                                else "本场人物在本场时点的认知"
                            ),
                            priority=5 if pov else 3,
                            required=pov and entry.timing == "in_effect",
                            visibility=visibility,
                            references=(
                                (stance.id, stance.revision_id),
                                (proposition.id, proposition.revision_id),
                            ),
                            matched_terms=words_in(proposition.text),
                        )
                    )
                    work.available_propositions.add(proposition.id)
                excluded_count = snapshot.excluded
                if excluded_count.not_yet:
                    work.notes.append(
                        f"{name}:有 {excluded_count.not_yet} 条认知在本场时点之后才获得，未纳入"
                    )
        elif involved and knowledge is not None:
            work.notes.append("未确定故事时点，人物认知按未知处理，未纳入任何人物认知")
        # Reader-known items that contradict a belief of an involved character, or that a
        # character on stage does not hold: narrative-level usage notes, never motives.
        included_props = {
            c.references[1][0]
            for c in work.candidates
            if c.kind == "stance" and len(c.references) > 1
        }
        for proposition_id, entry in reader_known.items():
            proposition = entry.proposition
            related = any(
                other in proposition.contradicts_ids
                or proposition.id in propositions.get(other, proposition).contradicts_ids
                for other in included_props
                if other != proposition.id
            )
            unaware = [
                names.get(item, "人物")
                for item in involved
                if item not in held.get(proposition_id, set())
            ]
            if not (related or proposition_id in included_props) or not unaware:
                continue
            who = "、".join(unaware)
            work.candidates.append(
                _Candidate(
                    key=f"proposition:{proposition.id}",
                    kind="proposition",
                    title=f"读者已知:{proposition.text[:40]}",
                    source="character_knowledge",
                    text=(
                        f"[读者已知·{who}不知] {proposition.text}。用法:叙述层可借读者已知制造张力，"
                        f"不得作为{who}的行动理由，也不要当作首次揭密来写。"
                    ),
                    reason="读者已获知而本场人物未知、且与人物所信相关的信息",
                    priority=2,
                    visibility="reader_known",
                    references=(
                        (proposition.id, proposition.revision_id),
                        (entry.stance.id, entry.stance.revision_id),
                    ),
                )
            )
            work.available_propositions.add(proposition_id)
        # Reviewers also see undisclosed truths related to what is on stage, marked as such.
        if request.purpose == "reviewer":
            for proposition in propositions.values():
                if (
                    proposition.status != "active"
                    or proposition.id in included_props
                    or proposition.id in reader_known
                ):
                    continue
                related = any(
                    other in proposition.contradicts_ids
                    or proposition.id in propositions[other].contradicts_ids
                    for other in included_props
                    if other in propositions
                )
                if not related:
                    continue
                work.candidates.append(
                    _Candidate(
                        key=f"proposition:{proposition.id}",
                        kind="proposition",
                        title=f"真相(未向读者披露):{proposition.text[:40]}",
                        source="character_knowledge",
                        text=(
                            f"[真相·读者尚未获知，正文不得泄露] {proposition.text}"
                            f"【客观真相:{TRUTH_LABELS[proposition.truth]}】"
                        ),
                        reason="评审可见的真实情况与披露边界，用于区分误信、谎言与意外泄露",
                        priority=2,
                        visibility="truth",
                        references=((proposition.id, proposition.revision_id),),
                    )
                )

        # ---- situation (states and traits)
        situation = control.situation_service
        if situation is not None:
            for character_id in involved:
                name = names.get(character_id, "人物")
                pov = character_id == viewpoint
                traits = situation._repository.get(project_id, character_id)
                if pov and traits is not None:
                    filled = [
                        f"{label}:{value.strip()}"
                        for label, value in (
                            ("欲望", traits.desire),
                            ("底线", traits.bottom_line),
                            ("取舍", traits.values_tradeoff),
                            ("恐惧", traits.fear),
                            ("习惯", traits.habits),
                            ("声音", traits.voice),
                        )
                        if value.strip()
                    ]
                    if filled:
                        work.candidates.append(
                            _Candidate(
                                key=f"traits:{character_id}",
                                kind="traits",
                                title=f"{name}的内在档案",
                                source="character_situation",
                                text=f"[内在档案·{name}] " + ";".join(filled),
                                reason="视角人物的内在档案(作者填写项)",
                                priority=3,
                                references=((character_id, traits.revision_id),),
                            )
                        )
                if point is None:
                    continue
                result = situation.character_situation_at(
                    project_id,
                    _situation_query(character_id, point.id, branch),
                )
                for situated in result.entries:
                    state = situated.state
                    if writer and not pov and state.attribute == "knowledge":
                        continue
                    label = ATTRIBUTE_LABELS.get(state.attribute, state.attribute)
                    holding = (
                        ""
                        if state.holding is None
                        else HOLDING_LABELS.get(state.holding, state.holding)
                    )
                    target = (
                        f"{holding}{situated.target_name or ''}"
                        if (holding or situated.target_name)
                        else ""
                    )
                    timing = (
                        ""
                        if situated.timing == "in_effect"
                        else f";时点不明:{situated.unknown_reason}"
                    )
                    text = (
                        f"[处境·{name}] {label}·{state.label}:{state.value}"
                        + (f"(对象:{target})" if target else "")
                        + (f";度量 {state.measure}" if state.measure is not None else "")
                        + timing
                    )
                    source = (
                        "open_actions" if state.attribute == "promise" else "character_situation"
                    )
                    # P4-02: a change that begins at this very time point or in this chapter
                    # (the same scene) outranks older standing states of the same person;
                    # otherwise a long book's many older states crowd it out of the budget.
                    began = events.get(state.start_event_id or "")
                    fresh = began is not None and (
                        began.id == point.id or began.chapter_id == point.chapter_id
                    )
                    work.candidates.append(
                        _Candidate(
                            key=f"state:{state.id}",
                            kind="state",
                            title=f"{name}·{label}·{state.label}",
                            source=source,
                            text=text.replace("[处境", "[未完行动·承诺")
                            if source == "open_actions"
                            else text,
                            reason="本场时点仍有效的承诺"
                            if source == "open_actions"
                            else "本场刚发生的处境变化(本场直接相关，优先保留)"
                            if fresh
                            else "本场时点生效的处境",
                            priority=(4 if pov else 2) + fresh,
                            immediate=fresh,
                            references=((state.id, state.revision_id),),
                            matched_terms=words_in(state.label + state.value),
                        )
                    )
                if result.excluded.not_yet:
                    work.notes.append(
                        f"{name}:有 {result.excluded.not_yet} 项处境在本场时点之后才开始，未纳入"
                    )

        # ---- matched retrieval terms
        for match in matches.matched:
            entity = match.entity
            aliases = "、".join(entity.aliases)
            work.candidates.append(
                _Candidate(
                    key=f"entity:{entity.id}",
                    kind="entity",
                    title=f"词条《{entity.name}》",
                    source="story_terms",
                    text=f"[名物] {entity.name}"
                    + (f"(别名:{aliases})" if aliases else "")
                    + (f";{entity.note.strip()}" if entity.note.strip() else "")
                    + (
                        ";[同名歧义] 本次请求无法区分同名对象，请作者确认"
                        if match.ambiguous
                        else ""
                    ),
                    reason="本次请求提及的词条"
                    + (",同名对象无法区分(歧义)" if match.ambiguous else ""),
                    priority=1,
                    references=((entity.id, entity.revision_id),),
                    matched_terms=match.hits,
                )
            )
        for entity, term in matches.displaced:
            work.omit(
                f"entity:{entity.id}",
                "entity",
                f"词条《{entity.name}》",
                "story_terms",
                f"同名异物:“{term}”按上下文指向另一词条",
                references=((entity.id, entity.revision_id),),
            )

        # ---- a character simulation keeps only what that character can reach
        if solo:
            work.candidates = self._reachable(work, viewpoint or "", names, all_events)

        # ---- P4-02: open goals and threads compete by relevance, within their caps
        self._cap_open_items(work, frozenset(pinned_keys) | excluded_keys)

        # ---- pins and exclusions
        by_key: dict[str, _Candidate] = {}
        for candidate in work.candidates:
            by_key.setdefault(candidate.key, candidate)
        for key in pinned_keys:
            if key in by_key:
                by_key[key].pinned = True
                continue
            pinned = self._pinned_candidate(
                key,
                restricted,
                point,
                order,
                events,
                layout,
                propositions,
                stances_by_id,
                items,
                names,
            )
            if isinstance(pinned, str):
                raise AISelectionBlocked({"key": key, "reason": pinned})
            pinned.pinned = True
            by_key[key] = pinned
            if pinned.kind in ("proposition", "stance"):
                work.available_propositions.add(pinned.references[-1][0])
        chosen: list[_Candidate] = []
        for key, candidate in by_key.items():
            if key in excluded_keys:
                work.omit(
                    key,
                    candidate.kind,
                    candidate.title,
                    candidate.source,
                    "作者排除",
                    references=candidate.references,
                    required=candidate.required,
                    visibility=candidate.visibility,
                )
                if candidate.key == "source:previous_chapter":
                    lead.pop("previous_chapter", None)
                continue
            chosen.append(candidate)

        # ---- budget: pins first, then required, then by priority; never cut silently
        chosen.sort(
            key=lambda item: (
                not item.pinned,
                not item.required,
                not item.immediate,
                LEAD_ORDER.index(item.source) if item.source in LEAD_ORDER else 99,
                -item.priority,
            )
        )
        used = 0
        conflicts: list[str] = []
        needed = 0
        included: list[tuple[_Candidate, int]] = []
        for candidate in chosen:
            cost = len(candidate.text) + 1 if candidate.text else 0
            if used + cost > SELECTION_CHARACTER_LIMIT:
                if candidate.pinned or candidate.required:
                    conflicts.append(candidate.title)
                    needed += cost
                    continue
                work.omit(
                    candidate.key,
                    candidate.kind,
                    candidate.title,
                    candidate.source,
                    "选材预算不足，按优先级省略",
                    references=candidate.references,
                    visibility=candidate.visibility,
                )
                continue
            used += cost
            included.append((candidate, cost))
        if conflicts:
            raise AISelectionBudgetConflict(
                {
                    "items": conflicts[:20],
                    "needed_characters": used + needed,
                    "limit_characters": SELECTION_CHARACTER_LIMIT,
                    "suggestion": (
                        f"本场必需或固定的资料约 {used + needed} 字，超过选材上限 "
                        f"{SELECTION_CHARACTER_LIMIT} 字。请把本场拆为两个场景分别准备"
                        "(例如按人物或时点拆分)，或取消部分固定项、排除不需要的资料。"
                    ),
                }
            )

        # ---- assemble lead sources in a fixed order
        grouped: dict[str, list[str]] = {}
        references: dict[str, list[tuple[str, str]]] = {}
        for candidate, _cost in included:
            if not candidate.text:
                continue
            grouped.setdefault(candidate.source, []).append(candidate.text)
            references.setdefault(candidate.source, []).extend(candidate.references)
        sources: list[ContextSource] = []
        required_sources: set[str] = set()
        for name in LEAD_ORDER:
            if name == "previous_chapter":
                if "previous_chapter" in lead:
                    sources.append(lead["previous_chapter"])
                    required_sources.add("previous_chapter")
                continue
            if name not in grouped:
                continue
            sources.append(
                ContextSource(
                    name,
                    tuple(dict.fromkeys(references[name])),
                    "\n".join(grouped[name]),
                    SOURCE_REASONS[name],
                    None,
                    False,
                )
            )
            if any(c.source == name and (c.required or c.pinned) for c, _ in included):
                required_sources.add(name)

        # ---- confirmed facts with the request focus (pins/exclusions of facts apply)
        if solo:
            # Confirmed manuscript facts are narrative-level: whether this character knows
            # them is not recorded, so a simulation never receives them by default.
            memory_source, recall = None, None
            work.notes.append("推演只用该人物可接触的资料;正文事实、设定与作者计划不默认附带")
        else:
            memory_source, recall = self._control._memory.focused_source(
                chapter_id, control.selection_policy(chapter_id), focus
            )
        fact_items: list[SelectionItem] = []
        if recall is not None:
            for fact in recall.selected:
                pinned_fact = recall.reasons.get(fact.id) == "pinned"
                matched = (recall.matched or {}).get(fact.id, ())
                fact_items.append(
                    SelectionItem(
                        key=f"fact:{fact.id}",
                        kind="fact",
                        title=fact.title,
                        decision="included",
                        reason=(
                            "作者固定"
                            if pinned_fact
                            else (
                                "本次请求提及:" + "、".join(matched)
                                if matched
                                else "作者已确认的前文事实，按文字关联与前文顺序排序"
                            )
                        ),
                        source="story_memory",
                        pinned=pinned_fact,
                        characters=recall.costs.get(fact.id, 0),
                        references=((fact.id, fact.revision_id),),
                        matched_terms=matched,
                    )
                )
            labels = {
                "excluded": "作者排除",
                "same_name_other": "同名异物:本次请求按上下文指向另一同名词条",
                "budget": "事实召回预算不足(24 项 / 10000 字)",
            }
            for fact_id, title, reason in recall.omitted[:100]:
                fact_items.append(
                    SelectionItem(
                        key=f"fact:{fact_id}",
                        kind="fact",
                        title=(title or "已失效事实")[:200],
                        decision="omitted",
                        reason=labels.get(reason, reason),
                        source="story_memory",
                    )
                )

        # ---- withheld secrets for a writer: active propositions nobody on stage holds and
        # the reader has not been shown. They may not reach the writer via any source.
        withheld: tuple[tuple[str, str], ...] = ()
        if restricted:
            withheld = tuple(
                (item.id, item.text)
                for item in propositions.values()
                if item.status == "active"
                and item.id not in work.available_propositions
                # What the reader knows is still a secret to a character who does not.
                and (solo or item.id not in reader_known)
            )

        manifest_items = tuple(
            SelectionItem(
                key=candidate.key,
                kind=candidate.kind,
                title=candidate.title[:200],
                decision="included",
                reason=candidate.reason,
                source=candidate.source,
                required=candidate.required,
                pinned=candidate.pinned,
                characters=cost
                if candidate.text
                else len(lead["previous_chapter"].text)
                if candidate.source == "previous_chapter" and "previous_chapter" in lead
                else 0,
                visibility=candidate.visibility,
                references=candidate.references,
                matched_terms=candidate.matched_terms,
            )
            for candidate, cost in included
        )
        mode = "deterministic" if recall is None else recall.mode
        retrieval_note = "词条与别名逐字匹配(不依赖语义服务)"
        if recall is not None and recall.semantic_note:
            retrieval_note += f";{recall.semantic_note}"
        excluded_sources = frozenset(
            key.split(":", 1)[1]
            for key in excluded_keys
            if key.startswith("source:") and key.split(":", 1)[1] in EXCLUDABLE_SOURCES
        )
        for source_name in sorted(excluded_sources - {"previous_chapter"}):
            work.omit(f"source:{source_name}", "source", source_name, source_name, "作者排除")
        manifest = SelectionManifest(
            purpose=request.purpose,
            branch_id=branch,
            at_event_id=None if point is None else point.id,
            at_event_title=None if point is None else point.title,
            time_note=time_note,
            viewpoint_character_id=viewpoint,
            viewpoint_name=None if viewpoint is None else names.get(viewpoint),
            policy_version=0 if policy is None else policy.version,
            retrieval_mode=mode,
            retrieval_note=retrieval_note,
            items=manifest_items + tuple(fact_items) + tuple(work.omitted),
            notes=tuple(dict.fromkeys(work.notes)),
        )
        return SelectionResult(
            lead_sources=tuple(sources),
            memory_source=memory_source,
            manifest=manifest,
            required_sources=frozenset(required_sources),
            excluded_sources=excluded_sources,
            withheld=withheld,
            item_texts=tuple(
                (candidate.key, candidate.text) for candidate, _cost in included if candidate.text
            ),
        )

    @staticmethod
    def _cap_open_items(work: "_Plan", kept: frozenset[str]) -> None:
        """P4-02: keep the open goals and threads most related to this chapter.

        Pinned and excluded keys are left to the pin/exclusion step. The rest are ranked by
        relevance (this chapter's neighbourhood, the request's words, characters on stage,
        then the latest chapter they point at) and those past the cap are listed as omitted
        with the reason, never dropped silently.
        """
        caps = {
            "goal": (MAX_OPEN_GOALS, "未完行动(目标推进)"),
            "thread": (MAX_OPEN_THREADS, "伏笔"),
        }
        ranked: dict[str, list[_Candidate]] = {kind: [] for kind in caps}
        for candidate in work.candidates:
            if candidate.kind in caps and candidate.key not in kept:
                ranked[candidate.kind].append(candidate)
        dropped: set[int] = set()
        for kind, (limit, label) in caps.items():
            group = sorted(
                ranked[kind],
                key=lambda item: (item.relevance, item.priority, item.key),
                reverse=True,
            )
            for candidate in group[limit:]:
                dropped.add(id(candidate))
                work.omit(
                    candidate.key,
                    candidate.kind,
                    candidate.title,
                    candidate.source,
                    f"{label}只取与本章最相关的 {limit} 项"
                    "(按与本章、出场人物和本次请求的相关度排序)",
                    references=candidate.references,
                    visibility=candidate.visibility,
                )
        if dropped:
            work.candidates = [item for item in work.candidates if id(item) not in dropped]

    @staticmethod
    def _reachable(
        work: "_Plan", character_id: str, names: dict[str, str], events: dict[str, Event]
    ) -> list["_Candidate"]:
        """P1-05: drop candidates the simulated character cannot reach, with reasons."""
        name = names.get(character_id, "人物")
        kept: list[_Candidate] = []
        for candidate in work.candidates:
            reason = ""
            if candidate.visibility in ("plan", "reader_known", "truth"):
                reason = "作者计划、读者已知或真相不是人物可接触的资料，不作为行动依据"
            elif candidate.kind == "entity":
                reason = "作者词条说明不一定为该人物所知，推演不默认附带"
            elif candidate.kind == "event":
                event = events.get(candidate.key.partition(":")[2])
                if event is None or character_id not in event.character_ids:
                    reason = f"{name}未参与此事件，是否知情未记录，不作为推演依据"
            if reason:
                work.omit(
                    candidate.key,
                    candidate.kind,
                    candidate.title,
                    candidate.source,
                    reason,
                    references=candidate.references,
                    visibility=candidate.visibility,
                )
                continue
            kept.append(candidate)
        return kept

    def _pinned_candidate(
        self,
        key: str,
        writer: bool,
        point: Event | None,
        order: StoryOrder,
        events: dict[str, Event],
        layout: BookLayout,
        propositions: dict[str, Proposition],
        stances: dict[str, Stance],
        items: tuple[object, ...],
        names: dict[str, str],
    ) -> "_Candidate | str":
        """A pinned record that retrieval did not find on its own, or why it cannot be sent."""
        kind, _, record_id = key.partition(":")
        if kind == "event":
            event = events.get(record_id)
            if event is None:
                return "固定的事件已归档、不存在或在其他分支"
            if point is not None and order.compare(event.id, point.id) == "after":
                return "固定的事件在本场故事时点之后，不能作为此刻已发生的事"
            unknown = point is not None and order.compare(event.id, point.id) == "unknown"
            return _Candidate(
                key=key,
                kind="event",
                title=f"固定事件《{event.title}》",
                source="story_causes",
                text=f"[作者固定·事件] {event.title}"
                + (f";{event.description.strip()}" if event.description.strip() else "")
                + (";与本场时点先后不明" if unknown else ""),
                reason="作者固定",
                references=((event.id, event.revision_id),),
            )
        if kind in ("goal", "thread", "state"):
            record = next(
                (
                    item
                    for item in items
                    if getattr(item, "kind", "") == kind and getattr(item, "id", "") == record_id
                ),
                None,
            )
            if record is None:
                return "固定的记录不存在"
            if isinstance(record, Goal):
                if record.status != "active":
                    return "固定的目标已归档"
                return _Candidate(
                    key=key,
                    kind="goal",
                    title=f"固定目标《{record.title}》",
                    source="open_actions",
                    text=f"[作者固定·目标] {record.title}"
                    + (f";冲突:{record.conflict}" if record.conflict.strip() else ""),
                    reason="作者固定(作者计划)",
                    visibility="plan",
                    references=((record.id, record.revision_id),),
                )
            if isinstance(record, Thread):
                if record.status in ("paid_off", "abandoned"):
                    return "固定的伏笔已兑现或放弃"
                return _Candidate(
                    key=key,
                    kind="thread",
                    title=f"固定伏笔《{record.title}》",
                    source="open_actions",
                    text=f"[作者固定·伏笔] {record.title}:{record.content.strip()}",
                    reason="作者固定(作者计划)",
                    visibility="plan",
                    references=((record.id, record.revision_id),),
                )
            assert isinstance(record, State)
            if record.archived:
                return "固定的处境已撤销"
            if point is None:
                return "未确定故事时点，无法核对固定的处境此刻是否生效"
            situation = self._control.situation_service
            if situation is None:
                return "人物处境不可用"
            result = situation.character_situation_at(
                layout.project_id, _situation_query(record.character_id, point.id, None)
            )
            if not any(entry.state.id == record.id for entry in result.entries):
                return "固定的处境在本场时点不生效(尚未开始、已结束或在其他分支)"
            label = ATTRIBUTE_LABELS.get(record.attribute, record.attribute)
            name = names.get(record.character_id, "人物")
            return _Candidate(
                key=key,
                kind="state",
                title=f"{name}·{label}·{record.label}",
                source="character_situation",
                text=f"[作者固定·处境·{name}] {label}·{record.label}:{record.value}",
                reason="作者固定",
                references=((record.id, record.revision_id),),
            )
        if kind == "stance":
            stance = stances.get(record_id)
            if stance is None or stance.status != "active":
                return "固定的认知已撤销或不存在"
            proposition = propositions.get(stance.proposition_id)
            if proposition is None or proposition.status != "active":
                return "固定认知所依据的命题已撤销"
            if stance.holder == "character":
                if point is None:
                    return "未确定故事时点，无法核对固定的人物认知此刻是否有效"
                knowledge = self._control.knowledge_service
                assert knowledge is not None
                snapshot = knowledge.knowledge_at(
                    layout.project_id,
                    KnowledgeAtQuery(
                        holder="character",
                        character_id=stance.character_id,
                        at_event_id=point.id,
                    ),
                )
                if not any(entry.stance.id == stance.id for entry in snapshot.entries):
                    return "固定的人物认知在本场时点尚未获得或已失效"
            holder = (
                names.get(stance.character_id or "", "人物")
                if stance.holder == "character"
                else "读者"
                if stance.holder == "reader"
                else "作者计划"
            )
            attitude = ATTITUDE_LABELS.get(stance.attitude, stance.attitude)
            return _Candidate(
                key=key,
                kind="stance",
                title=f"固定:{holder}{attitude}:{proposition.text[:40]}",
                source="character_knowledge",
                text=f"[作者固定·{holder}] {holder}{attitude}:{proposition.text}"
                + ("(人物所信，不等于客观事实)" if stance.holder == "character" else ""),
                reason="作者固定",
                visibility="character" if stance.holder == "character" else "plan",
                references=(
                    (stance.id, stance.revision_id),
                    (proposition.id, proposition.revision_id),
                ),
            )
        if kind == "proposition":
            proposition = propositions.get(record_id)
            if proposition is None or proposition.status != "active":
                return "固定的命题已撤销或不存在"
            return _Candidate(
                key=key,
                kind="proposition",
                title=f"固定设定:{proposition.text[:40]}",
                source="character_knowledge",
                text=f"[作者固定·设定] {proposition.text}"
                + ("" if writer else f"【客观真相:{TRUTH_LABELS[proposition.truth]}】"),
                reason="作者固定(作者明确允许本请求使用)",
                visibility="plan",
                references=((proposition.id, proposition.revision_id),),
            )
        if kind == "entity":
            entity = next(
                (item for item in self._entities(layout.project_id) if item.id == record_id), None
            )
            if entity is None or entity.archived:
                return "固定的词条已撤销或不存在"
            return _Candidate(
                key=key,
                kind="entity",
                title=f"词条《{entity.name}》",
                source="story_terms",
                text=f"[作者固定·名物] {entity.name}"
                + (f"(别名:{'、'.join(entity.aliases)})" if entity.aliases else "")
                + (f";{entity.note.strip()}" if entity.note.strip() else ""),
                reason="作者固定",
                references=((entity.id, entity.revision_id),),
            )
        return "无法识别的固定项"

    # ------------------------------------------------------------------ preview and checks

    def preview(self, chapter_id: str, data: SelectionPreviewInput) -> SelectionPreview:
        """The selection a preparation would freeze, with why it would be refused; no writes."""
        scene = None
        if data.scene_id is not None:
            if self._scene_goal_reader is None:
                raise StoryControlInvalid
            try:
                _, scene = self._scene_goal_reader(chapter_id, data.scene_id, data.scene_version)
            except DomainError:
                raise StoryControlInvalid from None
        request = SelectionRequest(
            chapter_id, data.purpose, scene, data.story_event_id, data.branch_id
        )
        try:
            result = self.select(request)
        except (AISelectionBudgetConflict, AISelectionBlocked) as error:
            problem = str(error.details.get("suggestion") or error.details.get("reason") or "")
            return self._blocked_preview(chapter_id, data, scene, problem or error.message)
        except RecallPinsInvalid as error:
            # A pinned fact that is withdrawn, stale or over the fact budget blocks the
            # preparation; the preview reports it as a blocked state instead of an error,
            # with the split plan (P4-02) when the refusal carries one.
            problem = "固定的事实已失效或超出事实召回预算，请调整召回设置"
            raw = error.details.get("split_plan")
            plan = None if raw is None else RecallSplitPlan.model_validate(raw)
            if plan is not None:
                problem += ";" + plan.suggestion
            blocked = self._blocked_preview(chapter_id, data, scene, problem)
            return blocked.model_copy(update={"split_plan": plan})
        manifest = result.manifest
        return SelectionPreview(
            chapter_id=chapter_id,
            purpose=manifest.purpose,  # type: ignore[arg-type]
            branch_id=manifest.branch_id,
            at_event_id=manifest.at_event_id,
            at_event_title=manifest.at_event_title,
            time_note=manifest.time_note,
            viewpoint_character_id=manifest.viewpoint_character_id,
            viewpoint_name=manifest.viewpoint_name,
            policy_version=manifest.policy_version,
            retrieval_mode=manifest.retrieval_mode,
            retrieval_note=manifest.retrieval_note,
            items=[
                SelectionPreviewItem(
                    key=item.key,
                    kind=item.kind,
                    title=item.title,
                    decision=item.decision,  # type: ignore[arg-type]
                    reason=item.reason,
                    source=item.source,
                    required=item.required,
                    pinned=item.pinned,
                    characters=item.characters,
                    visibility=item.visibility,
                    references=[list(ref) for ref in item.references],
                    matched_terms=list(item.matched_terms),
                )
                for item in manifest.items
            ],
            notes=list(manifest.notes),
            blocked=False,
            problem=None,
            used_characters=sum(
                item.characters
                for item in manifest.items
                if item.decision == "included" and item.source != "story_memory"
            ),
            character_limit=SELECTION_CHARACTER_LIMIT,
        )

    @staticmethod
    def _blocked_preview(
        chapter_id: str, data: SelectionPreviewInput, scene: SceneTarget | None, problem: str
    ) -> SelectionPreview:
        return SelectionPreview(
            chapter_id=chapter_id,
            purpose=data.purpose,
            branch_id=data.branch_id,
            at_event_id=data.story_event_id,
            at_event_title=None,
            time_note="",
            viewpoint_character_id=None if scene is None else scene.pov_character_id,
            viewpoint_name=None if scene is None else scene.pov_character_name,
            policy_version=0,
            retrieval_mode="deterministic",
            retrieval_note=None,
            items=[],
            notes=[],
            blocked=True,
            problem=problem,
            used_characters=0,
            character_limit=SELECTION_CHARACTER_LIMIT,
        )

    def verify(self, chapter_id: str, manifest: SelectionManifest | None) -> None:
        """Re-check every included source version right before a send (no re-selection).

        Facts and the previous chapter are re-checked by each request's own head check.
        """
        if manifest is None:
            return
        included = [
            item
            for item in manifest.items
            if item.decision == "included" and item.kind not in ("fact", "chapter")
        ]
        if not included:
            return
        project_id = self._control._chapter_project(chapter_id)
        current: dict[str, str] = {}
        for record in self._control._items(project_id):
            retired = getattr(record, "archived", False) or getattr(record, "status", "") in (
                "archived",
                "paid_off",
                "abandoned",
            )
            current[str(getattr(record, "id", ""))] = (
                "" if retired else str(getattr(record, "revision_id", ""))
            )
        knowledge = self._control.knowledge_service
        if knowledge is not None:
            for known in knowledge._items(project_id):
                current[known.id] = "" if known.status == "withdrawn" else known.revision_id
        for entity in self._entities(project_id):
            current[entity.id] = "" if entity.archived else entity.revision_id
        situation = self._control.situation_service
        changed: list[str] = []
        for item in included:
            if item.kind == "traits":
                traits = (
                    None
                    if situation is None
                    else situation._repository.get(project_id, item.references[0][0])
                )
                if traits is None or traits.revision_id != item.references[0][1]:
                    changed.append(item.title)
                continue
            if item.kind == "plan":
                brief = None if self._plans is None else self._plans(item.references[0][0])
                if brief is None or brief.revision_id != item.references[0][1]:
                    changed.append(item.title)
                continue
            if any(current.get(ref_id) != revision for ref_id, revision in item.references):
                changed.append(item.title)
        if changed:
            raise AISelectionChanged({"items": changed[:20]})


def _situation_query(character_id: str, event_id: str, branch: str | None) -> SituationQuery:
    return SituationQuery(character_id=character_id, at_event_id=event_id, branch_id=branch)


class StoryEntityRepository(Protocol):
    def list(self, project_id: str) -> tuple[StoryEntity, ...]: ...

    def history(self, project_id: str, entity_id: str) -> builtins.list[EntityRevision]: ...

    def save(
        self,
        item: StoryEntity,
        expected_version: int,
        validate: Callable[[tuple[StoryEntity, ...]], None],
    ) -> StoryEntity: ...
