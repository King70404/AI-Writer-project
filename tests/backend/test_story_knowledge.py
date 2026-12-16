"""P1-01 story time and information sources over a real migrated SQLite database and HTTP.

The scenario follows the acceptance experiment "同一个人，在不同时间可以有不同答案": the elder
brother lies that their father died, the younger brother believes it, a third person doubts
it and the reader sees through it; later the younger brother reads a letter, first only
holds it, and believes it at the end of the scene; a later chapter narrates an earlier
moment as a flashback.
"""

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_story_control import (
    add_chapter,
    api,
    character,
    error,
    project_path,
    revision,
    set_content,
    timeline,
    volume_of,
)

from aiwebnovel.story_control.story_time import StoryOrder

__all__ = ["workflow"]


def event(w, expect=201, **changes):
    body = {"expected_version": 0, "title": "事件", **changes}
    return api(w, "post", project_path(w) + "/story-events", body, expect)


def proposition(w, expect=201, **changes):
    body = {"text": "父亲病故", **changes}
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-knowledge/propositions", headers=w.headers, json=body
    )
    assert response.status_code == expect, response.text
    if expect == 201:
        assert response.headers["etag"] == '"1"'
    return response.json()


def stance(w, expect=201, **changes):
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-knowledge/stances", headers=w.headers, json=changes
    )
    assert response.status_code == expect, response.text
    return response.json()


def put(w, kind, entity_id, body, etag, expect=200):
    headers = dict(w.headers)
    if etag is not None:
        headers["If-Match"] = etag
    response = w.client.put(
        f"/api/v1{project_path(w)}/story-knowledge/{kind}/{entity_id}", headers=headers, json=body
    )
    assert response.status_code == expect, response.text
    return response


def at(w, expect=200, **params):
    response = w.client.get(f"/api/v1{project_path(w)}/story-knowledge/at", params=params)
    assert response.status_code == expect, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def held(snapshot):
    """(proposition text, attitude) -> timing for every returned entry."""
    return {
        (item["proposition"]["text"], item["stance"]["attitude"]): item["timing"]
        for item in snapshot["entries"]
    }


def document(item):
    return {
        key: value
        for key, value in item.items()
        if key
        not in {"id", "revision_id", "project_id", "version", "created_at", "updated_at", "kind"}
    }


@pytest.fixture
def story(workflow):
    """Four chapters: 10, 90, 100 and 105 (a flashback to chapter 90's moment)."""
    w = workflow
    volume = volume_of(w)
    c10 = w.chapter
    set_content(w, c10, "哥哥说父亲病故了。可灯下那封回信的字迹分明是父亲的。")
    c90 = add_chapter(w, volume, "第九十章", 2, "弟弟出于感激，替哥哥瞒下了真相。")
    c100 = add_chapter(w, volume, "第一百章", 3, "弟弟读到那封信，起初不信。到夜深他终于信了。")
    c105 = add_chapter(w, volume, "第一百零五章", 4, "那年，弟弟还以为父亲早已不在。")
    brother = character(w, name="哥哥")
    younger = character(w, name="弟弟")
    third = character(w, name="丙")
    lie = event(w, title="哥哥说父亲病故", chapter_id=c10, character_ids=[brother, younger])
    helps = event(w, title="弟弟帮忙隐瞒", chapter_id=c90, after_event_ids=[lie["id"]])
    reads = event(
        w,
        title="弟弟读到信",
        chapter_id=c100,
        scene_key="读信",
        scene_step=1,
        viewpoint_character_id=younger,
        after_event_ids=[helps["id"]],
    )
    believes = event(
        w,
        title="弟弟终于相信",
        chapter_id=c100,
        scene_key="读信",
        scene_step=2,
        viewpoint_character_id=younger,
    )
    # Chapter 105 narrates chapter 90's moment: later in the book, earlier in story time.
    flashback = event(
        w,
        title="倒叙-那年隐瞒",
        chapter_id=c105,
        simultaneous_event_ids=[helps["id"]],
        viewpoint_character_id=younger,
    )
    died = proposition(w, text="父亲病故", truth="false", note="哥哥编造")
    alive = proposition(w, text="父亲尚在人世", truth="true", contradicts_ids=[died["id"]])
    return SimpleNamespace(
        w=w,
        chapters=(c10, c90, c100, c105),
        brother=brother,
        younger=younger,
        third=third,
        lie=lie["id"],
        helps=helps["id"],
        reads=reads["id"],
        believes=believes["id"],
        flashback=flashback["id"],
        died=died,
        alive=alive,
    )


def test_one_lie_is_told_believed_doubted_and_seen_through(story):
    s, w = story, story.w
    stance(
        w,
        proposition_id=s.died["id"],
        holder="character",
        character_id=s.brother,
        attitude="asserts",
        start_event_id=s.lie,
    )
    stance(
        w,
        proposition_id=s.died["id"],
        holder="character",
        character_id=s.younger,
        attitude="believes",
        channel="told",
        source_character_id=s.brother,
        start_event_id=s.lie,
        end_event_id=s.believes,
    )
    stance(
        w,
        proposition_id=s.died["id"],
        holder="character",
        character_id=s.third,
        attitude="doubts",
        channel="heard",
        start_event_id=s.lie,
    )
    c10 = s.chapters[0]
    stance(
        w,
        proposition_id=s.died["id"],
        holder="reader",
        attitude="knows_false",
        channel="narrated",
        start_chapter_id=c10,
        evidence=[
            {
                "chapter_id": c10,
                "chapter_revision_id": revision(w, c10),
                "quote": "那封回信的字迹分明是父亲的",
            }
        ],
    )
    alignment = {}
    for holder, character_id in (
        ("brother", s.brother),
        ("younger", s.younger),
        ("third", s.third),
    ):
        snapshot = at(w, holder="character", character_id=character_id, at_event_id=s.helps)
        [entry] = snapshot["entries"]
        assert entry["timing"] == "in_effect" and entry["unknown_reason"] is None
        alignment[holder] = (entry["stance"]["attitude"], entry["alignment"])
    reader = at(w, holder="reader", at_chapter_id=c10)
    [entry] = reader["entries"]
    alignment["reader"] = (entry["stance"]["attitude"], entry["alignment"])
    assert alignment == {
        "brother": ("asserts", "contradicts_truth"),  # the lie as told
        "younger": ("believes", "contradicts_truth"),  # the false belief
        "third": ("doubts", "not_applicable"),
        "reader": ("knows_false", "matches_truth"),  # seen through
    }
    younger = at(w, holder="character", character_id=s.younger, at_event_id=s.helps)
    assert younger["entries"][0]["stance"]["source_character_id"] == s.brother
    assert younger["entries"][0]["stance"]["channel"] == "told"
    # No model request was made by any write or query.
    assert w.calls == []


def test_reading_evidence_and_believing_it_are_separate_and_flashbacks_do_not_see_ahead(story):
    s, w = story, story.w
    stance(
        w,
        proposition_id=s.died["id"],
        holder="character",
        character_id=s.younger,
        attitude="believes",
        channel="told",
        source_character_id=s.brother,
        start_event_id=s.lie,
        end_event_id=s.believes,
    )
    c100 = s.chapters[2]
    letter = {
        "chapter_id": c100,
        "chapter_revision_id": revision(w, c100),
        "quote": "弟弟读到那封信",
    }
    for attitude, start, end in (
        ("aware", s.reads, None),
        ("doubts", s.reads, s.believes),
        ("believes", s.believes, None),
    ):
        stance(
            w,
            proposition_id=s.alive["id"],
            holder="character",
            character_id=s.younger,
            attitude=attitude,
            channel="read",
            start_event_id=start,
            end_event_id=end,
            evidence=[letter],
        )

    def ask(event_id):
        return at(w, holder="character", character_id=s.younger, at_event_id=event_id)

    before = ask(s.helps)
    assert held(before) == {("父亲病故", "believes"): "in_effect"}
    assert before["excluded"]["not_yet"] == 3
    # Chapter 105 is narrated after chapter 100, but its moment is chapter 90's: the letter
    # read in chapter 100 must not leak into it.
    flashback = ask(s.flashback)
    assert held(flashback) == held(before)
    assert flashback["excluded"] == before["excluded"]
    # Read, still doubting: holding the letter is not believing it.
    reading = ask(s.reads)
    assert held(reading) == {
        ("父亲病故", "believes"): "in_effect",
        ("父亲尚在人世", "aware"): "in_effect",
        ("父亲尚在人世", "doubts"): "in_effect",
    }
    contradictions = {
        item["proposition"]["text"]: item["contradicted_by"] for item in reading["entries"]
    }
    assert contradictions["父亲病故"] == [s.alive["id"]]
    assert contradictions["父亲尚在人世"] == [s.died["id"]]
    # End of the scene: believes the letter, the old belief and the doubt have ended.
    after = ask(s.believes)
    assert held(after) == {
        ("父亲尚在人世", "aware"): "in_effect",
        ("父亲尚在人世", "believes"): "in_effect",
    }
    assert after["excluded"]["ended"] == 2
    assert {item["alignment"] for item in after["entries"]} == {
        "not_applicable",
        "matches_truth",
    }


def test_contradicting_testimonies_coexist_and_unknown_order_stays_unknown(story):
    s, w = story, story.w
    c90 = s.chapters[1]
    red = proposition(w, text="凶手穿红衣")
    blue = proposition(w, text="凶手穿蓝衣", contradicts_ids=[red["id"]])
    side = event(w, title="丙在集市听闻", chapter_id=c90)  # unrelated in story time
    for text_id, source in ((red["id"], s.brother), (blue["id"], s.younger)):
        stance(
            w,
            proposition_id=text_id,
            holder="character",
            character_id=s.third,
            attitude="aware",
            channel="told",
            source_character_id=source,
            start_event_id=s.lie,
        )
    stance(
        w,
        proposition_id=s.alive["id"],
        holder="character",
        character_id=s.third,
        attitude="believes",
        channel="heard",
        start_event_id=side["id"],
    )
    stance(
        w,
        proposition_id=s.died["id"],
        holder="character",
        character_id=s.third,
        attitude="doubts",
    )
    snapshot = at(w, holder="character", character_id=s.third, at_event_id=s.helps)
    by_text = {item["proposition"]["text"]: item for item in snapshot["entries"]}
    assert by_text["凶手穿红衣"]["contradicted_by"] == [blue["id"]]
    assert by_text["凶手穿蓝衣"]["contradicted_by"] == [red["id"]]
    assert by_text["凶手穿红衣"]["alignment"] == "not_applicable"
    unknown = by_text["父亲尚在人世"]
    assert unknown["timing"] == "unknown" and "先后未知" in unknown["unknown_reason"]
    no_start = by_text["父亲病故"]
    assert no_start["timing"] == "unknown" and "未记录" in no_start["unknown_reason"]
    board = api(w, "get", project_path(w) + "/story-knowledge")
    problems = {
        item["stance"]["id"]: item["problems"]
        for item in board["stances"]
        if item["stance"]["start_event_id"] is None
    }
    assert any("获知时点未知" in text for text in next(iter(problems.values())))


def test_withdrawal_keeps_history_and_stops_taking_effect(story):
    s, w = story, story.w
    doubt = stance(
        w,
        proposition_id=s.died["id"],
        holder="character",
        character_id=s.third,
        attitude="doubts",
        start_event_id=s.lie,
    )
    path = "stances"
    # Missing, malformed and stale If-Match are refused before anything is written.
    assert put(w, path, doubt["id"], document(doubt), None, 428).json()["error"]["code"] == (
        "PRECONDITION_REQUIRED"
    )
    assert put(w, path, doubt["id"], document(doubt), "1", 400).json()["error"]["code"] == (
        "INVALID_IF_MATCH"
    )
    assert put(w, path, doubt["id"], document(doubt), '"7"', 412).json()["error"]["code"] == (
        "STORY_KNOWLEDGE_VERSION_CONFLICT"
    )
    withdrawn = put(
        w,
        path,
        doubt["id"],
        {**document(doubt), "status": "withdrawn", "withdraw_reason": "丙其实从未听说"},
        '"1"',
    )
    assert withdrawn.headers["etag"] == '"2"'
    snapshot = at(w, holder="character", character_id=s.third, at_event_id=s.helps)
    assert snapshot["entries"] == [] and snapshot["excluded"]["withdrawn"] == 1
    history = api(w, "get", project_path(w) + f"/story-knowledge/stances/{doubt['id']}/revisions")
    assert [item["version"] for item in history["revisions"]] == [1, 2]
    assert history["revisions"][0]["item"]["status"] == "active"
    assert history["revisions"][1]["item"]["withdraw_reason"] == "丙其实从未听说"
    # Withdrawing the proposition removes every stance on it from later answers.
    believer = stance(
        w,
        proposition_id=s.alive["id"],
        holder="character",
        character_id=s.third,
        attitude="believes",
        start_event_id=s.lie,
    )
    put(
        w,
        "propositions",
        s.alive["id"],
        {**document(s.alive), "status": "withdrawn", "withdraw_reason": "改设定"},
        '"1"',
    )
    snapshot = at(w, holder="character", character_id=s.third, at_event_id=s.helps)
    assert snapshot["entries"] == [] and snapshot["excluded"]["withdrawn"] == 2
    board = api(w, "get", project_path(w) + "/story-knowledge")
    view = next(item for item in board["stances"] if item["stance"]["id"] == believer["id"])
    assert any("命题已撤销" in text for text in view["problems"])
    # A new active stance on a withdrawn proposition is refused.
    assert (
        stance(
            w,
            expect=422,
            proposition_id=s.alive["id"],
            holder="reader",
            attitude="aware",
            start_chapter_id=s.chapters[0],
        )["error"]["code"]
        == "STORY_KNOWLEDGE_INVALID"
    )
    # Revisions cannot be rewritten or deleted in the database either.
    with closing(sqlite3.connect(w.db)) as connection:
        for statement in (
            "UPDATE story_knowledge_revisions SET version = 9",
            "DELETE FROM story_knowledge_revisions",
        ):
            with pytest.raises(sqlite3.DatabaseError, match="immutable"):
                connection.execute(statement)


def test_withdrawal_needs_reason_and_validation_refuses_impossible_records(story):
    s, w = story, story.w
    doubt = stance(
        w,
        proposition_id=s.died["id"],
        holder="character",
        character_id=s.third,
        attitude="doubts",
        start_event_id=s.lie,
    )
    put(w, "stances", doubt["id"], {**document(doubt), "status": "withdrawn"}, '"1"', 422)
    base = {"proposition_id": s.died["id"], "holder": "character", "character_id": s.third}
    for changes in (
        {"attitude": "plans"},  # only the author plans
        {"attitude": "believes", "start_chapter_id": s.chapters[0]},  # narrative anchor
        {"attitude": "believes", "start_event_id": s.believes, "end_event_id": s.lie},
        {"attitude": "believes", "start_event_id": "missing-event"},
        {"attitude": "believes", "source_character_id": s.third},
    ):
        stance(w, expect=422, **base, **changes)
    c10 = s.chapters[0]
    stance(w, expect=422, proposition_id=s.died["id"], holder="reader", attitude="asserts")
    stance(
        w,
        proposition_id=s.died["id"],
        holder="author",
        attitude="plans",
        channel="planned",
        start_chapter_id=s.chapters[3],
        note="第一百零五章前不让读者确认",
    )
    plans = at(w, holder="author")
    assert [item["stance"]["attitude"] for item in plans["entries"]] == ["plans"]
    # Evidence must quote the chapter's current saved revision verbatim.
    evidence = {"chapter_id": c10, "chapter_revision_id": revision(w, c10), "quote": "不存在的话"}
    assert stance(w, expect=422, **base, attitude="aware", evidence=[evidence])["error"][
        "code"
    ] == ("STORY_CONTROL_INVALID")
    old = revision(w, c10)
    set_content(w, c10, "哥哥说父亲病故了。灯下有一封信。")
    stale = {"chapter_id": c10, "chapter_revision_id": old, "quote": "哥哥说父亲病故了"}
    assert stance(w, expect=409, **base, attitude="aware", evidence=[stale])["error"]["code"] == (
        "STORY_CONTROL_CONFLICT"
    )
    # Ill-formed queries are refused rather than guessed.
    at(w, 422, holder="character", character_id=s.third, at_chapter_id=c10)
    at(w, 422, holder="reader")
    at(w, 422, holder="nobody")
    # Unsafe writes still need the CSRF token.
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-knowledge/propositions", json={"text": "无凭据"}
    )
    assert response.status_code == 403


def test_evidence_turns_stale_after_the_chapter_changes(story):
    s, w = story, story.w
    c10 = s.chapters[0]
    stance(
        w,
        proposition_id=s.died["id"],
        holder="reader",
        attitude="knows_false",
        start_chapter_id=c10,
        evidence=[
            {
                "chapter_id": c10,
                "chapter_revision_id": revision(w, c10),
                "quote": "字迹分明是父亲的",
            }
        ],
    )
    assert at(w, holder="reader", at_chapter_id=c10)["entries"][0]["evidence_stale"] is False
    set_content(w, c10, "哥哥说父亲病故了。")
    assert at(w, holder="reader", at_chapter_id=c10)["entries"][0]["evidence_stale"] is True
    board = api(w, "get", project_path(w) + "/story-knowledge")
    assert board["stances"][0]["evidence_stale"] is True
    assert any("待复核" in text for text in board["stances"][0]["problems"])
    # Reader knowledge follows reading order: asked at a narrated event in the same chapter,
    # the in-chapter order is unknown; at the next chapter it is in effect.
    same = at(w, holder="reader", at_event_id=s.lie)
    assert same["entries"][0]["timing"] == "unknown"
    assert at(w, holder="reader", at_event_id=s.helps)["entries"][0]["timing"] == "in_effect"


def test_branches_only_see_the_main_line_and_themselves(story):
    s, w = story, story.w
    alternative = event(
        w,
        title="另一条线-弟弟提前得知",
        chapter_id=s.chapters[1],
        after_event_ids=[s.lie],
        branch_id="if-early",
    )
    stance(
        w,
        proposition_id=s.alive["id"],
        holder="character",
        character_id=s.younger,
        attitude="believes",
        start_event_id=alternative["id"],
        branch_id="if-early",
    )
    main = at(w, holder="character", character_id=s.younger, at_event_id=s.believes)
    assert main["entries"] == [] and main["excluded"]["other_branch"] == 1
    branch = at(w, holder="character", character_id=s.younger, at_event_id=alternative["id"])
    assert branch["branch_id"] == "if-early"
    assert held(branch) == {("父亲尚在人世", "believes"): "in_effect"}
    # A main-line stance cannot start at a branch-only event.
    stance(
        w,
        expect=422,
        proposition_id=s.alive["id"],
        holder="character",
        character_id=s.younger,
        attitude="aware",
        start_event_id=alternative["id"],
    )
    # Events on two different branches never share a relation.
    event(
        w,
        expect=422,
        title="另一分支",
        after_event_ids=[alternative["id"]],
        branch_id="if-late",
    )


def test_timeline_marks_simultaneous_scene_steps_and_legacy_events_as_unknown(story):
    s, w = story, story.w
    # An event saved before P1-01 has none of the new fields.
    legacy_id = "legacy-event"
    with closing(sqlite3.connect(w.db)) as connection:
        payload = {
            "kind": "event",
            "id": legacy_id,
            "revision_id": "legacy-revision",
            "project_id": w.project,
            "version": 1,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
            "title": "旧版事件",
            "description": "",
            "story_time": "",
            "chapter_id": None,
            "character_ids": [],
            "after_event_ids": [],
            "before_event_ids": [],
            "archived": False,
        }
        connection.execute(
            "INSERT INTO story_control_revisions "
            "(id, entity_id, kind, version, project_id, payload, created_at) "
            "VALUES (?, ?, 'event', 1, ?, ?, '2026-01-01 00:00:00')",
            ("legacy-revision", legacy_id, w.project, json.dumps(payload)),
        )
        connection.commit()
    views = {item["event"]["id"]: item for item in timeline(w)["events"]}
    legacy = views[legacy_id]
    assert legacy["event"]["viewpoint_character_id"] is None
    assert legacy["event"]["scene_step"] is None and legacy["event"]["branch_id"] is None
    assert legacy["event"]["simultaneous_event_ids"] == []
    assert legacy["order_known"] is False
    assert views[s.flashback]["simultaneous_with"] == [s.helps]
    assert views[s.helps]["simultaneous_with"] == [s.flashback]
    assert views[s.reads]["story_order"] < views[s.believes]["story_order"]
    assert views[s.believes]["order_known"] is True
    # A legacy event can be asked about: nothing anchored, so nothing is claimed.
    snapshot = at(w, holder="character", character_id=s.younger, at_event_id=legacy_id)
    assert snapshot["entries"] == []
    # Simultaneous plus "after" would put an event before itself.
    assert (
        event(
            w, expect=422, title="矛盾", simultaneous_event_ids=[s.lie], after_event_ids=[s.reads]
        )["error"]["code"]
        == "STORY_CONTROL_CYCLE"
    )
    assert error(
        w,
        "post",
        project_path(w) + "/story-events",
        {"expected_version": 0, "title": "无章场景", "scene_key": "甲板"},
    ) in ("VALIDATION_ERROR", "REQUEST_VALIDATION_ERROR")


def _ordered(**fields):
    base = {
        "after_event_ids": [],
        "before_event_ids": [],
        "simultaneous_event_ids": [],
        "chapter_id": None,
        "scene_key": None,
        "scene_step": None,
    }
    return SimpleNamespace(**{**base, **fields})


def test_story_order_is_a_partial_order_with_unknown():
    a = _ordered(id="a")
    b = _ordered(id="b", after_event_ids=["a"])
    c = _ordered(id="c", simultaneous_event_ids=["b"])
    d = _ordered(id="d", chapter_id="ch", scene_key="s", scene_step=1, after_event_ids=["c"])
    e = _ordered(id="e", chapter_id="ch", scene_key="s", scene_step=3)
    f = _ordered(id="f", chapter_id="ch", scene_key="s", scene_step=3)
    g = _ordered(id="g")
    order = StoryOrder([a, b, c, d, e, f, g])
    assert order.compare("a", "c") == "before"
    assert order.compare("c", "b") == "same"
    assert order.compare("e", "f") == "same"
    assert order.compare("e", "a") == "after"  # a < b = c < d < e
    assert order.compare("g", "a") == "unknown"
    assert order.compare("missing", "a") == "unknown"
    assert not order.has_cycle()
    assert StoryOrder([a, _ordered(id="b", after_event_ids=["a"], simultaneous_event_ids=["a"])])
    assert StoryOrder(
        [
            a,
            _ordered(id="x", after_event_ids=["a"]),
            _ordered(id="y", simultaneous_event_ids=["a", "x"]),
        ]
    ).has_cycle()
