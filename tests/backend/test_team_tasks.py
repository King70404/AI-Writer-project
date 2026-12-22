"""P2-02 team tasks over real migrated SQLite and HTTP; only the gateway transport is fake.

Requests are intercepted at ``generate_text`` so the composed, metered gateway, strict
budget, reservation and usage ledger all run. No real or paid model is called.
"""

import json
import sqlite3
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_candidate_edits_budget import put_budget, put_price
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import revision
from tests.backend.test_usage_ledger import transport

from aiwebnovel.ai_writing.application.models import GeneratedText, GenerationMessage
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot
from aiwebnovel.ai_writing.errors import AIProviderTimeout
from aiwebnovel.team_review.roles import PreparedCall, RoleContext, RoleResult, RoleSpec
from aiwebnovel.team_review.team_models import SendRole
from aiwebnovel.usage.attribution import usage_attribution

__all__ = ["workflow"]

CLEAN = json.dumps({"summary": "无明显矛盾", "facts": [], "findings": []}, ensure_ascii=False)
ONE = json.dumps(
    {
        "summary": "一处待核",
        "facts": [],
        "findings": [
            {
                "quote": "雨😀雨。",
                "explanation": "天气承接不明",
                "instruction": "补一句",
                "fact_ids": [],
            }
        ],
    },
    ensure_ascii=False,
)


def reply(text=CLEAN):
    return GeneratedText(text, "workflow-test")


def team(w):
    return w.app.state.story_memory_service.team_tasks


def rows(w, sql, *args):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql, args).fetchall()


def freeze_manuscript(w):
    response = w.client.post(
        w.base + "/review-targets",
        headers=w.headers,
        json={"expected_revision_id": revision(w), "kind": "manuscript"},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def create(w, expect=201, **body):
    response = w.client.post(
        w.base + "/team-tasks",
        headers=w.headers,
        json={"mode": "single_check", "idempotency_key": f"team-{uuid4().hex}", **body},
    )
    assert response.status_code == expect, response.text
    return response.json()


def detail(w, task):
    response = w.client.get(w.base + f"/team-tasks/{task['id']}")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["etag"] == f'"{response.json()["version"]}"'
    return response.json()


def act(w, task, action, expect=200):
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/{action}",
        headers={**w.headers, "If-Match": f'"{task["version"]}"'},
        json={},
    )
    assert response.status_code == expect, response.text
    return response.json()


def prepare(w, task, role="check", expect=200, **body):
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/{role}/prepare",
        headers={**w.headers, "If-Match": f'"{task["version"]}"'},
        json=body,
    )
    assert response.status_code == expect, response.text
    return response.json()


def role_of(task, key="check"):
    return next(item for item in task["roles"] if item["key"] == key)


def latest(task, key="check"):
    return role_of(task, key)["attempts"][-1]


def send(w, task, role="check", expect=200, key=None, approve=True, **body):
    attempt = latest(task, role)
    approved = attempt["estimate"]["cost_upper"] if approve and attempt["estimate"] else None
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/{role}/send",
        headers=w.headers,
        json={
            "attempt_id": attempt["id"],
            "expected_version": attempt["version"],
            "idempotency_key": key or f"send-{uuid4().hex}",
            "approved_cost_upper": approved,
            **body,
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


def test_modes_never_shrink_and_single_check_records_roles_models_and_keys(workflow, monkeypatch):
    w = workflow
    calls = transport(monkeypatch)
    options = w.client.get(w.base + "/team-tasks/options")
    assert options.status_code == 200 and options.headers["cache-control"] == "no-store"
    modes = {item["mode"]: item for item in options.json()["modes"]}
    assert modes["single_check"]["available"] and modes["single_check"]["needs_target"]
    # P2-04/P2-05: a single check may pick any registered reviewer or arc review role.
    assert [item["kind"] for item in modes["single_check"]["check_kinds"] if item["available"]] == [
        "consistency",
        "character_causality",
        "continuity",
        "language_narrative",
        "chapter_review",
        "volume_review",
    ]
    assert not modes["full_team"]["available"]
    assert modes["full_team"]["missing"] == ["主笔"]
    assert (
        modes["full_team"]["planned_requests"] == 5
        and "14 次" in modes["full_team"]["cost_example"]
    )
    assert not modes["quick_draft"]["available"]
    target = freeze_manuscript(w)
    # A mode with an unregistered role is refused, never run with fewer roles.
    refused = create(w, 422, mode="full_team")
    assert refused["error"]["code"] == "TEAM_ROLE_UNAVAILABLE"
    # Without a target the full team needs the drafter (P2-03), still not registered.
    assert refused["error"]["details"]["missing"] == ["主笔(P2-03)"]
    assert create(w, 422)["error"]["code"] == "TEAM_TASK_INVALID"  # single check needs a target
    assert create(w, 422, target_id=target["id"], cost_limit="1")["error"]["code"] == (
        "TEAM_TASK_INVALID"
    )
    assert rows(w, "SELECT count(*) FROM team_tasks") == [(0,)]
    body = {"target_id": target["id"], "idempotency_key": "team-key-0001"}
    task = create(w, **body)
    assert create(w, 200, **body)["id"] == task["id"]
    conflict = create(
        w,
        409,
        target_id=target["id"],
        idempotency_key="team-key-0001",
        cost_limit="1",
        currency="CNY",
    )
    assert conflict["error"]["code"] == "TEAM_TASK_CONFLICT"
    assert task["mode_label"] == "单项检查" and task["status"] == "active"
    assert task["planned_requests"] == 1 and task["requests_sent"] == 0
    assert task["target"]["id"] == target["id"] and task["target"]["status"] == "current"
    check = role_of(task)
    assert check["kind"] == "consistency" and check["state"] == "pending" and check["sendable"]
    assert check["model"]["id"] == "default-local" and check["model"]["model"] == "workflow-test"
    assert task["sendable"] == ["check"] and task["progress"] == "incomplete"
    assert task["unfinished"] == [
        {"key": "check", "label": "一致性评审", "state": "pending", "reason": "尚未发送"}
    ]
    assert task["models"] == [
        {
            "name": check["model"]["name"],
            "kind": "local",
            "model": "workflow-test",
            "roles": ["一致性评审"],
        }
    ]
    assert task["independence_note"] == "单一岗位，一次请求。"
    listed = w.client.get(w.base + "/team-tasks").json()["items"]
    assert [item["id"] for item in listed] == [task["id"]]
    other = w.client.get(f"/api/v1/chapters/{w.chapter}/team-tasks/{uuid4()}")
    assert other.status_code == 404 and other.json()["error"]["code"] == "TEAM_TASK_NOT_FOUND"
    assert calls == []


def test_one_permission_one_request_with_estimate_cap_and_idempotent_resend(workflow, monkeypatch):
    w = workflow
    put_price(w)
    target = freeze_manuscript(w)
    task = create(w, target_id=target["id"], cost_limit="1", currency="CNY")
    missing = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/check/prepare", headers=w.headers, json={}
    )
    assert missing.status_code == 428
    calls = transport(monkeypatch, reply(ONE))
    stale = prepare(w, {**task, "version": task["version"] + 1}, expect=409)
    assert stale["error"]["code"] == "TEAM_TASK_CONFLICT"
    prepared = prepare(w, task)
    attempt = latest(prepared)
    assert attempt["status"] == "prepared" and attempt["estimate"]["cost_upper"] is not None
    assert attempt["estimate"]["currency"] == "CNY" and attempt["model"]["id"] == "default-local"
    assert role_of(prepared)["state"] == "prepared" and calls == []
    # The author must approve the estimate they saw; a lower approval refuses.
    low = send(w, prepared, approve=False, expect=409)
    assert low["error"]["code"] == "TEAM_ESTIMATE_CHANGED" and calls == []
    low = send(w, prepared, approve=False, approved_cost_upper="0.000001", expect=409)
    assert low["error"]["code"] == "TEAM_ESTIMATE_CHANGED" and calls == []
    done = send(w, prepared, key="send-key-0001")
    assert len(calls) == 1
    assert calls[0][2].operation == "story_review"
    sent = latest(done)
    assert sent["status"] == "completed" and sent["findings"] == 1 and sent["summary"] == "1 条意见"
    assert sent["cloud_consent"] is False and sent["permitted_at"] is not None
    assert sent["approved_cost_upper"] == attempt["estimate"]["cost_upper"]
    assert calls[0][2].task_id == sent["ref"]
    usage = w.client.get(f"/api/v1/projects/{w.project}/usage").json()["items"]
    assert [item["task_id"] for item in usage] == [sent["ref"]]
    assert sent["cost"]["attempts"] == 1 and sent["cost"]["unpriced_attempts"] == 0
    assert done["progress"] == "completed" and done["unfinished"] == []
    assert "不代表稿件通过" in done["progress_note"]
    assert done["cost"]["limit"] == "1.00" and done["cost"]["remaining"] is not None
    assert done["requests_sent"] == 1 and done["sendable"] == []
    # The same permission again returns the original outcome; nothing is resent.
    again = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/check/send",
        headers=w.headers,
        json={
            "attempt_id": attempt["id"],
            "expected_version": attempt["version"],
            "idempotency_key": "send-key-0001",
            "approved_cost_upper": attempt["estimate"]["cost_upper"],
        },
    )
    assert again.status_code == 200 and again.json()["requests_sent"] == 1 and len(calls) == 1
    assert send(w, prepared, expect=409)["error"]["code"] == "TEAM_TASK_CONFLICT"
    assert prepare(w, done, expect=409)["error"]["code"] == "TEAM_TASK_CONFLICT"
    assert len(calls) == 1
    # The review itself is the existing candidate review: nothing was written to the text.
    review = next(
        item
        for item in w.client.get(w.base + "/memory").json()["reviews"]
        if item["id"] == sent["ref"]
    )
    assert review["target"]["id"] == target["id"] and review["status"] == "completed"
    assert w.client.get(w.base + "/content").json()["content"] == "雨😀雨。"


def test_budget_shortfall_timeout_and_manual_retry_show_unfinished_roles(workflow, monkeypatch):
    w = workflow
    put_price(w)
    target = freeze_manuscript(w)
    calls = transport(monkeypatch, AIProviderTimeout(), reply())
    capped = create(w, target_id=target["id"], cost_limit="0.000001", currency="CNY")
    capped = prepare(w, capped)
    short = send(w, capped, expect=409)
    assert short["error"]["code"] == "TEAM_BUDGET_INSUFFICIENT"
    assert short["error"]["details"]["reason"] == "TEAM_LIMIT_EXCEEDED"
    assert short["error"]["details"]["unfinished"] == ["check"] and calls == []
    view = detail(w, capped)
    assert role_of(view)["state"] == "prepared"
    assert "团队费用上限不足" in view["unfinished"][0]["reason"]
    # Project strict budget refusal also stops before anything is sent.
    put_budget(w, task_limit="0.000001")
    task = prepare(w, create(w, target_id=target["id"]))
    refused = send(w, task, expect=409)
    assert refused["error"]["code"] == "AI_BUDGET_REFUSED" and calls == []
    assert "严格预算" in detail(w, task)["unfinished"][0]["reason"]
    put_budget(w, version=1, mode="off", currency=None)
    # A timeout is recorded once; nothing is retried or resent automatically.
    task = prepare(w, create(w, target_id=target["id"]))
    timed = send(w, task)
    assert len(calls) == 1 and latest(timed)["status"] == "timeout"
    assert latest(timed)["error"] == "AIProviderTimeout"
    assert (
        timed["unfinished"][0]["state"] == "timeout"
        and "未自动重发" in timed["unfinished"][0]["reason"]
    )
    assert timed["sendable"] == ["check"] and detail(w, timed)["requests_sent"] == 1
    assert len(calls) == 1
    # An explicit retry is a new attempt and a new permission, with its own estimate.
    retried = prepare(w, timed)
    assert [item["status"] for item in role_of(retried)["attempts"]] == ["timeout", "prepared"]
    finished = send(w, retried)
    assert len(calls) == 2
    assert [item["status"] for item in role_of(finished)["attempts"]] == ["timeout", "completed"]
    assert finished["progress"] == "completed" and finished["requests_sent"] == 2
    # The timed-out request keeps its reserved upper bound: its cost is not assumed zero.
    timeout_cost = role_of(finished)["attempts"][0]["cost"]
    assert timeout_cost["attempts"] == 1 and timeout_cost["pending_attempts"] == 1
    assert finished["cost"]["pending_attempts"] >= 1


def test_model_change_is_never_silent_and_cloud_needs_consent(workflow, monkeypatch):
    w = workflow
    target = freeze_manuscript(w)
    task = create(w, target_id=target["id"])
    calls = transport(monkeypatch, reply())
    changed = w.client.put(
        "/api/v1/ai/models/default-local",
        headers=w.headers,
        json={
            "name": "本地",
            "kind": "local",
            "base_url": "http://127.0.0.1:18123",
            "model": "other-model",
        },
    )
    assert changed.status_code == 200, changed.text
    refused = prepare(w, task, expect=409)
    assert refused["error"]["code"] == "TEAM_ROLE_MODEL_CHANGED"
    assert refused["error"]["details"]["before"]["model"] == "workflow-test"
    assert refused["error"]["details"]["after"]["model"] == "other-model"
    accepted = prepare(w, task, accept_model_change=True)
    attempt = latest(accepted)
    assert attempt["model"]["model"] == "other-model"
    assert attempt["model_change"]["from"]["model"] == "workflow-test"
    assert role_of(accepted)["model"]["model"] == "other-model"
    assert any(event["action"] == "model_changed" for event in accepted["events"])
    # Changed again after the author approved it: send refuses instead of swapping.
    again = w.client.put(
        "/api/v1/ai/models/default-local",
        headers=w.headers,
        json={
            "name": "本地",
            "kind": "local",
            "base_url": "http://127.0.0.1:18123",
            "model": "third",
        },
    )
    assert again.status_code == 200
    assert send(w, accepted, expect=409)["error"]["code"] == "TEAM_ROLE_MODEL_CHANGED"
    assert calls == [] and latest(detail(w, accepted))["status"] == "prepared"
    # A cloud role needs explicit consent for each send.
    cloud = ModelSnapshot("default-local", "云模型", "cloud", "https://example.invalid/v1", "m", 64)
    w.app.state.story_memory_service._model_reader = lambda _: cloud
    team(w)._model = lambda _: cloud
    task = prepare(w, create(w, target_id=target["id"]), accept_model_change=True)
    denied = send(w, task, expect=403)
    assert denied["error"]["code"] == "TEAM_CLOUD_CONSENT_REQUIRED" and calls == []


def test_pause_cancel_and_writing_job_stop_sending(workflow, monkeypatch):
    w = workflow
    target = freeze_manuscript(w)
    calls = transport(monkeypatch)
    job = w.client.post(
        f"/api/v1/projects/{w.project}/writing-jobs",
        headers=w.headers,
        json={"title": "第一章", "chapter_ids": [w.chapter]},
    ).json()
    task = create(w, target_id=target["id"], writing_job_id=job["job_id"])
    assert task["writing_job_id"] == job["job_id"]
    assert create(w, 422, target_id=target["id"], writing_job_id=str(uuid4()))["error"]["code"] == (
        "TEAM_TASK_INVALID"
    )
    paused = act(w, task, "pause")
    assert paused["status"] == "paused" and paused["sendable"] == []
    assert "已暂停" in prepare(w, paused, expect=409)["error"]["details"]["reasons"][0]
    assert act(w, task, "resume", expect=409)["error"]["code"] == "TEAM_TASK_CONFLICT"
    resumed = act(w, paused, "resume")
    prepared = prepare(w, resumed)
    # The writing job it belongs to is paused: the role cannot be sent.
    paused_job = w.client.post(
        f"/api/v1/writing-jobs/{job['job_id']}/pause",
        headers=w.headers,
        json={"expected_version": job["version"]},
    )
    assert paused_job.status_code == 200
    blocked = send(w, prepared, expect=409)
    assert "写作任务" in blocked["error"]["details"]["reasons"][0] and calls == []
    cancelled = act(w, prepared, "cancel")
    assert cancelled["status"] == "cancelled" and cancelled["progress"] == "cancelled"
    assert latest(cancelled)["status"] == "cancelled"
    assert cancelled["unfinished"] == [
        {"key": "check", "label": "一致性评审", "state": "cancelled", "reason": "任务已取消"}
    ]
    assert act(w, cancelled, "resume", expect=409)["error"]["code"] == "TEAM_TASK_CONFLICT"
    assert [event["action"] for event in cancelled["events"]] == [
        "created",
        "paused",
        "resumed",
        "prepared",
        "cancelled",
    ]
    assert calls == []


class Crash(BaseException):
    """Simulates the process stopping (not an ordinary error the coordinator records)."""


def test_restart_reuses_a_saved_result_and_marks_unknown_requests_interrupted(
    workflow, monkeypatch
):
    w = workflow
    target = freeze_manuscript(w)
    service = team(w)
    handler = service.registry.get("consistency")
    original = handler.send
    calls = transport(monkeypatch, reply(ONE))

    # 1. The process stops after the review result was saved but before the task knew it.
    def after_result(*args):
        original(*args)
        raise Crash

    task = prepare(w, create(w, target_id=target["id"]))
    attempt = latest(task)
    monkeypatch.setattr(handler, "send", after_result)
    with pytest.raises(Crash):
        service.send(
            w.chapter,
            task["id"],
            "check",
            SendRole(
                attempt_id=attempt["id"],
                expected_version=attempt["version"],
                approved_cost_upper=attempt["estimate"]["cost_upper"],
                idempotency_key="crash-after-1",
            ),
        )
    assert latest(detail(w, task))["status"] == "running" and len(calls) == 1
    assert service.recover_interrupted() == 1
    recovered = detail(w, task)
    assert latest(recovered)["status"] == "completed" and "未重发" in latest(recovered)["note"]
    assert recovered["progress"] == "completed" and len(calls) == 1
    assert service.recover_interrupted() == 0

    # 2. The process stops while the request is in flight: cost unknown, no resend.
    def mid_request(*args, **kwargs):
        calls.append(args)
        raise Crash

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", mid_request)
    monkeypatch.setattr(handler, "send", original)
    task = prepare(w, create(w, target_id=target["id"]))
    attempt = latest(task)
    with pytest.raises(Crash):
        service.send(
            w.chapter,
            task["id"],
            "check",
            SendRole(
                attempt_id=attempt["id"],
                expected_version=attempt["version"],
                approved_cost_upper=attempt["estimate"]["cost_upper"],
                idempotency_key="crash-mid-0001",
            ),
        )
    assert len(calls) == 2
    # Restart order as composed: usage ledger, reviews, then team tasks.
    w.app.state.usage_ledger_service.recover_interrupted()
    w.app.state.story_memory_service._repository.recover_interrupted()
    assert service.recover_interrupted() == 1
    view = detail(w, task)
    assert latest(view)["status"] == "interrupted" and "费用未明" in latest(view)["note"]
    assert view["unfinished"][0]["state"] == "interrupted"
    assert "未自动重发" in view["unfinished"][0]["reason"] and view["sendable"] == ["check"]
    assert len(calls) == 2
    # Retrying is an explicit new permission.
    monkeypatch.setattr(
        "aiwebnovel.model_gateway.service.generate_text",
        lambda *args, **kwargs: calls.append(args) or reply(),
    )
    finished = send(w, prepare(w, view))
    assert len(calls) == 3 and finished["progress"] == "completed"
    assert [item["status"] for item in role_of(finished)["attempts"]] == [
        "interrupted",
        "completed",
    ]


def test_existing_result_for_same_target_and_model_is_reused_without_a_request(
    workflow, monkeypatch
):
    w = workflow
    target = freeze_manuscript(w)
    calls = transport(monkeypatch, reply(ONE))
    review = w.client.post(
        w.base + "/memory/reviews",
        headers=w.headers,
        json={
            "source_revision": revision(w),
            "profile_id": "default-local",
            "target_id": target["id"],
        },
    ).json()
    sent = w.client.post(
        w.base + f"/memory/reviews/{review['id']}/send",
        headers=w.headers,
        json={"expected_version": review["version"]},
    )
    assert sent.status_code == 200 and len(calls) == 1
    task = create(w, target_id=target["id"])
    assert [item["ref"] for item in role_of(task)["reusable"]] == [review["id"]]
    bad = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/check/reuse",
        headers={**w.headers, "If-Match": f'"{task["version"]}"'},
        json={"source_ref": str(uuid4())},
    )
    assert bad.status_code == 409
    reused = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/check/reuse",
        headers={**w.headers, "If-Match": f'"{task["version"]}"'},
        json={"source_ref": review["id"]},
    )
    assert reused.status_code == 200, reused.text
    view = reused.json()
    assert role_of(view)["state"] == "reused" and latest(view)["reused_from"] == review["id"]
    assert latest(view)["cost"] is None and view["requests_sent"] == 0
    assert view["progress"] == "completed" and len(calls) == 1
    # Changing the text makes the reused conclusion no longer the current draft's.
    content = w.client.get(w.base + "/content")
    w.client.put(
        w.base + "/content",
        headers={**w.headers, "If-Match": content.headers["etag"]},
        json={"content": "新的雨。"},
    )
    later = detail(w, view)
    assert later["progress"] == "incomplete" and role_of(later)["result_stale"]
    assert later["target"]["status"] == "changed"
    assert "不再是当前稿" in later["unfinished"][0]["reason"]


class FakeRole:
    """A test-only handler that sends one request through the real metered gateway."""

    def __init__(self, kind, label, provider, fail=False):
        self.spec = RoleSpec(kind=kind, label=label, description="test")
        self._provider = provider
        self._fail = fail
        self.records: dict[str, RoleResult] = {}
        self.seen: list[RoleContext] = []
        self.lock = threading.Lock()

    def _model(self):
        return {
            "id": "default-local",
            "name": "本地模型",
            "kind": "local",
            "base_url": "http://127.0.0.1:18123",
            "model": "workflow-test",
            "max_output_tokens": 2048,
        }

    def prepare(self, context):
        ref = str(uuid4())
        with self.lock:
            self.records[ref] = RoleResult(ref=ref, state="ready", model=self._model())
        return PreparedCall(ref, context_model(context, self._model()))

    def messages(self, context, ref):
        return (GenerationMessage("system", self.spec.label), GenerationMessage("user", "稿"))

    def send(self, context, ref, cloud_consent):
        self.seen.append(context)
        model = self._model()
        snapshot = ModelSnapshot(**model)
        with usage_attribution(
            "story_review", ref, project_id=context.project_id, chapter_id=context.chapter_id
        ):
            self._provider(snapshot.id, self.messages(context, ref), 2048, snapshot)
        if self._fail:
            raise AIProviderTimeout
        with self.lock:
            self.records[ref] = RoleResult(
                ref=ref, state="completed", summary="0 条意见", findings=0
            )
        return self.records[ref]

    def read(self, context, ref):
        return self.records.get(ref, RoleResult(ref=ref, state="missing"))

    def reusable(self, context, model):
        return ()


def context_model(context, model: Mapping[str, object]):
    return dict(model)


def test_full_team_runs_only_independent_roles_together_and_names_shared_models(
    workflow, monkeypatch
):
    w = workflow
    service = team(w)
    profile = w.client.get("/api/v1/ai/models").json()
    local = next(item for item in profile["items"] if item["id"] == "default-local")
    assert local["model"] == "workflow-test"
    provider = w.app.state.story_memory_service._provider
    roles = {
        "character_causality": FakeRole("character_causality", "人物与因果", provider),
        "continuity": FakeRole("continuity", "连续性", provider, fail=True),
        "language_narrative": FakeRole("language_narrative", "语言叙事", provider),
        "chief_editor": FakeRole("chief_editor", "总编裁决", provider),
    }
    for handler in roles.values():
        # Replace the registered role of the same kind (P2-04 reviewers) with a test double.
        service.registry._handlers.pop(handler.spec.kind, None)
        handler._model = lambda local=local: {
            key: local[key]
            for key in ("id", "name", "kind", "base_url", "model", "max_output_tokens")
        }
        service.registry.register(handler)
    target = freeze_manuscript(w)
    replies = [reply(), reply(), reply()]
    lock = threading.Lock()
    calls = []

    def fake(profile, messages, *, api_key, max_output_tokens):
        with lock:
            calls.append(messages[0].content)
            return replies.pop()

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", fake)
    task = create(w, mode="full_team", target_id=target["id"])
    assert [item["key"] for item in task["roles"]] == [
        "character_causality",
        "continuity",
        "language_narrative",
        "chief_editor",
    ]
    assert role_of(task, "chief_editor")["depends_on"] == [
        "character_causality",
        "continuity",
        "language_narrative",
    ]
    # The server names which roles may go now; the chief editor waits for all three.
    assert task["sendable"] == ["character_causality", "continuity", "language_narrative"]
    assert role_of(task, "chief_editor")["state"] == "waiting"
    waiting = prepare(w, task, "chief_editor", expect=409)
    assert "等待依赖岗位完成" in waiting["error"]["details"]["reasons"][0]
    assert (
        "同一模型" in task["independence_note"] and "不是独立专家共识" in task["independence_note"]
    )
    assert task["models"][0]["roles"] == ["人物与因果", "连续性", "语言叙事", "总编裁决"]
    for key in ("character_causality", "continuity", "language_narrative"):
        task = prepare(w, task, key)
    # Independent roles are sent at the same time, each under its own permission.
    with ThreadPoolExecutor(3) as pool:
        results = list(
            pool.map(
                lambda key: send(w, task, key),
                ["character_causality", "continuity", "language_narrative"],
            )
        )
    assert len(results) == 3 and sorted(calls) == ["人物与因果", "语言叙事", "连续性"]
    view = detail(w, task)
    states = {item["key"]: item["state"] for item in view["roles"]}
    assert states == {
        "character_causality": "completed",
        "continuity": "timeout",
        "language_narrative": "completed",
        "chief_editor": "waiting",
    }
    # One failed reviewer keeps the chief editor waiting; nothing is marked as passed.
    assert view["progress"] == "incomplete" and view["sendable"] == ["continuity"]
    unfinished = {item["key"]: item["reason"] for item in view["unfinished"]}
    assert set(unfinished) == {"continuity", "chief_editor"}
    assert "连续性" in unfinished["chief_editor"]
    assert view["requests_sent"] == 3 and len(calls) == 3
    # After an explicit retry of the failed role, the chief editor sees all three results.
    roles["continuity"]._fail = False
    replies.extend([reply(), reply()])
    view = send(w, prepare(w, view, "continuity"), "continuity")
    assert view["sendable"] == ["chief_editor"]
    view = send(w, prepare(w, view, "chief_editor"), "chief_editor")
    seen = roles["chief_editor"].seen[-1]
    assert set(seen.dependencies) == {"character_causality", "continuity", "language_narrative"}
    assert seen.target_id == target["id"]
    assert view["progress"] == "completed" and view["requests_sent"] == 5 and len(calls) == 5


def test_rows_are_retained_and_migration_refuses_downgrade_with_tasks(workflow):
    w = workflow
    target = freeze_manuscript(w)
    task = create(w, target_id=target["id"])
    with closing(sqlite3.connect(w.db)) as connection:
        for sql in (
            "DELETE FROM team_tasks",
            "UPDATE team_tasks SET mode = 'full_team'",
            "UPDATE team_tasks SET chapter_id = 'x'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql)
    assert rows(w, "SELECT status, version FROM team_tasks") == [("active", task["version"])]


def test_migration_adds_team_tables_and_refuses_downgrade_with_rows(tmp_path):
    path = tmp_path / "team.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0037_add_review_targets").returncode == 0
    upgraded = _run_alembic(path, "upgrade", "0038_add_team_tasks")
    assert upgraded.returncode == 0, upgraded.stderr
    assert {row[0] for row in objects("SELECT name FROM sqlite_master WHERE type='trigger'")} >= {
        "trg_team_tasks_no_delete",
        "trg_team_tasks_fixed_identity",
        "trg_team_role_attempts_no_delete",
        "trg_team_role_attempts_fixed_identity",
    }
    down = _run_alembic(path, "downgrade", "0037_add_review_targets")
    assert down.returncode == 0, down.stderr
    assert objects("SELECT name FROM sqlite_master WHERE name LIKE 'team_%'") == []
    assert _run_alembic(path, "upgrade", "0038_add_team_tasks").returncode == 0
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO team_tasks VALUES "
            "('t', 'p', 'c', 'single_check', 'active', 1, 'key-0001', '', '', '{}')"
        )
        connection.commit()
    refused = _run_alembic(path, "downgrade", "0037_add_review_targets")
    assert refused.returncode != 0 and "Team tasks must be retained" in refused.stderr
    assert objects("SELECT count(*) FROM team_tasks") == [(1,)]
