"""P3-05 learning from the author's edits over real migrated SQLite and HTTP.

Edits are recorded only when the author adopts an edited chapter-draft segment, with its
location, scene and character. Proposals and suggestions come from local rules; no model
request is ever made by this feature (only the fake transport serves draft generation).
"""

import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from tests.backend.test_action_drafter import action, body
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_chapter_drafts import (
    ORIGINAL,
    adopt,
    change,
    content,
    prepare,
    reply,
    segment,
    send,
)
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_scene_goal import _goal, _plan, _scenes
from tests.backend.test_usage_ledger import transport, usage

from aiwebnovel.writing_studio.application.author_edits import (
    MIN_SCENES,
    EditFacts,
    analyze,
    diff,
    mine,
)

__all__ = ["workflow"]

PLOT_BEFORE = "林舟最后还是上了船，回头看了一眼码头。"
PLOT_AFTER = "林舟最后还是留在了岸上，回头看了一眼码头。"
EXPLAIN_BEFORE = "他没有说话，因为他知道妹妹已经不会原谅他了。"
EXPLAIN_AFTER = "他没有说话，把船票折了两折，塞进妹妹手里。"
ADD_EXPLAIN_BEFORE = "她把灯关了。"
ADD_EXPLAIN_AFTER = "她把灯关了，因为她觉得自己不该再看那封信。"


# ---------------------------------------------------------------------- local rules


def test_diff_locates_merged_hunks_in_both_texts():
    hunks, total, changed, similarity = diff(PLOT_BEFORE, PLOT_AFTER)
    assert total == 1 and len(hunks) == 1
    hunk = hunks[0]
    assert (hunk.before, hunk.after) == ("上了船", "留在了岸上")
    assert PLOT_BEFORE[hunk.candidate_start : hunk.candidate_end] == "上了船"
    assert PLOT_AFTER[hunk.adopted_start : hunk.adopted_end] == "留在了岸上"
    assert hunk.context_before.endswith("最后还是") and hunk.context_after.startswith("，回头")
    assert changed == 5 and 0 < similarity < 1


def test_local_proposals_never_call_a_model():
    plot = analyze(PLOT_BEFORE, PLOT_AFTER)
    assert plot.proposed_category == "plot_change" and plot.features == ()
    explain = analyze(EXPLAIN_BEFORE, EXPLAIN_AFTER)
    assert "action_over_explanation" in explain.features
    assert explain.proposed_category == "aesthetic"
    assert analyze("雨下的很大。", "雨下得很大。").proposed_category == "correction"
    assert analyze("他说，走。", "他说\uff1a走。").proposed_category == "correction"
    adverbs = analyze("她缓缓地转过身，轻轻地叹了口气。", "她转过身，叹了口气。")
    assert adverbs.features == ("fewer_adverbs",)
    added = analyze(ADD_EXPLAIN_BEFORE, ADD_EXPLAIN_AFTER)
    assert "explanation_added" in added.features
    unknown = analyze(
        "灯下的影子很长，像一条河。", "灯下的影子很长，像一条被风吹皱的旧河，流向门外。"
    )
    assert unknown.proposed_category is None


def facts(n, scene, character=None, category=None, features=("action_over_explanation",)):
    proposal = "plot_change" if category == "plot_change" else "aesthetic"
    return EditFacts(
        id=f"r{n}",
        scene_key=f"scene:{scene}",
        scene_label=scene,
        character=character,
        category=category,
        proposed_category=proposal,
        features=tuple(features),
        chapter_id="c",
        created_at=str(n),
    )


def test_plot_changes_never_become_style_preferences():
    edits = [facts(i, f"s{i}", category="plot_change") for i in range(6)]
    assert mine(edits) == []
    # Unexplained edits whose local proposal is a plot change do not count either.
    unexplained = [
        EditFacts(f"u{i}", f"scene:s{i}", "s", None, None, "plot_change", (), "c", "0")
        for i in range(6)
    ]
    assert mine(unexplained) == []


def test_threshold_counts_independent_scenes_not_repetitions():
    same_scene = [facts(i, "dock") for i in range(5)]
    assert mine(same_scene) == []  # Five edits in one scene are one scene.
    two = [facts(1, "a"), facts(2, "b")]
    assert mine(two) == []
    three = [*two, facts(3, "c")]
    [found] = mine(three)
    assert found.scope_kind == "book" and found.support_scenes == MIN_SCENES
    assert [item.id for item in found.support] == ["r1", "r2", "r3"]


def test_quiet_character_gets_a_character_level_suggestion_first():
    edits = [facts(i, f"s{i}", character="阿哑") for i in range(3)]
    edits.append(facts(9, "s9", character="话痨"))
    edits.append(facts(10, "s10", category="plot_change", character="阿哑"))
    [found] = mine(edits)
    assert (found.scope_kind, found.scope_value) == ("character", "阿哑")
    assert found.category == "character_voice"
    reasons = {item.id: why for item, why in found.exceptions}
    assert "不在本角色范围" in reasons["r9"] and "剧情改变" in reasons["r10"]
    assert "先建议角色级偏好" in found.reason


def test_spread_across_characters_is_book_level_and_counter_evidence_is_shown():
    edits = [
        facts(1, "a", character="甲"),
        facts(2, "b", character="乙"),
        facts(3, "c", character="丙"),
        facts(4, "d", character="甲", features=("explanation_added",)),
    ]
    [found] = mine(edits)
    assert found.scope_kind == "book" and found.counter_scenes == 1
    assert [item.id for item in found.counter] == ["r4"]
    assert any("相反选择" in note for note in found.notes)
    # Counter-evidence as strong as the support holds the suggestion back.
    edits += [
        facts(5, "e", features=("explanation_added",)),
        facts(6, "f", features=("explanation_added",)),
    ]
    assert mine(edits) == []


# ---------------------------------------------------------------------- HTTP helpers


def api(w, method, path, expect=200, **payload):
    url = f"/api/v1/projects/{w.project}/writing{path}"
    kwargs = {} if method == "get" else {"headers": w.headers, "json": payload}
    response = getattr(w.client, method)(url, **kwargs)
    assert response.status_code == expect, response.text
    if expect < 300:
        assert response.headers["cache-control"] == "no-store"
    return response.json()


def count(w, sql):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql).fetchone()[0]


def record(w, scene, candidate, adopted, pov=None, chapter="chapter-x"):
    """Record one adopted edit through the composed adoption listener (as adopt does)."""
    recorder = w.app.state.writing_studio_service.author_edit_recorder
    engine = create_engine(f"sqlite+pysqlite:///{w.db}")
    with Session(engine) as session:
        recorder(
            session,
            {
                "project_id": w.project,
                "chapter_id": chapter,
                "draft_id": str(uuid4()),
                "revision_id": str(uuid4()),
                "mode": "unit",
                "scene": {"scene_id": scene, "scene_title": scene, "pov": pov or "未记录"},
                "segments": [{"index": 0, "candidate": candidate, "adopted": adopted, "offset": 0}],
            },
        )
        session.commit()
    engine.dispose()


# ---------------------------------------------------------------------- HTTP


def test_edit_is_recorded_only_on_adoption_with_location(workflow, monkeypatch):
    w = workflow
    draft = prepare(w, max_segments=4)
    transport(monkeypatch, reply("甲"), reply("乙"), reply("丙"))
    sent = send(w, draft, segments=3)
    edited_text = "他把船票折了两折。" + segment("甲")
    edited = change(w, sent, 0, "edit", edited_text)
    # Editing alone records nothing: the author has not adopted it yet.
    assert api(w, "get", "/author-edits")["total"] == 0
    calls = transport(monkeypatch)
    adopted = adopt(w, edited, "key-adopt-1")
    listed = api(w, "get", "/author-edits")
    assert listed["total"] == 1 and listed["unexplained"] == 1  # unedited segments skipped
    item = listed["items"][0]
    location = item["location"]
    assert location["chapter_id"] == w.chapter and location["draft_id"] == draft["id"]
    assert location["segment_index"] == 0
    assert location["revision_id"] == adopted["current_revision_id"]
    text = content(w)
    assert text[location["offset"] : location["offset"] + len(edited_text)] == edited_text
    assert text.startswith(ORIGINAL)
    assert item["hunks"][0]["after"] == "他把船票折了两折。"
    assert item["scene"]["recorded"] is False and item["scene"]["label"].startswith("场景未记录")
    assert item["category"] is None and item["category_label"] == "未说明"
    assert item["proposal"]["source"] == "local_rules"
    # Filter by chapter; no model request and no usage row from the learning feature.
    assert api(w, "get", f"/author-edits?chapter_id={w.chapter}")["total"] == 1
    assert api(w, "get", "/author-edits?chapter_id=other")["total"] == 0
    api(w, "get", "/author-edit-suggestions")
    assert calls == [] and len(usage(w)["items"]) == 3
    # Replaying the adoption receipt does not record twice.
    adopt(w, edited, "key-adopt-1")
    assert count(w, "SELECT COUNT(*) FROM author_edit_records") == 1


def test_action_unit_edit_keeps_scene_and_author_classifies(workflow, monkeypatch):
    w = workflow
    plan = _plan(w, 0, _scenes(None))
    draft = prepare(w, mode="unit", max_segments=2, instruction="写码头", **_goal(plan, "dock"))
    transport(monkeypatch, action(body("甲单元", 700), "场景结束", False))
    sent = send(w, draft)
    original = sent["segments"][0]["text"]
    edited = change(w, sent, 0, "edit", original.replace("甲单元", "林舟留在了岸上", 1))
    adopt(w, edited, "key-adopt-unit")
    [item] = api(w, "get", "/author-edits")["items"]
    assert item["scene"]["scene_id"] == "dock" and item["scene"]["label"] == "码头告别"
    assert item["character"] == {"name": None, "source": None}  # POV not recorded
    # The author classifies it as a plot change and names the character.
    stale = item["version"]
    done = api(
        w,
        "put",
        f"/author-edits/{item['id']}/classification",
        expected_version=stale,
        category="plot_change",
        character_name="林舟",
    )
    assert done["category"] == "plot_change" and done["category_label"] == "剧情改变"
    assert done["character"] == {"name": "林舟", "source": "author"}
    assert done["counts_toward_style"] is False and "剧情改变" in done["style_exclusion"]
    assert done["history"][0]["category"] is None
    conflict = api(
        w,
        "put",
        f"/author-edits/{item['id']}/classification",
        409,
        expected_version=stale,
        category="pacing",
    )
    assert conflict["error"]["code"] == "WRITING_CONFLICT"
    later = api(
        w,
        "put",
        f"/author-edits/{item['id']}/classification",
        expected_version=done["version"],
        category="unspecified",
    )
    assert later["category_label"] == "暂不说明" and later["explained"] is False
    api(
        w,
        "put",
        f"/author-edits/{item['id']}/classification",
        422,
        expected_version=later["version"],
        category="style",
    )
    api(
        w, "put", "/author-edits/missing/classification", 404, expected_version=1, category="pacing"
    )


def test_suggestion_confirm_revoke_and_dismiss_without_repeat(workflow):
    w = workflow
    # A plot change repeated everywhere never becomes a style suggestion.
    for scene in ("p1", "p2", "p3", "p4"):
        record(w, scene, PLOT_BEFORE, PLOT_AFTER, pov="阿哑")
    assert api(w, "get", "/author-edit-suggestions")["suggestions"] == []
    # "Action instead of explanation" only on the quiet character -> character level.
    for scene in ("s1", "s2"):
        record(w, scene, EXPLAIN_BEFORE, EXPLAIN_AFTER, pov="阿哑")
    assert api(w, "get", "/author-edit-suggestions")["suggestions"] == []  # 2 < 3 scenes
    record(w, "s3", EXPLAIN_BEFORE, EXPLAIN_AFTER, pov="阿哑")
    record(w, "s3", EXPLAIN_BEFORE, EXPLAIN_AFTER, pov="阿哑")  # same scene again
    record(w, "s4", ADD_EXPLAIN_BEFORE, ADD_EXPLAIN_AFTER, pov="阿哑")
    data = api(w, "get", "/author-edit-suggestions")
    [found] = data["suggestions"]
    assert data["min_scenes"] == 3 and data["effective"] is False
    assert (found["scope_kind"], found["scope_value"]) == ("character", "阿哑")
    assert found["scope_label"] == "角色:阿哑" and found["support_scenes"] == 3
    assert len(found["support"]) == 4 and len(found["counter"]) == 1
    assert (
        found["counter"][0]["after"].startswith("，因为") or "因为" in found["counter"][0]["after"]
    )
    decision = {
        "pattern": found["pattern"],
        "scope_kind": "character",
        "scope_value": "阿哑",
        "evidence_fingerprint": found["fingerprint"],
    }
    # A stale fingerprint is refused; nothing is stored.
    stale = api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        409,
        **{**decision, "evidence_fingerprint": "0" * 64},
        decision="confirm",
        idempotency_key="confirm-0001",
    )
    assert stale["error"]["code"] == "WRITING_CONFLICT"
    confirmed = api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        201,
        **decision,
        decision="confirm",
        idempotency_key="confirm-0001",
    )
    assert confirmed["status"] == "confirmed" and confirmed["active"] is True
    assert "未生效" in confirmed["status_label"] and len(confirmed["snapshot"]["support_ids"]) == 4
    replay = api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        201,
        **decision,
        decision="confirm",
        idempotency_key="confirm-0001",
    )
    assert replay["id"] == confirmed["id"] and replay["replayed"] is True
    data = api(w, "get", "/author-edit-suggestions")
    assert data["suggestions"] == [] and data["candidate_preferences"][0]["id"] == confirmed["id"]
    # Revoking the confirmation brings the suggestion back; the history is kept.
    revoked = api(
        w,
        "post",
        f"/author-edit-preferences/{confirmed['id']}/revoke",
        expected_version=confirmed["version"],
    )
    assert revoked["active"] is False and revoked["revoked_at"]
    api(w, "post", f"/author-edit-preferences/{confirmed['id']}/revoke", 409, expected_version=2)
    data = api(w, "get", "/author-edit-suggestions")
    assert len(data["suggestions"]) == 1 and data["revoked"][0]["id"] == confirmed["id"]
    # Dismiss it: it is not offered again, even with more evidence.
    dismissed = api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        201,
        **{**decision, "evidence_fingerprint": data["suggestions"][0]["fingerprint"]},
        decision="dismiss",
        idempotency_key="dismiss-0001",
    )
    record(w, "s5", EXPLAIN_BEFORE, EXPLAIN_AFTER, pov="阿哑")
    data = api(w, "get", "/author-edit-suggestions")
    assert data["suggestions"] == [] and data["dismissed"][0]["id"] == dismissed["id"]
    # Same key with a different decision is a conflict.
    api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        409,
        **decision,
        decision="confirm",
        idempotency_key="dismiss-0001",
    )
    # Only after the author revokes the dismissal does the suggestion return.
    api(
        w,
        "post",
        f"/author-edit-preferences/{dismissed['id']}/revoke",
        expected_version=dismissed["version"],
    )
    assert len(api(w, "get", "/author-edit-suggestions")["suggestions"]) == 1
    # Input checks: unknown pattern, book scope with a value.
    api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        422,
        **{**decision, "pattern": "unknown"},
        decision="confirm",
        idempotency_key="bad-00001",
    )
    api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        422,
        **{**decision, "scope_kind": "book"},
        decision="confirm",
        idempotency_key="bad-00002",
    )


def test_rows_are_retained_and_evidence_is_immutable(workflow):
    w = workflow
    record(w, "s1", EXPLAIN_BEFORE, EXPLAIN_AFTER)
    with closing(sqlite3.connect(w.db)) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM author_edit_records")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE author_edit_records SET evidence = '{}'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE author_edit_records SET scene_key = 'x'")


def test_migration_upgrade_and_downgrade(tmp_path):
    path = tmp_path / "author.db"
    assert _run_alembic(path, "upgrade", "0047_add_method_validation_trials").returncode == 0
    upgraded = _run_alembic(path, "upgrade", "0048_add_author_edit_learning")
    assert upgraded.returncode == 0, upgraded.stderr
    with closing(sqlite3.connect(path)) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        triggers = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'trg_author_%'"
            )
        }
    assert {"author_edit_records", "author_edit_preferences"} <= tables
    assert triggers == {
        "trg_author_edit_records_no_delete",
        "trg_author_edit_records_fixed_identity",
        "trg_author_edit_preferences_no_delete",
        "trg_author_edit_preferences_fixed_identity",
        "trg_author_edit_preferences_no_reactivate",
    }
    downgraded = _run_alembic(path, "downgrade", "0047_add_method_validation_trials")
    assert downgraded.returncode == 0, downgraded.stderr
    with closing(sqlite3.connect(path)) as connection:
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    assert not any(name.startswith(("author_edit", "trg_author_edit")) for name in names)
    assert _run_alembic(path, "upgrade", "0048_add_author_edit_learning").returncode == 0


def test_workflow_learning_after_confirmation_only(workflow):
    from tests.backend.test_ai_workflow import create_run, generate
    from tests.backend.test_candidate_edits_budget import adopt as accept
    from tests.backend.test_candidate_edits_budget import edit, pending
    from tests.backend.test_scene_goal import _character

    w = workflow
    plan = _plan(w, 0, _scenes(_character(w, "林舟")))
    for index, mode in enumerate(("rewrite", "continue")):
        selection = (
            dict(selected_text="雨", selection_start=3, selection_end=4) if index == 0 else {}
        )
        run = generate(
            w,
            create_run(
                w,
                operation=mode,
                max_steps=1,
                max_output_characters=300,
                **selection,
                **_goal(plan, "dock"),
            ),
        )
        key = pending(run)["candidate_id"]
        change = pending(edit(w, key, "他留在岸上。"))["latest_edit"]
        assert api(w, "get", "/author-edits")["total"] == index
        for _ in range(2):
            accept(w, key, "accepted-" + mode, 2 + index, change["edit_id"])
        rows = api(w, "get", "/author-edits")["items"]
        assert len(rows) == index + 1
        row = next(r for r in rows if r["mode"] == mode)
        assert row["scene"]["label"] == "码头告别" and row["character"]["name"] == "林舟"
        assert row["location"]["draft_id"] == run["run_id"]
        offset = row["location"]["offset"]
        assert offset == (2 if index == 0 else len(content(w)) - len("他留在岸上。"))
        assert content(w)[offset:].startswith("他留在岸上。")
