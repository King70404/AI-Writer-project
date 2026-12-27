"""P2-04 three independent reviewers over real migrated SQLite and HTTP.

Only the gateway transport is fake (``generate_text``): the composed, metered gateway,
strict budget, reservation and usage ledger all run. No real or paid model is called.

Acceptance cases (LONGFORM_CREATION_ACCEPTANCE):

* E: the younger brother believes their father died of illness while the brother lied;
  reviewers keep a deliberate lie, a character's misbelief, an author's gap and a real
  fact conflict apart, each with verbatim quotes and evidence.
* L: one sentence repeated 20 times in the reviewed draft; every repeat is located, the
  structure statistics stay clues (never a certain conflict on their own) and the reviewer
  may suggest keeping the repetition.
"""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_material_selection import brothers
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import revision, set_content
from tests.backend.test_team_tasks import latest, role_of

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.usage.attribution import current_usage_attribution

__all__ = ["brothers", "workflow"]

LABEL_OF = {
    "人物与因果": "character_causality",
    "连续性": "continuity",
    "语言叙事": "language_narrative",
}


def chapter_view(w, chapter):
    return SimpleNamespace(**{**vars(w), "base": f"/api/v1/chapters/{chapter}", "chapter": chapter})


def gateway(monkeypatch, replies):
    """Fake transport: answers each role from ``replies[kind]`` (a list, popped in order)."""
    calls = []

    def fake(profile, messages, *, api_key, max_output_tokens):
        kind = next(
            value for label, value in LABEL_OF.items() if f"「{label}」" in messages[0].content
        )
        calls.append((kind, messages, current_usage_attribution()))
        reply = replies[kind].pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return GeneratedText(
            reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False),
            "workflow-test",
        )

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", fake)
    return calls


def freeze(w):
    response = w.client.post(
        w.base + "/review-targets",
        headers=w.headers,
        json={"expected_revision_id": revision(w, w.chapter), "kind": "manuscript"},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def check(w, kind, target, expect=201):
    response = w.client.post(
        w.base + "/team-tasks",
        headers=w.headers,
        json={
            "mode": "single_check",
            "check_kind": kind,
            "target_id": target["id"],
            "idempotency_key": f"team-{uuid4().hex}",
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


def prepare(w, task, expect=200):
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/check/prepare",
        headers={**w.headers, "If-Match": f'"{task["version"]}"'},
        json={},
    )
    assert response.status_code == expect, response.text
    return response.json()


def send(w, task, expect=200):
    attempt = latest(task)
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/check/send",
        headers=w.headers,
        json={
            "attempt_id": attempt["id"],
            "expected_version": attempt["version"],
            "idempotency_key": f"send-{uuid4().hex}",
            "approved_cost_upper": (attempt["estimate"] or {}).get("cost_upper"),
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


def review(w, ref, chapter=None, expect=200):
    response = w.client.get(f"/api/v1/chapters/{chapter or w.chapter}/team-reviews/{ref}")
    assert response.status_code == expect, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def run(w, kind, target):
    task = prepare(w, check(w, kind, target))
    return send(w, task)


def opinion(quote, nature, judgement, evidence, aspect, disposition="revise", **extra):
    return {
        "quote": quote,
        "occurrence": None,
        "aspect": aspect,
        "nature": nature,
        "judgement": judgement,
        "evidence": evidence,
        "impact": "影响读者判断",
        "suggestion": "按作者意图处理",
        "disposition": disposition,
        "uncertainty": "medium",
        "uncertainty_note": "资料有限",
        **extra,
    }


def rows(w, sql, *args):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql, args).fetchall()


# ---------------------------------------------------------------------------- E


def confirm_fact(w, chapter, title, text, quote):
    base = f"/api/v1/chapters/{chapter}"
    memory = w.client.get(base + "/memory").json()
    created = w.client.post(
        base + "/memory/facts",
        headers=w.headers,
        json={
            "expected_version": 0,
            "source_revision": memory["source_revision"],
            "title": title,
            "text": text,
            "quote": quote,
            "status": "pending",
        },
    )
    assert created.status_code == 201, created.text
    fact = created.json()
    confirmed = w.client.put(
        base + f"/memory/facts/{fact['id']}",
        headers=w.headers,
        json={
            **{key: fact[key] for key in ("title", "text", "quote", "source_revision")},
            "expected_version": fact["version"],
            "status": "confirmed",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def test_e_lie_misbelief_gap_and_fact_conflict_are_marked_apart_by_independent_roles(
    brothers, monkeypatch
):
    b = brothers
    fact = confirm_fact(b.w, b.c1, "父亲下葬", "父亲已于三日前下葬", "哥哥说父亲病故了")
    set_content(
        b.w,
        b.c3,
        "弟弟在灵堂前跪着，想起哥哥那晚的话。哥哥说父亲是病死的。弟弟信了。"
        "父亲明日才下葬。灵前那盏灯是谁点的，没有人说。",
    )
    w = chapter_view(b.w, b.c3)
    target = freeze(w)
    character = {
        "verdict": "issues",
        "summary": "人物岗-独有摘要",
        "opinions": [
            opinion(
                "哥哥说父亲是病死的。",
                "deliberate_lie",
                "possible_risk",
                [{"kind": "material", "quote": "父亲被哥哥毒杀"}],
                "动机",
                disposition="keep",
            ),
            opinion(
                "弟弟信了。",
                "character_misbelief",
                "aesthetic",
                [{"kind": "material", "quote": "父亲病故"}],
                "选择",
                disposition="keep",
            ),
        ],
    }
    continuity = {
        "verdict": "issues",
        "summary": "连续性岗-独有摘要",
        "opinions": [
            opinion(
                "父亲明日才下葬。",
                "fact_conflict",
                "certain_conflict",
                [{"kind": "fact", "fact_id": fact["id"]}, {"kind": "text", "quote": "明日才下葬"}],
                "时间",
            ),
            opinion(
                "灵前那盏灯是谁点的，没有人说。",
                "author_gap",
                "aesthetic",
                [{"kind": "text", "quote": "没有人说"}],
                "信息传播",
                disposition="keep",
            ),
        ],
    }
    language = {"verdict": "no_issues", "summary": "语言岗-独有摘要", "opinions": []}
    calls = gateway(
        monkeypatch,
        {
            "character_causality": [character],
            "continuity": [continuity],
            "language_narrative": [language],
        },
    )
    views = {
        kind: run(w, kind, target)
        for kind in ("character_causality", "language_narrative", "continuity")
    }
    assert [call[0] for call in calls] == [
        "character_causality",
        "language_narrative",
        "continuity",
    ]
    # Each role sends one request under its own usage operation, with its own record id.
    for kind, _messages, attribution in calls:
        ref = role_of(views[kind], "check")["result_ref"]
        assert attribution.task_id == ref
        assert (
            attribution.operation
            == {
                "character_causality": "character_review",
                "continuity": "continuity_review",
                "language_narrative": "language_review",
            }[kind]
        )
    requests = {kind: messages[1].content for kind, messages, _ in calls}
    # Independence: no request contains another role's opinion (the last one sent included).
    for content in requests.values():
        for other in ("人物岗-独有摘要", "连续性岗-独有摘要", "语言岗-独有摘要"):
            assert other not in content
        assert "哥哥说父亲是病死的" in content
    # Material is split by role: the character and continuity roles see the marked truth
    # and confirmed facts; the language role gets neither the truth nor the facts.
    assert "毒杀" in requests["character_causality"] and "误信" in requests["character_causality"]
    assert fact["id"] in requests["continuity"] and "毒杀" in requests["continuity"]
    assert "毒杀" not in requests["language_narrative"]
    assert "confirmed_facts" not in requests["language_narrative"]
    assert "structure_stats" in requests["language_narrative"]
    first = review(w, role_of(views["character_causality"], "check")["result_ref"])
    assert first["verdict"] == "issues" and first["operation"] == "character_review"
    assert [
        (item["nature_label"], item["judgement_label"], item["disposition_label"])
        for item in first["opinions"]
    ] == [
        ("故意谎言", "可能风险", "建议保留"),
        ("角色误信", "审美建议", "建议保留"),
    ]
    assert first["opinions"][0]["locations"][0]["paragraph"] == 1
    assert {item["source"] for item in first["material"]} >= {"character_knowledge"}
    second = review(w, role_of(views["continuity"], "check")["result_ref"])
    assert [(item["nature_label"], item["judgement_label"]) for item in second["opinions"]] == [
        ("事实冲突", "确定冲突"),
        ("作者留白", "审美建议"),
    ]
    assert second["opinions"][0]["evidence"][0]["fact_id"] == fact["id"]
    assert fact["id"] in second["fact_ids"]
    third = review(w, role_of(views["language_narrative"], "check")["result_ref"])
    assert third["verdict_label"] == "无问题" and third["opinions"] == []
    assert third["fact_ids"] == [] and "只作线索" in third["stats_note"]
    # Opinions are records: nothing in the manuscript or facts changed.
    content = w.client.get(w.base + "/content").json()["content"]
    assert "父亲明日才下葬" in content
    task = w.client.get(w.base + f"/team-tasks/{views['continuity']['id']}").json()
    assert "不代表稿件通过" in task["progress_note"]


# ---------------------------------------------------------------------------- L

LINE = "他又抬手摸了摸腰间的刀。"


def test_l_twenty_repeats_located_stats_are_clues_and_may_be_kept(workflow, monkeypatch):
    w = workflow
    set_content(w, w.chapter, "\n".join([f"第{n}回，风起。{LINE}" for n in range(1, 21)]))
    target = freeze(w)
    reply = {
        "verdict": "issues",
        "summary": "重复动作",
        "opinions": [
            opinion(
                LINE,
                "craft",
                "certain_conflict",
                [{"kind": "stats", "quote": LINE}],
                "重复动作",
                disposition="keep",
            ),
            opinion(
                LINE,
                "craft",
                "possible_risk",
                [{"kind": "text", "quote": LINE}],
                "节奏",
                occurrence=3,
            ),
        ],
    }
    calls = gateway(monkeypatch, {"language_narrative": [reply]})
    view = run(w, "language_narrative", target)
    assert len(calls) == 1
    assert '"repeated_sentence"' in calls[0][1][1].content and "只作线索" in calls[0][1][1].content
    data = review(w, role_of(view, "check")["result_ref"])
    repeated = next(item for item in data["stats"] if item["kind"] == "repeated_sentence")
    assert repeated["text"] == LINE and repeated["count"] == 20 and len(repeated["locations"]) == 20
    first, second = data["opinions"]
    # Every repeat is located, with its paragraph; statistics alone are never certain.
    assert len(first["locations"]) == 20
    assert [item["paragraph"] for item in first["locations"]] == list(range(1, 21))
    assert first["judgement"] == "possible_risk" and first["downgraded"]
    assert "结构统计" in first["downgrade_note"] and first["disposition_label"] == "建议保留"
    assert [item["occurrence"] for item in second["locations"]] == [3] and not second["downgraded"]
    assert role_of(view, "check")["state"] == "completed"


# ---------------------------------------------------------------------------- verdicts, failures


def test_no_issues_insufficient_evidence_and_strict_parse_failure_keeps_raw_reply(
    workflow, monkeypatch
):
    w = workflow
    target = freeze(w)
    calls = gateway(
        monkeypatch,
        {
            "continuity": [
                {"verdict": "insufficient_evidence", "summary": "资料不足", "opinions": []}
            ],
            "character_causality": [
                "这不是 JSON，只是一段闲聊。",
                {"verdict": "no_issues", "summary": "无", "opinions": []},
            ],
            "language_narrative": [
                {
                    "verdict": "issues",
                    "summary": "引文不在稿中",
                    "opinions": [
                        opinion(
                            "稿里没有这句。",
                            "craft",
                            "aesthetic",
                            [{"kind": "text", "quote": "雨"}],
                            "节奏",
                        )
                    ],
                }
            ],
        },
    )
    done = run(w, "continuity", target)
    assert review(w, role_of(done, "check")["result_ref"])["verdict_label"] == "证据不足"
    failed = run(w, "character_causality", target)
    attempt = latest(failed)
    assert attempt["status"] == "failed" and attempt["error"] == "TeamReviewOutputInvalid"
    assert len(calls) == 2  # one request, never retried automatically
    record = review(w, attempt["ref"])
    assert record["status"] == "failed" and record["raw_reply"] == "这不是 JSON，只是一段闲聊。"
    assert record["opinions"] == [] and not record["raw_reply_truncated"]
    # The same record is never sent twice; a manual retry prepares a new record.
    service = w.app.state.story_memory_service.team_reviews
    with pytest.raises(Exception, match="") as refused:
        service.send(w.chapter, attempt["ref"], False)
    assert type(refused.value).__name__ == "TeamReviewConflict" and len(calls) == 2
    retried = send(w, prepare(w, failed))
    assert (
        latest(retried)["ref"] != attempt["ref"]
        and role_of(retried, "check")["state"] == "completed"
    )
    assert len(calls) == 3
    quoted = run(w, "language_narrative", target)
    assert latest(quoted)["error"] == "TeamReviewOutputInvalid"
    assert "稿里没有这句" in review(w, latest(quoted)["ref"])["raw_reply"]
    # The record view is per chapter and read only.
    review(w, attempt["ref"], chapter="chp_01MAEWN1VM77KVSE2665HK2599", expect=404)
    review(w, str(uuid4()), expect=404)


def test_three_roles_send_concurrently_and_ledger_uses_their_own_operations(workflow, monkeypatch):
    w = workflow
    target = freeze(w)
    clean = {"verdict": "no_issues", "summary": "无", "opinions": []}
    calls = gateway(
        monkeypatch,
        {
            "character_causality": [clean],
            "continuity": [dict(clean)],
            "language_narrative": [dict(clean)],
        },
    )
    tasks = [
        prepare(w, check(w, kind, target))
        for kind in ("character_causality", "continuity", "language_narrative")
    ]
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda task: send(w, task), tasks))
    assert all(role_of(item, "check")["state"] == "completed" for item in results)
    assert sorted(call[0] for call in calls) == [
        "character_causality",
        "continuity",
        "language_narrative",
    ]
    assert sorted(row[0] for row in rows(w, "SELECT operation FROM model_usage_attempts")) == [
        "character_review",
        "continuity_review",
        "language_review",
    ]
    # A completed result for the same target and model may be reused without a request.
    again = check(w, "continuity", target)
    reusable = role_of(again, "check")["reusable"]
    assert [item["ref"] for item in reusable] == [role_of(results[1], "check")["result_ref"]]


def test_full_team_with_drafter_reviewers_and_chief_editor_is_complete(workflow):
    w = workflow
    options = w.client.get(w.base + "/team-tasks/options").json()
    full = next(item for item in options["modes"] if item["mode"] == "full_team")
    available = {item["kind"]: item["available"] for item in full["roles"]}
    assert available["character_causality"] and available["continuity"]
    # Integration A: drafter (P2-03) and chief editor (P2-05) are registered as well.
    assert available["language_narrative"] and available["chief_editor"]
    assert available["drafter"] and full["missing"] == []
    # Without a target the plan starts with the drafter (end to end: test_team_full_flow).
    response = w.client.post(
        w.base + "/team-tasks",
        headers=w.headers,
        json={"mode": "full_team", "idempotency_key": "team-full-0000"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["roles"][0]["key"] == "drafter"
    target = freeze(w)
    response = w.client.post(
        w.base + "/team-tasks",
        headers=w.headers,
        json={"mode": "full_team", "target_id": target["id"], "idempotency_key": "team-full-0001"},
    )
    assert response.status_code == 201, response.text
    assert "drafter" not in [item["key"] for item in response.json()["roles"]]


def test_restart_marks_in_flight_reviews_interrupted_without_resending(workflow, monkeypatch):
    w = workflow
    target = freeze(w)
    calls = gateway(monkeypatch, {"continuity": []})
    task = prepare(w, check(w, "continuity", target))
    ref = latest(task)["ref"]
    service = w.app.state.story_memory_service.team_reviews
    team = w.app.state.story_memory_service.team_tasks
    row = service.record(w.chapter, ref)
    row.payload["status"] = "running"
    row.payload["attempts"] = 1
    service._store.save(row, row.version)

    def claim(task_row, attempts, _):
        attempts[0].status = "running"

    team._store.mutate(w.chapter, task["id"], claim)
    assert service.recover() == 1
    assert team.recover_interrupted() == 1
    view = w.client.get(w.base + f"/team-tasks/{task['id']}").json()
    assert latest(view)["status"] == "interrupted" and calls == []
    assert review(w, ref)["status"] == "interrupted"


def test_records_are_retained_and_identity_is_fixed(workflow, monkeypatch):
    w = workflow
    target = freeze(w)
    gateway(monkeypatch, {})
    prepare(w, check(w, "language_narrative", target))
    with closing(sqlite3.connect(w.db)) as connection:
        for sql in (
            "DELETE FROM team_reviews",
            "UPDATE team_reviews SET kind = 'continuity'",
            "UPDATE team_reviews SET chapter_id = 'x'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql)


def test_migration_adds_reviews_and_operations_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "reviews.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0038_add_team_tasks").returncode == 0
    triggers = len(objects("SELECT name FROM sqlite_master WHERE type='trigger'"))
    upgraded = _run_alembic(path, "upgrade", "0040_add_team_reviews")
    assert upgraded.returncode == 0, upgraded.stderr
    names = {row[0] for row in objects("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"trg_team_reviews_no_delete", "trg_team_reviews_fixed_identity"} <= names
    assert len(names) == triggers + 2
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'character_review'" in ledger and "'language_review'" in ledger
    down = _run_alembic(path, "downgrade", "0038_add_team_tasks")
    assert down.returncode == 0, down.stderr
    assert objects("SELECT name FROM sqlite_master WHERE name='team_reviews'") == []
    assert len(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
    assert _run_alembic(path, "upgrade", "0040_add_team_reviews").returncode == 0
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO team_reviews VALUES ('r', 'p', 'c', 'continuity', 1, '', '', '{}')"
        )
        connection.commit()
    refused = _run_alembic(path, "downgrade", "0038_add_team_tasks")
    assert refused.returncode != 0 and "Team reviews must be retained" in refused.stderr
    assert objects("SELECT count(*) FROM team_reviews") == [(1,)]
