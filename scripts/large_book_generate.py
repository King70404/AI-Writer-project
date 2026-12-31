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

P4-02 additions: ``--seed`` (default ``DEFAULT_SEED``) makes every record revision id and
timestamp the script writes reproducible; ids the product creates over HTTP (project,
volumes, chapters, characters) are mapped to stable symbols (``ch:<n>``, ``vol:<n>``,
``char:<n>``) in ``truth.json`` so two runs can be compared. ``--scale-scenarios`` adds the
P4-02 scenario fixtures (scenario events, facts, a state and a thread per volume, retrieval
terms, knowledge, chapter summaries, pins, a story bible and an empty chapter) and writes
``scenario-truth.json``: the expected answer of every checkpoint, derived only from what
this script built, before any product query. The 400 chapter texts are unchanged in both
modes, so the P4-01 fingerprint of ``P4-C1M`` still holds.
"""

# Synthetic Chinese text uses full-width punctuation by design.
# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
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
DEFAULT_SEED = 20261230
# Fixed timestamp of every seeded record (reproducible payloads).
GENERATED_AT = datetime(2026, 12, 30, tzinfo=UTC).isoformat()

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


class Ids:
    """Seeded revision ids: the same seed gives the same ids in the same order."""

    def __init__(self, seed: int = DEFAULT_SEED) -> None:
        self.seed = seed
        self._random = random.Random(seed)

    def revision(self) -> str:
        return str(uuid.UUID(int=self._random.getrandbits(128), version=4))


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
        self.now = GENERATED_AT
        self.started_at = datetime.now(UTC).isoformat()

    def call(self, method: str, path: str, expected: int, **kwargs: Any) -> Any:
        response = self.client.request(method, path, **kwargs)
        if response.status_code != expected:
            raise RuntimeError(f"{method} {path} -> {response.status_code}: {response.text[:200]}")
        return response

    def write(
        self, method: str, path: str, body: dict[str, Any], expected: int = 200, **kw: Any
    ) -> Any:
        headers = {**self.headers, **kw.pop("headers", {})}
        return self.call(method, path, expected, json=body, headers=headers, **kw)

    # ---------------------------------------------------------------- structure
    def structure_session(self) -> None:
        session = self.call(
            "GET", "/api/v1/security/session", 200, headers={"Origin": self.longform.ORIGIN}
        )
        self.headers = {
            "Origin": self.longform.ORIGIN,
            "X-CSRF-Token": str(session.json()["csrf_token"]),
        }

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

    # ---------------------------------------------------------------- P4-02 scenarios
    def chapter_meta(self, chapter: str, summary: str) -> None:
        current = self.call("GET", f"/api/v1/chapters/{chapter}", 200)
        body = current.json()
        self.write(
            "PUT",
            f"/api/v1/chapters/{chapter}",
            {"title": body["title"], "summary": summary, "position": body["position"]},
            headers={"If-Match": current.headers["etag"]},
        )

    def pins(self, chapter: str, facts: list[str], items: list[str]) -> None:
        current = self.call("GET", f"/api/v1/chapters/{chapter}/recall-policy", 200).json()
        self.write(
            "PUT",
            f"/api/v1/chapters/{chapter}/recall-policy",
            {
                "expected_version": current["version"],
                "pinned_fact_ids": facts,
                "excluded_fact_ids": [],
                "pinned_items": items,
                "excluded_items": [],
            },
        )

    def apply_scenarios(self, layout: dict[str, Any], seeded: dict[str, Any]) -> dict[str, Any]:
        """Retrieval terms, knowledge, summaries, pins, a story bible and an empty chapter.

        Everything goes through the product's HTTP API as an author would enter it. The
        returned ids map the scenario symbols (``stance:belief-3``) to product ids.
        """
        project = layout["project_id"]
        chapters, characters = layout["chapters"], layout["characters"]
        base_path = f"/api/v1/projects/{project}"
        symbols: dict[str, str] = {}
        for volume in range(VOLUMES):
            base = volume * CHAPTERS_PER_VOLUME
            words = scenario_names(volume)
            viewpoint, other = scenario_people(volume)
            x, y = characters[viewpoint], characters[other]
            terms = (
                (
                    "compass",
                    words["compass"],
                    [words["compass_alias"], words["compass_alias2"]],
                    [f"sc-clue-{volume}"],
                    "罗盘",
                ),
                # Same-name things are told apart by their other terms (aliases), never by
                # the free note (P1-04 contract).
                ("keyA", words["key"], [words["key_a"]], [f"sc-keyA-{volume}"], "祠堂供桌"),
                ("keyB", words["key"], [words["key_b"]], [f"sc-keyB-{volume}"], "船坞缆桩"),
            )
            for symbol, name, aliases, fact_ids, note in terms:
                created = self.write(
                    "POST",
                    f"{base_path}/story-entities",
                    {
                        "name": name,
                        "aliases": aliases,
                        "entity_type": "object",
                        "fact_ids": fact_ids,
                        "note": note,
                    },
                    201,
                ).json()
                symbols[f"entity:{symbol}-{volume}"] = created["id"]
            propositions = (
                ("false", words["false_claim"], "false"),
                ("secret", words["secret"], "true"),
                ("relay", words["relay"], "true"),
            )
            for symbol, text, truth_value in propositions:
                created = self.write(
                    "POST",
                    f"{base_path}/story-knowledge/propositions",
                    {"text": text, "truth": truth_value},
                    201,
                ).json()
                symbols[f"proposition:{symbol}-{volume}"] = created["id"]
            stances = (
                ("belief", "false", x, "believes", "heard", None),
                ("secret", "secret", y, "aware", "witnessed", None),
                ("relay", "relay", x, "believes", "told", y),
            )
            for symbol, proposition, holder, attitude, channel, source in stances:
                body = {
                    "proposition_id": symbols[f"proposition:{proposition}-{volume}"],
                    "holder": "character",
                    "character_id": holder,
                    "attitude": attitude,
                    "channel": channel,
                    "start_event_id": f"sc-ev-{volume}-a",
                }
                if source is not None:
                    body["source_character_id"] = source
                created = self.write(
                    "POST", f"{base_path}/story-knowledge/stances", body, 201
                ).json()
                symbols[f"stance:{symbol}-{volume}"] = created["id"]
            summaries = {
                30: f"众人追问{words['compass_alias']}的下落",
                31: f"寻找那只{words['box_synonym']}",
                33: f"{words['key']}不见了",
                36: f"找回{words['key_b']}",
            }
            for offset, summary in summaries.items():
                self.chapter_meta(chapters[base + offset], summary)
            self.pins(chapters[base + 35], [], [f"thread:sc-thread-{volume}"])
            self.pins(chapters[base + 38], [f"sc-pin-{volume}"], [])
        # Context pressure (one volume): a long story bible whose fixed line comes last,
        # a fitting set of pins and an over-budget set of pins.
        budget = BUDGET_VOLUME * CHAPTERS_PER_VOLUME
        filler = "雾港的潮水一日两涨，盐仓的账房按潮汐记账，城防营按钟声换岗。" * 200
        self.write(
            "POST",
            f"{base_path}/story-bible",
            {
                "title": "雾港设定",
                "content": "【固定设定·开头】灯塔的钟只在子时敲响。\n"
                + filler
                + "\n【固定设定·结尾】盐仓的井水不能饮用。",
            },
            201,
        )
        big = [f"sc-big-{BUDGET_VOLUME}-{number}" for number in range(BIG_FACTS)]
        self.pins(
            chapters[budget + 28],
            [*big[:4], f"sc-pin-{BUDGET_VOLUME}"],
            [f"thread:sc-thread-{BUDGET_VOLUME}"],
        )
        self.pins(chapters[budget + 29], big, [])
        self.pins(
            chapters[budget + 27],
            [],
            [f"thread:sc-long-{BUDGET_VOLUME}-{number}" for number in range(LONG_THREADS)],
        )
        # An empty chapter at the end of the last volume.
        last_volume = layout["volumes"][-1]
        created = self.write(
            "POST",
            f"/api/v1/projects/{project}/volumes/{last_volume}/chapters",
            {
                "title": "空章检查点",
                "summary": f"{scenario_names(VOLUMES - 1)['compass_alias']}去了哪里",
                "position": CHAPTERS_PER_VOLUME + 1,
            },
            201,
        ).json()
        symbols["chapter:empty"] = created["chapter_id"]
        # The same-name book gets a same-name retrieval term that must never cross over.
        other = layout["other"]
        created = self.write(
            "POST",
            f"/api/v1/projects/{other['project_id']}/story-entities",
            {
                "name": scenario_names(0)["compass"],
                "aliases": [scenario_names(0)["compass_alias"]],
                "entity_type": "object",
                "fact_ids": ["other-fact-0"],
                "note": "另一本书",
            },
            201,
        ).json()
        symbols["entity:other-compass"] = created["id"]
        return symbols


def _stored(
    ids: Ids, kind: str, project: str, entity: str, version: int, now: str, **document: Any
) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": entity,
        "revision_id": ids.revision(),
        "project_id": project,
        "version": version,
        "created_at": now,
        "updated_at": now,
        **document,
    }


def seed_records(
    database: Path,
    layout: dict[str, Any],
    now: str,
    ids: Ids | None = None,
    scenarios: bool = False,
) -> dict[str, Any]:
    """Validate every payload with the product models, then append it to the revisions."""
    ids = ids or Ids()
    from pydantic import TypeAdapter

    from aiwebnovel.story_control.models import ControlItem
    from aiwebnovel.story_memory.models import Fact

    control_item = TypeAdapter[ControlItem](ControlItem)
    project = layout["project_id"]
    chapters, revisions, characters = layout["chapters"], layout["revisions"], layout["characters"]
    memory_rows: list[tuple[Any, ...]] = []
    control_rows: list[tuple[Any, ...]] = []

    def add_fact(
        entity: str,
        chapter: int,
        version: int,
        status: str,
        title: str,
        text: str | None = None,
        quote_number: int | None = None,
    ) -> None:
        number = int(title.rsplit("-", 1)[1]) if quote_number is None else quote_number
        payload = Fact.model_validate(
            {
                "id": entity,
                "revision_id": ids.revision(),
                "kind": "fact",
                "project_id": project,
                "chapter_id": chapters[chapter],
                "version": version,
                "source_revision": revisions[chapter],
                "title": title,
                "text": title + "（合成事实）" if text is None else text,
                "quote": fact_sentence(chapter, number),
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
            facts.append({"id": entity, "chapter": chapter, "status": status, "quote": number})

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
            add_control(_stored(ids, "event", project, entity, 1, now, **document))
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
        add_control(_stored(ids, "event", project, event["id"], 2, now, **document))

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
        add_control(_stored(ids, "state", project, f"state-{index}", 1, now, **document))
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
        add_control(_stored(ids, "thread", project, f"thread-{index}", 1, now, **document))
        threads.append(
            {
                "id": f"thread-{index}",
                "setup": setup,
                "payoff": payoff,
                "quote": index % FACTS_PER_CHAPTER,
            }
        )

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
        add_control(_stored(ids, "goal", project, f"goal-{index}", 1, now, **document))
        goals.append(
            {"id": f"goal-{index}", "volume": volume, "links": sorted(set(linked)), "quote": 0}
        )
    # Two goals retracted by a tombstone revision (as plan-proposal undo does).
    for retracted in ("goal-518", "goal-519"):
        control_rows.append(
            (
                ids.revision(),
                retracted,
                "goal",
                2,
                project,
                json.dumps({"kind": "goal", "id": retracted, "retracted": True}),
                now,
            )
        )
    goals = [goal for goal in goals if goal["id"] not in ("goal-518", "goal-519")]

    scenario: dict[str, Any] = {}
    if scenarios:
        scenario = seed_scenario_records(
            layout, ids, now, facts, events, states, threads, add_fact, add_control
        )

    # The same-name second book gets its own facts and events that must never leak.
    other = layout["other"]
    for number in range(3):
        payload = Fact.model_validate(
            {
                "id": f"other-fact-{number}",
                "revision_id": ids.revision(),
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
        "scenario": scenario,
    }


# ---------------------------------------------------------------------------- P4-02 scenarios
SCENARIO_EVENT_CHAPTERS = {"0": 1, "a": 5, "b": 12, "c": 25, "d": 25}
BIG_FACTS = 12  # the context-pressure volume gets this many ~900-character facts
LONG_THREADS = 5  # and this many ~1,900-character plot threads
BUDGET_VOLUME = 4
RELAY_VOLUME = 6


def scenario_names(volume: int) -> dict[str, str]:
    """Scenario words of one volume; every word carries the volume number."""
    return {
        "compass": f"青铜罗盘{volume}",
        "compass_alias": f"老盘{volume}",
        "compass_alias2": f"罗盘{volume}号",
        "box": f"铁皮箱{volume}",
        "box_synonym": f"金属匣子{volume}",
        "key": f"铜钥匙{volume}",
        "key_a": f"供桌下的铜钥匙{volume}",
        "key_b": f"缆桩旁的铜钥匙{volume}",
        "bell": f"铜铃{volume}之约",
        "false_claim": f"码头老周{volume}已死于海难",
        "secret": f"城防图{volume}藏在钟楼夹墙",
        "relay": f"北渡码头今夜换防{volume}",
        "injury": f"左臂受伤{volume}",
        "big": f"潮汐账册{volume}",
    }


def scenario_people(volume: int) -> tuple[int, int]:
    """(viewpoint character index, other character index) of one volume's scenes."""
    return (volume * 6) % CHARACTERS, (volume * 6 + 1) % CHARACTERS


def seed_scenario_records(
    layout: dict[str, Any],
    ids: Ids,
    now: str,
    facts: list[dict[str, Any]],
    events: list[dict[str, Any]],
    states: list[dict[str, Any]],
    threads: list[dict[str, Any]],
    add_fact: Any,
    add_control: Any,
) -> dict[str, Any]:
    """Per volume: five ordered scenario events, clue facts, one state and one far thread."""
    project = layout["project_id"]
    chapters, revisions, characters = (
        layout["chapters"],
        layout["revisions"],
        layout["characters"],
    )
    last_chain: dict[int, str] = {}
    for event in events:
        if event["kind"] == "chain":
            last_chain[event["chapter"]] = event["id"]
    added_events: list[str] = []
    added_facts: list[str] = []
    for volume in range(VOLUMES):
        base = volume * CHAPTERS_PER_VOLUME
        words = scenario_names(volume)
        viewpoint, other = scenario_people(volume)
        who = [characters[viewpoint], characters[other]]
        previous: str | None = None
        for step, offset in SCENARIO_EVENT_CHAPTERS.items():
            chapter = base + offset
            after = [item for item in (previous, last_chain.get(chapter)) if item is not None]
            if step == "d":
                after = [previous] if previous else []
            entity = f"sc-ev-{volume}-{step}"
            document = {
                "title": f"场景事件{volume}{step}",
                "chapter_id": chapters[chapter],
                "character_ids": who,
                "after_event_ids": after,
                "before_event_ids": [],
                "simultaneous_event_ids": [],
                "scene_key": "SC" if step in ("c", "d") else f"SC{step}",
                "viewpoint_character_id": who[0],
                "branch_id": None,
            }
            add_control(_stored(ids, "event", project, entity, 1, now, **document))
            events.append(
                {
                    "id": entity,
                    "chapter": chapter,
                    "kind": "scenario",
                    "after": after,
                    "before": [],
                    "simultaneous": [],
                    "characters": who,
                }
            )
            added_events.append(entity)
            previous = entity
        clue_facts = (
            (f"sc-clue-{volume}", 2, f"{words['compass']}背面刻着北渡的潮汐表"),
            (f"sc-syn-{volume}", 3, f"{words['box']}沉在盐仓井底"),
            (f"sc-keyA-{volume}", 4, f"祠堂供桌下压着{words['key']}"),
            (f"sc-keyB-{volume}", 6, f"船坞缆桩旁埋着{words['key']}"),
            (f"sc-pin-{volume}", 1, f"远处的约定{volume}：灯塔第三层的木箱不能打开"),
        )
        for entity, offset, text in clue_facts:
            chapter = base + offset
            add_fact(entity, chapter, 1, "confirmed", f"场景事实{entity}", text, quote_number=2)
            facts.append({"id": entity, "chapter": chapter, "status": "confirmed", "quote": 2})
            added_facts.append(entity)
        if volume == BUDGET_VOLUME:
            filler = "账页上记着每一次潮水涨落的时辰与船只进出的数目，" * 40
            for number in range(BIG_FACTS):
                chapter = base + 7 + number
                entity = f"sc-big-{volume}-{number}"
                text = f"{words['big']}第{number}页：" + filler[: 900 - 12]
                add_fact(entity, chapter, 1, "confirmed", f"大事实{number}", text, quote_number=4)
                facts.append({"id": entity, "chapter": chapter, "status": "confirmed", "quote": 4})
                added_facts.append(entity)
        if volume == BUDGET_VOLUME:
            for number in range(LONG_THREADS):
                setup = base + 5 + number
                body = f"{words['big']}长伏笔{number}：" + "潮水账目逐日记下，" * 300
                long_thread = {
                    "title": f"{words['big']}长伏笔{number}",
                    "content": body[:1900],
                    "character_ids": [],
                    "status": "planted",
                    "anchors": [
                        {
                            "role": "setup",
                            "chapter_id": chapters[setup],
                            "chapter_revision_id": revisions[setup],
                            "quote": fact_sentence(setup, 6),
                        }
                    ],
                }
                entity = f"sc-long-{volume}-{number}"
                add_control(_stored(ids, "thread", project, entity, 1, now, **long_thread))
                threads.append({"id": entity, "setup": setup, "payoff": None, "quote": 6})
        state = {
            "character_id": who[0],
            "attribute": "injury",
            "label": words["injury"],
            "value": "合成状态值",
            "start_event_id": f"sc-ev-{volume}-c",
            "end_event_id": f"sc-ev-{volume}-d",
            "fact_ids": [],
            "archived": False,
        }
        add_control(_stored(ids, "state", project, f"sc-state-{volume}", 1, now, **state))
        states.append(
            {"id": f"sc-state-{volume}", "start": f"sc-ev-{volume}-c", "end": f"sc-ev-{volume}-d"}
        )
        setup = volume * 3 + 1  # volume one: the far setup of every volume's payoff
        thread = {
            "title": words["bell"],
            "content": f"合成伏笔：{words['bell']}在全书开头立下，直到第{volume + 1}卷才回收",
            "character_ids": [who[0]],
            "status": "planted",
            "anchors": [
                {
                    "role": "setup",
                    "chapter_id": chapters[setup],
                    "chapter_revision_id": revisions[setup],
                    "quote": fact_sentence(setup, 2),
                }
            ],
        }
        add_control(_stored(ids, "thread", project, f"sc-thread-{volume}", 1, now, **thread))
        threads.append({"id": f"sc-thread-{volume}", "setup": setup, "payoff": None, "quote": 2})
    return {"events": added_events, "facts": added_facts}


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


def _in_effect(order: Order, start: str, end: str | None, cutoff: str) -> bool:
    """The generator's own interval rule (the same one ``truth`` uses for states)."""
    if end is not None and order.compare(end, cutoff) in ("before", "same"):
        return False
    return order.compare(start, cutoff) in ("before", "same")


def scenario_truth(
    layout: dict[str, Any], seeded: dict[str, Any], symbols: dict[str, str]
) -> dict[str, Any]:
    """Every P4-02 checkpoint with its expected answer, from what the generator built.

    Chapters are named by reading-order index (``ch:<n>``) or ``chapter:empty``; records by
    their seeded ids or scenario symbols. Nothing here reads the product.
    """
    events = seeded["events"]
    order = Order(events)
    texts = {item: chapter_text(item) for item in range(len(layout["chapters"]))}
    checkpoints: list[dict[str, Any]] = []

    def add(volume: int, kind: str, chapter: int | str, **expect: Any) -> None:
        checkpoints.append(
            {
                "id": f"v{volume}-{kind}",
                "volume": volume,
                "type": kind,
                "chapter": chapter if isinstance(chapter, str) else f"ch:{chapter}",
                "story_event_id": expect.pop("story_event_id", None),
                "expect": expect,
            }
        )

    for volume in range(VOLUMES):
        base = volume * CHAPTERS_PER_VOLUME
        words = scenario_names(volume)
        belief, secret = f"stance:belief-{volume}", f"stance:secret-{volume}"
        relay = f"stance:relay-{volume}"
        # Switching volumes: the narrative previous ending crosses the volume boundary.
        if volume:
            add(
                volume,
                "volume_switch",
                base,
                previous_chapter=f"ch:{base - 1}",
                previous_reason_contains="跨卷",
                final_contains=[texts[base - 1][-30:]],
            )
        else:
            add(volume, "volume_switch", base, previous_chapter=None)
        add(
            volume,
            "alias",
            base + 30,
            include=[f"fact:sc-clue-{volume}"],
            matched_terms={f"fact:sc-clue-{volume}": words["compass_alias"]},
            final_contains=[f"{words['compass']}背面刻着北渡的潮汐表"],
            forbid_prefix=["fact:other-fact"],
        )
        add(
            volume,
            "synonym",
            base + 31,
            relevant=[f"fact:sc-syn-{volume}"],
            note="近义表述不在别名中：确定性检索预期找不到，只计入非必需证据查全",
        )
        add(
            volume,
            "far_payoff",
            base + 35,
            include=[f"thread:sc-thread-{volume}"],
            required_pinned=[f"thread:sc-thread-{volume}"],
            final_contains=[words["bell"]],
            distance_chapters=base + 35 - (volume * 3 + 1),
        )
        point_b = f"sc-ev-{volume}-b"
        assert _in_effect(order, f"sc-ev-{volume}-a", None, point_b)
        add(
            volume,
            "false_belief",
            base + 12,
            story_event_id=point_b,
            include=[belief],
            required=[belief],
            final_contains=[words["false_claim"], "不等于客观事实"],
            final_absent=[words["secret"]],
        )
        add(
            volume,
            "restricted_view",
            base + 13,
            story_event_id=point_b,
            include=[relay],
            exclude=[secret],
            final_absent=[words["secret"]],
            restricted=[words["secret"]],
        )
        add(
            volume,
            "same_name_ambiguous",
            base + 33,
            ambiguous_term=words["key"],
            relevant=[f"fact:sc-keyA-{volume}", f"fact:sc-keyB-{volume}"],
        )
        add(
            volume,
            "same_name_resolved",
            base + 36,
            include=[f"fact:sc-keyB-{volume}"],
            exclude=[f"fact:sc-keyA-{volume}"],
        )
        point_0 = f"sc-ev-{volume}-0"
        assert not _in_effect(order, f"sc-ev-{volume}-a", None, point_0)
        flash = any(
            event["chapter"] == base + 19 and order.compare(event["id"], point_0) == "after"
            for event in events
        )
        add(
            volume,
            "flashback",
            base + 20,
            story_event_id=point_0,
            exclude=[belief, relay],
            final_absent=[words["false_claim"], words["relay"]],
            previous_reason_contains="倒叙" if flash else None,
        )
        add(
            volume,
            "near_distractor",
            base + 38,
            include=[f"fact:sc-pin-{volume}"],
            required_pinned=[f"fact:sc-pin-{volume}"],
            final_contains=[f"远处的约定{volume}"],
        )
        point_c, point_d = f"sc-ev-{volume}-c", f"sc-ev-{volume}-d"
        assert _in_effect(order, point_c, point_d, point_c)
        assert not _in_effect(order, point_c, point_d, point_d)
        add(
            volume,
            "same_scene_state_on",
            base + 25,
            story_event_id=point_c,
            include=[f"state:sc-state-{volume}"],
            final_contains=[words["injury"]],
        )
        add(
            volume,
            "same_scene_state_off",
            base + 25,
            story_event_id=point_d,
            exclude=[f"state:sc-state-{volume}"],
            final_absent=[words["injury"]],
        )
        loose = next(
            (
                event["id"]
                for chapter in range(base + 15, base + CHAPTERS_PER_VOLUME)
                for event in events
                if event["chapter"] == chapter and event["kind"] == "loose"
            ),
            None,
        )
        if loose is not None:
            assert order.compare(f"sc-ev-{volume}-a", loose) == "unknown"
            add(
                volume,
                "unknown_time",
                base + 15,
                story_event_id=loose,
                unknown_marker={"text": words["false_claim"], "marker": "时点不明"},
                notes_contain="先后不明",
            )
    last = VOLUMES - 1
    add(
        last,
        "empty_chapter",
        "chapter:empty",
        include=[f"fact:sc-clue-{last}"],
        previous_chapter=f"ch:{len(layout['chapters']) - 1}",
        final_contains=[f"{scenario_names(last)['compass']}背面刻着北渡的潮汐表"],
    )
    budget = BUDGET_VOLUME * CHAPTERS_PER_VOLUME
    big = [f"fact:sc-big-{BUDGET_VOLUME}-{number}" for number in range(BIG_FACTS)]
    add(
        BUDGET_VOLUME,
        "context_fit",
        budget + 28,
        include=[*big[:4], f"fact:sc-pin-{BUDGET_VOLUME}", f"thread:sc-thread-{BUDGET_VOLUME}"],
        required_pinned=[*big[:4], f"fact:sc-pin-{BUDGET_VOLUME}"],
        final_contains=[
            f"{scenario_names(BUDGET_VOLUME)['big']}第{number}页" for number in range(4)
        ]
        + [
            f"远处的约定{BUDGET_VOLUME}",
            "【固定设定·开头】灯塔的钟只在子时敲响",
            texts[budget + 27][-30:],
        ],
        observe_contains=["【固定设定·结尾】盐仓的井水不能饮用"],
        final_absent=[scenario_names(BUDGET_VOLUME)["secret"]],
    )
    add(
        BUDGET_VOLUME,
        "context_overflow_fact_pins",
        budget + 29,
        blocked=True,
        refused_codes=["AI_RECALL_PINS_INVALID", "AI_SELECTION_BUDGET_CONFLICT"],
        problem_contains="拆",
        pinned_characters=900 * BIG_FACTS,
    )
    add(
        BUDGET_VOLUME,
        "context_overflow_selection",
        budget + 27,
        blocked=True,
        refused_codes=["AI_SELECTION_BUDGET_CONFLICT"],
        problem_contains="拆",
        pinned_characters=1900 * LONG_THREADS,
    )
    return {
        "version": "p4-02-scenarios/1",
        "symbols": symbols,
        "checkpoints": checkpoints,
        "per_volume": {
            str(volume): sum(item["volume"] == volume for item in checkpoints)
            for volume in range(VOLUMES)
        },
    }


def symbolic(value: Any, mapping: dict[str, str]) -> Any:
    """Replace product-created ids by stable symbols so two runs compare equal."""
    if isinstance(value, dict):
        return {key: symbolic(item, mapping) for key, item in value.items()}
    if isinstance(value, list):
        return [symbolic(item, mapping) for item in value]
    if isinstance(value, str):
        return mapping.get(value, value)
    return value


def id_symbols(layout: dict[str, Any]) -> dict[str, str]:
    mapping = {layout["project_id"]: "project:main"}
    for prefix, key in (("ch", "chapters"), ("rev", "revisions"), ("vol", "volumes")):
        for index, item in enumerate(layout[key]):
            mapping[item] = f"{prefix}:{index}"
    for index, item in enumerate(layout["characters"]):
        mapping[item] = f"char:{index}"
    other = layout["other"]
    mapping[other["project_id"]] = "project:other"
    mapping[other["chapter"]] = "other:ch"
    mapping[other["revision"]] = "other:rev"
    for index, item in enumerate(other["characters"]):
        mapping[item] = f"other:char:{index}"
    return mapping


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--scale-scenarios",
        action="store_true",
        help="add the P4-02 scenario fixtures and write scenario-truth.json",
    )
    arguments = parser.parse_args(argv)
    longform = load_longform()
    try:
        work_root = longform.validate_work_root(arguments.work_root)
    except longform.IsolationError as error:
        print(f"[large-book] {error}", file=sys.stderr)
        return 2
    work_root.mkdir(exist_ok=True)
    builder = Builder(longform, work_root)
    ids = Ids(arguments.seed)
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
    seeded = seed_records(database, layout, builder.now, ids, arguments.scale_scenarios)
    seed_s = time.perf_counter() - seeded_at
    expected = truth(layout, seeded)
    mapping = id_symbols(layout)
    symbolic_truth = symbolic(expected, mapping)
    report: dict[str, Any] = {}
    if arguments.scale_scenarios:
        scenario_at = time.perf_counter()
        with (
            longform.isolated_environment(builder.data_root),
            longform.FakeModelServer() as server,
            longform.application(builder.data_root, server.base_url) as client,
        ):
            builder.client = client
            builder.structure_session()
            symbols = builder.apply_scenarios(layout, seeded)
            calls += len(server.calls)
        scenarios = scenario_truth(layout, seeded, symbols)
        scenario_symbols = {value: key for key, value in symbols.items()}
        scenario_digest = digest(symbolic(scenarios, {**mapping, **scenario_symbols}))
        (work_root / "scenario-truth.json").write_text(
            json.dumps(scenarios, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        report["scenario_seconds"] = round(time.perf_counter() - scenario_at, 1)
        report["scenario_checkpoints"] = len(scenarios["checkpoints"])
        report["scenario_checkpoints_per_volume"] = scenarios["per_volume"]
        report["scenario_truth_sha256"] = scenario_digest
    (work_root / "truth.json").write_text(
        json.dumps(
            {
                "layout": layout,
                "truth": expected,
                "seed": arguments.seed,
                "id_symbols": mapping,
                "truth_symbolic_sha256": digest(symbolic_truth),
                # The generator's own records, for checks that derive new expected answers
                # after a change (impact sets, reordering) without asking the product.
                "records": {
                    key: seeded[key] for key in ("facts", "events", "states", "threads", "goals")
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    report = {
        "generator": "scripts/large_book_generate.py",
        "seed": arguments.seed,
        "scale_scenarios": arguments.scale_scenarios,
        "volumes": VOLUMES,
        "chapters": len(layout["chapters"]),
        "manuscript_non_whitespace_characters": layout["manuscript_characters"],
        "chapter_text_sha256": chapter_text_digest(),
        "truth_symbolic_sha256": digest(symbolic_truth),
        "counts": expected["counts"],
        "memory_revisions": seeded["memory_revisions"],
        "control_revisions": seeded["control_revisions"],
        "model_calls_during_generation": calls,
        "structure_seconds": round(structure_s, 1),
        "seed_seconds": round(seed_s, 1),
        "database_bytes": database.stat().st_size,
        "seeding": "structure and manuscript via HTTP; records appended after model validation"
        + (
            "; scenario terms, knowledge, pins and summaries via HTTP"
            if arguments.scale_scenarios
            else ""
        ),
        **report,
    }
    (work_root / "generate-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def scale_spec_digest() -> str:
    """Fingerprint of the P4-02 sample without building it: the chapter texts, every size
    constant and every scenario word and person. Any change to the fixtures changes it."""
    spec = {
        "chapter_text_sha256": chapter_text_digest(),
        "constants": {
            "volumes": VOLUMES,
            "chapters_per_volume": CHAPTERS_PER_VOLUME,
            "facts_per_chapter": FACTS_PER_CHAPTER,
            "events": EVENTS,
            "states": STATES,
            "threads": THREADS,
            "goals": GOALS,
            "characters": CHARACTERS,
            "default_seed": DEFAULT_SEED,
            "generated_at": GENERATED_AT,
            "scenario_event_chapters": SCENARIO_EVENT_CHAPTERS,
            "big_facts": BIG_FACTS,
            "long_threads": LONG_THREADS,
            "budget_volume": BUDGET_VOLUME,
            "relay_volume": RELAY_VOLUME,
        },
        "volumes": [
            {"words": scenario_names(volume), "people": scenario_people(volume)}
            for volume in range(VOLUMES)
        ],
    }
    return digest(spec)


def chapter_text_digest() -> str:
    """SHA-256 of the 400 chapter texts (the P4-01 ``P4-C1M`` fingerprint method)."""
    hasher = hashlib.sha256()
    for index in range(VOLUMES * CHAPTERS_PER_VOLUME):
        hasher.update(chapter_text(index).encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()


if __name__ == "__main__":
    sys.exit(main())
