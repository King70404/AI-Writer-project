"""P2-06 targeted revision rounds (定向返修和复核) over real migrated SQLite and HTTP.

Only the gateway transport is fake (``generate_text``): the composed, metered gateway,
strict budget, reservations, usage ledger, the team coordinator and the review targets all
run. No real or paid model is called.

* The author picks issues from the chief editor's ruling (or lets hard conflicts be chosen
  under one explicit permission per request; soft issues are never auto-selected).
* The reviser patches only the chosen issue's paragraph; protected and unchosen sentences
  are untouchable and every character outside the patch stays identical; the reviser cannot
  give a pass. The patched text is frozen as a new review target (version chain).
* An independent recheck flags a new time conflict the patch introduced; the chief editor
  re-rules and cannot overrule an unconfirmed fix. At most three rounds, then stop.
* Author actions: reject a version, keep an objection, hand edit, choose a version; the
  manuscript and facts never change here.
"""

import json
import sqlite3
from contextlib import closing

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_chief_editor import (
    GONG,
    KIND_OF,
    LAMP,
    REVIEWER_REPLIES,
    REVIEWERS,
    SHIP,
    TEXT,
    TICKET,
    chief_reply,
    create,
    freeze,
    prepare,
    run,
)
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import set_content
from tests.backend.test_team_tasks import role_of

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.team_review.reviewer_persistence import ReviewRow
from aiwebnovel.team_review.reviewer_service import TeamReviewerService
from aiwebnovel.team_review.revision_models import RevisionOutputInvalid
from aiwebnovel.team_review.revision_service import (
    RevisionService,
    apply_patches,
    outside_identical,
)
from aiwebnovel.usage.attribution import current_usage_attribution

__all__ = ["workflow"]

LABELS = {
    "「返修复核」": "revision_recheck",
    "「总编再裁决」": "revision_rerule",
    "「返修」": "revision",
    **KIND_OF,
}


def gateway(monkeypatch, replies):
    calls = []

    def fake(profile, messages, *, api_key, max_output_tokens):
        kind = next(value for label, value in LABELS.items() if label in messages[0].content)
        calls.append((kind, messages, current_usage_attribution()))
        reply = replies[kind].pop(0)
        return GeneratedText(
            reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False),
            "workflow-test",
        )

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", fake)
    return calls


def ruled_team(w, monkeypatch, replies):
    set_content(w, w.chapter, TEXT)
    target = freeze(w)
    queue = {kind: [REVIEWER_REPLIES[kind]] for kind in REVIEWERS}
    queue["chief_editor"] = [chief_reply()]
    for key, value in replies.items():
        queue[key] = list(value)
    calls = gateway(monkeypatch, queue)
    task = create(w, mode="full_team", target_id=target["id"])
    for key in (*REVIEWERS, "chief_editor"):
        task = run(w, task, key)
    assert len(calls) == 4 and task["unfinished"] == []
    return task, target, calls


def cycle(w, task, expect=200):
    response = w.client.get(w.base + f"/team-tasks/{task['id']}/revision")
    assert response.status_code == expect, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def detail(w, task):
    return w.client.get(w.base + f"/team-tasks/{task['id']}").json()


def start(w, task, expect=200, version=None, **body):
    version = detail(w, task)["version"] if version is None else version
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/revision/rounds",
        headers={**w.headers, "If-Match": f'"{version}"'},
        json=body,
    )
    assert response.status_code == expect, response.text
    return response.json()


def decide(w, task, expect=200, **body):
    version = detail(w, task)["version"]
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/revision/decisions",
        headers={**w.headers, "If-Match": f'"{version}"'},
        json=body,
    )
    assert response.status_code == expect, response.text
    return response.json()


def run_round(w, task, number):
    for key in (f"revision_{number}", f"recheck_{number}", f"rerule_{number}"):
        task = run(w, detail(w, task), key)
    return task


def rows(w, sql, *args):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql, args).fetchall()


def content(w):
    return w.client.get(w.base + "/content").json()["content"]


FIXED = "天亮后河面上传来第二声锣。"


def revision_reply(issue="continuity#2", find=GONG, replace=FIXED, **extra):
    reply = {
        "summary": "只改锣声一句",
        "patches": [{"issue_id": issue, "find": find, "replace": replace, "note": "补时间"}],
        "unaddressed": [],
    }
    reply.update(extra)
    return reply


def recheck_reply(items, new_issues=()):
    return {"summary": "独立复核", "items": list(items), "new_issues": list(new_issues)}


def rerule_reply(rulings):
    return {"summary": "再裁决", "rulings": list(rulings)}


def item(issue, status, quote="", note="核对"):
    return {"issue_id": issue, "status": status, "quote": quote, "note": note}


def ruling(issue, decision, category="possible_risk", **extra):
    return {
        "issue_id": issue,
        "decision": decision,
        "category": category,
        "reason": "依复核",
        **extra,
    }


TIME_CONFLICT = {
    "quote": "天亮后",
    "aspect": "时间",
    "problem": "雾还没散、船昨夜才走，天亮后与开头时间不符",
    "evidence_quote": "渡口的雾还没散。",
    "category": "certain_conflict",
}


def test_hard_issue_round_patches_one_sentence_flags_new_time_conflict_and_rerules(
    workflow, monkeypatch
):
    w = workflow
    task, target, calls = ruled_team(
        w,
        monkeypatch,
        {
            "revision": [revision_reply(), revision_reply("r1-new#1", "天亮后河面", "河面")],
            "revision_recheck": [
                recheck_reply([item("continuity#2", "resolved")], [TIME_CONFLICT]),
                recheck_reply([item("r1-new#1", "resolved")]),
            ],
            "revision_rerule": [
                rerule_reply(
                    [
                        ruling("continuity#2", "resolved"),
                        ruling("r1-new#1", "unresolved", "certain_conflict"),
                    ]
                ),
                rerule_reply([ruling("r1-new#1", "resolved")]),
            ],
        },
    )
    before = content(w)
    view = cycle(w, task)
    assert view["status"] == "open" and view["can_start"] and view["rounds_used"] == 0
    issues = {item["id"]: item for item in view["issues"]}
    assert [key for key, value in issues.items() if value["hard"]] == ["continuity#2"]
    assert issues["character_causality#2"]["category"] == "possible_risk"
    assert view["versions"][0]["number"] == 0 and view["versions"][0]["text"] == TEXT

    # One explicit permission for hard conflicts: soft issues are skipped, not revised.
    view = start(w, task, auto_hard=True)
    assert view["rounds"][0]["issue_ids"] == ["continuity#2"]
    assert set(view["rounds"][0]["skipped_soft"]) == set(issues) - {"continuity#2"}
    team = detail(w, task)
    assert [item["key"] for item in team["roles"]][-3:] == ["revision_1", "recheck_1", "rerule_1"]
    assert team["planned_requests"] == 7 and team["sendable"] == ["revision_1"]
    assert len(calls) == 4  # starting a round sends nothing
    # Each round role is its own preparation and permission; later ones wait.
    prepare(w, team, "recheck_1", expect=409)

    team = run(w, team, "revision_1")
    kind, messages, attribution = calls[-1]
    assert kind == "revision" and attribution.operation == "revision"
    assert attribution.task_id == role_of(team, "revision_1")["result_ref"]
    sent = json.loads(messages[1].content)
    assert [item["id"] for item in sent["issues"]] == ["continuity#2"]
    assert sent["issues"][0]["editable_region"] == [GONG]
    guarded = {item["text"]: item["reason"] for item in sent["protected_spans"]}
    # Unchosen sentences are protected; the chosen sentence (also addition#1) is not.
    assert {SHIP, LAMP, TICKET} <= set(guarded) and GONG not in guarded
    assert "不判断问题是否已经解决" in messages[0].content
    revision = role_of(team, "revision_1")
    assert revision["state"] == "completed"
    assert "是否解决由复核与再裁决决定" in revision["result_summary"]
    version = w.client.get(w.base + f"/review-targets/{revision['output_target_id']}").json()
    assert version["kind"] == "revision" and version["status"] == "current"
    assert version["source_id"] == target["id"]
    # Outside the patch every character is identical: only the gong line changed.
    old_lines, new_lines = TEXT.split("\n"), version["text"].split("\n")
    assert old_lines[:-1] == new_lines[:-1] and new_lines[-1] == FIXED

    team = run(w, team, "recheck_1")
    kind, messages, attribution = calls[-1]
    assert kind == "revision_recheck" and attribution.operation == "revision_recheck"
    sent = json.loads(messages[1].content)
    assert sent["revised_text"] == version["text"] and sent["original_text"] == TEXT
    # The recheck is independent: it gets the change, not the reviser's notes or summary.
    assert "补时间" not in messages[1].content and "只改锣声一句" not in messages[1].content
    team = run(w, team, "rerule_1")
    assert calls[-1][2].operation == "revision_rerule"

    view = cycle(w, task)
    first = view["rounds"][0]
    assert first["outcome"] == "unresolved"
    new = first["new_issues"][0]
    assert new["id"] == "r1-new#1" and new["aspect"] == "时间"
    assert new["introduced_by_revision"] and "引入的新问题" in new["note"]
    assert [item["decision_label"] for item in first["rulings"]] == ["已解决", "未解决"]
    assert [v["number"] for v in view["versions"]] == [0, 1]
    assert view["versions"][1]["patches"][0]["replace"] == FIXED
    issues = {item["id"]: item for item in view["issues"]}
    assert not issues["continuity#2"]["selectable"]
    assert issues["r1-new#1"]["selectable"] and issues["r1-new#1"]["hard"]
    assert issues["r1-new#1"]["introduced_by_revision"]

    view = start(w, task, issue_ids=["r1-new#1"])
    run_round(w, task, 2)
    view = cycle(w, task)
    assert view["status"] == "resolved" and not view["can_start"]
    assert "不是通过结论" in view["status_note"]
    assert [v["number"] for v in view["versions"]] == [0, 1, 2]
    assert view["versions"][2]["text"].split("\n")[-1] == GONG
    assert view["requests_sent"] == 6 and view["planned_requests"] == 6
    ledger = dict(
        rows(w, "SELECT operation, count(*) FROM model_usage_attempts GROUP BY operation")
    )
    assert {key: ledger[key] for key in ("revision", "revision_recheck", "revision_rerule")} == {
        "revision": 2,
        "revision_recheck": 2,
        "revision_rerule": 2,
    }
    # Choosing a version only records the author's choice; adoption stays elsewhere.
    view = decide(w, task, action="choose_version", version_number=1, note="用第一版再手改")
    assert view["chosen_version"] == 1 and view["versions"][1]["chosen"]
    assert content(w) == before


def test_reviser_cannot_pass_or_touch_text_outside_its_paragraph(workflow, monkeypatch):
    w = workflow
    bad = [
        # The reviser tries to give a verdict: extra field, the whole reply fails.
        revision_reply(verdict="pass"),
        # A patch outside the chosen issue's paragraph (an unchosen sentence).
        revision_reply(find=LAMP, replace="她把灯吹灭。"),
        # A chosen issue neither patched nor explained.
        {"summary": "", "patches": [], "unaddressed": []},
    ]
    task, _, calls = ruled_team(w, monkeypatch, {"revision": bad})
    before = content(w)
    start(w, task, issue_ids=["continuity#2"])
    reasons = []
    for _ in bad:
        team = run(w, detail(w, task), "revision_1")
        role = role_of(team, "revision_1")
        assert role["state"] == "failed" or role["attempts"][-1]["status"] == "failed"
        view = cycle(w, task)
        reasons.append(view["rounds"][0]["roles"][0]["failure_reason"])
        assert view["rounds"][0]["roles"][0]["raw_reply"]
    # One request per attempt, never resent automatically; no version was frozen.
    assert len(calls) == 4 + 3
    assert "通过" in reasons[0]
    assert "恰好出现一次" in reasons[1]
    assert reasons[2] is not None
    assert [v["number"] for v in cycle(w, task)["versions"]] == [0]
    assert rows(w, "SELECT count(*) FROM review_targets WHERE kind='revision'") == [(0,)]
    assert content(w) == before


def test_patch_rules_protect_spans_and_keep_text_outside_identical():
    old = "甲句一。\n乙句二。\n丙句三。"
    patches = [(5, 9, "乙句改。")]
    new = apply_patches(old, patches)
    assert new == "甲句一。\n乙句改。\n丙句三。" and outside_identical(old, new, patches)
    assert not outside_identical(old, new.replace("甲", "丁"), patches)
    payload = {
        "target_text": old,
        "issues": [{"id": "a#1", "regions": [[5, 9]]}],
        # The unchosen issue's quote sits in the same paragraph and is protected.
        "protected_spans": [{"start": 5, "end": 7, "reason": "未选问题 b#1 的原句"}],
        "target": {"pieces": []},
    }
    row = ReviewRow("r", "p", "c", "revision", 1, "", "", payload)

    def parse(find, replace):
        reply = {
            "summary": "",
            "patches": [{"issue_id": "a#1", "find": find, "replace": replace, "note": ""}],
            "unaddressed": [],
        }
        return RevisionService._parse_revision(row, json.dumps(reply, ensure_ascii=False))

    with pytest.raises(RevisionOutputInvalid, match="受保护"):
        parse("乙句", "丁句")
    result = parse("二", "改")
    assert result["new_text"] == "甲句一。\n乙句改。\n丙句三。"
    with pytest.raises(RevisionOutputInvalid, match="恰好出现一次"):
        parse("丙句", "戊句")  # outside the chosen issue's paragraph
    assert issubclass(RevisionService, TeamReviewerService)


def test_three_rounds_then_stop_and_rerule_cannot_overrule_the_recheck(workflow, monkeypatch):
    w = workflow
    replace = ["天亮前河面上传来第二声锣。", "夜里河面上传来第二声锣。", "雾里河面上传来第二声锣。"]
    finds = [GONG, replace[0], replace[1]]
    task, _, calls = ruled_team(
        w,
        monkeypatch,
        {
            "revision": [revision_reply(find=finds[n], replace=replace[n]) for n in range(3)],
            "revision_recheck": [
                recheck_reply([item("continuity#2", "unresolved", replace[n])]) for n in range(3)
            ],
            # The chief editor tries to call it solved; the recheck did not confirm it.
            "revision_rerule": [
                rerule_reply([ruling("continuity#2", "resolved", "certain_conflict")])
                for _ in range(3)
            ],
        },
    )
    before = content(w)
    for number in (1, 2, 3):
        start(w, task, auto_hard=True)
        run_round(w, task, number)
        view = cycle(w, task)
        ruled = view["rounds"][-1]["rulings"][0]
        assert ruled["decision"] == "unresolved" and ruled["model_decision"] == "resolved"
        assert any("复核未确认" in note for note in ruled["notes"])
        assert ruled["category"] == "certain_conflict"
    assert view["status"] == "stopped" and "三轮" in view["status_note"]
    assert not view["can_start"]
    refused = start(w, task, expect=409, auto_hard=True)
    assert any("3 轮" in reason for reason in refused["error"]["details"]["reasons"])
    # Every version is kept for the author.
    assert [v["number"] for v in view["versions"]] == [0, 1, 2, 3]
    team = detail(w, task)
    # 3 reviewers + chief editor + 3 rounds x (revision, recheck, re-ruling) = 13.
    assert team["planned_requests"] == 13 and team["requests_sent"] == 13
    assert len(calls) == 13 and view["requests_sent"] == 9
    assert "14" in view["cost_note"]
    assert content(w) == before


def test_soft_issues_are_not_auto_revised_and_author_can_object_reject_or_hand_edit(
    workflow, monkeypatch
):
    w = workflow
    task, _, calls = ruled_team(
        w,
        monkeypatch,
        {
            "revision": [revision_reply("character_causality#2", LAMP, "她把灯吹灭了。")],
            "revision_recheck": [
                recheck_reply([item("character_causality#2", "unresolved", "她把灯吹灭了。")])
            ],
            "revision_rerule": [rerule_reply([ruling("character_causality#2", "unresolved")])],
        },
    )
    # Round start needs If-Match with the current task version.
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/revision/rounds",
        headers=w.headers,
        json={"auto_hard": True},
    )
    assert response.status_code == 428
    start(w, task, expect=409, version=1, auto_hard=True)
    start(w, task, expect=422, auto_hard=True, issue_ids=["continuity#2"])
    # The author keeps an objection to the only hard issue: nothing is left to auto-revise.
    decide(w, task, action="keep_objection", issue_id="continuity#2", note="锣声是有意的")
    refused = start(w, task, expect=409, auto_hard=True)
    assert "默认留给作者" in refused["error"]["details"]["reasons"][0]
    refused = start(w, task, expect=409, issue_ids=["continuity#2"])
    assert "保留异议" in refused["error"]["details"]["reasons"][0]
    decide(w, task, action="manual_edit", issue_id="continuity#3", note="我自己补前文")
    view = cycle(w, task)
    issues = {item["id"]: item for item in view["issues"]}
    assert issues["continuity#2"]["author_action_label"] == "保留异议"
    assert issues["continuity#3"]["author_action_label"] == "作者手改"
    assert not issues["continuity#3"]["selectable"]
    assert detail(w, task)["planned_requests"] == 4 and len(calls) == 4
    # The author may still choose a soft issue explicitly.
    start(w, task, issue_ids=["character_causality#2"])
    run_round(w, task, 1)
    view = decide(w, task, action="reject_version", version_number=1, note="改得不像她")
    assert view["status"] == "rejected" and view["versions"][1]["rejected"]
    assert not view["can_start"]
    decide(w, task, expect=409, action="choose_version", version_number=1)
    decide(w, task, expect=409, action="reject_version", version_number=0)
    decide(w, task, expect=422, action="choose_version", issue_id="continuity#2")
    view = decide(w, task, action="choose_version", version_number=0)
    assert view["chosen_version"] == 0
    assert [item["action"] for item in view["decisions"]] == [
        "keep_objection",
        "manual_edit",
        "reject_version",
        "choose_version",
    ]
    refused = start(w, task, expect=409, issue_ids=["r1-new#9"])
    assert refused["error"]["code"] == "TEAM_TASK_CONFLICT"


def test_round_needs_a_full_team_ruling_and_missing_roles_refuse_not_shrink(workflow, monkeypatch):
    w = workflow
    set_content(w, w.chapter, TEXT)
    target = freeze(w)
    calls = gateway(monkeypatch, {kind: [REVIEWER_REPLIES[kind]] for kind in REVIEWERS})
    single = create(w, mode="single_check", check_kind="continuity", target_id=target["id"])
    refused = start(w, single, expect=409, auto_hard=True)
    assert "完整团队" in refused["error"]["details"]["reasons"][0]
    task = create(w, mode="full_team", target_id=target["id"])
    assert cycle(w, task)["status"] == "awaiting_ruling"
    refused = start(w, task, expect=409, auto_hard=True)
    assert "等待总编裁决完成" in refused["error"]["details"]["reasons"]
    for key in REVIEWERS:
        task = run(w, task, key)
    calls.clear()
    registry = w.app.state.story_memory_service.team_tasks.registry
    handler = registry._handlers.pop("revision_recheck")
    monkeypatch.setattr(
        "aiwebnovel.model_gateway.service.generate_text",
        lambda *a, **k: GeneratedText(json.dumps(chief_reply(), ensure_ascii=False), "t"),
    )
    task = run(w, detail(w, task), "chief_editor")
    try:
        refused = start(w, task, expect=422, auto_hard=True)
        assert refused["error"]["code"] == "TEAM_ROLE_UNAVAILABLE"
        assert refused["error"]["details"]["missing"] == ["返修复核(P2-06)"]
    finally:
        registry._handlers["revision_recheck"] = handler
    assert len(detail(w, task)["roles"]) == 4


def test_migration_adds_revision_kinds_and_operations_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "revision.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0041_add_chief_editor").returncode == 0
    triggers = sorted(objects("SELECT name FROM sqlite_master WHERE type='trigger'"))
    tables = sorted(objects("SELECT name FROM sqlite_master WHERE type='table'"))
    upgraded = _run_alembic(path, "upgrade", "0042_add_revision_rounds")
    assert upgraded.returncode == 0, upgraded.stderr
    assert sorted(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
    assert sorted(objects("SELECT name FROM sqlite_master WHERE type='table'")) == tables
    table = objects("SELECT sql FROM sqlite_master WHERE name='team_reviews'")[0][0]
    assert "'revision_rerule'" in table and "'chief_editor'" in table
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    for name in ("'revision'", "'revision_recheck'", "'revision_rerule'", "'action_draft'"):
        assert name in ledger
    assert "'chief_editor_review'" in ledger and "'volume_review'" in ledger
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO team_reviews VALUES ('r', 'p', 'c', 'revision', 1, '', '', '{}')"
        )
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM team_reviews")
    refused = _run_alembic(path, "downgrade", "0041_add_chief_editor")
    assert refused.returncode != 0 and "must be retained" in refused.stderr
    path = tmp_path / "empty.sqlite3"
    assert _run_alembic(path, "upgrade", "0042_add_revision_rounds").returncode == 0
    down = _run_alembic(path, "downgrade", "0041_add_chief_editor")
    assert down.returncode == 0, down.stderr
    table = objects("SELECT sql FROM sqlite_master WHERE name='team_reviews'")[0][0]
    assert "'revision'" not in table and "'chief_editor'" in table
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'revision_recheck'" not in ledger and "'action_draft'" in ledger
    assert sorted(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
