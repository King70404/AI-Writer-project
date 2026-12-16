"""P1-08 paged point-in-time record queries, source lookup and index maintenance.

Every query has two equivalent paths. A verified, caught-up index filters, counts and pages
in SQL over its summary rows, reading only the requested page; otherwise the same entries
are recomputed from the authoritative revisions and filtered here. Both apply the same
verdicts (pinned against each other by tests and the large-book check), so the answer
never depends on which path ran, only the cost. Book order comes from chapter places
(identifiers and positions, no prose).
Item contents always come from the authoritative revision named by the summary. Nothing
here causes a model request; saving a chapter changes nothing in the index (staleness is a
revision comparison made when a page is read).
"""

import base64
import binascii
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from aiwebnovel.story_control.models import Event, Goal, State, Thread
from aiwebnovel.story_control.record_extract import parse_record
from aiwebnovel.story_control.record_index_models import (
    RECORD_KINDS,
    Entry,
    IndexAction,
    IndexActionInput,
    IndexInfo,
    IndexPageQuery,
    IndexState,
    IndexStatus,
    RecordItem,
    RecordKind,
    RecordPage,
    RecordQuery,
    RecordQueryInvalid,
    SourceHit,
    SourcePage,
    SourceQuery,
    SourceRef,
)
from aiwebnovel.story_control.service import AnyLayout
from aiwebnovel.story_control.story_time import StoryOrder
from aiwebnovel.story_memory.models import Fact

_STATUSES: dict[str, frozenset[str]] = {
    "fact": frozenset({"pending", "confirmed", "rejected"}),
    "goal": frozenset({"active", "archived"}),
    "thread": frozenset({"planned", "planted", "advancing", "paid_off", "abandoned"}),
    "event": frozenset({"active", "archived"}),
    "state": frozenset({"active", "archived"}),
}


class RecordIndexStore(Protocol):
    def raw_latest(self, project_id: str, kinds: list[RecordKind] | None = None) -> list[Entry]: ...

    def payloads(
        self, project_id: str, kind: RecordKind, keys: list[tuple[str, int]]
    ) -> dict[str, dict[str, Any]]: ...

    def entries(self, project_id: str, kind: RecordKind) -> list[Entry]: ...

    def sources(
        self, project_id: str, kind: RecordKind | None = None
    ) -> dict[tuple[str, str], tuple[SourceRef, ...]]: ...

    def citing(
        self, project_id: str, target_type: str, target_ids: list[str]
    ) -> list[tuple[str, str, SourceRef]]: ...

    def summaries(
        self, project_id: str, keys: list[tuple[str, str]]
    ) -> dict[tuple[str, str], Entry]: ...

    def page(self, project_id: str, query: IndexPageQuery) -> tuple[list[Entry], int, int]: ...

    def order_events(self, project_id: str) -> list[Entry]: ...

    def usable(self, project_id: str) -> tuple[bool, IndexStatus]: ...

    def state(self, project_id: str) -> IndexState: ...

    def act(
        self,
        project_id: str,
        action: IndexAction,
        expected_version: int,
        batch_size: int,
        compare: Callable[[list[Entry], list[Entry]], int],
    ) -> IndexState: ...


@dataclass(frozen=True, slots=True)
class _OrderEvent:
    id: str
    after_event_ids: list[str]
    before_event_ids: list[str]
    simultaneous_event_ids: list[str]
    chapter_id: str | None
    scene_key: str | None
    scene_step: int | None


def _encode(*parts: object) -> str:
    raw = ":".join(str(part) for part in parts).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(cursor: str, size: int) -> list[str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        parts = base64.urlsafe_b64decode(padded.encode("ascii")).decode().split(":")
    except (binascii.Error, UnicodeError, ValueError):
        raise RecordQueryInvalid from None
    if len(parts) != size:
        raise RecordQueryInvalid
    return parts


def compare_entries(indexed: list[Entry], expected: list[Entry]) -> int:
    """Number of records whose indexed summary or references differ from the revisions."""

    def normal(entry: Entry) -> tuple[Entry, frozenset[SourceRef]]:
        sources = frozenset(entry.sources)
        return replace(entry, sources=()), sources

    left = {(item.kind, item.entity_id): normal(item) for item in indexed}
    right = {(item.kind, item.entity_id): normal(item) for item in expected}
    return sum(left.get(key) != right.get(key) for key in set(left) | set(right))


class _Data:
    """Entries per kind, from the verified index or recomputed from revisions."""

    def __init__(self, store: RecordIndexStore, project_id: str) -> None:
        self._store = store
        self._project_id = project_id
        self.usable, self.status = store.usable(project_id)
        self._cache: dict[str, list[Entry]] = {}

    @property
    def info(self) -> IndexInfo:
        return IndexInfo(source="index" if self.usable else "raw", status=self.status)

    def of(self, kind: str) -> list[Entry]:
        if kind in self._cache:
            return self._cache[kind]
        if self.usable:
            sources = self._store.sources(self._project_id, kind)  # type: ignore[arg-type]
            result = [
                replace(item, sources=sources.get((kind, item.entity_id), ()))
                for item in self._store.entries(self._project_id, kind)  # type: ignore[arg-type]
            ]
        else:
            result = sorted(
                self._store.raw_latest(self._project_id, [kind]),  # type: ignore[list-item]
                key=lambda item: item.seq,
            )
        self._cache[kind] = result
        return result


def _chapters(entry: Entry, roles: frozenset[str] | None = None) -> list[str]:
    return [
        source.target_id
        for source in entry.sources
        if source.target_type == "chapter" and (roles is None or source.role in roles)
    ]


def _targets(entry: Entry, target_type: str, role: str | None = None) -> list[str]:
    return [
        source.target_id
        for source in entry.sources
        if source.target_type == target_type and (role is None or source.role == role)
    ]


class RecordIndexService:
    def __init__(self, store: RecordIndexStore, layout: Callable[[str], AnyLayout]) -> None:
        self._store = store
        self._layout = layout

    # ------------------------------------------------------------------ records

    def records(self, project_id: str, query: RecordQuery) -> RecordPage:
        kind = query.kind
        data = _Data(self._store, project_id)
        layout = self._layout(project_id)
        position = {chapter.chapter_id: index for index, chapter in enumerate(layout.chapters)}
        volume_of = {chapter.chapter_id: chapter.volume_id for chapter in layout.chapters}
        if query.status is not None and query.status not in _STATUSES[kind]:
            raise RecordQueryInvalid
        if query.character_id is not None and kind in ("fact", "goal"):
            raise RecordQueryInvalid
        if query.at_event_id is not None and kind not in ("event", "state"):
            raise RecordQueryInvalid
        if query.at_event_id is not None and query.at_chapter_id is not None:
            raise RecordQueryInvalid
        for chapter in (query.chapter_from, query.chapter_to, query.at_chapter_id):
            if chapter is not None and chapter not in position:
                raise RecordQueryInvalid
        low = 0 if query.chapter_from is None else position[query.chapter_from]
        high = len(layout.chapters) - 1 if query.chapter_to is None else position[query.chapter_to]
        ranged = query.chapter_from is not None or query.chapter_to is not None
        if ranged and low > high:
            raise RecordQueryInvalid
        in_range = {chapter for chapter, index in position.items() if low <= index <= high}
        after = -1
        if query.cursor is not None:
            cursor_kind, seq = _decode(query.cursor, 2)
            if cursor_kind != kind or not seq.isdecimal():
                raise RecordQueryInvalid
            after = int(seq)

        relations: dict[str, str] | None = None
        if query.at_event_id is not None:
            # Story time needs every active event's order relative to the cutoff; the
            # index path reads only the ordering columns of the events.
            ordering = self._store.order_events(project_id) if data.usable else data.of("event")
            active_events = [item for item in ordering if not item.archived]
            if query.at_event_id not in {item.entity_id for item in active_events}:
                raise RecordQueryInvalid
            relations = dict(
                StoryOrder(
                    _OrderEvent(
                        id=item.entity_id,
                        after_event_ids=_targets(item, "event", "after"),
                        before_event_ids=_targets(item, "event", "before"),
                        simultaneous_event_ids=_targets(item, "event", "simultaneous"),
                        chapter_id=item.chapter_id,
                        scene_key=item.scene_key,
                        scene_step=item.scene_step,
                    )
                    for item in active_events
                ).relations_to(query.at_event_id)
            )

        if data.usable:
            # P1-08: filter, count and page in SQL; only this page's summaries are read.
            found, total, unknown = self._store.page(
                project_id,
                IndexPageQuery(
                    kind=kind,
                    positions=position,
                    limit=query.limit,
                    after=after,
                    status=query.status,
                    archived=query.archived,
                    character_id=query.character_id,
                    low=low if ranged else None,
                    high=high if ranged else None,
                    point=None if query.at_chapter_id is None else position[query.at_chapter_id],
                    volume_id=None
                    if query.at_chapter_id is None
                    else volume_of[query.at_chapter_id],
                    relations=relations,
                ),
            )
            page, more = found[: query.limit], len(found) > query.limit
        else:
            page, total, unknown, more = self._recompute(
                data, kind, query, position, volume_of, in_range, ranged, relations, after
            )
        payloads = self._store.payloads(
            project_id, kind, [(entry.entity_id, entry.version) for entry in page]
        )
        revisions = {chapter.chapter_id: chapter.current_revision_id for chapter in layout.chapters}
        items: list[RecordItem] = []
        for entry in page:
            payload = payloads.get(entry.entity_id)
            if payload is None:
                raise RecordQueryInvalid
            record = parse_record(kind, payload)
            if isinstance(record, Fact):
                record = record.model_copy(
                    update={"stale": revisions.get(record.chapter_id) != record.source_revision}
                )
            items.append(self._item(entry, record))
        return RecordPage(
            kind=kind,
            items=items,
            total=total,
            unknown_total=unknown,
            limit=query.limit,
            next_cursor=_encode(kind, page[-1].seq) if more else None,
            index=data.info,
        )

    @staticmethod
    def _recompute(
        data: _Data,
        kind: RecordKind,
        query: RecordQuery,
        position: dict[str, int],
        volume_of: dict[str, str],
        in_range: set[str],
        ranged: bool,
        relations: dict[str, str] | None,
        after: int,
    ) -> tuple[list[Entry], int, int, bool]:
        """The same filter over entries recomputed from the authoritative revisions."""
        events: dict[str, Entry] = (
            {item.entity_id: item for item in data.of("event")} if kind == "state" else {}
        )

        def narrated(event_id: str | None) -> int | None:
            event = events.get(event_id or "")
            if event is None or event.chapter_id is None:
                return None
            return position.get(event.chapter_id)

        def range_ok(entry: Entry) -> bool:
            if not ranged:
                return True
            if kind in ("fact", "event"):
                return entry.chapter_id in in_range
            if kind == "state":
                start = events.get(entry.start_event_id or "")
                return start is not None and start.chapter_id in in_range
            return any(chapter in in_range for chapter in _chapters(entry))

        def at_chapter(entry: Entry) -> bool | None:
            assert query.at_chapter_id is not None
            point = position[query.at_chapter_id]
            if kind in ("fact", "event"):
                where = position.get(entry.chapter_id or "")
                return None if where is None else where <= point
            if kind == "state":
                start = narrated(entry.start_event_id)
                if start is None:
                    return None
                if start > point:
                    return False
                if entry.end_event_id is None:
                    return True
                end = narrated(entry.end_event_id)
                return None if end is None else end > point
            if kind == "thread":
                setups = [position.get(c) for c in _chapters(entry, frozenset({"setup"}))]
                payoffs = [position.get(c) for c in _chapters(entry, frozenset({"payoff"}))]
                return any(p is not None and p <= point for p in setups) and not any(
                    p is not None and p <= point for p in payoffs
                )
            return entry.volume_id is None or entry.volume_id == volume_of[query.at_chapter_id]

        def at_event(entry: Entry) -> bool | None:
            # ``relations`` holds compare(event, cutoff) for every active event only.
            assert relations is not None

            def relation(event_id: str) -> str:
                return relations.get(event_id, "unknown")

            if kind == "event":
                if entry.archived:
                    return False
                found = relation(entry.entity_id)
                return None if found == "unknown" else found in ("before", "same")
            start, end = entry.start_event_id, entry.end_event_id
            if end is not None and end in relations and relation(end) in ("before", "same"):
                return False
            if start is None or start not in relations:
                return None
            found = relation(start)
            if found == "after":
                return False
            if found == "unknown":
                return None
            if end is None:
                return True
            if end not in relations:
                return None
            return True if relation(end) == "after" else None

        matched: list[Entry] = []
        unknown = 0
        for entry in data.of(kind):
            if query.status is not None and entry.status != query.status:
                continue
            if query.archived == "exclude" and entry.archived:
                continue
            if query.archived == "only" and not entry.archived:
                continue
            if query.character_id is not None and not (
                entry.character_id == query.character_id
                if kind == "state"
                else query.character_id in _targets(entry, "character")
            ):
                continue
            if not range_ok(entry):
                continue
            verdict: bool | None = True
            if query.at_chapter_id is not None:
                verdict = at_chapter(entry)
            elif relations is not None:
                verdict = at_event(entry)
            if verdict is None:
                unknown += 1
                continue
            if verdict:
                matched.append(entry)
        remaining = [entry for entry in matched if entry.seq > after]
        page = remaining[: query.limit]
        return page, len(matched), unknown, len(remaining) > len(page)

    @staticmethod
    def _item(entry: Entry, record: Fact | Goal | Thread | Event | State) -> RecordItem:
        return RecordItem(
            entity_id=entry.entity_id,
            version=entry.version,
            revision_id=entry.revision_id,
            title=entry.title,
            chapter_id=entry.chapter_id,
            status=entry.status,
            archived=entry.archived,
            record=record,
        )

    # ------------------------------------------------------------------ sources

    def sources(self, project_id: str, query: SourceQuery) -> SourcePage:
        data = _Data(self._store, project_id)
        layout = self._layout(project_id)
        hits: list[tuple[str, str, SourceRef]]
        if data.usable:
            hits = self._store.citing(project_id, query.target_type, [query.target_id])
        else:
            hits = [
                (entry.kind, entry.entity_id, source)
                for kind in RECORD_KINDS
                for entry in data.of(kind)
                for source in entry.sources
                if source.target_type == query.target_type and source.target_id == query.target_id
            ]
        if query.revision_id is not None:
            hits = [hit for hit in hits if hit[2].revision_id == query.revision_id]
        summaries: dict[tuple[str, str], Entry]
        if data.usable:
            # P1-08: only the cited records' summaries, not every summary of their kinds.
            summaries = self._store.summaries(project_id, [(hit[0], hit[1]) for hit in hits])
        else:
            kinds = sorted({hit[0] for hit in hits})
            summaries = {
                (kind, entry.entity_id): entry for kind in kinds for entry in data.of(kind)
            }
        rank: dict[str, int] = {kind: index for index, kind in enumerate(RECORD_KINDS)}

        def key(hit: tuple[str, str, SourceRef]) -> tuple[int, int, str, str]:
            entry = summaries.get((hit[0], hit[1]))
            return (rank[hit[0]], -1 if entry is None else entry.seq, hit[2].role, hit[1])

        ordered = sorted((hit for hit in hits if (hit[0], hit[1]) in summaries), key=key)
        start = 0
        if query.cursor is not None:
            kind_rank, seq, role, entity = _decode(query.cursor, 4)
            if not (kind_rank.isdecimal() and seq.isdecimal()):
                raise RecordQueryInvalid
            marker = (int(kind_rank), int(seq), role, entity)
            start = next(
                (index for index, hit in enumerate(ordered) if key(hit) > marker), len(ordered)
            )
        page = ordered[start : start + query.limit]
        chapter = layout.chapter(query.target_id) if query.target_type == "chapter" else None
        items = [
            SourceHit(
                kind=kind,  # type: ignore[arg-type]
                entity_id=entity,
                title=summaries[(kind, entity)].title,
                role=source.role,
                revision_id=source.revision_id,
                current=None
                if query.target_type != "chapter" or source.revision_id is None
                else chapter is not None and chapter.current_revision_id == source.revision_id,
            )
            for kind, entity, source in page
        ]
        more = start + len(page) < len(ordered)
        return SourcePage(
            target_type=query.target_type,
            target_id=query.target_id,
            items=items,
            total=len(ordered),
            limit=query.limit,
            next_cursor=_encode(*key(page[-1])) if more and page else None,
            index=data.info,
        )

    # ------------------------------------------------------------------ maintenance

    def state(self, project_id: str) -> IndexState:
        return self._store.state(project_id)

    def act(self, project_id: str, action: IndexAction, data: IndexActionInput) -> IndexState:
        return self._store.act(
            project_id, action, data.expected_version, data.batch_size, compare_entries
        )
