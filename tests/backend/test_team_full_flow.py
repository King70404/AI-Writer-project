"""P2 integration A: the full team (完整团队) end to end without a given review target.

主笔 (P2-03) writes one action unit, its unit is frozen as the review target, the three
reviewers (P2-04) each read exactly that target in their own single request, and the chief
editor (P2-05) rules on their opinions. Real migrated SQLite and HTTP; only the gateway
transport is fake (``generate_text``), so the metered gateway, strict budget, reservations,
usage ledger and the team coordinator all run. No real or paid model is called.
"""

import json
import sqlite3
from contextlib import closing

from tests.backend.test_ai_workflow import workflow
from tests.backend.test_chief_editor import (
    KIND_OF,
    REVIEWER_REPLIES,
    REVIEWERS,
    TEXT,
    chief_reply,
    create,
    prepare,
    ruling,
    run,
)
from tests.backend.test_team_tasks import role_of

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.usage.attribution import current_usage_attribution

__all__ = ["workflow"]

ITEMS = ("明显重复", "叙述视角", "行动缺口", "提前泄露")


def drafter_reply(text):
    return json.dumps(
        {
            "正文": text,
            "停顿原因": "场景结束",
            "场景是否继续": False,
            "偏短原因": "测试用短单元",
            "自检": [
                {"项目": item, "结论": "无问题", "引文": "", "说明": "未见"} for item in ITEMS
            ],
        },
        ensure_ascii=False,
    )


def gateway(monkeypatch, replies):
    calls = []

    def fake(profile, messages, *, api_key, max_output_tokens):
        kind = next(
            (value for label, value in KIND_OF.items() if label in messages[0].content),
            "drafter",
        )
        calls.append((kind, messages, current_usage_attribution()))
        reply = replies[kind].pop(0)
        return GeneratedText(
            reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False),
            "workflow-test",
        )

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", fake)
    return calls


def content(w):
    return w.client.get(w.base + "/content").json()["content"]


def test_full_team_without_target_runs_drafter_reviewers_and_chief_editor(workflow, monkeypatch):
    w = workflow
    before = content(w)
    replies = {kind: [REVIEWER_REPLIES[kind]] for kind in REVIEWERS}
    replies["drafter"] = [drafter_reply(TEXT)]
    replies["chief_editor"] = [chief_reply()]
    calls = gateway(monkeypatch, replies)
    options = w.client.get(w.base + "/team-tasks/options").json()
    modes = {item["mode"]: item for item in options["modes"]}
    assert modes["full_team"]["available"] and modes["full_team"]["missing"] == []
    task = create(
        w,
        mode="full_team",
        drafter={"mode": "unit", "instruction": "写渡口", "length_min": 20, "length_max": 600},
    )
    assert [item["key"] for item in task["roles"]] == ["drafter", *REVIEWERS, "chief_editor"]
    assert task["planned_requests"] == 5 and task["target"] is None
    # Nothing but the drafter may be prepared before it completes.
    assert task["sendable"] == ["drafter"]
    for key in (*REVIEWERS, "chief_editor"):
        prepare(w, task, key, expect=409)
    assert calls == []

    task = run(w, task, "drafter")
    drafter = role_of(task, "drafter")
    assert drafter["state"] == "completed", drafter
    target_id = drafter["output_target_id"]
    assert target_id is not None
    target = w.client.get(w.base + f"/review-targets/{target_id}").json()
    assert target["kind"] == "chapter_draft" and target["status"] == "current"
    assert target["source_id"] == drafter["result_ref"]
    assert sorted(task["sendable"]) == sorted(REVIEWERS)

    for key in REVIEWERS:
        task = run(w, task, key)
        assert role_of(task, key)["state"] == "completed", role_of(task, key)
    assert task["sendable"] == ["chief_editor"]
    task = run(w, task, "chief_editor")
    chief = role_of(task, "chief_editor")
    assert chief["state"] == "completed", chief
    assert task["requests_sent"] == 5 and task["unfinished"] == []

    # One request per role, each under its own usage operation and record id.
    assert [kind for kind, _, _ in calls] == ["drafter", *REVIEWERS, "chief_editor"]
    operations = [attribution.operation for _, _, attribution in calls]
    assert operations == [
        "action_draft",
        "character_review",
        "continuity_review",
        "language_review",
        "chief_editor_review",
    ]
    refs = {key: role_of(task, key)["result_ref"] for key in ("drafter", *REVIEWERS)}
    refs["chief_editor"] = chief["result_ref"]
    assert [attribution.task_id for _, _, attribution in calls] == [
        refs[key] for key in ("drafter", *REVIEWERS, "chief_editor")
    ]
    # Every reviewer and the chief editor read exactly the drafter's frozen unit.
    for _, messages, _ in calls[1:]:
        assert "掌柜说那艘船昨夜就走了。" in "".join(m.content for m in messages)
    with closing(sqlite3.connect(w.db)) as connection:
        targets = connection.execute(
            "SELECT json_extract(payload, '$.target.id') FROM team_reviews ORDER BY created_at"
        ).fetchall()
        ledger = connection.execute(
            "SELECT operation, count(*) FROM model_usage_attempts GROUP BY operation"
        ).fetchall()
    assert targets == [(target_id,)] * 4
    assert dict(ledger) == {
        "action_draft": 1,
        "character_review": 1,
        "continuity_review": 1,
        "language_review": 1,
        "chief_editor_review": 1,
    }
    data = ruling(w, refs["chief_editor"])
    assert data["status"] == "completed" and len(data["rulings"]) == 5
    # Everything stays a candidate or an opinion: the manuscript is unchanged.
    assert content(w) == before


def test_full_team_with_an_unregistered_role_is_refused_not_shrunk(workflow):
    w = workflow
    registry = w.app.state.story_memory_service.team_tasks.registry
    handler = registry._handlers.pop("chief_editor")
    try:
        refused = create(w, 422, mode="full_team")
        assert refused["error"]["code"] == "TEAM_ROLE_UNAVAILABLE"
        assert refused["error"]["details"]["missing"] == ["总编裁决(P2-05)"]
    finally:
        registry._handlers["chief_editor"] = handler
    with closing(sqlite3.connect(w.db)) as connection:
        assert connection.execute("SELECT count(*) FROM team_tasks").fetchone() == (0,)
