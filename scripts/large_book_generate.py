"""P1-08 synthetic million-character book in a self-owned isolated data root.

Builds 10 volumes x 40 chapters (>= 1,000,000 non-whitespace characters of synthetic text)
through the real FastAPI application, then seeds >= 6,000 facts, 3,000 events, 4,000
character states, a boundary group of > 500 goals and > 1,000 plot threads, revision
history, rejected and pending facts, an alternative branch and a second book with the same
character names. Facts, events, states, threads and goals are appended straight into the
append-only revision tables after validation by the product's own domain models, because
writing them one by one over HTTP re-validates the whole book on every write; the script
says so in its report. Expected answers (``truth.json``) are computed by this script from
what it built, never from product queries.

Usage: python scripts/large_book_generate.py --work-root <absolute new folder>
Never point it at the formal author data root: the shared isolation check refuses it.
"""

# Synthetic Chinese text uses full-width punctuation by design.
# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
import time
import uuid
from collections import deque
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
VOLUMES = 10
CHAPTERS_PER_VOLUME = 40
FACTS_PER_CHAPTER = 16
EVENTS = 3_000
STATES = 4_000
THREADS = 1_050
GOALS = 520
CHARACTERS = 60
TARGET_CHARACTERS = 2_560  # non-whitespace characters per chapter

_SURNAMES = "林沈顾苏陆许韩温秦白江叶"
_GIVEN = "照砚青晚迟棠"
_PLACES = ("雾港", "盐仓", "灯塔", "茶楼", "船坞", "藏书阁", "城防营", "海神祠", "南岸", "北渡")
_ACTIONS = ("收起铜灯", "记下账目", "点亮塔灯", "说完一段", "修好船舵", "抄完残卷", "换岗巡夜")
_FILLER = (
    "潮水退去时，街巷里只剩下湿冷的石板和远处断续的钟声。",
    "风从海面吹来，带着盐和铁锈的味道，檐下的灯笼轻轻摇晃。",
    "有人在桥头低声交谈，话音很快被浪声吞没，只留下一串脚印。",
    "雨后的码头格外安静，木桩上缠着的旧绳在月光里泛着白。",
)


def load_longform() -> ModuleType:
    """Reuse the RF-16 harness isolation helpers (work-root checks, migration, app)."""
    spec = importlib.util.spec_from_file_location(
        "longform_eval_helpers", REPOSITORY_ROOT / "scripts" / "longform_eval.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def non_whitespace(text: str) -> int:
    return sum(not character.isspace() for character in text)


def character_name(index: int) -> str:
    return _SURNAMES[index % len(_SURNAMES)] + _GIVEN[(index // len(_SURNAMES)) % len(_GIVEN)]


def fact_sentence(chapter: int, number: int) -> str:
    who = character_name((chapter * 7 + number) % CHARACTERS)
    place = _PLACES[(chapter + number) % len(_PLACES)]
    action = _ACTIONS[(chapter * 3 + number) % len(_ACTIONS)]
    return f"{who}在{place}{action}，这是第{chapter + 1}章第{number + 1}件事。"


def chapter_text(chapter: int) -> str:
    parts: list[str] = []
    count = 0
    step = 0
    while count < TARGET_CHARACTERS:
        if step % 3 == 0 and step // 3 < FACTS_PER_CHAPTER:
            sentence = fact_sentence(chapter, step // 3)
        else:
            sentence = _FILLER[(chapter + step) % len(_FILLER)] + f"（{chapter + 1}-{step}）"
        parts.append(sentence)
        count += non_whitespace(sentence)
        step += 1
    while step // 3 < FACTS_PER_CHAPTER:  # every fact sentence must be present
        parts.append(fact_sentence(chapter, step // 3))
        step += 3
    paragraphs = ["".join(parts[index : index + 6]) for index in range(0, len(parts), 6)]
    return "\n\n".join(paragraphs)


class Builder:
    def __init__(self, longform: ModuleType, work_root: Path) -> None:
        self.longform = longform
        self.work_root = work_root
        self.data_root = work_root / "root"
        self.client: Any = None
        self.headers: dict[str, str] = {}
        self.timings: dict[str, float] = {}
        self.now = datetime.now(UTC).isoformat()

    def call(self, method: str, path: str, expected: int, **kwargs: Any) -> Any:
        response = self.client.request(method, path, **kwargs)
        if response.status_code != expected:
            raise RuntimeError(f"{method} {path} -> {response.status_code}: {response.text[:200]}")
        return response

    def write(self, method: str, path: str, body: dict[str, Any], expected: int = 200, **kw: Any):
        headers = {**self.headers, **kw.pop("headers", {})}
        return self.call(method, path, expected, json=body, headers=headers, **kw)

    # ---------------------------------------------------------------- structure
    def structure(self) -> dict[str, Any]:
        session = self.call(
            "GET", "/api/v1/security/session", 200, headers={"Origin": self.longform.ORIGIN}
        )
        self.headers = {
            "Origin": self.longform.ORIGIN,
            "X-CSRF-Token": str(session.json()["csrf_token"]),
        }
        project = self.write("POST", "/api/v1/projects", {"title": "百万字合成样本"}, 201).json()
        project_id = project["project_id"]
        characters = [
            self.write(
                "POST",
                f"/api/v1/projects/{project_id}/characters",
                {"name": character_name(index), "role": "合成人物", "profile": "合成样本"},
                201,
            ).json()["character_id"]
            for index in range(CHARACTERS)
        ]
        volumes, chapters, revisions, characters_total = [], [], [], 0
        for volume_index in range(VOLUMES):
            volume = self.write(
                "POST",
                f"/api/v1/projects/{project_id}/volumes",
                {"title": f"第{volume_index + 1}卷", "summary": "", "position": volume_index + 1},
                201,
            ).json()["volume_id"]
            volumes.append(volume)
            for position in range(CHAPTERS_PER_VOLUME):
                index = volume_index * CHAPTERS_PER_VOLUME + position
                created = self.write(
                    "POST",
                    f"/api/v1/projects/{project_id}/volumes/{volume}/chapters",
                    {"title": f"第{index + 1}章", "summary": "", "position": position + 1},
                    201,
                )
                chapter = created.json()["chapter_id"]
                text = chapter_text(index)
                characters_total += non_whitespace(text)
                saved = self.write(
                    "PUT",
                    f"/api/v1/chapters/{chapter}/content",
                    {"content": text},
                    headers={"If-Match": created.headers["etag"]},
                ).json()
                chapters.append(chapter)
                revisions.append(saved["current_revision_id"])
        # A second book reusing the same character names (cross-book same-name entities).
        other = self.write("POST", "/api/v1/projects", {"title": "同名对照书"}, 201).json()
        other_id = other["project_id"]
        other_characters = [
            self.write(
                "POST",
                f"/api/v1/projects/{other_id}/characters",
                {"name": character_name(index), "role": "同名", "profile": "对照"},
                201,
            ).json()["character_id"]
            for index in range(5)
        ]
        other_volume = self.write(
            "POST",
            f"/api/v1/projects/{other_id}/volumes",
            {"title": "对照卷", "summary": "", "position": 1},
            201,
        ).json()["volume_id"]
        created = self.write(
            "POST",
            f"/api/v1/projects/{other_id}/volumes/{other_volume}/chapters",
            {"title": "对照章", "summary": "", "position": 1},
            201,
        )
        other_chapter = created.json()["chapter_id"]
        other_revision = self.write(
            "PUT",
            f"/api/v1/chapters/{other_chapter}/content",
            {"content": chapter_text(0)},
            headers={"If-Match": created.headers["etag"]},
        ).json()["current_revision_id"]
        return {
            "project_id": project_id,
            "characters": characters,
            "volumes": volumes,
            "chapters": chapters,
            "revisions": revisions,
            "manuscript_characters": characters_total,
            "other": {
                "project_id": other_id,
                "characters": other_characters,
                "chapter": other_chapter,
                "revision": other_revision,
            },
        }


def _stored(kind: str, project: str, entity: str, version: int, now: str, **document: Any):
    return {
        "kind": kind,
        "id": entity,
        "revision_id": str(uuid.uuid4()),
        "project_id": project,
        "version": version,
        "created_at": now,
        "updated_at": now,
        **document,
    }


def seed_records(database: Path, layout: dict[str, Any], now: str) -> dict[str, Any]:
    """Validate every payload with the product models, then append it to the revisions."""
    from pydantic import TypeAdapter

    from aiwebnovel.story_control.models import ControlItem
    from aiwebnovel.story_memory.models import Fact

    control_item = TypeAdapter[ControlItem](ControlItem)
    project = layout["project_id"]
    chapters, revisions, characters = layout["chapters"], layout["revisions"], layout["characters"]
    memory_rows: list[tuple[Any, ...]] = []
    control_rows: list[tuple[Any, ...]] = []

    def add_fact(entity: str, chapter: int, version: int, status: str, title: str) -> None:
        payload = Fact.model_validate(
            {
                "id": entity,
                "revision_id": str(uuid.uuid4()),
                "kind": "fact",
                "project_id": project,
                "chapter_id": chapters[chapter],
                "version": version,
                "source_revision": revisions[chapter],
                "title": title,
                "text": title + "（合成事实）",
                "quote": fact_sentence(chapter, int(title.rsplit("-", 1)[1])),
                "status": status,
                "updated_at": now,
            }
        ).model_dump()
        memory_rows.append(
            (
                payload["revision_id"],
                entity,
                version,
                project,
                chapters[chapter],
                json.dumps(payload),
            )
        )

    def add_control(payload: dict[str, Any]) -> None:
        item = control_item.validate_python(payload)
        dumped = control_item.dump_python(item, mode="json")
        control_rows.append(
            (
                dumped["revision_id"],
                dumped["id"],
                dumped["kind"],
                dumped["version"],
                project,
                json.dumps(dumped, ensure_ascii=False),
                now,
            )
        )

    # Facts: 16 per chapter. Every 4th fact has a pending revision before its latest one.
    facts: list[dict[str, Any]] = []
    for chapter in range(len(chapters)):
        for number in range(FACTS_PER_CHAPTER):
            entity = f"fact-{chapter}-{number}"
            status = (
                "rejected" if number % 16 == 5 else "pending" if number % 8 == 7 else "confirmed"
            )
            title = f"事实{chapter + 1}-{number}"
            if number % 4 == 0:
                add_fact(entity, chapter, 1, "pending", title)
                add_fact(entity, chapter, 2, status, title)
            else:
                add_fact(entity, chapter, 1, status, title)
            facts.append({"id": entity, "chapter": chapter, "status": status})

    # Events: one story chain across the whole book plus loose (unordered) events,
    # flashbacks ("before" an earlier chapter's event) and a few simultaneous pairs.
    per_chapter = [EVENTS // len(chapters) + (1 if c % 2 else 0) for c in range(len(chapters))]
    while sum(per_chapter) > EVENTS:
        per_chapter[per_chapter.index(max(per_chapter))] -= 1
    events: list[dict[str, Any]] = []
    chain: list[str] = []
    for chapter, count in enumerate(per_chapter):
        for number in range(count):
            index = len(events)
            entity = f"event-{index}"
            kind = "loose" if index % 10 == 9 else "flash" if index % 37 == 17 else "chain"
            after: list[str] = []
            before: list[str] = []
            simultaneous: list[str] = []
            if kind == "chain" and chain:
                after = [chain[-1]]
            if kind == "flash" and len(chain) > 40:
                before = [chain[-40]]
            if kind == "loose" and index % 50 == 49 and chain:
                kind = "same"
                simultaneous = [chain[-1]]
            who = [characters[(index * 3) % CHARACTERS], characters[(index * 3 + 1) % CHARACTERS]]
            document = {
                "title": f"事件{index}",
                "chapter_id": chapters[chapter],
                "character_ids": who,
                "after_event_ids": after,
                "before_event_ids": before,
                "simultaneous_event_ids": simultaneous,
                "scene_key": f"S{number // 3}",
                "viewpoint_character_id": who[0],
                "branch_id": "alt" if index % 211 == 100 else None,
            }
            add_control(_stored("event", project, entity, 1, now, **document))
            events.append(
                {
                    "id": entity,
                    "chapter": chapter,
                    "kind": kind,
                    "after": after,
                    "before": before,
                    "simultaneous": simultaneous,
                    "characters": who,
                }
            )
            if kind == "chain":
                chain.append(entity)
    # Some events get a second revision (history) that only edits the description.
    for event in events[::25]:
        document = {
            "title": f"事件{event['id'].split('-')[1]}",
            "description": "补记",
            "chapter_id": chapters[event["chapter"]],
            "character_ids": event["characters"],
            "after_event_ids": event["after"],
            "before_event_ids": event["before"],
            "simultaneous_event_ids": event["simultaneous"],
            "scene_key": "S0",
            "viewpoint_character_id": event["characters"][0],
        }
        add_control(_stored("event", project, event["id"], 2, now, **document))

    # States: start at an event, end (for most) at a later chain event.
    position = {entity: index for index, entity in enumerate(chain)}
    states: list[dict[str, Any]] = []
    for index in range(STATES):
        start = events[index % len(events)]
        end: str | None = None
        if start["id"] in position and index % 5 != 0:
            later = position[start["id"]] + 5 + index % 30
            end = chain[later] if later < len(chain) else None
        fact_ids = [f"fact-{start['chapter']}-1"] if index % 3 == 0 else []
        document = {
            "character_id": start["characters"][index % 2],
            "attribute": ("identity", "injury", "possession", "knowledge", "other")[index % 5],
            "label": f"状态{index}",
            "value": "合成状态值",
            "start_event_id": start["id"],
            "end_event_id": end,
            "fact_ids": fact_ids,
            "archived": index % 97 == 0,
        }
        add_control(_stored("state", project, f"state-{index}", 1, now, **document))
        states.append({"id": f"state-{index}", "start": start["id"], "end": end})

    # Plot threads (boundary group > 1,000): setup evidence, many paid off later.
    threads: list[dict[str, Any]] = []
    total = len(chapters)
    for index in range(THREADS):
        setup = index % total
        payoff = setup + 5 + index % 55 if index % 5 in (1, 2) else None
        payoff = payoff if payoff is not None and payoff < total else None
        anchors = [
            {
                "role": "setup",
                "chapter_id": chapters[setup],
                "chapter_revision_id": revisions[setup],
                "quote": fact_sentence(setup, index % FACTS_PER_CHAPTER),
            }
        ]
        status = "planted"
        if payoff is not None:
            anchors.append(
                {
                    "role": "payoff",
                    "chapter_id": chapters[payoff],
                    "chapter_revision_id": revisions[payoff],
                    "quote": fact_sentence(payoff, index % FACTS_PER_CHAPTER),
                }
            )
            status = "paid_off"
        document = {
            "title": f"伏笔{index}",
            "character_ids": [characters[index % CHARACTERS]],
            "status": status,
            "anchors": anchors,
        }
        add_control(_stored("thread", project, f"thread-{index}", 1, now, **document))
        threads.append({"id": f"thread-{index}", "setup": setup, "payoff": payoff})

    # Goals (boundary group > 500): one per volume plus book goals linked to chapters.
    goals: list[dict[str, Any]] = []
    for index in range(GOALS):
        volume = layout["volumes"][index % VOLUMES] if index < VOLUMES else None
        linked = [(index * 7 + step) % total for step in (0, 13)]
        document = {
            "scope": "volume" if volume else "book",
            "volume_id": volume,
            "title": f"目标{index}",
            "links": [
                {
                    "chapter_id": chapters[chapter],
                    "chapter_revision_id": revisions[chapter],
                    "quote": fact_sentence(chapter, 0),
                }
                for chapter in sorted(set(linked))
            ],
        }
        add_control(_stored("goal", project, f"goal-{index}", 1, now, **document))
        goals.append({"id": f"goal-{index}", "volume": volume, "links": sorted(set(linked))})
    # Two goals retracted by a tombstone revision (as plan-proposal undo does).
    for retracted in ("goal-518", "goal-519"):
        control_rows.append(
            (
                str(uuid.uuid4()),
                retracted,
                "goal",
                2,
                project,
                json.dumps({"kind": "goal", "id": retracted, "retracted": True}),
                now,
            )
        )
    goals = [goal for goal in goals if goal["id"] not in ("goal-518", "goal-519")]

    # The same-name second book gets its own facts and events that must never leak.
    other = layout["other"]
    for number in range(3):
        payload = Fact.model_validate(
            {
                "id": f"other-fact-{number}",
                "revision_id": str(uuid.uuid4()),
                "kind": "fact",
                "project_id": other["project_id"],
                "chapter_id": other["chapter"],
                "version": 1,
                "source_revision": other["revision"],
                "title": f"对照事实{number}",
                "text": "同名人物的另一本书",
                "quote": fact_sentence(0, number),
                "status": "confirmed",
                "updated_at": now,
            }
        ).model_dump()
        memory_rows.append(
            (
                payload["revision_id"],
                payload["id"],
                1,
                other["project_id"],
                other["chapter"],
                json.dumps(payload),
            )
        )

    with closing(sqlite3.connect(database)) as connection:
        connection.executemany(
            "INSERT INTO story_memory_revisions "
            "(id, entity_id, version, project_id, chapter_id, payload) VALUES (?, ?, ?, ?, ?, ?)",
            memory_rows,
        )
        connection.executemany(
            "INSERT INTO story_control_revisions "
            "(id, entity_id, kind, version, project_id, payload, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            control_rows,
        )
        connection.commit()
    return {
        "facts": facts,
        "events": events,
        "states": states,
        "threads": threads,
        "goals": goals,
        "memory_revisions": len(memory_rows),
        "control_revisions": len(control_rows),
    }


class Order:
    """Independent story-order oracle for the truth file (union-find + BFS)."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        parent = {event["id"]: event["id"] for event in events}

        def find(node: str) -> str:
            while parent[node] != node:
                node = parent[node]
            return node

        for event in events:
            for other in event["simultaneous"]:
                a, b = find(event["id"]), find(other)
                if a != b:
                    parent[b] = a
        self.group = {node: find(node) for node in parent}
        self.edges: dict[str, set[str]] = {}
        for event in events:
            for earlier in event["after"]:
                self.edges.setdefault(self.group[earlier], set()).add(self.group[event["id"]])
            for later in event["before"]:
                self.edges.setdefault(self.group[event["id"]], set()).add(self.group[later])
        self._cache: dict[str, set[str]] = {}

    def reach(self, node: str) -> set[str]:
        group = self.group[node]
        if group not in self._cache:
            seen: set[str] = set()
            queue = deque(self.edges.get(group, ()))
            while queue:
                item = queue.popleft()
                if item not in seen:
                    seen.add(item)
                    queue.extend(self.edges.get(item, ()))
            self._cache[group] = seen
        return self._cache[group]

    def compare(self, first: str, second: str) -> str:
        a, b = self.group[first], self.group[second]
        if a == b:
            return "same"
        if b in self.reach(first):
            return "before"
        if a in self.reach(second):
            return "after"
        return "unknown"


def truth(layout: dict[str, Any], seeded: dict[str, Any]) -> dict[str, Any]:
    chapters = layout["chapters"]
    facts, events, states = seeded["facts"], seeded["events"], seeded["states"]
    threads, goals = seeded["threads"], seeded["goals"]
    event_chapter = {event["id"]: event["chapter"] for event in events}
    volumes = []
    for volume in range(VOLUMES):
        low, high = volume * CHAPTERS_PER_VOLUME, (volume + 1) * CHAPTERS_PER_VOLUME - 1
        middle = low + CHAPTERS_PER_VOLUME // 2
        volumes.append(
            {
                "chapter_from": chapters[low],
                "chapter_to": chapters[high],
                "facts_in_range": sum(low <= item["chapter"] <= high for item in facts),
                "events_in_range": sum(low <= item["chapter"] <= high for item in events),
                "states_in_range": sum(
                    low <= event_chapter[item["start"]] <= high for item in states
                ),
                "at_chapter": chapters[middle],
                "threads_open_at": sum(
                    item["setup"] <= middle
                    and not (item["payoff"] is not None and item["payoff"] <= middle)
                    for item in threads
                ),
                "facts_at": sum(item["chapter"] <= middle for item in facts),
            }
        )
    # Story-time checkpoints for states, from the independent oracle (archived excluded
    # from the order exactly as the product contract says: archived states still answer).
    order = Order(events)
    chain = [event["id"] for event in events if event["kind"] == "chain"]
    checkpoints = []
    for volume in range(VOLUMES):
        cutoff = chain[(volume * len(chain)) // VOLUMES + len(chain) // (2 * VOLUMES)]
        active, unknown = 0, 0
        for state in states:
            end, start = state["end"], state["start"]
            if end is not None and order.compare(end, cutoff) in ("before", "same"):
                continue
            relation = order.compare(start, cutoff)
            if relation == "after":
                continue
            if relation == "unknown":
                unknown += 1
                continue
            if end is None or order.compare(end, cutoff) == "after":
                active += 1
            else:
                unknown += 1
        checkpoints.append({"at_event_id": cutoff, "states_active": active, "unknown": unknown})
    return {
        "counts": {
            "fact": len(facts),
            "event": len(events),
            "state": len(states),
            "thread": len(threads),
            "goal": len(goals),
            "fact_confirmed": sum(item["status"] == "confirmed" for item in facts),
            "fact_pending": sum(item["status"] == "pending" for item in facts),
            "fact_rejected": sum(item["status"] == "rejected" for item in facts),
        },
        "volumes": volumes,
        "story_time": checkpoints,
        "sample_chapter": chapters[len(chapters) // 2],
        "goal_link_chapter": chapters[goals[0]["links"][0]],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-root", required=True)
    arguments = parser.parse_args(argv)
    longform = load_longform()
    try:
        work_root = longform.validate_work_root(arguments.work_root)
    except longform.IsolationError as error:
        print(f"[large-book] {error}", file=sys.stderr)
        return 2
    work_root.mkdir(exist_ok=True)
    builder = Builder(longform, work_root)
    started = time.perf_counter()
    database = longform.migrate(builder.data_root)
    with (
        longform.isolated_environment(builder.data_root),
        longform.FakeModelServer() as server,
        longform.application(builder.data_root, server.base_url) as client,
    ):
        builder.client = client
        layout = builder.structure()
        structure_s = time.perf_counter() - started
        calls = len(server.calls)
    seeded_at = time.perf_counter()
    seeded = seed_records(database, layout, builder.now)
    seed_s = time.perf_counter() - seeded_at
    expected = truth(layout, seeded)
    (work_root / "truth.json").write_text(
        json.dumps({"layout": layout, "truth": expected}, ensure_ascii=False), encoding="utf-8"
    )
    report = {
        "generator": "scripts/large_book_generate.py",
        "volumes": VOLUMES,
        "chapters": len(layout["chapters"]),
        "manuscript_non_whitespace_characters": layout["manuscript_characters"],
        "counts": expected["counts"],
        "memory_revisions": seeded["memory_revisions"],
        "control_revisions": seeded["control_revisions"],
        "model_calls_during_generation": calls,
        "structure_seconds": round(structure_s, 1),
        "seed_seconds": round(seed_s, 1),
        "database_bytes": database.stat().st_size,
        "seeding": "structure and manuscript via HTTP; records appended after model validation",
    }
    (work_root / "generate-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
