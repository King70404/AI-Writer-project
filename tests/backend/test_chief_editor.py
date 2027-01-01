"""P2-05 chief editor rulings and chapter/volume reviews over real migrated SQLite and HTTP.

Only the gateway transport is fake (``generate_text``): the composed, metered gateway,
strict budget, reservations, usage ledger and the team coordinator all run. No real or
paid model is called.

* Full team with a given review target: three reviewers, then the chief editor, who reads
  only its dependencies; every reviewer opinion is ruled once, duplicates are merged.
* Evidence, not votes: one opinion with evidence outweighs two without; two agreeing
  opinions without evidence cannot make a certain conflict.
* Requests for evidence, assumptions (reader expectation), chief-editor additions.
* Strict parse: a dropped opinion fails the whole reply, keeps the raw text, one request.
* Chapter-end review: a quiet chapter is not required to twist; reader pull is a
  hypothesis; the plan and volume outline reach the request; volume-end review likewise.
"""

import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import goal, revision, set_content
from tests.backend.test_team_tasks import latest, role_of

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.usage.attribution import current_usage_attribution

__all__ = ["workflow"]

KIND_OF = {
    "「人物与因果」": "character_causality",
    "「连续性」": "continuity",
    "「语言叙事」": "language_narrative",
    "「总编」": "chief_editor",
    "「章末评审」": "chapter_review",
    "「卷末评审」": "volume_review",
}
REVIEWERS = ("character_causality", "continuity", "language_narrative")

TEXT = (
    "渡口的雾还没散。\n"
    "阿青把船票塞进袖子，回头看了一眼。\n"
    "掌柜说那艘船昨夜就走了。\n"
    "她没有再问，只是把灯吹灭。\n"
    "河面上传来第二声锣。"
)


def gateway(monkeypatch, replies):
    calls = []

    def fake(profile, messages, *, api_key, max_output_tokens):
        kind = next(value for label, value in KIND_OF.items() if label in messages[0].content)
        calls.append((kind, messages, current_usage_attribution()))
        reply = replies[kind].pop(0)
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


def create(w, expect=201, **body):
    response = w.client.post(
        w.base + "/team-tasks",
        headers=w.headers,
        json={"idempotency_key": f"team-{uuid4().hex}", **body},
    )
    assert response.status_code == expect, response.text
    return response.json()


def prepare(w, task, key, expect=200):
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/{key}/prepare",
        headers={**w.headers, "If-Match": f'"{task["version"]}"'},
        json={},
    )
    assert response.status_code == expect, response.text
    return response.json()


def send(w, task, key, expect=200):
    attempt = latest(task, key)
    response = w.client.post(
        w.base + f"/team-tasks/{task['id']}/roles/{key}/send",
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


def run(w, task, key):
    return send(w, prepare(w, task, key), key)


def ruling(w, ref, chapter=None, expect=200):
    response = w.client.get(f"/api/v1/chapters/{chapter or w.chapter}/chief-rulings/{ref}")
    assert response.status_code == expect, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def review(w, ref, expect=200):
    response = w.client.get(w.base + f"/team-reviews/{ref}")
    assert response.status_code == expect, response.text
    return response.json()


def opinion(quote, aspect, judgement, evidence, nature="craft", **extra):
    return {
        "quote": quote,
        "occurrence": None,
        "aspect": aspect,
        "nature": nature,
        "judgement": judgement,
        "evidence": evidence,
        "impact": "影响理解",
        "suggestion": "按作者意图处理",
        "disposition": "revise",
        "uncertainty": "medium",
        "uncertainty_note": "",
        **extra,
    }


def rows(w, sql, *args):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql, args).fetchall()


SHIP = "掌柜说那艘船昨夜就走了。"
LAMP = "她没有再问，只是把灯吹灭。"
GONG = "河面上传来第二声锣。"
TICKET = "阿青把船票塞进袖子，回头看了一眼。"

REVIEWER_REPLIES = {
    # Two opinions without independent evidence (only the quoted sentence itself) say the
    # same thing about SHIP; another pair without evidence about LAMP.
    "character_causality": {
        "verdict": "issues",
        "summary": "人物岗",
        "opinions": [
            opinion(SHIP, "因果", "certain_conflict", [{"kind": "text", "quote": SHIP}]),
            opinion(LAMP, "选择", "certain_conflict", [{"kind": "text", "quote": LAMP}]),
            opinion(TICKET, "动机", "aesthetic", [{"kind": "text", "quote": TICKET}]),
        ],
    },
    "language_narrative": {
        "verdict": "issues",
        "summary": "语言岗",
        "opinions": [
            opinion(SHIP, "节奏", "certain_conflict", [{"kind": "text", "quote": SHIP}]),
            opinion(LAMP, "解释过度", "possible_risk", [{"kind": "text", "quote": LAMP}]),
        ],
    },
    # One opinion with independent evidence (another sentence of the draft) says SHIP is a
    # deliberate gap the second gong pays off; one claim with evidence about GONG; one
    # opinion the reviewer itself could not support.
    "continuity": {
        "verdict": "issues",
        "summary": "连续性岗",
        "opinions": [
            opinion(
                SHIP,
                "信息传播",
                "aesthetic",
                [{"kind": "text", "quote": "第二声锣"}],
                nature="author_gap",
                disposition="keep",
            ),
            opinion(
                GONG,
                "时间",
                "certain_conflict",
                [{"kind": "text", "quote": "雾还没散"}],
                nature="fact_conflict",
            ),
            opinion(
                TICKET,
                "资源",
                "possible_risk",
                [{"kind": "text", "quote": TICKET}],
                disposition="needs_evidence",
            ),
        ],
    },
}


def chief_reply(**changes):
    reply = {
        "summary": "按证据裁决",
        "rulings": [
            {
                # Minority with evidence wins: two unsupported opinions are rejected.
                "opinion_ids": [
                    "character_causality#1",
                    "language_narrative#1",
                    "continuity#1",
                ],
                "decision": "reject",
                "category": "aesthetic",
                "reason": "连续性岗有正文证据表明是有意留白，两条无据意见不采信",
            },
            {
                # The model tries to make two agreeing, unsupported opinions certain.
                "opinion_ids": ["character_causality#2", "language_narrative#2"],
                "decision": "accept",
                "category": "certain_conflict",
                "reason": "两个岗位都指出",
            },
            {
                "opinion_ids": ["continuity#2"],
                "decision": "accept",
                "category": "certain_conflict",
                "reason": "有正文证据",
            },
            {
                "opinion_ids": ["continuity#3"],
                "decision": "needs_evidence",
                "category": "possible_risk",
                "reason": "资源来源不明",
                "evidence_request": "请补充船票从何而来的前文",
            },
            {
                "opinion_ids": ["character_causality#3"],
                "decision": "author",
                "category": "aesthetic",
                "reason": "回头一眼能制造读者期待，属作者取舍",
            },
        ],
        "additions": [
            {
                "quote": GONG,
                "occurrence": None,
                "concern": "第一声锣没有出现",
                "category": "certain_conflict",
                "evidence_request": "请确认前文是否写过第一声锣",
            }
        ],
    }
    reply.update(changes)
    return reply


def reviewed_team(w, monkeypatch, chief_replies):
    set_content(w, w.chapter, TEXT)
    target = freeze(w)
    replies = {kind: [REVIEWER_REPLIES[kind]] for kind in REVIEWERS}
    replies["chief_editor"] = chief_replies
    calls = gateway(monkeypatch, replies)
    task = create(w, mode="full_team", target_id=target["id"])
    assert [item["key"] for item in task["roles"]] == [*REVIEWERS, "chief_editor"]
    # The chief editor waits for the three reviewers; preparing it now is refused.
    assert task["sendable"] == list(REVIEWERS)
    prepare(w, task, "chief_editor", expect=409)
    for key in REVIEWERS:
        task = run(w, task, key)
    assert len(calls) == 3 and task["sendable"] == ["chief_editor"]
    return task, calls


def test_full_team_rules_every_opinion_by_evidence_not_votes(workflow, monkeypatch):
    w = workflow
    task, calls = reviewed_team(w, monkeypatch, [chief_reply()])
    task = run(w, task, "chief_editor")
    assert len(calls) == 4
    kind, messages, attribution = calls[-1]
    ref = role_of(task, "chief_editor")["result_ref"]
    assert kind == "chief_editor" and attribution.operation == "chief_editor_review"
    assert attribution.task_id == ref
    sent = json.loads(messages[1].content)
    # The chief editor reads the reviewers' opinions with ids and server-judged strength.
    strengths = {item["id"]: item["evidence_strength"] for item in sent["reviewer_opinions"]}
    assert strengths == {
        "character_causality#1": "none",
        "character_causality#2": "none",
        "character_causality#3": "none",
        "continuity#1": "text",
        "continuity#2": "text",
        "continuity#3": "none",
        "language_narrative#1": "none",
        "language_narrative#2": "none",
    }
    assert '不给"通过"结论' in messages[0].content
    assert role_of(task, "chief_editor")["state"] == "completed"
    data = ruling(w, ref)
    assert data["target_text"] == TEXT
    assert data["status"] == "completed" and data["operation"] == "chief_editor_review"
    assert [item["role_label"] for item in data["reviewers"]] == [
        "人物与因果",
        "连续性",
        "语言叙事",
    ]
    first, votes, evidenced, needs, author = data["rulings"]
    # One opinion with evidence beats two without: merged, rejected, counted by evidence.
    assert first["merged"] and first["decision_label"] == "驳回"
    assert (first["evidenced"], first["unsupported"]) == (1, 2)
    assert [item["id"] for item in first["opinions"]] == [
        "character_causality#1",
        "language_narrative#1",
        "continuity#1",
    ]
    assert first["roles"] == ["人物与因果", "语言叙事", "连续性"]
    # Two agreeing opinions without evidence are not a certain conflict.
    assert votes["decision_label"] == "采信" and votes["category"] == "possible_risk"
    assert votes["model_category"] == "certain_conflict"
    assert any("票数不能代替证据" in note for note in votes["notes"])
    assert evidenced["category_label"] == "确定冲突" and evidenced["notes"] == []
    assert needs["decision_label"] == "要求补证" and "船票" in needs["evidence_request"]
    # Reader expectation is a hypothesis.
    assert author["decision_label"] == "留给作者" and author["assumption"]
    assert "假设" in author["assumption_note"]
    # A problem no reviewer raised is a chief-editor addition that asks for evidence.
    (addition,) = data["additions"]
    assert addition["decision_label"] == "要求补证" and addition["category"] == "possible_risk"
    assert any("总编新增" in note for note in addition["notes"])
    assert [item["paragraph"] for item in addition["locations"]] == [5]
    assert data["counts"]["merged"] == 2 and data["counts"]["additions"] == 1
    assert "不是通过结论" in data["note"] and "不是独立专家共识" in data["model_note"]
    assert "不代表稿件通过" in task["progress_note"]
    # Rulings are advice: the manuscript is unchanged.
    assert w.client.get(w.base + "/content").json()["content"] == TEXT
    # The reviewer record endpoint does not serve chief rulings, and vice versa.
    review(w, ref, expect=404)
    ruling(w, role_of(task, "continuity")["result_ref"], expect=404)
    ruling(w, ref, chapter="chp_01MAEWN1VM77KVSE2665HK2599", expect=404)


def test_dropped_opinion_fails_strictly_keeps_raw_reply_and_manual_retry_is_new(
    workflow, monkeypatch
):
    w = workflow
    incomplete = chief_reply()
    incomplete["rulings"] = incomplete["rulings"][:-1]  # character_causality#3 never ruled
    task, calls = reviewed_team(w, monkeypatch, [incomplete, chief_reply()])
    failed = run(w, task, "chief_editor")
    attempt = latest(failed, "chief_editor")
    assert attempt["status"] == "failed" and attempt["error"] == "TeamReviewOutputInvalid"
    assert len(calls) == 4  # one request, never retried automatically
    data = ruling(w, attempt["ref"])
    assert data["status"] == "failed" and data["rulings"] == []
    assert json.loads(data["raw_reply"])["summary"] == "按证据裁决"
    service = w.app.state.story_memory_service.chief_editor
    with pytest.raises(Exception) as refused:
        service.send(w.chapter, attempt["ref"], False)
    assert type(refused.value).__name__ == "TeamReviewConflict" and len(calls) == 4
    retried = run(w, failed, "chief_editor")
    assert latest(retried, "chief_editor")["ref"] != attempt["ref"]
    assert role_of(retried, "chief_editor")["state"] == "completed" and len(calls) == 5


@pytest.mark.parametrize(
    "broken",
    [
        {"rulings": [{**chief_reply()["rulings"][0], "opinion_ids": ["continuity#9"]}]},
        {"rulings": [{**chief_reply()["rulings"][3], "evidence_request": ""}]},
        {"additions": [{**chief_reply()["additions"][0], "quote": "稿里没有这句"}]},
        {"verdict": "pass"},
    ],
)
def test_unknown_ids_missing_evidence_requests_and_pass_verdicts_are_refused(
    workflow, monkeypatch, broken
):
    w = workflow
    task, calls = reviewed_team(w, monkeypatch, [chief_reply(**broken)])
    failed = run(w, task, "chief_editor")
    assert latest(failed, "chief_editor")["error"] == "TeamReviewOutputInvalid"
    assert len(calls) == 4


# ---------------------------------------------------------------------------- arc reviews

QUIET = "夜里没有人说话。\n阿青把灯吹灭，靠着船舷睡了。"


def single(w, kind):
    target = freeze(w)
    task = create(w, mode="single_check", check_kind=kind, target_id=target["id"])
    return run(w, task, "check")


def test_chapter_review_lets_quiet_chapters_close_and_marks_reader_pull_as_assumption(
    workflow, monkeypatch
):
    w = workflow
    goal(w, title="阿青夺回渡口", conflict="船帮封锁渡口")
    set_content(w, w.chapter, QUIET)
    reply = {
        "verdict": "issues",
        "summary": "安静收束",
        "pacing": "quiet",
        "opinions": [
            opinion(
                "夜里没有人说话。",
                "紧张与舒缓",
                "certain_conflict",
                [{"kind": "text", "quote": "靠着船舷睡了"}],
                suggestion="结尾加一个反转",
            ),
            opinion(
                "阿青把灯吹灭，靠着船舷睡了。",
                "追读理由",
                "certain_conflict",
                [{"kind": "text", "quote": "夜里没有人说话"}],
            ),
            opinion(
                "阿青把灯吹灭，靠着船舷睡了。",
                "伏笔兑现",
                "possible_risk",
                [{"kind": "material", "quote": "阿青夺回渡口"}],
            ),
        ],
    }
    calls = gateway(monkeypatch, {"chapter_review": [reply, "不是 JSON"]})
    done = single(w, "chapter_review")
    assert len(calls) == 1 and calls[0][2].operation == "chapter_review"
    system, user = calls[0][1][0].content, calls[0][1][1].content
    assert "安静章节可以合理收束" in system and "假设" in system
    # Volume outline and book plan (P1-06) reach the request, labelled as such.
    assert "本卷: 测试卷" in user and "← 本章" in user and "(卷末)" in user
    assert "阿青夺回渡口" in user and "船帮封锁渡口" in user
    data = review(w, role_of(done, "check")["result_ref"])
    assert data["label"] == "章末评审" and data["pacing_label"] == "安静/收束"
    assert {item["source"] for item in data["material"]} >= {"volume_outline", "book_plan"}
    quiet, pull, thread = data["opinions"]
    # A quiet chapter is not required to twist: never a certain conflict, only taste.
    assert quiet["judgement_label"] == "审美建议"
    assert any("不要求每章反转" in note for note in quiet["notes"])
    # Reader pull is a hypothesis, never a certain conflict.
    assert pull["assumption"] and pull["judgement"] != "certain_conflict"
    assert thread["judgement_label"] == "可能风险" and thread["notes"] == []
    # A reply without the pacing reading fails strictly and keeps the raw text.
    failed = single(w, "chapter_review")
    attempt = latest(failed)
    assert attempt["error"] == "TeamReviewOutputInvalid" and len(calls) == 2
    assert review(w, attempt["ref"])["raw_reply"] == "不是 JSON"


def test_volume_review_uses_its_own_operation_and_full_volume_outline(workflow, monkeypatch):
    w = workflow
    reply = {
        "verdict": "insufficient_evidence",
        "summary": "缺卷摘要",
        "pacing": "climax",
        "opinions": [],
    }
    calls = gateway(monkeypatch, {"volume_review": [reply]})
    done = single(w, "volume_review")
    assert calls[0][2].operation == "volume_review"
    assert "「卷末评审」" in calls[0][1][0].content
    data = review(w, role_of(done, "check")["result_ref"])
    assert data["verdict_label"] == "证据不足" and data["pacing_label"] == "高潮"
    assert rows(w, "SELECT operation FROM model_usage_attempts") == [("volume_review",)]


# ---------------------------------------------------------------------------- migration


def test_migration_extends_review_kinds_and_operations_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "chief.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0040_add_team_reviews").returncode == 0
    triggers = sorted(objects("SELECT name FROM sqlite_master WHERE type='trigger'"))
    upgraded = _run_alembic(path, "upgrade", "0041_add_chief_editor")
    assert upgraded.returncode == 0, upgraded.stderr
    # No new table or trigger: the team review triggers survive the table rebuild.
    assert sorted(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
    table = objects("SELECT sql FROM sqlite_master WHERE name='team_reviews'")[0][0]
    assert "'chief_editor'" in table and "'volume_review'" in table
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'chief_editor_review'" in ledger and "'chapter_review'" in ledger
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO team_reviews VALUES ('r', 'p', 'c', 'chief_editor', 1, '', '', '{}')"
        )
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM team_reviews")
    refused = _run_alembic(path, "downgrade", "0040_add_team_reviews")
    assert refused.returncode != 0 and "must be retained" in refused.stderr
    assert objects("SELECT count(*) FROM team_reviews") == [(1,)]
    other = tmp_path / "empty.sqlite3"
    path = other
    assert _run_alembic(path, "upgrade", "0041_add_chief_editor").returncode == 0
    down = _run_alembic(path, "downgrade", "0040_add_team_reviews")
    assert down.returncode == 0, down.stderr
    table = objects("SELECT sql FROM sqlite_master WHERE name='team_reviews'")[0][0]
    assert "'chief_editor'" not in table
    assert sorted(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
