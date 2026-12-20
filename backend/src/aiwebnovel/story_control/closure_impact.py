"""P1-07 impact review: what a change definitely outdates and what it may affect.

For one changed source (a chapter's text, a fact, an event, a stance, a proposition, a
state, a plot thread or a retrieval term) this reads, without any model:

* **stale (明确过期)**: anything that cites the source at a version that is no longer
  current, or cites a record whose quoted evidence is no longer in the current text:
  prepared runs, chapter drafts, reviews and handoffs (the requests' frozen source
  references and P1-04 selection), summaries (their coverage), unadopted closure
  candidates, and records whose evidence quotes the changed chapter;
* **possible (可能受影响)**: later chapters, summaries, records and requests inside the
  change's time window that name the same characters, items or claim, without citing it.

Chapters outside the window or without any such mention are not listed (not locked). The
author records keep / add setup (a planned plot thread) / local rewrite per item; a decision
holds only for the change version it was made for. Nothing here rewrites any text.
"""

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from aiwebnovel.story_control.closure_models import (
    EXCERPT_RADIUS,
    MAX_IMPACT_ITEMS,
    ImpactCategory,
    ImpactCertainty,
    ImpactChanged,
    ImpactDecisionView,
    ImpactInvalid,
    ImpactItem,
    ImpactLocation,
    ImpactReport,
    ImpactReviewRecord,
    RecordReview,
)
from aiwebnovel.story_control.closure_sources import FrozenRequest
from aiwebnovel.story_control.knowledge_models import Proposition, Stance
from aiwebnovel.story_control.models import (
    Event,
    RecallPolicy,
    SaveThread,
    State,
    StoryControlInvalid,
    StoryControlNotFound,
    Thread,
)
from aiwebnovel.story_control.retrieval_models import StoryEntity
from aiwebnovel.story_control.service import StoryControlService
from aiwebnovel.story_control.story_time import StoryOrder
from aiwebnovel.story_memory.models import Fact

if TYPE_CHECKING:
    from aiwebnovel.story_control.closure import ClosureService

KIND_LABELS = {
    "chapter": "章节正文",
    "fact": "事实",
    "event": "事件",
    "stance": "认知",
    "proposition": "命题",
    "state": "人物状态",
    "thread": "伏笔",
    "entity": "名物与别名",
}
REQUEST_LABELS = {"run": "逐段任务", "draft": "整章候选稿", "review": "评审", "handoff": "外部交接"}
REQUEST_CATEGORY: dict[str, ImpactCategory] = {
    "run": "candidate",
    "draft": "candidate",
    "review": "review",
    "handoff": "handoff",
}
MIN_TERM = 2
MAX_LOCATIONS = 3


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class _Context:
    project_id: str
    order: list[str]
    titles: dict[str, str]
    revisions: dict[str, str]
    events: dict[str, Event]
    states: dict[str, State]
    threads: dict[str, Thread]
    policies: list[RecallPolicy]
    propositions: dict[str, Proposition]
    stances: dict[str, Stance]
    facts: dict[str, Fact]
    entities: dict[str, StoryEntity]
    names: dict[str, str]
    texts: dict[str, str] = field(default_factory=dict)

    def position(self, chapter_id: str | None) -> int | None:
        if chapter_id is None or chapter_id not in self.revisions:
            return None
        return self.order.index(chapter_id)


class ImpactReviewStore(Protocol):
    def list(self, project_id: str) -> list[ImpactReviewRecord]: ...

    def add(self, review: ImpactReviewRecord) -> ImpactReviewRecord: ...


class ImpactService:
    def __init__(
        self,
        control: StoryControlService,
        closures: "ClosureService",
        frozen_reader: Callable[[str, Iterable[str]], list[FrozenRequest]],
        reviews: "ImpactReviewStore",
    ) -> None:
        self._control = control
        self._closures = closures
        self._frozen = frozen_reader
        self._reviews = reviews

    # ------------------------------------------------------------------ context

    def _context(self, project_id: str) -> _Context:
        control = self._control
        layout = control._layout(project_id)
        items = control._items(project_id)
        knowledge = (
            ()
            if control.knowledge_service is None
            else (control.knowledge_service._items(project_id))
        )
        facts, _ = control._memory.project_facts(project_id)
        material = control.material_service
        entities = () if material is None else material._entities(project_id)
        return _Context(
            project_id=project_id,
            order=[item.chapter_id for item in layout.chapters],
            titles={item.chapter_id: item.title for item in layout.chapters},
            revisions=control.chapter_revisions(project_id),
            events={item.id: item for item in control._of(items, Event)},
            states={item.id: item for item in control._of(items, State)},
            threads={item.id: item for item in control._of(items, Thread)},
            policies=control._of(items, RecallPolicy),
            propositions={item.id: item for item in knowledge if isinstance(item, Proposition)},
            stances={item.id: item for item in knowledge if isinstance(item, Stance)},
            facts={item.id: item for item in facts},
            entities={item.id: item for item in entities},
            names={item.character_id: item.name for item in control.character_options(project_id)},
        )

    def _text(self, ctx: _Context, chapter_id: str) -> str:
        if chapter_id not in ctx.texts:
            try:
                [(_, text)] = self._control.chapter_texts(ctx.project_id, [chapter_id])
            except (StoryControlInvalid, ValueError):
                text = ""
            ctx.texts[chapter_id] = text
        return ctx.texts[chapter_id]

    def _character_terms(self, ctx: _Context, character_ids: Iterable[str]) -> list[str]:
        wanted = set(character_ids)
        terms = [ctx.names[item] for item in wanted if item in ctx.names]
        for entity in ctx.entities.values():
            if getattr(entity, "character_id", None) in wanted and not entity.archived:
                terms.extend(entity.terms())
        return terms

    def _entity_terms_in(self, ctx: _Context, texts: Iterable[str]) -> list[str]:
        joined = "\n".join(texts)
        terms: list[str] = []
        for entity in ctx.entities.values():
            if entity.archived:
                continue
            names = entity.terms()
            if any(name in joined for name in names if len(name) >= MIN_TERM):
                terms.extend(names)
        return terms

    # ------------------------------------------------------------------ change subject

    def _current_version(self, ctx: _Context, kind: str, entity_id: str) -> str | None:
        if kind == "chapter":
            return ctx.revisions.get(entity_id)
        pool: dict[
            str, dict[str, Fact | Event | Stance | Proposition | State | Thread | StoryEntity]
        ]
        pool = {
            "fact": dict(ctx.facts),
            "event": dict(ctx.events),
            "stance": dict(ctx.stances),
            "proposition": dict(ctx.propositions),
            "state": dict(ctx.states),
            "thread": dict(ctx.threads),
            "entity": dict(ctx.entities),
        }
        item = pool[kind].get(entity_id)
        return None if item is None else str(item.revision_id)

    def _event_window(self, ctx: _Context, start: str | None) -> tuple[set[str], str]:
        """Chapters from a story event onward (story time), skipping pure flashbacks."""
        if start is None or start not in ctx.events:
            return set(ctx.order), "起点未知，按全书核对"
        order = StoryOrder([item for item in ctx.events.values() if not item.archived])
        later = {
            item.id
            for item in ctx.events.values()
            if not item.archived and order.compare(start, item.id) in ("before", "same")
        }
        earlier = {
            item.id
            for item in ctx.events.values()
            if not item.archived and order.compare(item.id, start) == "before"
        }
        chapters = {ctx.events[item].chapter_id for item in later if ctx.events[item].chapter_id}
        begin = ctx.position(ctx.events[start].chapter_id)
        if begin is not None:
            for index, chapter_id in enumerate(ctx.order):
                if index < begin:
                    continue
                narrated = {
                    item.id for item in ctx.events.values() if item.chapter_id == chapter_id
                }
                # A chapter that only narrates earlier moments (倒叙) is outside the window.
                if narrated and narrated <= earlier:
                    continue
                chapters.add(chapter_id)
        title = ctx.events[start].title
        return {item for item in chapters if item}, f"故事时间自《{title}》起"

    def _chapter_window(self, ctx: _Context, chapter_id: str | None, inclusive: bool) -> set[str]:
        begin = ctx.position(chapter_id)
        if begin is None:
            return set(ctx.order)
        return {
            item
            for index, item in enumerate(ctx.order)
            if index > begin or (inclusive and index == begin)
        }

    def _subject(
        self, ctx: _Context, kind: str, entity_id: str
    ) -> tuple[str, str, str, set[str], list[str], set[str]]:
        """label, change text, window text, window chapters, terms, related keys."""
        if kind == "chapter":
            title = ctx.titles.get(entity_id, "已删除的章节")
            return (
                f"《{title}》正文",
                "章节正文已改动;引用旧修订的结果已过期",
                "叙述顺序在本章之后",
                self._chapter_window(ctx, entity_id, False),
                [],
                set(),
            )
        if kind == "fact":
            fact = ctx.facts.get(entity_id)
            if fact is None:
                return ("已删除的事实", "事实已不存在", "全书", set(ctx.order), [], set())
            texts = [fact.title, fact.text, fact.quote]
            valid = fact.status == "confirmed" and not fact.stale
            terms = self._entity_terms_in(ctx, texts)
            terms += [
                term
                for entity in ctx.entities.values()
                if entity_id in entity.fact_ids
                for term in entity.terms()
            ]
            return (
                f"事实《{fact.title}》",
                "事实已改动" if valid else "事实已失效(来源正文改动、未确认或被拒绝)",
                "叙述顺序在事实所在章之后",
                self._chapter_window(ctx, fact.chapter_id, False),
                terms,
                set(),
            )
        if kind == "event":
            event = ctx.events.get(entity_id)
            if event is None:
                return ("已删除的事件", "事件已不存在", "全书", set(ctx.order), [], set())
            window, text = self._event_window(ctx, entity_id)
            related = {
                f"state:{item.id}"
                for item in ctx.states.values()
                if entity_id in (item.start_event_id, item.end_event_id)
            } | {
                f"stance:{item.id}"
                for item in ctx.stances.values()
                if entity_id in (item.start_event_id, item.end_event_id)
            }
            return (
                f"事件《{event.title}》",
                "事件已改动" + ("(已归档)" if event.archived else ""),
                text,
                window,
                self._character_terms(ctx, event.character_ids),
                related,
            )
        if kind in ("stance", "proposition"):
            return self._knowledge_subject(ctx, kind, entity_id)
        if kind == "state":
            state = ctx.states.get(entity_id)
            if state is None:
                return ("已删除的人物状态", "人物状态已不存在", "全书", set(ctx.order), [], set())
            window, text = self._event_window(ctx, state.start_event_id)
            people = [state.character_id] + (
                [state.target_character_id] if state.target_character_id else []
            )
            return (
                f"人物状态《{ctx.names.get(state.character_id, '人物')}·{state.label}》",
                "人物状态已改动" + ("(已撤销)" if state.archived else ""),
                text,
                window,
                self._character_terms(ctx, people) + self._entity_terms_in(ctx, [state.label]),
                set(),
            )
        if kind == "thread":
            thread = ctx.threads.get(entity_id)
            if thread is None:
                return ("已删除的伏笔", "伏笔已不存在", "全书", set(ctx.order), [], set())
            first = next(
                (anchor.chapter_id for anchor in thread.anchors),
                thread.planned_setup_chapter_id,
            )
            return (
                f"伏笔《{thread.title}》",
                "伏笔已改动",
                "叙述顺序在伏笔埋设章及之后",
                self._chapter_window(ctx, first, True),
                self._character_terms(ctx, thread.character_ids)
                + self._entity_terms_in(ctx, [thread.title, thread.content]),
                set(),
            )
        entity = ctx.entities.get(entity_id)
        if entity is None:
            return ("已删除的名物", "名物已不存在", "全书", set(ctx.order), [], set())
        terms = list(entity.terms())
        history = self._entity_history(ctx.project_id, entity_id)
        for name in history:
            if name not in terms:
                terms.append(name)
        return (
            f"名物《{entity.name}》",
            "名物或别名已改动",
            "全书",
            set(ctx.order),
            terms,
            set(),
        )

    def _entity_history(self, project_id: str, entity_id: str) -> list[str]:
        material = self._control.material_service
        if material is None:
            return []
        try:
            history = material.entity_history(project_id, entity_id)
        except Exception:  # noqa: BLE001 - an unknown history just adds no old names
            return []
        names: list[str] = []
        for revision in history.revisions:
            names.extend(revision.item.terms())
        return names

    def _knowledge_subject(
        self, ctx: _Context, kind: str, entity_id: str
    ) -> tuple[str, str, str, set[str], list[str], set[str]]:
        knowledge = self._control.knowledge_service
        if kind == "stance":
            stance = ctx.stances.get(entity_id)
            if stance is None:
                return ("已删除的认知", "认知已不存在", "全书", set(ctx.order), [], set())
            proposition = ctx.propositions.get(stance.proposition_id)
            text = "" if proposition is None else proposition.text
            holder = (
                "读者"
                if stance.holder == "reader"
                else ctx.names.get(stance.character_id or "", "人物")
            )
            previous: Stance | None = None
            if knowledge is not None and stance.version > 1:
                revisions = knowledge.history(ctx.project_id, "stance", entity_id).revisions
                earlier = revisions[-2].item if len(revisions) >= 2 else None
                previous = earlier if isinstance(earlier, Stance) else None
            change = "认知已改动"
            if stance.holder == "reader":
                starts = [stance.start_chapter_id]
                if previous is not None:
                    starts.append(previous.start_chapter_id)
                    if previous.start_chapter_id != stance.start_chapter_id:
                        change = "读者获知的时点已调整"
                positions = [ctx.position(item) for item in starts]
                known = [item for item in positions if item is not None]
                window = (
                    set(ctx.order) if len(known) != len(positions) else set(ctx.order[min(known) :])
                )
                window_text = "叙述顺序自读者获知(调整前后取较早者)起"
            else:
                starts = [stance.start_event_id]
                if previous is not None:
                    starts.append(previous.start_event_id)
                    if previous.start_event_id != stance.start_event_id:
                        change = "人物获知的时点已调整"
                window = set()
                texts = []
                for start in dict.fromkeys(starts):
                    part, part_text = self._event_window(ctx, start)
                    window |= part
                    texts.append(part_text)
                window_text = ";".join(texts)
            if stance.status != "active":
                change = "认知已撤回"
            people = [item for item in (stance.character_id, stance.source_character_id) if item]
            related = {
                f"stance:{item.id}"
                for item in ctx.stances.values()
                if item.proposition_id == stance.proposition_id and item.id != entity_id
            } | {f"proposition:{stance.proposition_id}"}
            return (
                f"{holder}的认知「{text}」",
                change,
                window_text,
                window,
                self._character_terms(ctx, people) + self._entity_terms_in(ctx, [text]),
                related,
            )
        proposition = ctx.propositions.get(entity_id)
        if proposition is None:
            return ("已删除的命题", "命题已不存在", "全书", set(ctx.order), [], set())
        holders = [
            item.character_id
            for item in ctx.stances.values()
            if item.proposition_id == entity_id and item.character_id
        ]
        related = {
            f"stance:{item.id}" for item in ctx.stances.values() if item.proposition_id == entity_id
        }
        text = proposition.text
        return (
            f"命题「{text}」",
            "命题已改动" + ("(已撤回)" if proposition.status != "active" else ""),
            "全书",
            set(ctx.order),
            self._character_terms(ctx, holders) + self._entity_terms_in(ctx, [text]),
            related,
        )

    # ------------------------------------------------------------------ report

    def report(self, project_id: str, key: str) -> ImpactReport:
        kind, _, entity_id = key.partition(":")
        if kind not in KIND_LABELS or not entity_id:
            raise ImpactInvalid
        ctx = self._context(project_id)
        current = self._current_version(ctx, kind, entity_id)
        label, change, window_text, window, terms, related = self._subject(ctx, kind, entity_id)
        terms = [term for term in dict.fromkeys(terms) if len(term) >= MIN_TERM]
        stale: dict[str, ImpactItem] = {}
        possible: dict[str, ImpactItem] = {}

        def add(
            certainty: ImpactCertainty,
            item_key: str,
            category: ImpactCategory,
            title: str,
            reason: str,
            chapter_id: str | None,
            item_version: str,
            cited: str | None = None,
            matched: Iterable[str] = (),
            locations: Iterable[ImpactLocation] = (),
        ) -> None:
            if item_key in stale or (certainty == "possible" and item_key in possible):
                return
            if certainty == "stale":
                possible.pop(item_key, None)
            target = stale if certainty == "stale" else possible
            target[item_key] = ImpactItem(
                item_key=item_key,
                category=category,
                certainty=certainty,
                title=title,
                reason=reason,
                chapter_id=chapter_id,
                chapter_title=None if chapter_id is None else ctx.titles.get(chapter_id),
                item_version=item_version,
                cited_version=cited,
                matched_terms=list(matched),
                locations=list(locations),
                decision=None,
            )

        # Records whose evidence quotes the changed chapter and whose quote is gone.
        broken: dict[str, str] = {}
        if kind == "chapter":
            self._chapter_records(ctx, entity_id, add, broken)
            people: list[str] = []
            quotes: list[str] = []
            for record_key, quote in broken.items():
                quotes.append(quote)
                record_kind, _, record_id = record_key.partition(":")
                if record_kind == "stance" and record_id in ctx.stances:
                    stance = ctx.stances[record_id]
                    people += [
                        item for item in (stance.character_id, stance.source_character_id) if item
                    ]
                    proposition = ctx.propositions.get(stance.proposition_id)
                    if proposition is not None:
                        quotes.append(proposition.text)
                elif record_kind == "state" and record_id in ctx.states:
                    state = ctx.states[record_id]
                    people += [state.character_id] + (
                        [state.target_character_id] if state.target_character_id else []
                    )
                elif record_kind == "thread" and record_id in ctx.threads:
                    people += ctx.threads[record_id].character_ids
            terms = [
                term
                for term in dict.fromkeys(
                    self._character_terms(ctx, people) + self._entity_terms_in(ctx, quotes)
                )
                if len(term) >= MIN_TERM
            ]
            related |= set(broken)
        frozen = self._frozen(project_id, ctx.order)
        self._requests(ctx, kind, entity_id, current, frozen, broken, related, window, terms, add)
        self._summaries(ctx, kind, entity_id, window, terms, add)
        self._closure_candidates(ctx, kind, entity_id, add)
        self._policies(ctx, kind, entity_id, current, add)
        if kind != "chapter":
            self._records(ctx, kind, entity_id, related, window, terms, add)
        self._chapters(ctx, kind, entity_id, window, terms, add)
        fingerprint = f"{key}@{current or 'deleted'}"
        decisions = self._decisions(project_id, fingerprint)
        items = [*stale.values(), *possible.values()]
        truncated = len(items) > MAX_IMPACT_ITEMS
        touched = {item.chapter_id for item in items if item.chapter_id}
        if kind == "chapter":
            touched.add(entity_id)

        def decided(item: ImpactItem) -> ImpactItem:
            found = decisions.get((item.item_key, item.item_version))
            return item if found is None else item.model_copy(update={"decision": found})

        stale_items = [decided(item) for item in stale.values()][:MAX_IMPACT_ITEMS]
        possible_items = [decided(item) for item in possible.values()][
            : max(0, MAX_IMPACT_ITEMS - len(stale_items))
        ]
        return ImpactReport(
            project_id=project_id,
            key=key,
            label=label,
            exists=current is not None,
            current_version=current,
            fingerprint=fingerprint,
            change=change,
            window=window_text,
            terms=terms[:40],
            stale=stale_items,
            possible=possible_items,
            unaffected_chapters=len([item for item in ctx.order if item not in touched]),
            truncated=truncated,
        )

    def _chapter_records(
        self, ctx: _Context, chapter_id: str, add: Callable[..., None], broken: dict[str, str]
    ) -> None:
        current = ctx.revisions.get(chapter_id)
        text = self._text(ctx, chapter_id) if current else ""

        def check(record_key: str, title: str, revision: str, quote: str, version: str) -> None:
            if revision == current:
                return
            if quote in text:
                add(
                    "possible",
                    record_key,
                    "record",
                    title,
                    "证据所引原文仍在当前正文中，但章节已改版，请重新核对证据",
                    chapter_id,
                    version,
                    revision,
                    locations=self._locate(ctx, chapter_id, [quote]),
                )
            else:
                broken.setdefault(record_key, quote)
                add(
                    "stale",
                    record_key,
                    "record",
                    title,
                    f"证据原文「{quote[:60]}」已不在当前正文中",
                    chapter_id,
                    version,
                    revision,
                )

        for stance in ctx.stances.values():
            if stance.status != "active":
                continue
            for evidence in stance.evidence:
                if evidence.chapter_id == chapter_id:
                    proposition = ctx.propositions.get(stance.proposition_id)
                    who = (
                        "读者"
                        if stance.holder == "reader"
                        else ctx.names.get(stance.character_id or "", "人物")
                    )
                    check(
                        f"stance:{stance.id}",
                        f"{who}的认知「{getattr(proposition, 'text', '')}」",
                        evidence.chapter_revision_id,
                        evidence.quote,
                        str(stance.revision_id),
                    )
        for state in ctx.states.values():
            if state.archived:
                continue
            for item in state.evidence:
                if item.chapter_id == chapter_id:
                    check(
                        f"state:{state.id}",
                        f"{ctx.names.get(state.character_id, '人物')}·{state.label}",
                        item.chapter_revision_id,
                        item.quote,
                        state.revision_id,
                    )
        for thread in ctx.threads.values():
            for anchor in thread.anchors:
                if anchor.chapter_id == chapter_id:
                    check(
                        f"thread:{thread.id}",
                        f"伏笔《{thread.title}》",
                        anchor.chapter_revision_id,
                        anchor.quote,
                        thread.revision_id,
                    )
        for fact in ctx.facts.values():
            if fact.chapter_id == chapter_id and fact.status != "rejected":
                check(
                    f"fact:{fact.id}",
                    f"事实《{fact.title}》",
                    fact.source_revision,
                    fact.quote,
                    str(fact.revision_id),
                )

    def _requests(
        self,
        ctx: _Context,
        kind: str,
        entity_id: str,
        current: str | None,
        frozen: list[FrozenRequest],
        broken: dict[str, str],
        related: set[str],
        window: set[str],
        terms: list[str],
        add: Callable[..., None],
    ) -> None:
        fact = ctx.facts.get(entity_id) if kind == "fact" else None
        fact_invalid = fact is not None and (fact.status != "confirmed" or fact.stale)
        related_ids = {item.partition(":")[2]: item for item in related}
        broken_ids = {item.partition(":")[2]: item for item in broken}
        for request in frozen:
            label = REQUEST_LABELS[request.kind]
            category = REQUEST_CATEGORY[request.kind]
            item_key = f"{request.kind}:{request.id}"
            title = f"{label}({ctx.titles.get(request.chapter_id, '章节')})"
            cited = request.cites.get(entity_id)
            via = request.via.get(entity_id, "")
            selected = f"{kind}:{entity_id}" in request.selected
            if (cited is not None or selected) and (
                current is None or (cited is not None and cited != current) or fact_invalid
            ):
                add(
                    "stale",
                    item_key,
                    category,
                    title,
                    f"{via or '选材清单'}引用的是{KIND_LABELS[kind]}的旧版本或已失效内容",
                    request.chapter_id,
                    "frozen",
                    cited,
                )
                continue
            hit = next((raw for raw in broken_ids if raw in request.cites), None)
            if hit is not None:
                add(
                    "stale",
                    item_key,
                    category,
                    title,
                    f"{request.via.get(hit, '选材清单')}引用的记录所依据的原文已被删改",
                    request.chapter_id,
                    "frozen",
                    request.cites.get(hit),
                )
                continue
            hit = next(
                (
                    raw
                    for raw in related_ids
                    if raw in request.cites or related_ids[raw] in request.selected
                ),
                None,
            )
            if hit is not None and (request.chapter_id in window or not window):
                add(
                    "possible",
                    item_key,
                    category,
                    title,
                    "未直接引用本项，但引用了同一命题/事件的相关记录",
                    request.chapter_id,
                    "frozen",
                )

    def _summaries(
        self,
        ctx: _Context,
        kind: str,
        entity_id: str,
        window: set[str],
        terms: list[str],
        add: Callable[..., None],
    ) -> None:
        views = self._closures.summary_views(ctx.project_id)
        for view in views:
            summary = view.summary
            if summary.status != "active":
                continue
            item_key = f"summary:{summary.id}"
            level = {"scene": "场景", "chapter": "章", "volume": "卷", "book": "全书"}[
                summary.level
            ]
            title = f"{level}摘要《{summary.title}》"
            if kind == "chapter":
                hit = next(
                    (
                        item
                        for item in summary.coverage
                        if item.kind == "chapter" and item.id == entity_id
                    ),
                    None,
                )
                if hit is not None and hit.version != ctx.revisions.get(entity_id):
                    add(
                        "stale",
                        item_key,
                        "summary",
                        title,
                        "摘要覆盖的正文已改动",
                        entity_id,
                        summary.revision_id,
                        hit.version,
                    )
                    continue
            covered = {
                item.chapter_id or item.id for item in summary.coverage if item.kind != "summary"
            }
            if summary.level in ("volume", "book") and view.stale:
                children = [item for item in summary.coverage if item.kind == "summary"]
                if any(
                    any(
                        cover.kind == "chapter" and cover.id == entity_id
                        for child in views
                        if child.summary.id == item.id
                        for cover in child.summary.coverage
                    )
                    for item in children
                ):
                    add(
                        "stale",
                        item_key,
                        "summary",
                        title,
                        "下一层摘要覆盖的正文已改动",
                        None,
                        summary.revision_id,
                    )
                    continue
            matched = [term for term in terms if term in summary.text]
            if matched and (covered & window or summary.level in ("volume", "book")):
                add(
                    "possible",
                    item_key,
                    "summary",
                    title,
                    "摘要提到相关人物或名物",
                    summary.chapter_id,
                    summary.revision_id,
                    matched=matched,
                )

    def _closure_candidates(
        self, ctx: _Context, kind: str, entity_id: str, add: Callable[..., None]
    ) -> None:
        if kind != "chapter":
            return
        for closure, version in self._closures.frozen(ctx.project_id):
            if closure.chapter_id != entity_id or closure.revision_id == ctx.revisions.get(
                entity_id
            ):
                continue
            if closure.status not in ("ready", "completed"):
                continue
            total = (
                0
                if closure.output is None
                else (
                    len(closure.output.changes)
                    + len(closure.output.scene_summaries)
                    + (closure.output.chapter_summary is not None)
                )
            )
            if closure.status == "completed" and len(closure.receipts) >= total:
                continue
            add(
                "stale",
                f"closure:{closure.id}",
                "extraction",
                f"收场提取候选({closure.chapter_title})",
                "提取所依据的正文已改动，未采用的候选不能再采用",
                entity_id,
                str(version),
                closure.revision_id,
            )

    def _policies(
        self,
        ctx: _Context,
        kind: str,
        entity_id: str,
        current: str | None,
        add: Callable[..., None],
    ) -> None:
        for policy in ctx.policies:
            pinned = (
                entity_id in policy.pinned_fact_ids
                if kind == "fact"
                else f"{kind}:{entity_id}" in policy.pinned_items
            )
            excluded = (
                entity_id in policy.excluded_fact_ids
                if kind == "fact"
                else f"{kind}:{entity_id}" in policy.excluded_items
            )
            if not (pinned or excluded):
                continue
            add(
                "stale" if current is None else "possible",
                f"recall_policy:{policy.chapter_id}",
                "retrieval",
                f"选材设置({ctx.titles.get(policy.chapter_id, '章节')})",
                ("固定纳入" if pinned else "排除")
                + ("的项目已不存在" if current is None else "的项目已改动，请确认是否仍需如此"),
                policy.chapter_id,
                policy.revision_id,
            )

    def _records(
        self,
        ctx: _Context,
        kind: str,
        entity_id: str,
        related: set[str],
        window: set[str],
        terms: list[str],
        add: Callable[..., None],
    ) -> None:
        for record_key in sorted(related):
            record_kind, _, record_id = record_key.partition(":")
            if record_kind == "state" and record_id in ctx.states:
                state = ctx.states[record_id]
                add(
                    "possible",
                    record_key,
                    "record",
                    f"{ctx.names.get(state.character_id, '人物')}·{state.label}",
                    "以该事件为起止，请核对区间",
                    None,
                    state.revision_id,
                )
            elif record_kind == "stance" and record_id in ctx.stances:
                stance = ctx.stances[record_id]
                if stance.status != "active":
                    continue
                proposition = ctx.propositions.get(stance.proposition_id)
                who = (
                    "读者"
                    if stance.holder == "reader"
                    else ctx.names.get(stance.character_id or "", "人物")
                )
                add(
                    "possible",
                    record_key,
                    "record",
                    f"{who}的认知「{getattr(proposition, 'text', '')}」",
                    "同一命题或同一事件上的其他认知，可能需要调整先后或获知途径",
                    None,
                    str(stance.revision_id),
                )
        # Later events with the same characters.
        if kind in ("event", "stance", "state") and terms:
            people = {character_id for character_id, name in ctx.names.items() if name in terms}
            for event in ctx.events.values():
                if (
                    event.archived
                    or f"event:{event.id}" == f"{kind}:{entity_id}"
                    or event.chapter_id not in window
                    or not people & set(event.character_ids)
                ):
                    continue
                add(
                    "possible",
                    f"event:{event.id}",
                    "record",
                    f"事件《{event.title}》",
                    "时间窗口内涉及相同人物的事件",
                    event.chapter_id,
                    event.revision_id,
                    matched=[ctx.names[item] for item in people & set(event.character_ids)],
                )

    def _locate(self, ctx: _Context, chapter_id: str, terms: Iterable[str]) -> list[ImpactLocation]:
        text = self._text(ctx, chapter_id)
        found: list[ImpactLocation] = []
        for term in terms:
            start = 0
            while len(found) < MAX_LOCATIONS:
                offset = text.find(term, start)
                if offset < 0:
                    break
                begin = max(0, offset - EXCERPT_RADIUS)
                end = min(len(text), offset + len(term) + EXCERPT_RADIUS)
                found.append(
                    ImpactLocation(
                        chapter_id=chapter_id,
                        offset=offset,
                        paragraph=text[:offset].count("\n") + 1,
                        excerpt=("…" if begin else "")
                        + text[begin:end]
                        + ("…" if end < len(text) else ""),
                    )
                )
                start = offset + len(term)
            if len(found) >= MAX_LOCATIONS:
                break
        return found

    def _chapters(
        self,
        ctx: _Context,
        kind: str,
        entity_id: str,
        window: set[str],
        terms: list[str],
        add: Callable[..., None],
    ) -> None:
        if not terms:
            return
        for chapter_id in ctx.order:
            if chapter_id not in window or (kind == "chapter" and chapter_id == entity_id):
                continue
            text = self._text(ctx, chapter_id)
            matched = [term for term in terms if term in text]
            if not matched:
                continue
            add(
                "possible",
                f"chapter:{chapter_id}",
                "text",
                f"正文《{ctx.titles.get(chapter_id, '章节')}》",
                "正文提到 " + "、".join(matched[:6]) + ";确认前不会改动正文",
                chapter_id,
                ctx.revisions.get(chapter_id, ""),
                matched=matched,
                locations=self._locate(ctx, chapter_id, matched),
            )

    # ------------------------------------------------------------------ decisions

    def _decisions(
        self, project_id: str, fingerprint: str
    ) -> dict[tuple[str, str], ImpactDecisionView]:
        found: dict[tuple[str, str], ImpactDecisionView] = {}
        for review in self._reviews.list(project_id):
            if review.fingerprint != fingerprint:
                continue
            found[(review.item_key, review.item_version)] = ImpactDecisionView(
                decision=review.decision,
                note=review.note,
                thread_id=review.thread_id,
                at=review.created_at,
            )
        return found

    def record(self, project_id: str, data: RecordReview) -> ImpactReport:
        report = self.report(project_id, data.key)
        if report.fingerprint != data.fingerprint:
            raise ImpactChanged
        item = next(
            (
                entry
                for entry in [*report.stale, *report.possible]
                if entry.item_key == data.item_key and entry.item_version == data.item_version
            ),
            None,
        )
        if item is None:
            raise ImpactChanged
        thread_id: str | None = None
        if data.setup is not None:
            # 补铺垫: a planned thread the author fills in; no text is written here.
            identifier = (
                "setup-"
                + hashlib.sha256(
                    f"{data.fingerprint}|{data.item_key}|{data.setup.title}".encode()
                ).hexdigest()[:40]
            )
            existing = next(
                (
                    entry
                    for entry in self._control.list_threads(project_id)
                    if entry.id == identifier
                ),
                None,
            )
            if existing is None:
                try:
                    thread = self._control.create_thread_with_id(
                        project_id,
                        identifier,
                        SaveThread.model_validate(
                            {
                                "expected_version": 0,
                                "title": data.setup.title,
                                "content": data.setup.content,
                                "status": "planned",
                                "planned_setup_chapter_id": data.setup.chapter_id,
                                "note": f"补铺垫:{report.label}→{item.title}"[:2000],
                            }
                        ),
                    )
                except (StoryControlInvalid, StoryControlNotFound, ValueError):
                    raise ImpactInvalid from None
                thread_id = thread.id
            else:
                thread_id = existing.id
        self._reviews.add(
            ImpactReviewRecord(
                id=str(uuid4()),
                project_id=project_id,
                key=data.key,
                fingerprint=data.fingerprint,
                item_key=data.item_key,
                item_version=data.item_version,
                decision=data.decision,
                note=data.note,
                thread_id=thread_id,
                created_at=_now(),
            )
        )
        return self.report(project_id, data.key)
