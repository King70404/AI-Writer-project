"""P1-08 on real migrated SQLite and HTTP: paged point-in-time records, source lookup,
resumable derived index, crossing the removed whole-book totals, restart and downgrade."""

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import URL
from tests.backend.character_http_support import issue_write_headers
from tests.backend.factories import create_test_app
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_novel_structure_migration import (
    _run_alembic,
    migrated_novel_structure_database_context,
)
from tests.backend.test_story_control import (
    add_chapter,
    api,
    character,
    error,
    event,
    goal,
    revision,
    set_content,
    state,
    thread,
    volume_of,
)

from aiwebnovel.story_control.record_index_persistence import SqlAlchemyRecordIndexStore

__all__ = ["workflow"]


def fact_in(w, chapter, quote, title="事实", status="pending"):
    current = revision(w, chapter)
    body = {
        "expected_version": 0,
        "source_revision": current,
        "title": title,
        "text": title + "的内容",
        "quote": quote,
        "status": "pending",
    }
    created = api(w, "post", f"/chapters/{chapter}/memory/facts", body, 201)
    if status == "pending":
        return created
    body.update(expected_version=1, status=status)
    return api(w, "put", f"/chapters/{chapter}/memory/facts/{created['id']}", body)


def records(w, **params):
    response = w.client.get(f"/api/v1/projects/{w.project}/story-records", params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def sources(w, **params):
    response = w.client.get(f"/api/v1/projects/{w.project}/story-records/sources", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def index_state(w):
    return api(w, "get", f"/projects/{w.project}/story-index")


def act(w, action, expect=200, **body):
    version = index_state(w)["version"]
    return api(
        w,
        "post",
        f"/projects/{w.project}/story-index/{action}",
        {"expected_version": version, **body},
        expect,
    )


def build(w, batch_size=500):
    act(w, "start")
    while index_state(w)["status"] == "building":
        act(w, "step", batch_size=batch_size)
    return act(w, "verify")


def ids(page):
    return [item["entity_id"] for item in page["items"]]


def all_pages(w, **params):
    found, cursor = [], None
    while True:
        page = records(w, **params, **({"cursor": cursor} if cursor else {}))
        found += ids(page)
        cursor = page["next_cursor"]
        if cursor is None:
            return found


@pytest.fixture
def book(workflow):
    """Three chapters, two characters, an ordered event chain, states, a thread, goals."""
    w = workflow
    volume = volume_of(w)
    set_content(w, w.chapter, "第一章:船夫在渡口收桨。")
    second = add_chapter(w, volume, "第二章", 2, "第二章:渡口失火，船夫受伤。")
    third = add_chapter(w, volume, "第三章", 3, "第三章:船夫回忆旧事，伤口痊愈。")
    hero, other = character(w, name="船夫"), character(w, name="少女")
    first_event = event(w, title="收桨", chapter_id=w.chapter, character_ids=[hero])
    fire = event(
        w,
        title="失火",
        chapter_id=second,
        character_ids=[hero, other],
        after_event_ids=[first_event["id"]],
    )
    heal = event(w, title="痊愈", chapter_id=third, after_event_ids=[fire["id"]])
    loose = event(w, title="无先后", chapter_id=third)
    injury = state(
        w,
        character_id=hero,
        attribute="injury",
        label="左臂烧伤",
        value="烧伤",
        start_event_id=fire["id"],
        end_event_id=heal["id"],
    )
    rumour = state(
        w,
        character_id=other,
        attribute="knowledge",
        label="听说失火",
        value="听说",
        start_event_id=loose["id"],
    )
    facts = [
        fact_in(w, w.chapter, "船夫在渡口收桨", "收桨", "confirmed"),
        fact_in(w, second, "渡口失火", "失火", "confirmed"),
        fact_in(w, third, "伤口痊愈", "痊愈", "rejected"),
    ]
    plot = thread(
        w,
        title="旧伤",
        character_ids=[hero],
        status="planted",
        anchors=[
            {
                "role": "setup",
                "chapter_id": second,
                "chapter_revision_id": revision(w, second),
                "quote": "船夫受伤",
            }
        ],
    )
    book_goal = goal(
        w,
        links=[
            {
                "chapter_id": third,
                "chapter_revision_id": revision(w, third),
                "quote": "伤口痊愈",
            }
        ],
    )
    volume_goal = goal(w, scope="volume", volume_id=volume, title="第一卷")
    w.ch = [w.chapter, second, third]
    w.hero, w.other = hero, other
    w.events = {"first": first_event, "fire": fire, "heal": heal, "loose": loose}
    w.states = {"injury": injury, "rumour": rumour}
    w.facts = facts
    w.plot = plot
    w.goals = [book_goal, volume_goal]
    return w


def test_pages_filters_and_points_without_an_index(book):
    w = book
    page = records(w, kind="fact", limit=2)
    assert page["index"] == {"source": "raw", "status": "missing"}
    assert page["total"] == 3 and len(page["items"]) == 2 and page["next_cursor"]
    assert page["items"][0]["record"]["kind"] == "fact"
    rest = records(w, kind="fact", limit=2, cursor=page["next_cursor"])
    assert rest["next_cursor"] is None
    assert ids(page) + ids(rest) == [item["id"] for item in w.facts]
    assert all_pages(w, kind="event", limit=1) == [e["id"] for e in w.events.values()]

    assert ids(records(w, kind="fact", status="confirmed")) == [w.facts[0]["id"], w.facts[1]["id"]]
    assert ids(records(w, kind="fact", archived="only")) == [w.facts[2]["id"]]
    assert len(ids(records(w, kind="fact", archived="exclude"))) == 2
    # Chapter range: facts/events by their chapter, states by their start event's chapter.
    ranged = records(w, kind="event", chapter_from=w.ch[1], chapter_to=w.ch[2])
    assert ids(ranged) == [w.events[k]["id"] for k in ("fire", "heal", "loose")]
    assert ids(records(w, kind="state", chapter_to=w.ch[1])) == [w.states["injury"]["id"]]
    assert ids(records(w, kind="goal", chapter_from=w.ch[2])) == [w.goals[0]["id"]]
    assert ids(records(w, kind="thread", chapter_to=w.ch[0])) == []
    # Narrative point: after reading chapter two the injury holds and the thread is open.
    at_two = records(w, kind="state", at_chapter_id=w.ch[1])
    assert ids(at_two) == [w.states["injury"]["id"]] and at_two["unknown_total"] == 0
    assert ids(records(w, kind="state", at_chapter_id=w.ch[2])) == [w.states["rumour"]["id"]]
    assert ids(records(w, kind="thread", at_chapter_id=w.ch[1])) == [w.plot["id"]]
    assert ids(records(w, kind="thread", at_chapter_id=w.ch[0])) == []
    assert len(ids(records(w, kind="fact", at_chapter_id=w.ch[1]))) == 2
    assert len(ids(records(w, kind="goal", at_chapter_id=w.ch[0]))) == 2
    # Story-time point (P1-01 partial order): unknown order is counted, never guessed.
    at_fire = records(w, kind="state", at_event_id=w.events["fire"]["id"])
    assert ids(at_fire) == [w.states["injury"]["id"]] and at_fire["unknown_total"] == 1
    at_heal = records(w, kind="state", at_event_id=w.events["heal"]["id"])
    assert ids(at_heal) == [] and at_heal["unknown_total"] == 1
    events_at_fire = records(w, kind="event", at_event_id=w.events["fire"]["id"])
    assert ids(events_at_fire) == [w.events["first"]["id"], w.events["fire"]["id"]]
    assert events_at_fire["unknown_total"] == 1  # "无先后" has no relation to the fire.
    assert ids(records(w, kind="state", character_id=w.other)) == [w.states["rumour"]["id"]]
    assert len(ids(records(w, kind="event", character_id=w.hero))) == 2
    assert ids(records(w, kind="thread", character_id=w.other)) == []

    base = f"/projects/{w.project}/story-records"
    for bad in (
        "?kind=nope",
        "?kind=fact&at_event_id=x",
        f"?kind=fact&at_event_id={w.events['fire']['id']}",
        "?kind=goal&character_id=x",
        "?kind=fact&status=planted",
        "?kind=fact&limit=201",
        "?kind=fact&cursor=%%%",
        "?kind=fact&unknown=1",
        f"?kind=event&chapter_from={w.ch[2]}&chapter_to={w.ch[0]}",
        "?kind=event&chapter_from=missing",
    ):
        code = error(w, "get", base + bad)
        assert code in ("INVALID_STORY_CONTROL_QUERY", "INVALID_STORY_RECORD_QUERY"), bad
    cursor = records(w, kind="event", limit=1)["next_cursor"]
    assert error(w, "get", base + f"?kind=fact&cursor={cursor}") == "INVALID_STORY_RECORD_QUERY"


def test_source_lookup_reports_current_and_outdated_citations(book):
    w = book
    third = sources(w, target_type="chapter", target_id=w.ch[2])
    found = {(item["kind"], item["role"]): item for item in third["items"]}
    assert set(found) == {("fact", "fact_source"), ("event", "narrated"), ("goal", "goal_link")}
    assert found[("goal", "goal_link")]["current"] is True
    assert found[("event", "narrated")]["current"] is None
    # Writing the chapter changes no index row; the old citation now reads as outdated.
    set_content(w, w.ch[2], "第三章改写:伤口痊愈，船夫上路。")
    again = {
        (i["kind"], i["role"]): i
        for i in sources(w, target_type="chapter", target_id=w.ch[2])["items"]
    }
    assert again[("goal", "goal_link")]["current"] is False
    assert again[("fact", "fact_source")]["current"] is False
    by_event = sources(w, target_type="event", target_id=w.events["fire"]["id"])
    assert {(i["kind"], i["role"]) for i in by_event["items"]} == {
        ("event", "after"),
        ("state", "start"),
    }
    paged = sources(w, target_type="character", target_id=w.hero, limit=1)
    seen = [paged["items"][0]["entity_id"]]
    while paged["next_cursor"]:
        paged = sources(
            w, target_type="character", target_id=w.hero, limit=1, cursor=paged["next_cursor"]
        )
        seen += [item["entity_id"] for item in paged["items"]]
    assert len(seen) == paged["total"] == 4  # two events, the injury and the thread
    revision_hits = sources(
        w, target_type="chapter", target_id=w.ch[1], revision_id=revision(w, w.ch[1])
    )
    assert {i["kind"] for i in revision_hits["items"]} == {"fact", "thread"}


def test_index_builds_in_batches_pauses_resumes_verifies_and_matches_raw(book):
    w = book
    raw = {kind: records(w, kind=kind) for kind in ("fact", "event", "state", "thread", "goal")}
    raw_sources = sources(w, target_type="chapter", target_id=w.ch[1])
    assert index_state(w)["status"] == "missing" and index_state(w)["pending_rows"] > 0
    assert (
        error(w, "post", f"/projects/{w.project}/story-index/step", {"expected_version": 0}, 409)
        == "STORY_INDEX_CONFLICT"
    )
    started = act(w, "start")
    assert started["status"] == "building" and started["version"] == 1
    step = act(w, "step", batch_size=3)
    assert step["processed_rows"] == 3 and step["status"] == "building"
    assert act(w, "pause")["status"] == "paused"
    assert act(w, "step", expect=409)["error"]["code"] == "STORY_INDEX_CONFLICT"
    # A paused build is still answered from the revisions, unchanged.
    assert records(w, kind="fact")["index"]["source"] == "raw"
    stale_version = index_state(w)["version"] - 1
    assert (
        error(
            w,
            "post",
            f"/projects/{w.project}/story-index/start",
            {"expected_version": stale_version},
            409,
        )
        == "STORY_INDEX_CONFLICT"
    )
    act(w, "start")
    while index_state(w)["status"] == "building":
        act(w, "step", batch_size=4)
    assert index_state(w)["status"] == "built" and index_state(w)["pending_rows"] == 0
    assert records(w, kind="fact")["index"]["source"] == "raw"  # Not verified yet.
    verified = act(w, "verify")
    assert verified["status"] == "ready" and verified["mismatches"] == 0 and verified["verified_at"]
    for kind, page in raw.items():
        indexed = records(w, kind=kind)
        assert indexed["index"] == {"source": "index", "status": "ready"}
        assert {**indexed, "index": None} == {**page, "index": None}, kind
    assert {**sources(w, target_type="chapter", target_id=w.ch[1]), "index": None} == {
        **raw_sources,
        "index": None,
    }
    assert act(w, "step", expect=409)["error"]["code"] == "STORY_INDEX_CONFLICT"


def _matrix(w):
    """Every filter, point and cursor combination the book can answer (P1-08 parity)."""
    queries: list[dict[str, str | int]] = []
    kinds = ("fact", "event", "state", "thread", "goal")
    for kind in kinds:
        queries += [{"kind": kind}, {"kind": kind, "limit": 1}]
        queries += [{"kind": kind, "archived": value} for value in ("exclude", "only")]
        for low in range(3):
            for high in range(low, 3):
                queries.append({"kind": kind, "chapter_from": w.ch[low], "chapter_to": w.ch[high]})
            queries.append({"kind": kind, "at_chapter_id": w.ch[low]})
            queries.append({"kind": kind, "at_chapter_id": w.ch[low], "chapter_from": w.ch[low]})
    for status in ("pending", "confirmed", "rejected"):
        queries.append({"kind": "fact", "status": status})
    queries.append({"kind": "thread", "status": "planted"})
    for character_id in (w.hero, w.other):
        for kind in ("event", "state", "thread"):
            queries.append({"kind": kind, "character_id": character_id})
            queries.append({"kind": kind, "character_id": character_id, "at_chapter_id": w.ch[1]})
    for event_id in [item["id"] for item in w.events.values()]:
        for kind in ("event", "state"):
            queries.append({"kind": kind, "at_event_id": event_id})
            queries.append({"kind": kind, "at_event_id": event_id, "chapter_to": w.ch[1]})
            queries.append({"kind": kind, "at_event_id": event_id, "limit": 1})
    return queries


def _pages(w, query):
    """Every page of one query, following cursors."""
    pages, cursor = [], None
    while True:
        page = records(w, **query, **({"cursor": cursor} if cursor else {}))
        pages.append({**page, "index": None})
        cursor = page["next_cursor"]
        if cursor is None:
            return pages


def test_sql_paged_index_answers_equal_recomputed_answers(book):
    """P1-08: the index filters, counts and pages in SQL; every answer equals the
    recomputing path's, including unknown counts, cursors and source pages."""
    w = book
    # Edge cases: an event no chapter narrates, a state starting there (place unknown),
    # a state ending at an unordered event and a thread whose payoff is cited.
    floating = event(w, title="无章节", character_ids=[w.other])
    w.events["floating"] = floating
    state(
        w,
        character_id=w.other,
        attribute="knowledge",
        label="心绪",
        value="不安",
        start_event_id=floating["id"],
    )
    state(
        w,
        character_id=w.hero,
        attribute="injury",
        label="在渡口",
        value="渡口",
        start_event_id=w.events["first"]["id"],
        end_event_id=w.events["loose"]["id"],
    )
    thread(
        w,
        title="回忆",
        character_ids=[w.other],
        status="advancing",
        anchors=[
            {
                "role": "setup",
                "chapter_id": w.ch[0],
                "chapter_revision_id": revision(w, w.ch[0]),
                "quote": "收桨",
            },
            {
                "role": "payoff",
                "chapter_id": w.ch[2],
                "chapter_revision_id": revision(w, w.ch[2]),
                "quote": "回忆旧事",
            },
        ],
    )
    queries = _matrix(w)
    targets = [("chapter", chapter) for chapter in w.ch]
    targets += [("character", w.hero), ("character", w.other)]
    targets += [("event", item["id"]) for item in w.events.values()]
    targets += [("goal", w.goals[0]["id"]), ("fact", w.facts[0]["id"])]
    raw = [_pages(w, query) for query in queries]
    raw_sources = [sources(w, target_type=kind, target_id=target) for kind, target in targets]
    assert records(w, kind="fact")["index"]["source"] == "raw"
    assert build(w)["status"] == "ready"
    assert records(w, kind="fact")["index"] == {"source": "index", "status": "ready"}
    for query, expected in zip(queries, raw, strict=True):
        assert _pages(w, query) == expected, query
    for (kind, target), expected in zip(targets, raw_sources, strict=True):
        found = sources(w, target_type=kind, target_id=target)
        assert found["index"]["source"] == "index"
        assert {**found, "index": None} == {**expected, "index": None}, (kind, target)
    # Non-trivial coverage: unknown places and multi-page answers both occurred.
    assert any(page["unknown_total"] for pages in raw for page in pages)
    assert any(len(pages) > 1 for pages in raw)


def test_ready_index_follows_writes_and_detects_and_repairs_damage(book, monkeypatch):
    w = book
    build(w)
    created = fact_in(w, w.ch[2], "伤口痊愈", "第二条", "confirmed")
    page = records(w, kind="fact", status="confirmed")
    assert page["index"]["source"] == "index" and created["id"] in ids(page)
    moved = event(
        w,
        event_id=w.events["loose"]["id"],
        expected_version=1,
        title="改到第二章",
        chapter_id=w.ch[1],
        expect=200,
    )
    assert moved["version"] == 2
    assert w.events["loose"]["id"] in ids(records(w, kind="event", chapter_to=w.ch[1]))
    assert act(w, "verify")["status"] == "ready"

    with closing(sqlite3.connect(w.db)) as connection:
        connection.execute(
            "UPDATE story_record_index SET title = '被篡改' WHERE entity_id = ?",
            (w.facts[0]["id"],),
        )
        connection.commit()
    damaged = act(w, "verify")
    assert damaged["status"] == "failed" and damaged["mismatches"] == 1
    fallback = records(w, kind="fact")
    assert fallback["index"] == {"source": "raw", "status": "failed"}
    assert "被篡改" not in json.dumps(fallback, ensure_ascii=False)
    act(w, "reset")
    assert index_state(w)["entries"] == 0
    while index_state(w)["status"] == "building":
        act(w, "step", batch_size=5)
    assert act(w, "verify")["status"] == "ready"

    # An index failure never blocks the author's write: the index turns stale instead.
    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(SqlAlchemyRecordIndexStore, "_apply", staticmethod(broken))
    kept = fact_in(w, w.ch[0], "船夫在渡口收桨", "写入仍成功")
    state_now = index_state(w)
    assert state_now["status"] == "stale" and state_now["last_error"] == "RuntimeError"
    assert kept["id"] in ids(records(w, kind="fact"))
    assert records(w, kind="fact")["index"]["source"] == "raw"
    monkeypatch.undo()
    assert act(w, "verify")["status"] == "ready"


def test_saving_a_chapter_touches_no_index_and_sends_nothing(book):
    w = book
    build(w)
    before = index_state(w)
    for number in range(3):
        set_content(w, w.ch[1], f"第二章第{number}稿:渡口失火，船夫受伤。")
    after = index_state(w)
    assert after == before  # No rebuild, no watermark move, no version change.
    assert w.calls == []
    stale = records(w, kind="fact", status="confirmed")["items"]
    assert [item["record"]["stale"] for item in stale] == [False, True]


def _bulk_insert(path: Path, project: str, chapter: str, revision_id: str, count: int) -> None:
    """Append past-cap revisions straight into the authoritative tables (synthetic only)."""
    now = "2026-12-16T00:00:00+00:00"
    with closing(sqlite3.connect(path)) as connection:
        facts, events = [], []
        for number in range(count):
            fact_id, event_id = str(uuid.uuid4()), f"bulk-event-{number}"
            payload = {
                "id": fact_id,
                "revision_id": str(uuid.uuid4()),
                "kind": "fact",
                "project_id": project,
                "chapter_id": chapter,
                "version": 1,
                "source_revision": revision_id,
                "title": f"批量事实{number}",
                "text": "合成",
                "quote": "船夫",
                "status": "confirmed",
                "updated_at": now,
                "stale": False,
            }
            facts.append((str(uuid.uuid4()), fact_id, 1, project, chapter, json.dumps(payload)))
            payload = {
                "id": event_id,
                "revision_id": str(uuid.uuid4()),
                "project_id": project,
                "version": 1,
                "created_at": now,
                "updated_at": now,
                "kind": "event",
                "title": f"批量事件{number}",
                "chapter_id": chapter,
            }
            events.append(
                (str(uuid.uuid4()), event_id, "event", 1, project, json.dumps(payload), now)
            )
        connection.executemany(
            "INSERT INTO story_memory_revisions (id, entity_id, version, project_id, chapter_id, "
            "payload) VALUES (?, ?, ?, ?, ?, ?)",
            facts,
        )
        connection.executemany(
            "INSERT INTO story_control_revisions (id, entity_id, kind, version, project_id, "
            "payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            events,
        )
        connection.commit()


def test_crossing_the_old_whole_book_totals_still_writes_queries_and_revises(book):
    w = book
    _bulk_insert(w.db, w.project, w.ch[0], revision(w, w.ch[0]), 2_001)
    extra = fact_in(w, w.ch[0], "船夫在渡口收桨", "第2005条")
    revised = api(
        w,
        "put",
        f"/chapters/{w.ch[0]}/memory/facts/{extra['id']}",
        {
            "expected_version": 1,
            "source_revision": extra["source_revision"],
            "title": "第2005条已修订",
            "text": extra["text"],
            "quote": extra["quote"],
            "status": "confirmed",
        },
    )
    assert revised["version"] == 2
    new_event = event(w, title="上限之后的事件", chapter_id=w.ch[2])
    goal(w, title="上限之后的目标")
    page = records(w, kind="fact", limit=200)
    assert page["total"] == 2_005 and len(page["items"]) == 200
    assert records(w, kind="event")["total"] == 2_006
    state_after = build(w, batch_size=2_000)
    assert state_after["status"] == "ready" and state_after["entries"] >= 4_013
    last = records(w, kind="event", chapter_from=w.ch[2])
    assert new_event["id"] in ids(last)
    found = records(w, kind="fact", status="confirmed", limit=1)
    assert found["index"]["source"] == "index" and found["total"] == 2_004


@contextmanager
def _open(settings):
    app = create_test_app(**settings)
    with TestClient(app) as client:
        yield client, issue_write_headers(client)


def test_restart_keeps_a_ready_index_and_downgrade_keeps_every_revision(tmp_path):
    with migrated_novel_structure_database_context(tmp_path) as database:
        settings = dict(
            data_root=tmp_path / "app",
            database_url=str(URL.create("sqlite+pysqlite", database=database.path.as_posix())),
            ai_base_url="http://127.0.0.1:18123",
            ai_model="workflow-test",
            environment="production",
        )
        with _open(settings) as (client, headers):
            project = client.post("/api/v1/projects", headers=headers, json={"title": "重启"})
            project_id = project.json()["project_id"]
            for title in ("甲", "乙", "丙"):
                response = client.post(
                    f"/api/v1/projects/{project_id}/story-events",
                    headers=headers,
                    json={"expected_version": 0, "title": title},
                )
                assert response.status_code == 201, response.text
            base = f"/api/v1/projects/{project_id}/story-index"
            version = 0
            for action in ("start", "step", "verify"):
                response = client.post(
                    f"{base}/{action}", headers=headers, json={"expected_version": version}
                )
                assert response.status_code == 200, response.text
                version = response.json()["version"]
            assert response.json()["status"] == "ready"
        with _open(settings) as (client, headers):
            state = client.get(f"/api/v1/projects/{project_id}/story-index").json()
            assert state["status"] == "ready" and state["entries"] == 3
            page = client.get(
                f"/api/v1/projects/{project_id}/story-records", params={"kind": "event"}
            ).json()
            assert page["index"]["source"] == "index" and page["total"] == 3
            created = client.post(
                f"/api/v1/projects/{project_id}/story-events",
                headers=headers,
                json={"expected_version": 0, "title": "丁"},
            )
            assert created.status_code == 201
        database.engine.dispose()
        # Integration C: the index is the chain tail (0036), so dropping it returns to P1-07.
        down = _run_alembic(database.path, "downgrade", "0035_add_closure_review")
        assert down.returncode == 0, down.stderr
        with closing(sqlite3.connect(database.path)) as connection:
            tables = {
                row[0]
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            assert "story_record_index" not in tables and "story_index_states" not in tables
            assert {"story_closures", "story_agenda_revisions", "character_trait_revisions"} <= (
                tables
            )
            assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
                "0035_add_closure_review",
            )
            assert connection.execute(
                "SELECT count(*) FROM story_control_revisions WHERE kind='event'"
            ).fetchone() == (4,)
        up = _run_alembic(database.path, "upgrade", "head")
        assert up.returncode == 0, up.stderr
        with _open(settings) as (client, _headers):
            state = client.get(f"/api/v1/projects/{project_id}/story-index").json()
            assert state["status"] == "missing" and state["pending_rows"] == 4
            page = client.get(
                f"/api/v1/projects/{project_id}/story-records", params={"kind": "event"}
            ).json()
            assert page["index"]["source"] == "raw" and page["total"] == 4


def test_p1_02_and_p1_06_references_are_indexed_and_match_raw(book):
    """Integration C: references added by P1-02 (state counterpart, quoted evidence) and
    P1-06 (stage scene chapters, stage dependencies) are sources on both paths."""
    w = book
    owed = state(
        w,
        character_id=w.hero,
        attribute="promise",
        label="答应少女",
        value="渡她过河",
        start_event_id=w.events["fire"]["id"],
        target_character_id=w.other,
        evidence=[
            {
                "chapter_id": w.ch[1],
                "chapter_revision_id": revision(w, w.ch[1]),
                "quote": "渡口失火",
            }
        ],
    )
    staged = goal(
        w,
        title="渡口重建",
        line="main",
        stages=[
            {
                "id": "s1",
                "title": "伤愈复工",
                "required_scenes": [{"title": "重新撑船", "chapter_id": w.ch[2]}],
                "depends_on": [f"event:{w.events['heal']['id']}"],
            }
        ],
    )

    def hits(**params):
        page = sources(w, **params)
        return page["index"]["source"], {
            (item["kind"], item["entity_id"], item["role"]) for item in page["items"]
        }

    expected = {
        "counterpart": ("state", owed["id"], "state_target"),
        "evidence": ("state", owed["id"], "state_evidence"),
        "scene": ("goal", staged["id"], "stage_scene"),
        "depends": ("goal", staged["id"], "stage_depends"),
    }
    queries = {
        "counterpart": {"target_type": "character", "target_id": w.other},
        "evidence": {"target_type": "chapter", "target_id": w.ch[1]},
        "scene": {"target_type": "chapter", "target_id": w.ch[2]},
        "depends": {"target_type": "event", "target_id": w.events["heal"]["id"]},
    }
    raw = {}
    for name, params in queries.items():
        source, found = hits(**params)
        assert source == "raw" and expected[name] in found
        raw[name] = found
    assert build(w)["status"] == "ready"
    for name, params in queries.items():
        source, found = hits(**params)
        assert source == "index" and found == raw[name]
    # A goal whose stage scene sits in chapter 3 is found by a chapter-3 range on both paths.
    ranged = all_pages(w, kind="goal", chapter_from=w.ch[2], chapter_to=w.ch[2])
    assert staged["id"] in ranged
