"""P1-01 story-time partial order over author-entered events; pure, no I/O, no model calls.

Story time is a *partial* order. Three author inputs order two events:

* ``after_event_ids`` / ``before_event_ids`` (the original explicit relations);
* ``simultaneous_event_ids``: both events happen at the same story moment;
* the same narrating chapter and ``scene_key`` with both ``scene_step`` values set: a
  smaller step happens earlier inside that scene, an equal step at the same moment.

Anything else is *unknown*. Narrative order (which chapter tells the event) is never used to
infer story order, so a flashback told in a later chapter keeps its earlier story time.
"""

from collections import deque
from collections.abc import Callable, Iterable
from heapq import heapify, heappop, heappush
from itertools import count
from typing import Literal, Protocol

Comparison = Literal["before", "same", "after", "unknown"]


class OrderedEvent(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def after_event_ids(self) -> list[str]: ...

    @property
    def before_event_ids(self) -> list[str]: ...

    @property
    def simultaneous_event_ids(self) -> list[str]: ...

    @property
    def chapter_id(self) -> str | None: ...

    @property
    def scene_key(self) -> str | None: ...

    @property
    def scene_step(self) -> int | None: ...


class StoryOrder:
    """Groups simultaneous events and answers before/same/after/unknown between two events."""

    def __init__(self, events: Iterable[OrderedEvent]) -> None:
        listed = list(events)
        self._ids = {event.id for event in listed}
        parent = {event.id: event.id for event in listed}

        def find(node: str) -> str:
            while parent[node] != node:
                parent[node] = parent[parent[node]]
                node = parent[node]
            return node

        def union(first: str, second: str) -> None:
            if first in parent and second in parent:
                a, b = find(first), find(second)
                if a != b:
                    parent[max(a, b)] = min(a, b)

        scenes: dict[tuple[str, str], list[OrderedEvent]] = {}
        for event in listed:
            for other in event.simultaneous_event_ids:
                union(event.id, other)
            if event.chapter_id and event.scene_key and event.scene_step is not None:
                scenes.setdefault((event.chapter_id, event.scene_key), []).append(event)
        for members in scenes.values():
            for first in members:
                for second in members:
                    if first.scene_step == second.scene_step:
                        union(first.id, second.id)
        self._group = {node: find(node) for node in parent}
        edges: dict[str, set[str]] = {}

        def edge(earlier: str, later: str) -> None:
            if earlier in self._group and later in self._group:
                edges.setdefault(self._group[earlier], set()).add(self._group[later])

        for event in listed:
            for earlier in event.after_event_ids:
                edge(earlier, event.id)
            for later in event.before_event_ids:
                edge(event.id, later)
        for members in scenes.values():
            for first in members:
                for second in members:
                    assert first.scene_step is not None and second.scene_step is not None
                    if first.scene_step < second.scene_step:
                        edge(first.id, second.id)
        self.edges = edges
        self._reach: dict[str, frozenset[str]] = {}

    def group(self, event_id: str) -> str | None:
        return self._group.get(event_id)

    def members(self, event_id: str) -> list[str]:
        group = self._group.get(event_id)
        return sorted(node for node, item in self._group.items() if item == group)

    def has_cycle(self) -> bool:
        """A self edge (``after`` inside one simultaneous group) or a directed cycle."""
        if any(node in targets for node, targets in self.edges.items()):
            return True
        nodes = set(self._group.values())
        incoming = dict.fromkeys(nodes, 0)
        for targets in self.edges.values():
            for node in targets:
                incoming[node] += 1
        queue = deque(node for node, count in incoming.items() if count == 0)
        visited = 0
        while queue:
            node = queue.popleft()
            visited += 1
            for following in self.edges.get(node, ()):
                incoming[following] -= 1
                if incoming[following] == 0:
                    queue.append(following)
        return visited != len(nodes)

    def _reachable(self, group: str) -> frozenset[str]:
        cached = self._reach.get(group)
        if cached is not None:
            return cached
        seen: set[str] = set()
        queue = deque(self.edges.get(group, ()))
        while queue:
            node = queue.popleft()
            if node in seen:
                continue
            seen.add(node)
            queue.extend(self.edges.get(node, ()))
        result = frozenset(seen)
        self._reach[group] = result
        return result

    def compare(self, first: str, second: str) -> Comparison:
        """Story-time relation of ``first`` to ``second``; ``unknown`` when not derivable."""
        a, b = self._group.get(first), self._group.get(second)
        if a is None or b is None:
            return "unknown"
        if a == b:
            return "same"
        if b in self._reachable(a):
            return "before"
        if a in self._reachable(b):
            return "after"
        return "unknown"

    def relations_to(self, cutoff: str) -> dict[str, Comparison]:
        """``compare(event, cutoff)`` for every event, with two graph walks in total.

        P1-08: a point-in-time query compares every event with one cutoff; calling
        ``compare`` per event walked the graph from each event. Here the groups after the
        cutoff are its reachable set and the groups before it are those that reach it
        (a reverse walk); the precedence (same, before, after, unknown) is ``compare``'s.
        """
        target = self._group.get(cutoff)
        if target is None:
            return dict.fromkeys(self._group, "unknown")
        later = self._reachable(target)
        reverse: dict[str, list[str]] = {}
        for source, targets in self.edges.items():
            for node in targets:
                reverse.setdefault(node, []).append(source)
        earlier: set[str] = set()
        queue = deque(reverse.get(target, ()))
        while queue:
            node = queue.popleft()
            if node in earlier:
                continue
            earlier.add(node)
            queue.extend(reverse.get(node, ()))
        result: dict[str, Comparison] = {}
        for node, group in self._group.items():
            if group == target:
                result[node] = "same"
            elif group in earlier:
                result[node] = "before"
            elif group in later:
                result[node] = "after"
            else:
                result[node] = "unknown"
        return result

    def at_or_before(self, first: str, second: str) -> bool:
        return self.compare(first, second) in ("before", "same")

    def topological_groups(self, key: Callable[[str], tuple[int, ...]]) -> list[list[str]]:
        """Groups in a story order consistent with every known relation.

        Ties (unknown relative order) are broken by ``key`` of the group's first member, so
        the order is stable; the position of an unordered group is *not* a claim about story
        time.
        """
        groups: dict[str, list[str]] = {}
        for node, group in self._group.items():
            groups.setdefault(group, []).append(node)
        for members in groups.values():
            members.sort(key=key)
        incoming = dict.fromkeys(groups, 0)
        for source, targets in self.edges.items():
            for target in targets:
                if target != source:
                    incoming[target] += 1

        # Each group's tie-break key is computed once (``key`` can be costly) and the ready
        # set is a heap ordered by (key, arrival); equal keys leave in arrival order, exactly
        # as the former stable ``sort`` + ``pop(0)`` did.
        keys = {group: key(members[0]) for group, members in groups.items()}
        arrival = count()
        ready = [(keys[g], next(arrival), g) for g, n in incoming.items() if n == 0]
        heapify(ready)
        ordered: list[list[str]] = []
        while ready:
            group = heappop(ready)[2]
            ordered.append(groups[group])
            for target in self.edges.get(group, ()):
                if target == group:
                    continue
                incoming[target] -= 1
                if incoming[target] == 0:
                    heappush(ready, (keys[target], next(arrival), target))
        return ordered
