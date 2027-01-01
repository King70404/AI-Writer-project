"""P1-06 whole-book plan: supporting character agendas, the plan board, impact and dormancy.

Everything here is author-owned or read-only; nothing causes a model request.

Plan nodes are goals, threads, events, states and goal stages (``stage:<goal>/<stage>``). A
stage or an agenda that depends on nodes keeps the versions they had when the author last
confirmed it (its basis). When a node changes, only its dependents (transitively through
stages) show "needs review"; everything else keeps its basis and its place. The impact
preview lists exactly those dependents before or after a change.
"""

import builtins
from collections import deque
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import uuid4

from aiwebnovel.novel_structure.application.queries import GetChapterContentQuery
from aiwebnovel.story_control.book_plan_models import (
    DEFAULT_DORMANT_AFTER,
    MAX_AGENDAS,
    MAX_DORMANT_ITEMS,
    AgendaHistory,
    AgendaInvalid,
    AgendaNotFound,
    AgendaRevision,
    AgendaView,
    BookPlanBoard,
    ChangedNode,
    DormantItem,
    ImpactItem,
    ImpactPreview,
    LineView,
    SaveAgenda,
    SceneRef,
    StageView,
    StoryAgenda,
    ThreadTurns,
)
from aiwebnovel.story_control.models import (
    ControlItem,
    Event,
    Goal,
    NodeVersion,
    State,
    StoryControlInvalid,
    Thread,
    stage_version,
)
from aiwebnovel.story_control.service import (
    OPEN_THREAD_STATUSES,
    BookLayout,
    StoryControlService,
)

if TYPE_CHECKING:
    from aiwebnovel.story_control.knowledge import KnowledgeService


class AgendaRepository(Protocol):
    def list(self, project_id: str) -> tuple[StoryAgenda, ...]: ...

    def history(self, project_id: str, agenda_id: str) -> builtins.list[AgendaRevision]: ...

    def save(
        self,
        item: StoryAgenda,
        expected_version: int,
        validate: Callable[[tuple[StoryAgenda, ...]], None],
    ) -> StoryAgenda: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _changed(
    basis: Iterable[NodeVersion], versions: dict[str, str], titles: dict[str, str]
) -> list[ChangedNode]:
    changed = []
    for item in basis:
        current = versions.get(item.key)
        if current == item.version:
            continue
        changed.append(
            ChangedNode(
                key=item.key,
                title=titles.get(item.key, item.key),
                change="removed" if current is None else "changed",
            )
        )
    return changed


def node_titles(items: Iterable[ControlItem]) -> dict[str, str]:
    titles: dict[str, str] = {}
    for item in items:
        if isinstance(item, Goal):
            titles[f"goal:{item.id}"] = f"目标《{item.title}》"
            for stage in item.stages:
                titles[f"stage:{item.id}/{stage.id}"] = f"《{item.title}》阶段“{stage.title}”"
        elif isinstance(item, Thread):
            titles[f"thread:{item.id}"] = f"伏笔《{item.title}》"
        elif isinstance(item, Event):
            titles[f"event:{item.id}"] = f"事件《{item.title}》"
        elif isinstance(item, State):
            titles[f"state:{item.id}"] = f"人物状态《{item.label}》"
    return titles


class BookPlanService:
    def __init__(
        self,
        repository: AgendaRepository,
        control: StoryControlService,
        knowledge: "KnowledgeService | None" = None,
    ) -> None:
        self._repository = repository
        self._control = control
        self._knowledge = knowledge

    # ------------------------------------------------------------------ agendas

    def _agendas(self, project_id: str) -> tuple[StoryAgenda, ...]:
        return self._repository.list(project_id)

    def save_agenda(
        self, project_id: str, agenda_id: str | None, data: SaveAgenda, expected_version: int
    ) -> StoryAgenda:
        current = {item.id: item for item in self._agendas(project_id)}
        previous = None if agenda_id is None else current.get(agenda_id)
        if agenda_id is not None and previous is None:
            raise AgendaNotFound
        if agenda_id is None and expected_version != 0:
            raise AgendaInvalid
        items = self._control._items(project_id)
        try:
            self._control._require_characters(
                project_id,
                (data.character_id, *(item.character_id for item in data.alliances)),
            )
            self._control.require_nodes(items, [*data.depends_on, *data.consequences])
        except StoryControlInvalid:
            raise AgendaInvalid from None
        if previous is None and data.archived:
            raise AgendaInvalid
        propositions = [item.proposition_id for item in data.misjudgments if item.proposition_id]
        if propositions:
            known = (
                set()
                if self._knowledge is None
                else {
                    item.proposition.id for item in self._knowledge.board(project_id).propositions
                }
            )
            old = (
                set()
                if previous is None
                else {item.proposition_id for item in previous.misjudgments}
            )
            if any(item not in known and item not in old for item in propositions):
                raise AgendaInvalid
        document = data.model_dump(exclude={"reconfirm"})
        restamp = (
            previous is None
            or data.reconfirm
            or previous.reaction != data.reaction
            or previous.depends_on != data.depends_on
        )
        if restamp:
            versions = self._control.node_versions(items)
            basis = [{"key": key, "version": versions.get(key)} for key in data.depends_on]
        else:
            assert previous is not None
            basis = [item.model_dump() for item in previous.basis]
        now = _now()
        agenda = StoryAgenda.model_validate(
            {
                **document,
                "basis": basis,
                "id": agenda_id or str(uuid4()),
                "revision_id": str(uuid4()),
                "project_id": project_id,
                "version": expected_version + 1,
                "created_at": now if previous is None else previous.created_at,
                "updated_at": now,
            }
        )

        def validate(saved: tuple[StoryAgenda, ...]) -> None:
            if agenda_id is None and len(saved) >= MAX_AGENDAS:
                raise AgendaInvalid

        return self._repository.save(agenda, expected_version, validate)

    def agenda_history(self, project_id: str, agenda_id: str) -> AgendaHistory:
        return AgendaHistory(
            project_id=project_id,
            agenda_id=agenda_id,
            revisions=self._repository.history(project_id, agenda_id),
        )

    # ------------------------------------------------------------------ board

    def _scene_refs(self, layout: BookLayout, goal: Goal, stage_id: str) -> list[SceneRef]:
        stage = next(item for item in goal.stages if item.id == stage_id)
        refs = []
        for scene in stage.required_scenes:
            chapter = layout.chapter(scene.chapter_id)
            refs.append(
                SceneRef(
                    title=scene.title,
                    chapter_id=scene.chapter_id,
                    chapter_title=None if chapter is None else chapter.title,
                    scene_id=scene.scene_id,
                    problem="missing_chapter"
                    if scene.chapter_id is not None and chapter is None
                    else None,
                )
            )
        return refs

    def board(self, project_id: str, dormant_after: int = DEFAULT_DORMANT_AFTER) -> BookPlanBoard:
        items = self._control._items(project_id)
        layout = self._control._layout(project_id)
        versions = self._control.node_versions(items)
        titles = node_titles(items)
        names = {
            item.character_id: item.name for item in self._control.character_options(project_id)
        }
        goals = self._control._of(items, Goal)
        ordered = sorted(
            goals,
            key=lambda item: (
                item.scope != "book",
                item.line != "main",
                layout.volume_ids.index(item.volume_id)
                if item.volume_id in layout.volume_ids
                else len(layout.volume_ids),
            ),
        )
        lines = []
        decisions: list[str] = []
        for goal in ordered:
            stages = []
            for stage in goal.stages:
                changed = _changed(stage.basis, versions, titles)
                stages.append(
                    StageView(
                        key=f"stage:{goal.id}/{stage.id}",
                        stage=stage,
                        version=stage_version(stage),
                        needs_review=bool(changed),
                        changed=changed,
                        scenes=self._scene_refs(layout, goal, stage.id),
                    )
                )
            ending: Literal["decided", "undecided", "not_applicable"] = (
                "not_applicable"
                if goal.scope != "book"
                else "decided"
                if goal.outcome.strip()
                else "undecided"
            )
            if ending == "undecided" and goal.status == "active":
                decisions.append(
                    f"全书目标《{goal.title}》的结局尚未由作者决定"
                    + (f"(有 {len(goal.ending_options)} 个备选结局)" if goal.ending_options else "")
                )
            lines.append(
                LineView(
                    goal_id=goal.id,
                    goal_version=goal.version,
                    title=goal.title,
                    scope=goal.scope,
                    volume_id=goal.volume_id,
                    line=goal.line,
                    status=goal.status,
                    conflict=goal.conflict,
                    ending=ending,
                    outcome=goal.outcome,
                    ending_options=list(goal.ending_options),
                    stages=stages,
                )
            )
        if not any(goal.scope == "book" and goal.status == "active" for goal in goals):
            decisions.insert(
                0, "尚未确定全书目标(核心矛盾);可以从一句灵感或旧稿生成候选后由作者采用"
            )
        agendas = []
        for agenda in self._agendas(project_id):
            if agenda.archived:
                continue
            changed = _changed(agenda.basis, versions, titles)
            who = names.get(agenda.character_id, "未知人物")
            if agenda.reaction.kind == "undecided" and agenda.depends_on:
                decisions.append(f"{who}对所依赖节点的反应尚未决定(《{agenda.title}》)")
            if not agenda.decided:
                decisions.append(f"{who}的场外行动《{agenda.title}》仍是暂定,不作为场外事实")
            agendas.append(
                AgendaView(
                    agenda=agenda,
                    character_name=names.get(agenda.character_id),
                    ally_names={
                        item.character_id: names[item.character_id]
                        for item in agenda.alliances
                        if item.character_id in names
                    },
                    needs_review=bool(changed),
                    changed=changed,
                )
            )
        threads = [
            ThreadTurns(
                thread_id=item.id,
                title=item.title,
                status=item.status,
                version=item.version,
                dispositions=list(item.dispositions),
            )
            for item in self._control._of(items, Thread)
        ]
        last_written, dormant, unknown = self._dormancy(layout, items, names, dormant_after)
        return BookPlanBoard(
            project_id=project_id,
            lines=lines,
            agendas=agendas,
            threads=threads,
            dormant_after=dormant_after,
            last_written_chapter_id=last_written,
            dormant=dormant,
            dormant_unknown=unknown,
            open_decisions=decisions,
        )

    # ------------------------------------------------------------------ dormancy

    def _last_written(self, layout: BookLayout) -> int | None:
        for index in range(len(layout.chapters) - 1, -1, -1):
            chapter = layout.chapters[index]
            content = self._control._structure.get_chapter_content(
                GetChapterContentQuery(chapter.chapter_id)
            )
            if content.content.strip():
                return index
        return None

    def _dormancy(
        self,
        layout: BookLayout,
        items: tuple[ControlItem, ...],
        names: dict[str, str],
        threshold: int,
    ) -> tuple[str | None, list[DormantItem], list[DormantItem]]:
        """Open threads, open promises and characters untouched for ``threshold`` chapters.

        Only records that name a chapter count as a touch (evidence quotes, events placed in
        a chapter); a thing with no such record is listed as unknown, never as dormant.
        """
        last = self._last_written(layout)
        if last is None:
            return None, [], []

        def index(chapter_id: str | None) -> int | None:
            chapter = layout.chapter(chapter_id)
            return None if chapter is None else layout.index(chapter.chapter_id)

        def entry(
            kind: str, key: str, title: str, touched: Iterable[int | None], reason: str
        ) -> tuple[DormantItem, bool]:
            known = [item for item in touched if item is not None and item <= last]
            if not known:
                return (
                    DormantItem(
                        kind=kind,  # type: ignore[arg-type]
                        key=key,
                        title=title,
                        last_chapter_id=None,
                        last_chapter_title=None,
                        gap=None,
                        reason=reason,
                    ),
                    False,
                )
            latest = max(known)
            chapter = layout.chapters[latest]
            gap = last - latest
            return (
                DormantItem(
                    kind=kind,  # type: ignore[arg-type]
                    key=key,
                    title=title,
                    last_chapter_id=chapter.chapter_id,
                    last_chapter_title=chapter.title,
                    gap=gap,
                    reason=f"最后一次出现在《{chapter.title}》,之后已写 {gap} 章",
                ),
                gap >= threshold,
            )

        dormant: list[DormantItem] = []
        unknown: list[DormantItem] = []

        def add(result: tuple[DormantItem, bool]) -> None:
            item, is_dormant = result
            if item.gap is None:
                unknown.append(item)
            elif is_dormant:
                dormant.append(item)

        threads = self._control._of(items, Thread)
        events = [item for item in self._control._of(items, Event) if not item.archived]
        states = [item for item in self._control._of(items, State) if not item.archived]
        for thread in threads:
            if thread.status not in OPEN_THREAD_STATUSES:
                continue
            add(
                entry(
                    "thread",
                    f"thread:{thread.id}",
                    f"伏笔《{thread.title}》",
                    (index(anchor.chapter_id) for anchor in thread.anchors),
                    "没有原文证据,无法判断搁置了多久",
                )
            )
        for state in states:
            if state.attribute != "promise" or state.end_event_id is not None:
                continue
            add(
                entry(
                    "promise",
                    f"state:{state.id}",
                    f"{names.get(state.character_id, '未知人物')}的承诺《{state.label}》",
                    (index(item.chapter_id) for item in state.evidence),
                    "没有原文证据,无法判断搁置了多久",
                )
            )
        touches: dict[str, list[int | None]] = {key: [] for key in names}
        for event in events:
            for who in (*event.character_ids, event.viewpoint_character_id):
                if who in touches:
                    touches[who].append(index(event.chapter_id))
        for state in states:
            for who in (state.character_id, state.target_character_id):
                if who in touches:
                    touches[who].extend(index(item.chapter_id) for item in state.evidence)
        for thread in threads:
            for who in thread.character_ids:
                if who in touches:
                    touches[who].extend(index(anchor.chapter_id) for anchor in thread.anchors)
        for character_id, name in names.items():
            add(
                entry(
                    "character",
                    f"character:{character_id}",
                    f"人物 {name}",
                    touches[character_id],
                    "没有任何带章节的记录(事件、状态证据、伏笔证据),无法判断",
                )
            )
        dormant.sort(key=lambda item: -(item.gap or 0))
        return (
            layout.chapters[last].chapter_id,
            dormant[:MAX_DORMANT_ITEMS],
            unknown[:MAX_DORMANT_ITEMS],
        )

    # ------------------------------------------------------------------ impact

    def impact(self, project_id: str, key: str) -> ImpactPreview:
        """Plan stages, agendas and required scenes that depend on ``key``, transitively."""
        items = self._control._items(project_id)
        titles = node_titles(items)
        agendas = [item for item in self._agendas(project_id) if not item.archived]
        if key not in self._control.node_versions(items) and not any(
            key == f"agenda:{a.id}" for a in agendas
        ):
            raise StoryControlInvalid
        dependents: dict[str, list[tuple[str, str, str]]] = {}
        stage_keys: list[str] = []
        stage_scenes: dict[str, list[str]] = {}
        for goal in self._control._of(items, Goal):
            for stage in goal.stages:
                stage_key = f"stage:{goal.id}/{stage.id}"
                stage_keys.append(stage_key)
                stage_scenes[stage_key] = [scene.title for scene in stage.required_scenes]
                for node in stage.depends_on:
                    dependents.setdefault(node, []).append(("stage", stage_key, titles[stage_key]))
        names = {
            item.character_id: item.name for item in self._control.character_options(project_id)
        }
        for agenda in agendas:
            title = f"{names.get(agenda.character_id, '未知人物')}的场外行动《{agenda.title}》"
            origin = f"agenda:{agenda.id}"
            titles[origin] = title
            for result_key in agenda.consequences:
                if result_key not in titles:
                    continue
                kind = "stage" if result_key.startswith("stage:") else "result"
                dependents.setdefault(origin, []).append((kind, result_key, titles[result_key]))
                if result_key.startswith("goal:"):
                    for child in stage_keys:
                        if child.startswith("stage:" + result_key.split(":", 1)[1] + "/"):
                            dependents.setdefault(result_key, []).append(
                                ("stage", child, titles[child])
                            )
            for node in agenda.depends_on:
                dependents.setdefault(node, []).append(("agenda", f"agenda:{agenda.id}", title))
        # A goal's change reaches whatever depends on any of its stages as well.
        start = [key]
        if key.startswith("goal:"):
            goal_id = key.split(":", 1)[1]
            start.extend(item for item in stage_keys if item.startswith(f"stage:{goal_id}/"))
        affected: list[ImpactItem] = []
        seen = set(start)
        queue = deque((node, 0) for node in start)
        while queue:
            node, depth = queue.popleft()
            for kind, dependent, title in dependents.get(node, []):
                if dependent in seen:
                    continue
                seen.add(dependent)
                affected.append(
                    ImpactItem(key=dependent, kind=kind, title=title, via=node, depth=depth + 1)  # type: ignore[arg-type]
                )
                queue.append((dependent, depth + 1))
                if kind == "stage":
                    for number, scene in enumerate(stage_scenes[dependent], start=1):
                        affected.append(
                            ImpactItem(
                                key=f"{dependent}#scene{number}",
                                kind="scene",
                                title=f"所需场景“{scene}”",
                                via=dependent,
                                depth=depth + 2,
                            )
                        )
        stages_hit = {item.key for item in affected if item.kind == "stage"}
        agendas_hit = {item.key for item in affected if item.kind == "agenda"}
        return ImpactPreview(
            project_id=project_id,
            key=key,
            title=titles.get(key, key),
            affected=affected,
            unaffected_stages=len([item for item in stage_keys if item not in stages_hit])
            - len([item for item in start if item.startswith("stage:")]),
            unaffected_agendas=len(agendas) - len(agendas_hit) - int(key.startswith("agenda:")),
        )
