"""P2-03 主笔按行动写作 over real migrated SQLite and HTTP; only the gateway transport is fake.

Action units and whole-chapter drafts reuse the chapter draft record and adoption flow,
reply in strict JSON, keep the drafter's self-check next to a server-side local check and
never mark the chapter finished. The team drafter role prepares one single-request action
draft, sends it through the metered gateway and freezes its unit as the review target.
No real or paid model is called.
"""

import json

from tests.backend.test_ai_workflow import workflow
from tests.backend.test_chapter_drafts import _call, adopt, change, content, prepare, send
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_scene_goal import _goal, _plan, _scenes
from tests.backend.test_team_tasks import create, detail, role_of
from tests.backend.test_team_tasks import prepare as prepare_role
from tests.backend.test_team_tasks import send as send_role
from tests.backend.test_usage_ledger import transport, usage

from aiwebnovel.ai_writing.application.models import GeneratedText

__all__ = ["workflow"]

ITEMS = ("明显重复", "叙述视角", "行动缺口", "提前泄露")


def body(label: str, size: int) -> str:
    text = label + "风" * (size - len(label))
    assert len(text) == size
    return text


def action(text, stop="自然停顿", continues=True, short=None, checks=None):
    checks = checks or [
        {"项目": item, "结论": "无问题", "引文": "", "说明": "未见"} for item in ITEMS
    ]
    return GeneratedText(
        json.dumps(
            {
                "正文": text,
                "停顿原因": stop,
                "场景是否继续": continues,
                "偏短原因": short,
                "自检": checks,
            },
            ensure_ascii=False,
        ),
        "fake-model",
    )


def system(call):
    return call[1][0].content


def users(call):
    return [message.content for message in call[1] if message.role == "user"]


def test_action_units_span_one_scene_with_frozen_brief_and_action_usage(workflow, monkeypatch):
    w = workflow
    plan = _plan(w, 0, _scenes(None))
    draft = prepare(w, mode="unit", max_segments=3, instruction="写码头", **_goal(plan, "dock"))
    assert draft["mode"] == "unit" and draft["status"] == "ready" and draft["can_send"]
    assert (draft["length_min"], draft["length_max"], draft["length_cap"]) == (500, 1000, 2000)
    assert (draft["chapter_min"], draft["chapter_max"]) == (2000, 3000)
    brief = draft["action_brief"]
    assert brief["action_purpose"] == "让妹妹放手" and brief["end_condition"] == "船离岸"
    assert brief["forbidden_reveals"] == ["父亲仍在世"] and brief["pov"] == "未记录"
    assert "行动简报" in draft["next_request_preview"]
    assert "完整行动单元" in draft["next_request_preview"]
    assert draft["chapter_status"]["state"] == "unfinished"
    assert draft["chapter_status"]["finished"] is False

    calls = transport(
        monkeypatch,
        action(body("甲单元", 700), "自然停顿", True),
        action(body("乙单元", 650), "场景结束", False),
    )
    sent = send(w, draft, segments=2)
    assert len(calls) == 2
    assert [call[2].operation for call in calls] == ["action_draft", "action_draft"]
    assert {call[2].task_id for call in calls} == {draft["id"]}
    # The first, unadopted unit reaches the next unit only as "本次候选稿".
    pending = [text for text in users(calls[1]) if text.startswith("本次候选稿")]
    assert len(pending) == 1 and body("甲单元", 700) in pending[0]
    assert any(text.startswith("行动简报") for text in users(calls[0]))
    first, second = sent["segments"]
    assert first["characters"] == 700 and first["action"]["stop_reason"] == "natural_pause"
    assert first["action"]["scene_continues"] is True
    assert second["action"]["stop_reason"] == "scene_end"
    assert second["action"]["scene_continues"] is False
    assert first["action"]["below_suggested"] is False
    assert first["action"]["self_check_note"] == "自检不代替独立评审"
    # The raw JSON reply is the request evidence; the segment text is only the prose.
    assert sent["requests"][0]["reply"].startswith("{") and first["text"] == body("甲单元", 700)
    status = sent["chapter_status"]
    assert status["state"] == "unfinished" and status["drafted"] == 1350
    assert "目标 2000-3000" in status["detail"]
    operations = {item["operation"] for item in usage(w)["items"]}
    assert operations == {"action_draft"}
    # Adoption is the chapter draft's own author-confirmed flow.
    adopted = adopt(w, sent, "act-adopt-1")
    assert body("甲单元", 700) in content(w) and adopted["chapter_status"]["state"] == "unfinished"


def test_short_dialogue_is_not_padded_and_missing_reason_reads_unstated(workflow, monkeypatch):
    w = workflow
    draft = prepare(w, mode="unit", max_segments=3)
    calls = transport(
        monkeypatch,
        action("“走吧。”她说。", "场景结束", False, None),
        action("他点头。", "自然停顿", True, "一问一答即止"),
    )
    sent = send(w, draft, segments=2)
    assert len(calls) == 2 and sent["status"] == "ready"
    first, second = sent["segments"]
    assert first["characters"] < 500 and first["action"]["below_suggested"] is True
    assert first["action"]["short_reason"] == "未说明"
    assert second["action"]["short_reason"] == "一问一答即止"
    # The short-segment path keeps its 200-300 contract.
    assert prepare(w, expect=422, mode="segment", length_min=10)
    assert prepare(w, expect=422, mode="unit", length_min=900, length_max=800)
    assert prepare(w, expect=422, mode="unit", length_cap=2001)
    assert prepare(w, mode="segment")["chapter_status"]["state"] == "not_applicable"


def test_malformed_or_over_cap_reply_fails_with_evidence_and_no_retry(workflow, monkeypatch):
    w = workflow
    draft = prepare(w, mode="unit", max_segments=3, length_cap=1000)
    calls = transport(monkeypatch, GeneratedText("这不是JSON" * 3, "fake-model"))
    failed = send(w, draft, segments=3)
    assert len(calls) == 1 and failed["status"] == "failed" and failed["segments"] == []
    assert failed["failures"][0]["error"] == "ActionDraftOutputInvalid"
    assert failed["failures"][0]["evidence"] == "这不是JSON" * 3
    assert failed["last_error"] == "ActionDraftOutputInvalid"
    calls = transport(monkeypatch, action(body("超长", 1200)))
    again = send(w, failed)
    assert len(calls) == 1 and again["status"] == "failed" and again["segments"] == []
    assert '"正文"' in again["failures"][-1]["evidence"]
    missing = [{"项目": "明显重复", "结论": "无问题", "引文": "", "说明": ""}]
    calls = transport(monkeypatch, action("短句。", checks=missing))
    third = send(w, again)
    assert len(calls) == 1 and third["status"] == "failed"
    assert [item["operation"] for item in usage(w)["items"]] == ["action_draft"] * 3


def test_chapter_end_is_only_the_drafters_view_and_never_finished(workflow, monkeypatch):
    w = workflow
    draft = prepare(w, mode="chapter", max_segments=2, chapter_min=2000, chapter_max=3000)
    assert (draft["length_min"], draft["length_max"], draft["length_cap"]) == (2000, 3000, 8000)
    assert "本章剩余部分" in draft["next_request_preview"]
    before = content(w)
    transport(monkeypatch, action(body("终章", 1200), "章末", False, "收在离别"))
    sent = send(w, draft)
    status = sent["chapter_status"]
    assert status["state"] == "drafter_says_end" and status["finished"] is False
    assert "待作者核对，不是完稿" in status["detail"] and "低于章节目标下限" in status["detail"]
    assert "不修改章节编辑状态" in status["note"]
    assert content(w) == before
    # Discarding the unit takes the drafter's view back to "not finished".
    discarded = change(w, sent, 0, "discard")
    assert discarded["chapter_status"]["state"] == "unfinished"


def test_self_check_evidence_and_local_check_find_repeats_and_reveals(workflow, monkeypatch):
    w = workflow
    plan = _plan(w, 0, _scenes(None))
    draft = prepare(w, mode="unit", **_goal(plan, "dock"))
    repeated = "她把船票攥得发皱了。"
    text = repeated + "风声很大。" + repeated + "其实父亲仍在世，她不知道。"
    checks = [
        {"项目": "明显重复", "结论": "有问题", "引文": repeated, "说明": "重复一句"},
        {"项目": "叙述视角", "结论": "无问题", "引文": "", "说明": "视角稳定"},
        {"项目": "行动缺口", "结论": "不确定", "引文": "正文里没有这句", "说明": "存疑"},
        {"项目": "提前泄露", "结论": "无问题", "引文": "", "说明": "未见"},
    ]
    transport(monkeypatch, action(text, checks=checks, short="作为示例"))
    sent = send(w, draft)
    record = sent["segments"][0]["action"]
    by_kind = {item["kind"]: item for item in record["self_check"]}
    assert by_kind["repetition"]["quote_found"] is True
    assert by_kind["action_gap"]["quote_found"] is False
    assert by_kind["point_of_view"]["quote_found"] is None
    local = record["local_check"]
    assert local["repeats"] == [{"sentence": repeated, "positions": [0, len(repeated) + 5]}]
    assert local["forbidden_hits"] == [{"item": "父亲仍在世", "positions": [text.index("父亲")]}]
    assert local["note"] == "自检不代替独立评审" and local["forbidden_checked"] == 1


def test_quick_draft_team_drafter_freezes_review_target_and_goes_stale(workflow, monkeypatch):
    w = workflow
    options = w.client.get(w.base + "/team-tasks/options").json()
    modes = {item["mode"]: item for item in options["modes"]}
    assert modes["quick_draft"]["available"]
    assert "主笔" not in modes["full_team"]["missing"]
    # Drafter settings are refused where the plan has no drafter.
    assert create(w, 422, mode="single_check", drafter={"mode": "unit"})
    task = create(
        w,
        mode="quick_draft",
        drafter={"mode": "unit", "instruction": "写码头", "length_min": 300, "length_max": 600},
    )
    assert task["drafter"]["length_max"] == 600 and role_of(task, "drafter")["label"] == "主笔"
    calls = transport(monkeypatch, action(body("团队单元", 500), "场景结束", False))
    prepared = prepare_role(w, task, "drafter")
    attempt = role_of(prepared, "drafter")["attempts"][-1]
    ref = attempt["ref"]
    draft = _call(w, "get", f"/{ref}")
    assert draft["team_task_id"] == task["id"] and draft["max_segments"] == 1
    assert (draft["length_min"], draft["length_max"]) == (300, 600)
    assert "写码头" in draft["next_request_preview"] and calls == []
    done = send_role(w, prepared, "drafter")
    assert len(calls) == 1 and calls[0][2].operation == "action_draft"
    assert calls[0][2].task_id == ref
    last = role_of(done, "drafter")["attempts"][-1]
    assert last["status"] == "completed", last
    draft = _call(w, "get", f"/{ref}")
    assert draft["review_target_id"] is not None
    target = w.client.get(w.base + f"/review-targets/{draft['review_target_id']}").json()
    assert target["kind"] == "chapter_draft" and target["source_id"] == ref
    assert target["status"] == "current"
    assert body("团队单元", 500) in json.dumps(target, ensure_ascii=False)
    # Only a candidate: the chapter text is untouched until the author adopts.
    assert "团队单元" not in content(w)
    # An author edit makes the frozen target "不再是当前稿".
    change(w, draft, 0, "edit", "作者改过的单元。")
    role = role_of(detail(w, done), "drafter")
    assert role["result_stale"] is True and "不再是当前稿" in role["result_note"]
    assert role["output_target_id"] == draft["review_target_id"]
    # The ledger keeps an action_draft row, so the migration refuses to downgrade.
    refused = _run_alembic(w.db, "downgrade", "0038_add_team_tasks")
    assert refused.returncode != 0 and "Action draft usage records" in refused.stderr


def test_team_drafter_failure_records_error_code(workflow, monkeypatch):
    w = workflow
    task = create(w, mode="quick_draft")
    calls = transport(monkeypatch, GeneratedText("not json", "fake-model"))
    prepared = prepare_role(w, task, "drafter")
    done = send_role(w, prepared, "drafter")
    assert len(calls) == 1
    last = role_of(done, "drafter")["attempts"][-1]
    assert last["status"] == "failed" and last["error"] == "ActionDraftOutputInvalid"


def test_migration_adds_action_draft_operation_and_downgrades(tmp_path):
    path = tmp_path / "action.sqlite3"
    assert _run_alembic(path, "upgrade", "0038_add_team_tasks").returncode == 0
    upgraded = _run_alembic(path, "upgrade", "0039_add_action_draft_usage")
    assert upgraded.returncode == 0, upgraded.stderr
    import sqlite3
    from contextlib import closing

    def ledger():
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(
                "SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'"
            ).fetchone()[0]

    assert "'action_draft'" in ledger() and "'story_closure'" in ledger()
    down = _run_alembic(path, "downgrade", "0038_add_team_tasks")
    assert down.returncode == 0, down.stderr
    assert "'action_draft'" not in ledger() and "'story_closure'" in ledger()
