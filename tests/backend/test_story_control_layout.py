"""P1-08: Layout lookups and story-order grouping stay identical after the large-book fix.

``Layout.chapter``/``Layout.index``/``Layout.volume_position`` used to scan linearly and
``StoryOrder.topological_groups`` re-sorted the ready set (recomputing keys) on every step.
These tests pin the old observable behaviour against reference implementations.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from aiwebnovel.story_control.service import Layout
from aiwebnovel.story_control.story_time import StoryOrder


@dataclass(frozen=True)
class _Chapter:
    chapter_id: str
    volume_id: str


@dataclass(frozen=True)
class _Event:
    id: str
    after_event_ids: list[str] = field(default_factory=list)
    before_event_ids: list[str] = field(default_factory=list)
    simultaneous_event_ids: list[str] = field(default_factory=list)
    chapter_id: str | None = None
    scene_key: str | None = None
    scene_step: int | None = None


def _layout(chapters: list[_Chapter], volumes: tuple[str, ...]) -> Layout:
    return Layout("project", volumes, tuple(chapters))  # type: ignore[arg-type]


def test_layout_lookups_match_linear_scan() -> None:
    chapters = [_Chapter(f"c{i}", f"v{i // 3}") for i in range(10)]
    # A duplicated id must resolve to its first occurrence, as ``next(...)`` did.
    chapters.append(_Chapter("c2", "v9"))
    layout = _layout(chapters, ("v0", "v1", "v2", "v3", "v0"))

    for chapter_id in [*(item.chapter_id for item in chapters), "missing", None]:
        expected = next((item for item in chapters if item.chapter_id == chapter_id), None)
        assert layout.chapter(chapter_id) is expected
    for position, item in enumerate(chapters[:10]):
        assert layout.index(item.chapter_id) == position
    assert layout.index("c2") == 2
    with pytest.raises(StopIteration):
        layout.index("missing")

    assert layout.volume_position("v0") == 1
    assert layout.volume_position("v3") == 4
    with pytest.raises(ValueError):
        layout.volume_position("v9")


def test_layout_equality_ignores_lookup_tables() -> None:
    chapters = [_Chapter("c1", "v1")]
    assert _layout(chapters, ("v1",)) == _layout(list(chapters), ("v1",))


def _reference_groups(order: StoryOrder, key: Callable[[str], Any]) -> list[list[str]]:
    """The pre-P1-08 algorithm, verbatim in behaviour (stable sort + pop(0))."""
    groups: dict[str, list[str]] = {}
    for node in order._group:
        groups.setdefault(order._group[node], []).append(node)
    for members in groups.values():
        members.sort(key=key)
    incoming = dict.fromkeys(groups, 0)
    for source, targets in order.edges.items():
        for target in targets:
            if target != source:
                incoming[target] += 1

    def group_key(group: str) -> Any:
        return key(groups[group][0])

    ready = sorted((g for g, count in incoming.items() if count == 0), key=group_key)
    ordered: list[list[str]] = []
    while ready:
        group = ready.pop(0)
        ordered.append(groups[group])
        for target in order.edges.get(group, ()):
            if target == group:
                continue
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target)
        ready.sort(key=group_key)
    return ordered


def _random_events(rng: random.Random, size: int) -> list[_Event]:
    ids = [f"e{i:03d}" for i in range(size)]
    events = []
    for index, event_id in enumerate(ids):
        earlier = ids[:index]
        after = rng.sample(earlier, k=min(len(earlier), rng.randint(0, 2))) if earlier else []
        same = [rng.choice(earlier)] if earlier and rng.random() < 0.1 else []
        events.append(
            _Event(
                id=event_id,
                after_event_ids=after,
                simultaneous_event_ids=same,
                chapter_id=f"c{rng.randint(0, 5)}",
                scene_step=rng.choice([None, 0, 1, 2]),
            )
        )
    rng.shuffle(events)
    return events


@pytest.mark.parametrize("seed", range(25))
def test_topological_groups_match_reference(seed: int) -> None:
    rng = random.Random(seed)
    events = _random_events(rng, rng.randint(1, 60))
    order = StoryOrder(events)
    by_id = {event.id: event for event in events}
    created = {event.id: index for index, event in enumerate(events)}

    def unique_key(event_id: str) -> tuple[int, ...]:
        event = by_id[event_id]
        return (int((event.chapter_id or "c9")[1:]), event.scene_step or 0, created[event_id])

    def tied_key(event_id: str) -> tuple[int, ...]:
        # Deliberately non-unique: ties must leave in arrival order, as the stable sort did.
        return (int((by_id[event_id].chapter_id or "c9")[1:]) % 2,)

    for key in (unique_key, tied_key):
        assert order.topological_groups(key) == _reference_groups(order, key)


def test_topological_groups_calls_key_once_per_node() -> None:
    events = [_Event(id=f"e{i}", after_event_ids=[f"e{i - 1}"] if i else []) for i in range(200)]
    order = StoryOrder(events)
    calls = 0

    def key(event_id: str) -> tuple[int, ...]:
        nonlocal calls
        calls += 1
        return (int(event_id[1:]),)

    groups = order.topological_groups(key)
    assert [group[0] for group in groups] == [f"e{i}" for i in range(200)]
    # Old code called ``key`` for every ready item on every step; now each group's key is
    # computed once on top of the per-group member sort.
    assert calls <= 2 * len(events)


@pytest.mark.parametrize("seed", range(25))
def test_relations_to_matches_pairwise_compare(seed: int) -> None:
    """P1-08: one cutoff against every event gives exactly ``compare``'s answers."""
    rng = random.Random(1000 + seed)
    events = _random_events(rng, rng.randint(1, 60))
    ids = [event.id for event in events]
    # Extra ``before`` relations and shared scenes; some seeds make cycles on purpose.
    events = [
        _Event(
            id=event.id,
            after_event_ids=event.after_event_ids,
            before_event_ids=rng.sample(ids, k=1) if rng.random() < 0.15 else [],
            simultaneous_event_ids=event.simultaneous_event_ids,
            chapter_id=event.chapter_id,
            scene_key=rng.choice([None, "s1", "s2"]),
            scene_step=event.scene_step,
        )
        for event in events
    ]
    order = StoryOrder(events)
    for cutoff in [*rng.sample(ids, k=min(len(ids), 8)), "missing"]:
        relations = order.relations_to(cutoff)
        assert relations == {event_id: order.compare(event_id, cutoff) for event_id in ids}
