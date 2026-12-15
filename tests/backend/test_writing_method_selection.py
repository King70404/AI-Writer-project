"""Per-method identity, whole-item budgets, actual trial and drafting messages."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.backend.ai_writing_support import CHAPTER, sources
from tests.backend.test_ai_workflow import TEXT, create_run, generate, workflow
from tests.backend.test_chapter_drafts import prepare, send
from tests.backend.test_chapter_planning import document, save
from tests.backend.test_legacy_ai_metering import legacy
from tests.backend.test_usage_ledger import real_provider, rows, transport
from tests.backend.test_writing_context_composition import rules

from aiwebnovel.ai_writing.application.models import GeneratedText, MethodSource
from aiwebnovel.ai_writing.errors import AIRequiredMethodsOverflow
from aiwebnovel.writing_studio.persistence.repository import SqlAlchemyWritingRepository

__all__ = ["workflow"]


def _long_rules():
    return [
        {
            "name": f"方法{i}",
            "instruction": f"仅第{i}条" + "场" * 983 + "已读到结尾",
            "applies_to": "白日追逐" * 25,
            "scene_tags": ["街道", "追逐"],
            "excludes": "静态回忆",
            "priority": 4,
        }
        for i in range(1, 9)
    ]


def _choice(version, index, required=False):
    return {
        "rule_version_id": version["id"],
        "method_id": version["rules"][index]["method_id"],
        "required": required,
    }


def _text(call):
    return "\n".join(message.content for message in call[1])


def test_eighth_method_alone_in_real_trial_both_workflows_and_legacy(workflow, monkeypatch):
    w = workflow
    real_provider(w)
    version = rules(w, rules=_long_rules())
    choice = _choice(version, 7, True)
    plan = save(w, writing_rule_revision_ids=[version["id"]], writing_method_selections=[choice])
    assert w.client.get(w.base + "/planning").json()["writing_method_selections"] == [choice]
    calls = transport(monkeypatch, *(GeneratedText(TEXT, "fake") for _ in range(7)))
    trial_url = f"/api/v1/projects/{w.project}/writing/method-trials"
    prepared = w.client.post(
        trial_url,
        headers=w.headers,
        json={
            "chapter_id": w.chapter,
            "manuscript_revision_id": w.client.get(w.base + "/content").json()[
                "current_revision_id"
            ],
            "plan_revision_id": plan["revision_id"],
            "rule_version_id": version["id"],
            "rule_index": 7,
            "scene_id": "quay",
            "profile_id": "default-local",
        },
    )
    assert prepared.status_code == 201, prepared.text
    trial = prepared.json()
    assert calls == []
    for slot in ("A", "B"):
        response = w.client.post(
            trial_url + f"/{trial['id']}/send",
            headers=w.headers,
            json={"slot": slot, "expected_version": trial["version"], "cloud_consent": False},
        )
        assert response.status_code == 200, response.text
        trial = response.json()
    with_rule = max(calls, key=lambda call: len(call[1]))
    trial_json = with_rule[1][-1].content.removeprefix("本次方法变量:")
    assert json.loads(trial_json)["rules"] == [_long_rules()[7]]
    assert sum("仅第8条" in _text(call) for call in calls) == 1
    continued = create_run(w)
    method = next(
        s for s in continued["context"]["manifest"]["sources"] if s["source"] == "writing_rules"
    )
    assert (
        method["text"] == trial_json and "第8条" in method["reason"] and "必用" in method["reason"]
    )
    generate(w, continued)
    generate(
        w,
        create_run(
            w,
            operation="rewrite",
            selected_text="雨",
            selection_start=0,
            selection_end=1,
            max_steps=1,
        ),
    )
    draft = prepare(w)
    assert draft["method_notes"] == [method["reason"]]
    assert trial_json in draft["next_request_preview"]
    send(w, draft)
    legacy(w, "continue", 200)
    legacy(w, "rewrite", 200, text="雨")
    assert len(calls) == 7
    for call in calls[2:]:
        assert _text(call).count(trial_json) == 1
    for call in calls:
        assert all(f"仅第{i}条" not in _text(call) for i in range(1, 8))
        assert version["id"] not in _text(call) and choice["method_id"] not in _text(call)


def test_reserve_required_methods_across_groups_and_never_send_partial_json(workflow):
    w = workflow
    first = rules(w, rules=_long_rules())
    second = rules(w, instruction="第二组方法" + "雨" * 980)
    save(
        w,
        writing_rule_revision_ids=[first["id"], second["id"]],
        writing_method_selections=[_choice(second, 0, True)],
    )
    run = create_run(w)
    items = [s for s in run["context"]["manifest"]["sources"] if s["source"] == "writing_rules"]
    assert len(items) == 2
    assert sum(len(item["text"]) for item in items) < 8000
    first_rules = json.loads(items[0]["text"])["rules"]
    assert first_rules == _long_rules()[: len(first_rules)] and 1 <= len(first_rules) < 8
    assert "第8条「方法8」" in items[0]["reason"] and "方法预算不足" in items[0]["reason"]
    assert "仅第8条" not in run["context"]["text"]
    assert (
        json.loads(items[1]["text"])["rules"][0]["instruction"] == second["rules"][0]["instruction"]
    )
    assert run["context"]["text"].index("仅第1条") < run["context"]["text"].index("第二组方法")
    assert w.calls == []


def test_impossible_required_set_blocks_before_generation_or_charging(workflow, monkeypatch):
    w = workflow
    calls = transport(monkeypatch)
    version = rules(w, rules=_long_rules())
    save(
        w,
        writing_rule_revision_ids=[version["id"]],
        writing_method_selections=[_choice(version, i, True) for i in range(8)],
    )
    for path, body in [
        ("/ai/runs", {}),
        (
            "/ai/runs",
            {
                "operation": "rewrite",
                "selected_text": "雨",
                "selection_start": 0,
                "selection_end": 1,
                "max_steps": 1,
            },
        ),
        ("/ai/drafts", {"profile_id": "default-local"}),
        ("/ai/continue", {}),
        ("/ai/rewrite", {"text": "雨"}),
    ]:
        response = w.client.post(w.base + path, headers=w.headers, json=body)
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "AI_REQUIRED_METHODS_OVERFLOW"
    assert w.calls == [] and calls == [] and rows(w) == []
    save(
        w,
        expected_version=1,
        writing_rule_revision_ids=[version["id"]],
        writing_method_selections=[_choice(version, 7, True)],
    )
    assert "仅第8条" in create_run(w)["context"]["text"]


def test_method_ids_survive_author_revision_reordering_and_reject_forged_selection(workflow):
    w = workflow
    first = rules(w, rules=_long_rules())
    foreign = rules(w)
    original = [rule["method_id"] for rule in first["rules"]]
    assert len(set(original)) == 8
    url = f"/api/v1/projects/{w.project}/writing/rules/{first['rule_id']}/versions"

    def revise(values):
        return w.client.post(
            url,
            headers=w.headers,
            json={"title": "重排", "rules": values, "confirmed": True, "expected_version": 1},
        )

    assert revise(foreign["rules"]).status_code == 422
    assert revise([first["rules"][0]] * 2).status_code == 422
    result = revise([{**first["rules"][7], "instruction": "修改后的第八条"}, first["rules"][0]])
    assert result.status_code == 201, result.text
    second = result.json()
    assert [item["method_id"] for item in second["rules"]] == [original[7], original[0]]
    for invalid in [
        [_choice(first, 7), _choice(first, 7, True)],
        [_choice(second, 0)],
        [{**_choice(first, 7), "method_id": foreign["rules"][0]["method_id"]}],
        [{**_choice(first, 7), "required": 1}],
    ]:
        response = w.client.put(
            w.base + "/planning",
            headers=w.headers,
            json=document(
                writing_rule_revision_ids=[first["id"]], writing_method_selections=invalid
            ),
        )
        assert response.status_code == 422, response.text
    save(w, writing_rule_revision_ids=[first["id"]], writing_method_selections=[_choice(first, 7)])
    text = create_run(w)["context"]["text"]
    assert "仅第8条" in text and "修改后的第八条" not in text


def test_old_rule_records_gain_deterministic_ids_without_rewriting_payload():
    payload = {
        "id": "revision1",
        "rule_id": "family",
        "project_id": "project",
        "version": 1,
        "title": "规则",
        "reference_id": None,
        "rules": _long_rules(),
        "created_at": "old",
    }
    record = SimpleNamespace(payload=payload)
    first = SqlAlchemyWritingRepository._rules(record)
    second = SqlAlchemyWritingRepository._rules(record)
    assert first == second and len({item.method_id for item in first.rules}) == 8
    assert all(item.method_id for item in first.rules)
    assert all("method_id" not in item for item in payload["rules"])


def test_outer_context_budget_cannot_slice_an_atomic_method(monkeypatch):
    fixture = sources()
    atomic = MethodSource(
        "writing_rules", (("rule", "revision"),), "测" * 550, "test", None, False, False
    )
    monkeypatch.setattr("aiwebnovel.ai_writing.application.context.CONTEXT_CHARACTER_BUDGET", 500)
    fixture.builder._extra_source_reader = lambda _: (atomic,)
    context = fixture.builder.build(CHAPTER)
    item = context.manifest.sources[2]
    assert not item.text and item.truncated and "上下文预算不足" in item.omitted_reason
    fixture.builder._extra_source_reader = lambda _: (replace(atomic, required=True),)
    with pytest.raises(AIRequiredMethodsOverflow):
        fixture.builder.build(CHAPTER)
