"""P1-07 "收场、纠错与后文复核" over real migrated SQLite and HTTP; only the transport is fake.

* Closure extraction: from the author's selected saved text, one metered send proposes
  located changes (event, resource, cognition, relation, foreshadow) and scene/chapter
  summaries. Cards are candidates: duplicates and conflicts are flagged without a model,
  and only the cards the author ticks are written, through the normal validation.
* Layered summaries: chapter → volume → book roll-ups record what they cover (exact
  revisions) and what they do not (gaps); an edit below marks every layer above stale.
* Case F and the long-form experiments: changing the red cord to a blue cord, moving the
  message scene out, inserting a new witness or moving the reveal lists what definitely
  cites an old version apart from what may be affected, locates text, candidates,
  handoffs, summaries, retrieval settings and reviews, and never rewrites later text.
"""

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_candidate_edits_budget import put_budget
from tests.backend.test_material_selection import (
    entity,
    fact,
    plan,
    policy,
    prepare_draft,
    prepare_run,
    proposition,
    stance,
)
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import (
    add_chapter,
    api,
    character,
    event,
    project_path,
    revision,
    set_content,
    state,
    thread,
    volume_of,
)
from tests.backend.test_usage_ledger import transport, usage

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.story_control.closure import parse_output
from aiwebnovel.story_control.closure_models import ChangeCard, ClosureOutputInvalid

__all__ = ["workflow"]


# ---------------------------------------------------------------------------- helpers


def count(w, table):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def closures(w):
    return f"/api/v1{project_path(w)}/story-closures"


def prepare(w, expect=201, **values):
    body = {"profile_id": "default-local", "scope": "chapter", **values}
    response = w.client.post(closures(w), headers=w.headers, json=body)
    assert response.status_code == expect, response.text
    if expect == 201:
        assert response.headers["etag"] == '"1"'
    return response.json()


def call(w, path, closure, body=None, expect=200, version=None):
    response = w.client.post(
        f"{closures(w)}/{closure['id']}{path}",
        headers={**w.headers, "If-Match": f'"{version or closure["version"]}"'},
        json={} if body is None else body,
    )
    assert response.status_code == expect, response.text
    if expect < 300:
        assert response.headers["etag"] == f'"{response.json()["version"]}"'
    return response.json()


def reply(**values):
    return GeneratedText(json.dumps(values, ensure_ascii=False), "fake")


def cards(view):
    return {item["key"]: item for item in view["cards"]}


def codes(card):
    return [item["code"] for item in card["issues"]]


def story_rows(w):
    return (
        count(w, "story_control_revisions"),
        count(w, "story_knowledge_revisions"),
        count(w, "story_summary_revisions"),
    )


def summaries(w):
    response = w.client.get(f"/api/v1{project_path(w)}/story-summaries")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return {
        (item["summary"]["level"], item["summary"]["title"]): item
        for item in response.json()["summaries"]
    }


def impact(w, key, expect=200):
    response = w.client.get(f"/api/v1{project_path(w)}/story-impact", params={"key": key})
    assert response.status_code == expect, response.text
    return response.json()


def keyed(report, certainty):
    return {item["item_key"]: item for item in report[certainty]}


def review(w, report, item, expect=201, **values):
    body = {
        "key": report["key"],
        "fingerprint": report["fingerprint"],
        "item_key": item["item_key"],
        "item_version": item["item_version"],
        "decision": "keep",
        **values,
    }
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-impact/reviews", headers=w.headers, json=body
    )
    assert response.status_code == expect, response.text
    return response.json()


def text_of(w, chapter):
    return api(w, "get", f"/chapters/{chapter}/content")["content"]


# ---------------------------------------------------------------------------- extraction


CHAPTER = (
    "夜里，林舟把船契交给二当家。\n"
    "二当家收下船契，从此不再信任林舟。\n"
    "林舟听见账房说父亲是被人推下河的。\n"
    "读者看见账房袖中藏着一截红绳。"
)


@pytest.fixture
def quay(workflow):
    w = workflow
    set_content(w, w.chapter, CHAPTER)
    hero = character(w, name="林舟")
    elder = character(w, name="二当家")
    clerk = character(w, name="账房")
    plan(
        w,
        w.chapter,
        scenes=[
            {"id": "night", "title": "夜交船契", "setting": "", "character_ids": [], "beats": []},
            {"id": "clerk", "title": "账房低语", "setting": "", "character_ids": [], "beats": []},
        ],
    )
    old = event(w, title="交船契", chapter_id=w.chapter)
    trust = state(
        w,
        character_id=elder,
        attribute="relation",
        label="信任",
        value="信任林舟",
        target_character_id=hero,
    )
    cord = thread(w, title="红绳之谜", status="planned")
    return SimpleNamespace(
        w=w, hero=hero, elder=elder, clerk=clerk, old=old, trust=trust, cord=cord
    )


def extraction(q, **overrides):
    return {
        "changes": [
            {
                "kind": "event",
                "quote": "二当家收下船契",
                "title": "二当家收下船契",
                "detail": "船契易手",
                "character_ids": [q.hero, q.elder],
                "scene_id": "night",
            },
            {
                "kind": "resource",
                "quote": "二当家收下船契",
                "title": "船契",
                "detail": "在二当家手里",
                "character_id": q.elder,
                "holding": "holds",
                "event_ref": "change:0",
            },
            {
                "kind": "relation",
                "quote": "从此不再信任林舟",
                "title": "信任",
                "detail": "不再信任",
                "character_id": q.elder,
                "target_character_id": q.hero,
                "measure": -30,
                "event_ref": "change:0",
            },
            {
                "kind": "cognition",
                "quote": "林舟听见账房说父亲是被人推下河的",
                "title": "林舟得知父亲死因",
                "detail": "父亲是被人推下河的",
                "holder": "character",
                "character_id": q.hero,
                "attitude": "believes",
                "channel": "heard",
                "source_character_id": q.clerk,
                "event_ref": "change:0",
            },
            {
                "kind": "cognition",
                "quote": "读者看见账房袖中藏着一截红绳",
                "title": "读者看见红绳",
                "detail": "账房藏着红绳",
                "holder": "reader",
                "attitude": "aware",
                "channel": "narrated",
            },
            {
                "kind": "foreshadow",
                "quote": "账房袖中藏着一截红绳",
                "title": "红绳之谜",
                "thread_id": q.cord["id"],
                "role": "setup",
            },
            {
                "kind": "foreshadow",
                "quote": "正文里没有这句话",
                "title": "编造的伏笔",
                "role": "setup",
            },
            {
                "kind": "event",
                "quote": "夜里，林舟把船契交给二当家",
                "title": "交船契",
                "character_ids": [q.hero],
            },
            {
                "kind": "event",
                "quote": "二当家收下船契",
                "title": "二当家收下船契",
                "character_ids": [q.elder],
            },
        ],
        "scene_summaries": [
            {"scene_id": "night", "text": "林舟交出船契，二当家翻脸。", "quote": "夜里"},
            {"scene_id": "clerk", "text": "账房透露父亲死因。"},
        ],
        "chapter_summary": "船契易手，林舟得知父亲死于他人之手。",
        "notes": ["二当家是否早有预谋由作者决定"],
        **overrides,
    }


def test_closure_extracts_located_changes_and_writes_only_what_the_author_adopts(quay, monkeypatch):
    q, w = quay, quay.w
    calls = transport(monkeypatch, reply(**extraction(q)))
    before = story_rows(w)
    prepared = prepare(w, chapter_id=w.chapter, author_request="只记正文写明的变化")
    assert prepared["status"] == "ready" and prepared["cards"] == [] and calls == []
    assert prepared["revision_id"] == revision(w) and prepared["range_end"] == len(CHAPTER)
    assert [item["scene_id"] for item in prepared["scenes"]] == ["night", "clerk"]
    assert (
        "从此不再信任林舟" in prepared["request_preview"]
        and "红绳之谜" in prepared["request_preview"]
    )
    estimate = api(w, "get", f"{project_path(w)}/story-closures/{prepared['id']}/estimate")
    assert estimate["decision"] == "allowed"
    sent = call(w, "/send", prepared, {"cloud_consent": False})
    assert sent["status"] == "completed" and sent["attempts"] == 1
    [(_model, messages, attribution)] = calls
    assert attribution.operation == "story_closure" and attribution.task_id == prepared["id"]
    assert "\n\n".join(f"[{m.role}]\n{m.content}" for m in messages) == sent["request_preview"]
    [entry] = usage(w)["items"]
    assert entry["operation"] == "story_closure"
    # Candidates only: nothing in the story changed by sending.
    assert story_rows(w) == before
    assert sent["notes"] == ["二当家是否早有预谋由作者决定"]
    view = cards(sent)
    # Every change is located in the frozen text (offset into the chapter, paragraph).
    relation = view["change:2"]
    assert relation["location"]["paragraph"] == 2
    assert relation["location"]["offset"] == CHAPTER.index("从此不再信任林舟")
    assert "从此不再信任林舟" in relation["location"]["excerpt"]
    assert codes(view["change:0"]) == [] and codes(view["change:1"]) == []
    assert codes(relation) == ["conflict"]  # The trust record is still open.
    assert codes(view["change:6"]) == ["quote_not_found"]
    assert codes(view["change:7"]) == ["duplicate"]  # Same event already in this chapter.
    assert codes(view["change:8"]) == ["duplicate_card"]  # Repeats change:0.
    assert view["scene_summary:0"]["location"]["offset"] == 0
    assert codes(view["scene_summary:0"]) == [] and view["scene_summary:1"]["location"] is None
    # A hard problem or an unacknowledged conflict refuses before anything is written.
    for body in ({"cards": ["change:6"]}, {"cards": ["change:0", "change:2"]}):
        refused = call(w, "/adopt", sent, body, 422)
        assert refused["error"]["code"] == "STORY_CLOSURE_CARD_INVALID"
        assert story_rows(w) == before
    adopted = call(
        w,
        "/adopt",
        sent,
        {
            "cards": [
                "change:1",
                "change:0",
                "change:2",
                "change:3",
                "change:4",
                "change:5",
                "scene_summary:0",
                "chapter_summary",
            ],
            "acknowledge_conflicts": ["change:2"],
            "edits": {"chapter_summary": {"text": "船契易手;林舟得知父亲并非意外落水。"}},
        },
    )
    receipts = {key: item["receipt"] for key, item in cards(adopted).items() if item["receipt"]}
    assert set(receipts) == {
        "change:0",
        "change:1",
        "change:2",
        "change:3",
        "change:4",
        "change:5",
        "scene_summary:0",
        "chapter_summary",
    }
    timeline = api(w, "get", f"{project_path(w)}/timeline")
    event_id = receipts["change:0"]["target_id"]
    written = next(item for item in timeline["events"] if item["event"]["id"] == event_id)
    assert written["event"]["chapter_id"] == w.chapter
    assert written["event"]["scene_key"] == "night"
    states = {item["state"]["id"]: item["state"] for item in timeline["states"]}
    held = states[receipts["change:1"]["target_id"]]
    assert held["attribute"] == "possession" and held["holding"] == "holds"
    # The change takes effect at the adopted event; its evidence is the located quote.
    assert held["start_event_id"] == event_id
    assert held["evidence"][0]["quote"] == "二当家收下船契"
    assert held["evidence"][0]["chapter_revision_id"] == revision(w)
    trust = states[receipts["change:2"]["target_id"]]
    assert trust["measure"] == -30 and states[q.trust["id"]]["value"] == "信任林舟"
    board = api(w, "get", f"{project_path(w)}/story-knowledge")
    by_id = {item["stance"]["id"]: item["stance"] for item in board["stances"]}
    heard = by_id[receipts["change:3"]["target_id"]]
    assert (heard["attitude"], heard["channel"], heard["source_character_id"]) == (
        "believes",
        "heard",
        q.clerk,
    )
    assert heard["start_event_id"] == event_id
    reader = by_id[receipts["change:4"]["target_id"]]
    assert reader["holder"] == "reader" and reader["start_chapter_id"] == w.chapter
    cord = next(
        item
        for item in api(w, "get", f"{project_path(w)}/timeline")["threads"]
        if item["thread"]["id"] == q.cord["id"]
    )
    assert cord["thread"]["status"] == "planted"
    assert cord["thread"]["anchors"][0]["quote"] == "账房袖中藏着一截红绳"
    layered = summaries(w)
    chapter_summary = (
        layered[("chapter", "渡口")]["summary"]
        if ("chapter", "渡口") in layered
        else next(item["summary"] for key, item in layered.items() if key[0] == "chapter")
    )
    assert chapter_summary["text"] == "船契易手;林舟得知父亲并非意外落水。"
    assert chapter_summary["source"]["edited"] is True
    assert chapter_summary["coverage"][0]["version"] == revision(w)
    assert chapter_summary["partial"] is False
    scene = next(item["summary"] for key, item in layered.items() if key[0] == "scene")
    assert [item["kind"] for item in scene["coverage"]] == ["chapter", "scene"]
    # Adopting again writes nothing twice; adopted cards are not edited afterwards.
    rows = story_rows(w)
    again = call(w, "/adopt", adopted, {"cards": ["change:0", "change:3"]})
    assert story_rows(w) == rows and cards(again)["change:0"]["issues"] == []
    assert (
        call(w, "/adopt", again, {"cards": ["change:0"], "edits": {"change:0": {}}}, 409)["error"][
            "code"
        ]
        == "STORY_CLOSURE_CONFLICT"
    )
    # After the chapter changes, the remaining cards cannot be adopted against new text.
    set_content(w, w.chapter, CHAPTER + "\n雨停了。")
    stale = api(w, "get", f"{project_path(w)}/story-closures/{prepared['id']}")
    assert stale["stale"] is True
    assert call(w, "/adopt", stale, {"cards": ["scene_summary:1"]}, 409)["error"]["code"] == (
        "STORY_CLOSURE_STALE"
    )
    marked = next(item for key, item in summaries(w).items() if key[0] == "chapter")
    assert marked["stale"] and marked["stale_sources"][0]["reason"] == "章节正文已改动"
    listed = api(w, "get", f"{project_path(w)}/story-closures?chapter_id={w.chapter}")
    assert listed["items"][0]["adopted"] == 8


def test_selected_range_send_failures_budget_and_validation(quay, monkeypatch):
    q, w = quay, quay.w
    start = CHAPTER.index("林舟听见")
    end = CHAPTER.index("读者看见")
    ranged = prepare(w, chapter_id=w.chapter, range_start=start, range_end=end)
    assert ranged["characters_count"] == end - start
    assert "读者看见" not in ranged["request_preview"]
    for body in (
        {"chapter_id": w.chapter, "range_start": 5},
        {"chapter_id": w.chapter, "range_start": 5, "range_end": 3},
        {"scope": "volume", "chapter_id": w.chapter},
    ):
        assert prepare(w, 422, **body)["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    assert (
        prepare(w, 422, chapter_id=w.chapter, range_start=0, range_end=10_000)["error"]["code"]
        == "STORY_CLOSURE_INVALID"
    )
    assert prepare(w, 422, chapter_id="nope")["error"]["code"] == "STORY_CLOSURE_INVALID"
    # Missing and wrong If-Match.
    missing = w.client.post(
        f"{closures(w)}/{ranged['id']}/send", headers=w.headers, json={"cloud_consent": False}
    )
    assert missing.status_code == 428
    assert call(w, "/send", ranged, {}, 412, version=9)["error"]["code"] == (
        "STORY_CLOSURE_VERSION_CONFLICT"
    )
    # Quotes outside the selected range are not found, even though they are in the chapter.
    transport(
        monkeypatch,
        reply(
            changes=[
                {
                    "kind": "event",
                    "quote": "读者看见账房袖中藏着一截红绳",
                    "title": "看见红绳",
                }
            ],
            chapter_summary="账房透露死因",
        ),
    )
    sent = call(w, "/send", ranged, {})
    assert codes(cards(sent)["change:0"]) == ["quote_not_found"]
    # A partial range gives a partial chapter summary.
    adopted = call(w, "/adopt", sent, {"cards": ["chapter_summary"]})
    summary = next(item for key, item in summaries(w).items() if key[0] == "chapter")
    assert summary["summary"]["partial"] is True
    assert summary["summary"]["coverage"][0]["range_start"] == start
    assert adopted["cards"][-1]["receipt"]["action"] == "created"
    # An invalid reply fails the closure, is kept as evidence and is never retried.
    retry = prepare(w, chapter_id=w.chapter)
    calls = transport(monkeypatch, GeneratedText("不是 JSON", "fake"))
    failed = call(w, "/send", retry, {})
    assert failed["status"] == "failed" and failed["error"] == "ClosureOutputInvalid"
    assert failed["evidence"] == "不是 JSON" and len(calls) == 1
    assert call(w, "/send", failed, {}, 409)["error"]["code"] == "STORY_CLOSURE_CONFLICT"
    # Text changed after preparation: never sent.
    changed = prepare(w, chapter_id=w.chapter)
    set_content(w, w.chapter, CHAPTER + "。")
    calls = transport(monkeypatch)
    assert call(w, "/send", changed, {}, 409)["error"]["code"] == "STORY_CLOSURE_STALE"
    assert calls == []
    # Strict budget refuses locally; the closure stays ready.
    last = prepare(w, chapter_id=w.chapter)
    put_budget(w, task_limit="1")
    assert call(w, "/send", last, {}, 409)["error"]["code"] == "AI_BUDGET_REFUSED"
    again = api(w, "get", f"{project_path(w)}/story-closures/{last['id']}")
    assert again["status"] == "ready" and again["attempts"] == 0 and calls == []
    assert count(w, "model_budget_reservations") == 0
    assert w.client.get(f"{closures(w)}/nope").status_code == 404
    with pytest.raises(ClosureOutputInvalid):
        parse_output(json.dumps({"notes": []}), "chapter")
    with pytest.raises(ClosureOutputInvalid):
        parse_output(json.dumps({"summary": "卷摘要", "changes": []}), "chapter")
    with pytest.raises(ClosureOutputInvalid):
        parse_output(json.dumps({"chapter_summary": "章"}), "volume")
    with pytest.raises(ValueError):
        ChangeCard.model_validate(
            {"kind": "relation", "quote": "q", "title": "t", "detail": "d", "character_id": q.hero}
        )
    with pytest.raises(ValueError):
        ChangeCard.model_validate(
            {"kind": "foreshadow", "quote": "q", "title": "t", "role": "payoff"}
        )


# ---------------------------------------------------------------------------- summaries


def adopt_chapter_summary(w, monkeypatch, chapter, text):
    prepared = prepare(w, chapter_id=chapter)
    transport(monkeypatch, reply(chapter_summary=text))
    sent = call(w, "/send", prepared, {})
    return call(w, "/adopt", sent, {"cards": ["chapter_summary"]})


def test_layered_summaries_record_coverage_gaps_and_go_stale_upward(workflow, monkeypatch):
    w = workflow
    volume = volume_of(w)
    set_content(w, w.chapter, "林舟在渡口捞起船契。")
    second = add_chapter(w, volume, "码头", 2, "二当家在码头数银子。")
    third = add_chapter(w, volume, "空章", 3)
    assert prepare(w, 422, scope="volume", volume_id=volume)["error"]["code"] == (
        "STORY_CLOSURE_INVALID"
    )  # Nothing to roll up yet.
    adopt_chapter_summary(w, monkeypatch, w.chapter, "林舟捞起船契。")
    rolled = prepare(w, scope="volume", volume_id=volume)
    assert [item["title"] for item in rolled["children"]] == [
        api(w, "get", f"/chapters/{w.chapter}")["title"]
    ]
    assert {item["target_id"]: item["reason"] for item in rolled["gaps"]} == {
        second: "没有摘要",
        third: "没有摘要",
    }
    assert (
        "林舟捞起船契。" in rolled["request_preview"] and "数银子" not in rolled["request_preview"]
    )
    transport(monkeypatch, reply(summary="第一卷:林舟得到船契。", notes=["码头一章未覆盖"]))
    sent = call(w, "/send", rolled, {})
    adopted = call(w, "/adopt", sent, {"cards": ["rollup_summary"]})
    assert cards(adopted)["rollup_summary"]["receipt"]["target_kind"] == "summary"
    volume_summary = next(item for key, item in summaries(w).items() if key[0] == "volume")
    assert volume_summary["stale"] is False
    assert [item["kind"] for item in volume_summary["summary"]["coverage"]] == ["summary"]
    assert len(volume_summary["summary"]["gaps"]) == 2
    book = prepare(w, scope="book")
    transport(monkeypatch, reply(summary="全书:渡口少年夺船契。"))
    book_view = call(w, "/adopt", call(w, "/send", book, {}), {"cards": ["rollup_summary"]})
    assert book_view["children"][0]["level"] == "volume"
    # A change in the chapter marks the chapter, volume and book summaries stale.
    set_content(w, w.chapter, "林舟在渡口捞起一根蓝绳。")
    layered = summaries(w)
    stale = {key[0]: item for key, item in layered.items()}
    assert stale["chapter"]["stale"] and stale["volume"]["stale"] and stale["book"]["stale"]
    assert stale["volume"]["stale_sources"][0]["reason"] == "下一层摘要覆盖的正文已改动"
    # Author edit (If-Match) and withdrawal keep coverage and history.
    target = stale["chapter"]["summary"]
    path = f"/api/v1{project_path(w)}/story-summaries/{target['id']}"
    assert w.client.put(path, headers=w.headers, json={"text": "改"}).status_code == 428
    edited = w.client.put(
        path, headers={**w.headers, "If-Match": '"1"'}, json={"text": "林舟捞起船契(作者改)"}
    )
    assert edited.status_code == 200, edited.text
    assert edited.headers["etag"] == '"2"' and edited.json()["source"]["edited"] is True
    assert edited.json()["coverage"] == target["coverage"]
    conflict = w.client.put(path, headers={**w.headers, "If-Match": '"1"'}, json={"text": "x"})
    assert conflict.status_code == 412
    assert conflict.json()["error"]["code"] == "STORY_SUMMARY_VERSION_CONFLICT"
    bad = w.client.put(
        path, headers={**w.headers, "If-Match": '"2"'}, json={"text": "x", "withdraw_reason": "y"}
    )
    assert bad.status_code == 422
    withdrawn = w.client.put(
        path, headers={**w.headers, "If-Match": '"2"'}, json={"withdraw_reason": "正文已重写"}
    )
    assert withdrawn.status_code == 200 and withdrawn.json()["status"] == "withdrawn"
    history = api(w, "get", f"{project_path(w)}/story-summaries/{target['id']}/revisions")
    assert [item["version"] for item in history["revisions"]] == [1, 2, 3]
    assert (
        w.client.get(f"/api/v1{project_path(w)}/story-summaries/nope/revisions").status_code == 404
    )
    # Summary revisions and impact decisions are append-only.
    with closing(sqlite3.connect(w.db)) as connection, pytest.raises(sqlite3.DatabaseError):
        connection.execute("UPDATE story_summary_revisions SET payload='{}'")
    with closing(sqlite3.connect(w.db)) as connection, pytest.raises(sqlite3.DatabaseError):
        connection.execute("DELETE FROM story_summary_revisions")


# ---------------------------------------------------------------------------- case F


def test_f_red_cord_to_blue_cord_lists_stale_results_and_spares_unrelated_chapters(
    workflow, monkeypatch
):
    w = workflow
    volume = volume_of(w)
    set_content(w, w.chapter, "旧码头上，账房系着一根红绳。")
    middle = add_chapter(w, volume, "雨夜", 2, "雨下了一夜，河水涨了。")
    later = add_chapter(w, volume, "对质", 3, "林舟想起那根绳子，决定去找账房。")
    clue = fact(w, w.chapter, "独立线索红绳", "账房系着红绳", "账房系着一根红绳")
    policy(w, later, pinned_fact_ids=[clue["id"]])
    draft = prepare_draft(w, later)
    run = prepare_run(w, later)
    assert clue["id"] in json.dumps(draft["selection"]) and clue["id"] in json.dumps(run)
    reviewed = w.client.post(
        f"/api/v1/chapters/{later}/memory/reviews",
        headers=w.headers,
        json={"source_revision": revision(w, later), "profile_id": "default-local"},
    )
    assert reviewed.status_code == 201, reviewed.text
    body = {
        "instruction": "照计划写对质",
        "include_manuscript": True,
        "fact_revision_ids": [clue["revision_id"]],
    }
    preview = w.client.post(
        f"/api/v1/chapters/{later}/handoffs/preview", headers=w.headers, json=body
    )
    assert preview.status_code == 200, preview.text
    handoff = w.client.post(
        f"/api/v1/chapters/{later}/handoffs",
        headers=w.headers,
        json={**body, "context_sha256": preview.json()["context_sha256"]},
    )
    assert handoff.status_code == 200, handoff.text
    adopt_chapter_summary(w, monkeypatch, w.chapter, "账房系着红绳。")
    texts = {item: text_of(w, item) for item in (w.chapter, middle, later)}
    # Early chapter: red cord becomes blue cord.
    set_content(w, w.chapter, "旧码头上，账房系着一根蓝绳。")
    report = impact(w, f"chapter:{w.chapter}")
    assert report["exists"] and report["fingerprint"] == f"chapter:{w.chapter}@{revision(w)}"
    stale = keyed(report, "stale")
    assert stale[f"fact:{clue['id']}"]["category"] == "record"
    assert "已不在当前正文" in stale[f"fact:{clue['id']}"]["reason"]
    by_category = {item["category"] for item in report["stale"]}
    assert {"record", "candidate", "review", "handoff", "summary"} <= by_category
    kinds = {key.split(":")[0] for key in stale}
    assert {"draft", "run", "review", "handoff", "summary", "fact"} <= kinds
    assert all(
        item["chapter_id"] == later
        for item in report["stale"]
        if item["category"] in ("candidate", "review", "handoff")
    )
    # The unrelated rainy chapter is neither stale nor possibly affected (not locked).
    assert all(item["chapter_id"] != middle for item in report["stale"] + report["possible"])
    assert report["unaffected_chapters"] >= 1
    # From the fact's side the same results are stale, and the pinned retrieval is listed.
    by_fact = impact(w, f"fact:{clue['id']}")
    assert {"draft", "run", "review", "handoff"} <= {
        key.split(":")[0] for key in keyed(by_fact, "stale")
    }
    retrieval = keyed(by_fact, "possible")[f"recall_policy:{later}"]
    assert retrieval["category"] == "retrieval" and "固定纳入" in retrieval["reason"]
    # Nothing rewrote later text; listing is read-only.
    assert {item: text_of(w, item) for item in (middle, later)} == {
        middle: texts[middle],
        later: texts[later],
    }
    assert impact(w, "chapter:nope")["exists"] is False
    assert impact(w, "bad", 422)["error"]["code"] == "INVALID_STORY_CONTROL_QUERY"


# ---------------------------------------------------------------------------- experiment 1


@pytest.fixture
def letter(workflow):
    w = workflow
    volume = volume_of(w)
    c1 = w.chapter
    set_content(w, c1, "哥哥说父亲病故了。管家悄悄告诉弟弟,父亲是被毒死的。弟弟哭了一夜。")
    c2 = add_chapter(w, volume, "守灵", 2, "灵堂里只点着一盏灯。")
    c3 = add_chapter(w, volume, "旧信", 3, "弟弟在灵堂前跪着，想起管家那晚的话。")
    c4 = add_chapter(w, volume, "远行", 4, "丫鬟在后院烧掉了药渣。哥哥远行。")
    brother = character(w, name="哥哥")
    younger = character(w, name="弟弟")
    steward = character(w, name="管家")
    maid = character(w, name="丫鬟")
    lie = event(w, title="哥哥说父亲病故", chapter_id=c1, character_ids=[brother, younger])
    vigil = event(
        w,
        title="弟弟守灵",
        chapter_id=c3,
        character_ids=[younger],
        viewpoint_character_id=younger,
        after_event_ids=[lie["id"]],
    )
    leave = event(
        w, title="哥哥远行", chapter_id=c4, character_ids=[brother], after_event_ids=[vigil["id"]]
    )
    poisoned = proposition(w, text="父亲被毒死", truth="true")
    whisper = stance(
        w,
        proposition_id=poisoned["id"],
        holder="character",
        character_id=younger,
        attitude="believes",
        channel="told",
        source_character_id=steward,
        start_event_id=lie["id"],
        evidence=[
            {
                "chapter_id": c1,
                "chapter_revision_id": revision(w, c1),
                "quote": "管家悄悄告诉弟弟,父亲是被毒死的。",
            }
        ],
    )
    reader = stance(
        w,
        proposition_id=poisoned["id"],
        holder="reader",
        attitude="aware",
        channel="narrated",
        start_chapter_id=c3,
    )
    run = prepare_run(w, c3)
    assert f"stance:{whisper['id']}" in json.dumps(run["context"]["manifest"]["selection"])
    return SimpleNamespace(
        w=w,
        c1=c1,
        c2=c2,
        c3=c3,
        c4=c4,
        brother=brother,
        younger=younger,
        steward=steward,
        maid=maid,
        lie=lie,
        vigil=vigil,
        leave=leave,
        poisoned=poisoned,
        whisper=whisper,
        reader=reader,
        run=run,
    )


def test_moving_the_message_scene_out_marks_dependents_and_review_never_rewrites(letter):
    s, w = letter, letter.w
    texts = {item: text_of(w, item) for item in (s.c2, s.c3, s.c4)}
    set_content(w, s.c1, "哥哥说父亲病故了。弟弟哭了一夜。")  # 移走传话场景
    report = impact(w, f"chapter:{s.c1}")
    stale = keyed(report, "stale")
    whisper = stale[f"stance:{s.whisper['id']}"]
    assert whisper["category"] == "record" and "管家悄悄告诉弟弟" in whisper["reason"]
    run = stale[f"run:{s.run['run_id']}"]
    assert run["chapter_id"] == s.c3 and "原文已被删改" in run["reason"]
    possible = keyed(report, "possible")
    text = possible[f"chapter:{s.c3}"]
    assert text["category"] == "text" and set(text["matched_terms"]) >= {"弟弟", "管家"}
    [first, *_] = text["locations"]
    assert first["chapter_id"] == s.c3 and "弟弟" in first["excerpt"]
    # Chapters without those people (or outside the window) are not listed.
    assert f"chapter:{s.c2}" not in possible and f"chapter:{s.c4}" not in possible
    # Review: keep, add a setup (planned thread) or note a local rewrite; text never changes.
    kept = review(w, report, text, decision="keep", note="弟弟另有线索")
    assert keyed(kept, "possible")[f"chapter:{s.c3}"]["decision"]["decision"] == "keep"
    assert review(w, report, whisper, 422, decision="rewrite")["error"]["code"] == (
        "REQUEST_VALIDATION_ERROR"
    )
    setup = review(
        w,
        report,
        whisper,
        decision="setup",
        note="改由丫鬟传话",
        setup={"title": "丫鬟传话", "content": "在第二章补一句丫鬟的暗示", "chapter_id": s.c2},
    )
    decided = keyed(setup, "stale")[f"stance:{s.whisper['id']}"]["decision"]
    threads = {
        item["thread"]["id"]: item["thread"]
        for item in api(w, "get", f"{project_path(w)}/timeline")["threads"]
    }
    planned = threads[decided["thread_id"]]
    assert planned["status"] == "planned" and planned["planned_setup_chapter_id"] == s.c2
    rewrite = review(w, report, run, decision="rewrite", note="重写弟弟回忆那一句")
    assert keyed(rewrite, "stale")[run["item_key"]]["decision"]["decision"] == "rewrite"
    assert {item: text_of(w, item) for item in (s.c2, s.c3, s.c4)} == texts
    with closing(sqlite3.connect(w.db)) as connection, pytest.raises(sqlite3.DatabaseError):
        connection.execute("DELETE FROM story_impact_reviews")
    # A decision belongs to the version it was made for.
    assert review(w, report, text, 409, fingerprint="chapter:x@y")["error"]["code"] == (
        "STORY_IMPACT_CHANGED"
    )
    assert review(w, report, {**text, "item_version": "old"}, 409)
    set_content(w, s.c1, "哥哥说父亲病故了。弟弟哭了整整一夜。")
    newer = impact(w, f"chapter:{s.c1}")
    assert newer["fingerprint"] != report["fingerprint"]
    assert keyed(newer, "possible")[f"chapter:{s.c3}"]["decision"] is None


def test_new_witness_and_moved_reveal_list_possible_effects_without_false_alarms(letter):
    s, w = letter, letter.w
    entity(w, name="药渣", aliases=["药渣子"])
    witness = stance(
        w,
        proposition_id=s.poisoned["id"],
        holder="character",
        character_id=s.maid,
        attitude="aware",
        channel="witnessed",
        start_event_id=s.vigil["id"],
    )
    report = impact(w, f"stance:{witness['id']}")
    assert report["stale"] == []  # Nothing cited the new witness yet.
    possible = keyed(report, "possible")
    # The run never cited the new witness but cites another stance on the same claim.
    assert "未直接引用" in possible[f"run:{s.run['run_id']}"]["reason"]
    assert possible[f"stance:{s.whisper['id']}"]["category"] == "record"
    # The maid is named in the fourth chapter, inside the window after the vigil.
    assert "丫鬟" in possible[f"chapter:{s.c4}"]["matched_terms"]
    assert f"chapter:{s.c1}" not in possible and f"chapter:{s.c2}" not in possible
    # Moving the reveal later (reader learns in chapter 4 instead of 3).
    current = s.reader
    body = {
        key: current[key]
        for key in (
            "proposition_id",
            "holder",
            "attitude",
            "channel",
            "evidence",
            "note",
            "status",
            "withdraw_reason",
        )
    }
    moved = w.client.put(
        f"/api/v1{project_path(w)}/story-knowledge/stances/{current['id']}",
        headers={**w.headers, "If-Match": f'"{current["version"]}"'},
        json={**body, "start_chapter_id": s.c4},
    )
    assert moved.status_code == 200, moved.text
    reveal = impact(w, f"stance:{current['id']}")
    assert reveal["change"] == "读者获知的时点已调整"
    listed = {
        item["chapter_id"] for item in reveal["stale"] + reveal["possible"] if item["chapter_id"]
    }
    # Earlier, reasonable misbeliefs (chapters 1 and 2) are not flagged.
    assert s.c1 not in listed and s.c2 not in listed
    assert f"run:{s.run['run_id']}" in {
        item["item_key"] for item in reveal["stale"] + reveal["possible"]
    }


@pytest.mark.integration
def test_migration_adds_closure_tables_triggers_and_ledger_operation_and_downgrades(tmp_path):
    path = tmp_path / "closure.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0034_add_book_plan").returncode == 0
    upgraded = _run_alembic(path, "upgrade", "0035_add_closure_review")
    assert upgraded.returncode == 0, upgraded.stderr
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'story_closure'" in ledger and "'book_blueprint'" in ledger
    assert len(objects("SELECT name FROM sqlite_master WHERE name='story_closures'")) == 1
    triggers = objects(
        "SELECT name FROM sqlite_master WHERE type='trigger' "
        "AND tbl_name IN ('story_summary_revisions','story_impact_reviews')"
    )
    assert len(triggers) == 4
    down = _run_alembic(path, "downgrade", "0034_add_book_plan")
    assert down.returncode == 0, down.stderr
    assert (
        objects(
            "SELECT name FROM sqlite_master WHERE name IN "
            "('story_closures','story_summary_revisions','story_impact_reviews')"
        )
        == []
    )
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'story_closure'" not in ledger and "'book_blueprint'" in ledger
