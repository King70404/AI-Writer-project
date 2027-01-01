"""P1-02 character traits and "where a character stands at a story event" over real HTTP/SQLite.

Scenario: 甲 and 乙 meet at the ferry (chapter 1); 甲 is shot in the left arm and lends his
bronze sword to 乙 (chapter 2); the wound heals, 乙 returns the sword and 甲 turns against
the court (chapter 3); chapter 4 narrates the day they met as a flashback. Trust between
them is one-way and need not match; every item has an interval in story time and can be
traced to its verbatim evidence; anything not recorded comes back as unknown.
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
    state,
    timeline,
    volume_of,
)

__all__ = ["workflow"]


def event(w, expect=201, **changes):
    body = {"expected_version": 0, "title": "事件", **changes}
    return api(w, "post", project_path(w) + "/story-events", body, expect)


def situation(w, expect=200, **params):
    response = w.client.get(f"/api/v1{project_path(w)}/character-situation", params=params)
    assert response.status_code == expect, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def traits_path(w, character_id):
    return f"/api/v1{project_path(w)}/character-traits/{character_id}"


def evidence(w, chapter, quote):
    return {"chapter_id": chapter, "chapter_revision_id": revision(w, chapter), "quote": quote}


def by_label(snapshot, key="entries"):
    return {
        (item["state"]["attribute"], item["state"]["label"], item["state"]["value"]): item
        for item in snapshot[key]
    }


@pytest.fixture
def story(workflow):
    w = workflow
    volume = volume_of(w)
    c1 = w.chapter
    set_content(w, c1, "甲与乙在渡口结识。甲把青铜剑挂在腰间。")
    c2 = add_chapter(w, volume, "第二章", 2, "甲左臂中了一箭。甲把青铜剑借给乙。")
    c3 = add_chapter(w, volume, "第三章", 3, "甲的伤好了。乙把剑还给了甲。甲决意不再效忠朝廷。")
    c4 = add_chapter(w, volume, "第四章", 4, "那天渡口风大，甲还没受过伤。")
    a = character(w, name="甲")
    b = character(w, name="乙")
    meet = event(w, title="渡口结识", chapter_id=c1, character_ids=[a, b])
    hurt = event(w, title="甲中箭", chapter_id=c2, after_event_ids=[meet["id"]])
    lend = event(w, title="借剑", chapter_id=c2, after_event_ids=[hurt["id"]])
    heal = event(w, title="伤愈", chapter_id=c3, after_event_ids=[lend["id"]])
    give_back = event(w, title="还剑", chapter_id=c3, after_event_ids=[heal["id"]])
    turn = event(w, title="改换立场", chapter_id=c3, after_event_ids=[give_back["id"]])
    # Narrated last, but its story moment is the meeting.
    flashback = event(w, title="倒叙-结识那天", chapter_id=c4, simultaneous_event_ids=[meet["id"]])
    side = event(w, title="无关联的集市", chapter_id=c2)
    return SimpleNamespace(
        w=w,
        chapters=(c1, c2, c3, c4),
        a=a,
        b=b,
        meet=meet["id"],
        hurt=hurt["id"],
        lend=lend["id"],
        heal=heal["id"],
        give_back=give_back["id"],
        turn=turn["id"],
        flashback=flashback["id"],
        side=side["id"],
    )


def test_trust_is_one_way_and_need_not_be_symmetric(story):
    s, w = story, story.w
    state(
        w,
        character_id=s.a,
        attribute="relation",
        label="信任",
        value="托付性命",
        target_character_id=s.b,
        measure=80,
        start_event_id=s.meet,
    )
    state(
        w,
        character_id=s.b,
        attribute="relation",
        label="信任",
        value="提防",
        target_character_id=s.a,
        measure=-20,
        start_event_id=s.meet,
    )
    mine = situation(w, character_id=s.a, at_event_id=s.lend)
    [relation] = mine["entries"]
    assert relation["state"]["measure"] == 80 and relation["target_name"] == "乙"
    assert relation["timing"] == "in_effect"
    # 乙's view of 甲 is a separate, different record, shown beside 甲's own.
    [other] = mine["about"]
    assert other["state"]["character_id"] == s.b and other["state"]["measure"] == -20
    theirs = situation(w, character_id=s.b, at_event_id=s.lend)
    assert [item["state"]["measure"] for item in theirs["entries"]] == [-20]
    assert [item["state"]["measure"] for item in theirs["about"]] == [80]
    # A relation names the other side; a measure belongs to relations and resources only.
    base = {"character_id": s.a, "label": "x", "value": "x", "start_event_id": s.meet}
    for changes in (
        {"attribute": "relation"},
        {"attribute": "relation", "target_character_id": s.a},
        {"attribute": "injury", "measure": 3},
        {"attribute": "injury", "holding": "owns"},
        {"attribute": "possession", "holding": "lent_out"},
    ):
        assert error(
            w,
            "post",
            project_path(w) + "/state-intervals",
            {"expected_version": 0, **base, **changes},
        ) in ("VALIDATION_ERROR", "REQUEST_VALIDATION_ERROR")
    assert w.calls == []


def test_injury_and_healing_have_intervals_and_a_flashback_sees_no_future(story):
    s, w = story, story.w
    c2, c3 = s.chapters[1], s.chapters[2]
    state(
        w,
        character_id=s.a,
        attribute="injury",
        label="左臂",
        value="中箭",
        start_event_id=s.hurt,
        end_event_id=s.heal,
        evidence=[evidence(w, c2, "甲左臂中了一箭")],
    )
    state(
        w,
        character_id=s.a,
        attribute="injury",
        label="左臂",
        value="痊愈",
        start_event_id=s.heal,
        evidence=[evidence(w, c3, "甲的伤好了")],
    )

    def injury(event_id):
        return {
            item["state"]["value"]: item["timing"]
            for item in situation(w, character_id=s.a, at_event_id=event_id)["entries"]
        }

    before = situation(w, character_id=s.a, at_event_id=s.meet)
    assert before["entries"] == [] and before["excluded"]["not_yet"] == 2
    assert injury(s.lend) == {"中箭": "in_effect"}
    # At the healing event the wound has ended and the healed state has begun.
    healed = situation(w, character_id=s.a, at_event_id=s.heal)
    assert {item["state"]["value"] for item in healed["entries"]} == {"痊愈"}
    assert healed["excluded"]["ended"] == 1
    # Chapter 4 is narrated after the healing, but its story moment is the meeting.
    flashback = situation(w, character_id=s.a, at_event_id=s.flashback)
    assert flashback["entries"] == [] and flashback["excluded"] == before["excluded"]
    assert "injury" in flashback["missing_kinds"]
    # Unordered against the asked event: unknown with a reason, never assumed.
    unordered = situation(w, character_id=s.a, at_event_id=s.side)
    assert {item["timing"] for item in unordered["entries"]} == {"unknown"}
    assert all("先后未知" in item["unknown_reason"] for item in unordered["entries"])
    # The timeline shows the same records (one authority), without overlap warnings.
    assert timeline(w)["warnings"] == []
    assert len(timeline(w, character_id=s.a)["states"]) == 2


def test_lending_and_returning_an_item_changes_who_holds_it(story):
    s, w = story, story.w
    state(
        w,
        character_id=s.a,
        attribute="possession",
        label="青铜剑",
        value="祖传佩剑",
        holding="owns",
        start_event_id=s.meet,
        evidence=[evidence(w, s.chapters[0], "甲把青铜剑挂在腰间")],
    )
    state(
        w,
        character_id=s.a,
        attribute="possession",
        label="青铜剑",
        value="借给乙防身",
        holding="lent_out",
        target_character_id=s.b,
        start_event_id=s.lend,
        end_event_id=s.give_back,
        evidence=[evidence(w, s.chapters[1], "甲把青铜剑借给乙")],
    )

    def holdings(character_id, event_id, key="entries"):
        return sorted(
            item["state"]["holding"]
            for item in situation(w, character_id=character_id, at_event_id=event_id)[key]
        )

    assert holdings(s.a, s.hurt) == ["owns"]
    lent = situation(w, character_id=s.a, at_event_id=s.heal)
    assert sorted(item["state"]["holding"] for item in lent["entries"]) == ["lent_out", "owns"]
    # Owning and lending the same item are different facets, not conflicting values.
    assert all("多个不同的值" not in " ".join(item["problems"]) for item in lent["entries"])
    # The borrower sees the loan pointed at him.
    assert holdings(s.b, s.heal, "about") == ["lent_out"]
    assert situation(w, character_id=s.b, at_event_id=s.heal)["about"][0]["target_name"] == "乙"
    # After the return the loan has ended for both.
    assert holdings(s.a, s.turn) == ["owns"]
    assert holdings(s.b, s.turn, "about") == []


def test_a_changed_stance_and_the_latest_choice(story):
    s, w = story, story.w
    state(
        w,
        character_id=s.a,
        attribute="stance",
        label="对朝廷",
        value="效忠",
        start_event_id=s.meet,
        end_event_id=s.turn,
    )
    state(
        w,
        character_id=s.a,
        attribute="stance",
        label="对朝廷",
        value="反叛",
        start_event_id=s.turn,
        evidence=[evidence(w, s.chapters[2], "甲决意不再效忠朝廷")],
    )
    for value, start in (("借剑给乙", s.lend), ("留在渡口养伤", s.heal)):
        state(
            w, character_id=s.a, attribute="choice", label="选择", value=value, start_event_id=start
        )
    early = by_label(situation(w, character_id=s.a, at_event_id=s.give_back))
    assert ("stance", "对朝廷", "效忠") in early
    assert ("stance", "对朝廷", "反叛") not in early
    assert early[("choice", "选择", "留在渡口养伤")]["latest"] is True
    assert early[("choice", "选择", "借剑给乙")]["latest"] is False
    late = by_label(situation(w, character_id=s.a, at_event_id=s.turn))
    assert ("stance", "对朝廷", "反叛") in late and ("stance", "对朝廷", "效忠") not in late
    # Choices with no recorded order between them: none is claimed to be the latest.
    for title in ("夜访", "密会"):
        moment = event(w, title=title, after_event_ids=[s.meet], before_event_ids=[s.turn])
        state(
            w,
            character_id=s.a,
            attribute="choice",
            label="选择",
            value=title,
            start_event_id=moment["id"],
        )
    unordered = situation(w, character_id=s.a, at_event_id=s.turn)
    choices = [item for item in unordered["entries"] if item["state"]["attribute"] == "choice"]
    assert len(choices) == 4 and not any(item["latest"] for item in choices)
    assert sum("先后未知" in " ".join(item["problems"]) for item in choices) == 3


def test_evidence_is_checked_verbatim_traceable_and_flagged_after_edits(story):
    s, w = story, story.w
    c2 = s.chapters[1]
    path = project_path(w) + "/state-intervals"
    base = {
        "expected_version": 0,
        "character_id": s.a,
        "attribute": "injury",
        "label": "左臂",
        "value": "中箭",
        "start_event_id": s.hurt,
    }
    assert error(w, "post", path, {**base, "evidence": [evidence(w, c2, "右腿")]}) == (
        "STORY_CONTROL_INVALID"
    )
    wound = state(
        w,
        **{k: v for k, v in base.items() if k != "expected_version"},
        evidence=[evidence(w, c2, "甲左臂中了一箭")],
    )
    entry = situation(w, character_id=s.a, at_event_id=s.lend)["entries"][0]
    assert entry["evidence"][0]["evidence"]["quote"] == "甲左臂中了一箭"
    assert entry["evidence"][0]["chapter_title"] == "第二章"
    assert entry["evidence_stale"] is False and entry["problems"] == []
    old = revision(w, c2)
    set_content(w, c2, "甲左臂擦伤。甲把青铜剑借给乙。")
    entry = situation(w, character_id=s.a, at_event_id=s.lend)["entries"][0]
    assert entry["evidence_stale"] is True and entry["evidence"][0]["stale"] is True
    assert any("待复核" in text for text in entry["problems"])
    # The edit is flagged, not silently rewritten; quoting the old revision is refused.
    stale = {"chapter_id": c2, "chapter_revision_id": old, "quote": "甲左臂中了一箭"}
    assert error(w, "post", path, {**base, "evidence": [stale]}, 409) == "STORY_CONTROL_CONFLICT"
    # Keeping the old evidence on an unrelated edit is allowed; it stays flagged.
    kept = state(
        w,
        state_id=wound["id"],
        **{**base, "expected_version": 1, "value": "中箭，未愈"},
        evidence=wound["evidence"],
        expect=200,
    )
    assert kept["evidence"] == wound["evidence"]
    # An item with no evidence says so instead of inventing a source.
    state(
        w, character_id=s.a, attribute="location", label="所在", value="渡口", start_event_id=s.meet
    )
    location = by_label(situation(w, character_id=s.a, at_event_id=s.lend))[
        ("location", "所在", "渡口")
    ]
    assert "未附原文证据" in location["problems"]


def test_unfilled_traits_and_unrecorded_kinds_stay_unknown(story):
    s, w = story, story.w
    empty = situation(w, character_id=s.a, at_event_id=s.lend)
    assert empty["traits"] is None and empty["entries"] == [] and empty["about"] == []
    assert empty["unfilled_traits"] == [
        "desire",
        "bottom_line",
        "values_tradeoff",
        "fear",
        "habits",
        "voice",
    ]
    assert empty["missing_kinds"] == [
        "relation",
        "status",
        "promise",
        "injury",
        "ability_cost",
        "location",
        "possession",
        "resource",
        "choice",
        "stance",
    ]
    assert empty["growth_nodes"] == []
    # The author fills in only the key items.
    view = w.client.get(traits_path(w, s.a))
    assert view.status_code == 200 and "etag" not in view.headers
    assert view.json()["traits"] is None
    created = w.client.post(
        traits_path(w, s.a),
        headers=w.headers,
        json={
            "desire": "找到失散的父亲",
            "fear": "被至亲背叛",
            "growth_nodes": [
                {"event_id": s.turn, "description": "不再盲从"},
                {"description": "终于原谅哥哥"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    assert created.headers["etag"] == '"1"'
    state(
        w,
        character_id=s.a,
        attribute="resource",
        label="盘缠",
        value="碎银",
        measure=12,
        start_event_id=s.meet,
    )
    state(w, character_id=s.a, attribute="status", label="身份", value="渡口船夫")
    now = situation(w, character_id=s.a, at_event_id=s.lend)
    assert now["traits"]["desire"] == "找到失散的父亲"
    assert now["traits"]["bottom_line"] == ""  # not filled in, not guessed
    assert now["unfilled_traits"] == ["bottom_line", "values_tradeoff", "habits", "voice"]
    assert "resource" not in now["missing_kinds"] and "status" not in now["missing_kinds"]
    assert "promise" in now["missing_kinds"]
    status = by_label(now)[("status", "身份", "渡口船夫")]
    assert status["timing"] == "unknown" and "未记录" in status["unknown_reason"]
    assert {item["node"]["description"]: item["timing"] for item in now["growth_nodes"]} == {
        "不再盲从": "not_yet",
        "终于原谅哥哥": "unknown",
    }
    later = situation(w, character_id=s.a, at_event_id=s.turn)
    assert later["growth_nodes"][0]["timing"] == "reached"
    # Versioned with a strong ETag and If-Match, like every other versioned resource.
    body = {"desire": "找到失散的父亲", "bottom_line": "不伤无辜"}
    missing = w.client.put(traits_path(w, s.a), headers=w.headers, json=body)
    assert missing.status_code == 428
    stale = w.client.put(traits_path(w, s.a), headers={**w.headers, "If-Match": '"7"'}, json=body)
    assert stale.status_code == 412
    assert stale.json()["error"]["code"] == "CHARACTER_TRAITS_VERSION_CONFLICT"
    again = w.client.post(traits_path(w, s.a), headers=w.headers, json=body)
    assert again.status_code == 412
    updated = w.client.put(traits_path(w, s.a), headers={**w.headers, "If-Match": '"1"'}, json=body)
    assert updated.status_code == 200 and updated.headers["etag"] == '"2"'
    assert w.client.get(traits_path(w, s.a)).headers["etag"] == '"2"'
    history = w.client.get(traits_path(w, s.a) + "/revisions").json()
    assert [item["version"] for item in history["revisions"]] == [1, 2]
    assert history["revisions"][0]["item"]["fear"] == "被至亲背叛"
    assert history["revisions"][1]["item"]["fear"] == ""
    assert w.client.get(traits_path(w, s.b) + "/revisions").status_code == 404
    # Growth points must name a real event; another project's character is refused.
    bad = w.client.put(
        traits_path(w, s.a),
        headers={**w.headers, "If-Match": '"2"'},
        json={"growth_nodes": [{"event_id": "missing", "description": "x"}]},
    )
    assert bad.status_code == 422
    assert (
        w.client.post(
            traits_path(w, "chr_01ARZ3NDEKTSV4RRFFQ69G5FAV"), headers=w.headers, json={}
        ).status_code
        == 422
    )
    # Unsafe writes need the CSRF token; revisions cannot be rewritten in the database.
    assert w.client.post(traits_path(w, s.b), json={}).status_code == 403
    with closing(sqlite3.connect(w.db)) as connection:
        for statement in (
            "UPDATE character_trait_revisions SET version = 9",
            "DELETE FROM character_trait_revisions",
        ):
            with pytest.raises(sqlite3.DatabaseError, match="immutable"):
                connection.execute(statement)
    assert w.calls == []


def test_withdrawal_branches_legacy_states_and_knowledge_summary(story):
    s, w = story, story.w
    promise = state(
        w,
        character_id=s.a,
        attribute="promise",
        label="承诺",
        value="替乙保守秘密",
        target_character_id=s.b,
        start_event_id=s.meet,
    )
    document = {
        key: value
        for key, value in promise.items()
        if key
        not in {"id", "revision_id", "project_id", "version", "created_at", "updated_at", "kind"}
    }
    body = {**document, "archived": True, "expected_version": 1}
    path = project_path(w) + f"/state-intervals/{promise['id']}"
    assert error(w, "put", path, body) == "STORY_CONTROL_INVALID"  # needs a reason
    withdrawn = api(w, "put", path, {**body, "withdraw_reason": "改设定，从未许诺"})
    assert withdrawn["version"] == 2 and withdrawn["withdraw_reason"] == "改设定，从未许诺"
    gone = situation(w, character_id=s.a, at_event_id=s.lend)
    assert gone["entries"] == [] and gone["excluded"]["withdrawn"] == 1
    assert situation(w, character_id=s.b, at_event_id=s.lend)["about"] == []
    with closing(sqlite3.connect(w.db)) as connection:
        versions = connection.execute(
            "SELECT version FROM story_control_revisions WHERE entity_id = ? ORDER BY version",
            (promise["id"],),
        ).fetchall()
    assert versions == [(1,), (2,)]
    # A branch sees the main line and itself, never another branch.
    alternative = event(
        w,
        title="另一条线-甲没中箭",
        chapter_id=s.chapters[1],
        after_event_ids=[s.meet],
        branch_id="if-safe",
    )
    state(
        w,
        character_id=s.a,
        attribute="location",
        label="所在",
        value="京城",
        start_event_id=alternative["id"],
        branch_id="if-safe",
    )
    main = situation(w, character_id=s.a, at_event_id=s.lend)
    assert main["entries"] == [] and main["excluded"]["other_branch"] == 1
    branch = situation(w, character_id=s.a, at_event_id=alternative["id"])
    assert branch["branch_id"] == "if-safe"
    assert [item["state"]["value"] for item in branch["entries"]] == ["京城"]
    situation(w, 422, character_id=s.a, at_event_id=alternative["id"], branch_id="other")
    assert (
        error(
            w,
            "post",
            project_path(w) + "/state-intervals",
            {
                "expected_version": 0,
                "character_id": s.a,
                "attribute": "location",
                "label": "所在",
                "value": "x",
                "start_event_id": alternative["id"],
            },
        )
        == "STORY_CONTROL_INVALID"
    )
    # A state saved before P1-02 has none of the new fields and still reads back.
    payload = {
        "kind": "state",
        "id": "legacy-state",
        "revision_id": "legacy-state-revision",
        "project_id": w.project,
        "version": 1,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "character_id": s.a,
        "attribute": "identity",
        "label": "身份",
        "value": "船夫",
        "start_event_id": s.meet,
        "end_event_id": None,
        "fact_ids": [],
        "archived": False,
    }
    with closing(sqlite3.connect(w.db)) as connection:
        connection.execute(
            "INSERT INTO story_control_revisions "
            "(id, entity_id, kind, version, project_id, payload, created_at) "
            "VALUES (?, ?, 'state', 1, ?, ?, '2026-01-01 00:00:00')",
            ("legacy-state-revision", "legacy-state", w.project, json.dumps(payload)),
        )
        connection.commit()
    legacy = situation(w, character_id=s.a, at_event_id=s.lend)
    [entry] = legacy["entries"]
    assert entry["state"]["evidence"] == [] and entry["state"]["target_character_id"] is None
    assert entry["state"]["branch_id"] is None and "未附原文证据" in entry["problems"]
    assert "status" not in legacy["missing_kinds"]  # the original identity kind covers status
    # P1-01: the same answer carries what 甲 knows at that event.
    proposition = w.client.post(
        f"/api/v1{project_path(w)}/story-knowledge/propositions",
        headers=w.headers,
        json={"text": "乙是朝廷密探", "truth": "true"},
    ).json()
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-knowledge/stances",
        headers=w.headers,
        json={
            "proposition_id": proposition["id"],
            "holder": "character",
            "character_id": s.a,
            "attitude": "believes",
            "start_event_id": s.heal,
        },
    )
    assert response.status_code == 201, response.text
    assert situation(w, character_id=s.a, at_event_id=s.lend)["knowledge"]["entries"] == []
    known = situation(w, character_id=s.a, at_event_id=s.turn)["knowledge"]
    assert [item["proposition"]["text"] for item in known["entries"]] == ["乙是朝廷密探"]
    # Ill-formed questions are refused rather than guessed.
    situation(w, 422, character_id=s.a)
    situation(w, 422, character_id=s.a, at_event_id="missing")
    situation(w, 422, character_id="chr_01ARZ3NDEKTSV4RRFFQ69G5FAV", at_event_id=s.lend)
    situation(w, 422, character_id=s.a, at_event_id=s.lend, extra="1")
    assert w.calls == []


def test_state_interval_update_accepts_if_match_and_keeps_expected_version(story):
    s, w = story, story.w
    body = {
        "character_id": s.a,
        "attribute": "injury",
        "label": "左臂",
        "value": "中箭",
        "start_event_id": s.hurt,
    }
    url = f"/api/v1{project_path(w)}/state-intervals"
    created = w.client.post(url, headers=w.headers, json={"expected_version": 0, **body})
    assert created.status_code == 201 and created.headers["etag"] == '"1"'
    item = url + "/" + created.json()["id"]

    def put(headers=None, **changes):
        return w.client.put(
            item, headers={**w.headers, **(headers or {})}, json={**body, **changes}
        )

    # If-Match alone is enough; the response carries the new strong ETag.
    by_header = put({"If-Match": '"1"'}, value="箭伤化脓")
    assert by_header.status_code == 200 and by_header.headers["etag"] == '"2"'
    assert by_header.json()["version"] == 2
    history = w.client.get(url + "/history/" + s.a)
    assert history.status_code == 200, history.text
    assert [row["value"] for row in history.json() if row["id"] == created.json()["id"]] == [
        "箭伤化脓",
        "中箭",
    ]
    # A stale If-Match is a failed precondition, not a silent overwrite.
    stale = put({"If-Match": '"1"'}, value="不该写入")
    assert stale.status_code == 412
    assert stale.json()["error"]["code"] == "STATE_INTERVAL_VERSION_CONFLICT"
    # The legacy body field still works, with its original 409 on a stale version.
    legacy = put(expected_version=2, value="伤口结痂")
    assert legacy.status_code == 200 and legacy.headers["etag"] == '"3"'
    assert put(expected_version=2).json()["error"]["code"] == "STORY_CONTROL_CONFLICT"
    # Both together must agree; neither is a missing precondition; a malformed ETag is refused.
    assert put({"If-Match": '"3"'}, expected_version=3, value="痊愈前夕").status_code == 200
    disagree = put({"If-Match": '"4"'}, expected_version=3)
    assert disagree.status_code == 400 and disagree.json()["error"]["code"] == "INVALID_IF_MATCH"
    assert put().status_code == 428
    assert put({"If-Match": 'W/"4"'}).status_code == 400
    assert put({"If-Match": "4"}).status_code == 400
    assert w.client.put(item, headers={"If-Match": '"4"'}, json=body).status_code == 403
    [saved] = [
        x["state"] for x in timeline(w)["states"] if x["state"]["id"] == created.json()["id"]
    ]
    assert saved["value"] == "痊愈前夕" and saved["version"] == 4
    assert w.calls == []
