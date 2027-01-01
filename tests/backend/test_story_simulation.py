"""P1-05 "推演关键选择" over real migrated SQLite and HTTP; only the outgoing transport is fake.

Story experiment 2 of LONGFORM_CREATION_ACCEPTANCE: two people should sign an agreement.
甲 urgently needs to pay a debt, 乙 fears the ledger becoming public, 丙 promised to keep a
family secret. Each character is simulated only from what that character can reach; the
options are candidates; changing a character's interests changes the request and blocks
the stale one; only the option the author adopts is written, into one scene's goal.
"""

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_candidate_edits_budget import put_budget
from tests.backend.test_chapter_planning import document
from tests.backend.test_material_selection import event, proposition, stance
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import (
    add_chapter,
    api,
    character,
    project_path,
    set_content,
    state,
    volume_of,
)
from tests.backend.test_usage_ledger import transport, usage

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.story_control.simulation import option_issues, parse_output
from aiwebnovel.story_control.simulation_models import Simulation, SimulationOutputInvalid

__all__ = ["workflow"]


# ---------------------------------------------------------------------------- helpers


def base(w):
    return f"/api/v1{project_path(w)}/story-simulations"


def prepare(w, expect=201, **values):
    body = {"profile_id": "default-local", "mode": "situation", **values}
    response = w.client.post(base(w), headers=w.headers, json=body)
    assert response.status_code == expect, response.text
    assert response.headers["cache-control"] == "no-store"
    if expect == 201:
        assert response.headers["etag"] == '"1"'
    return response.json()


def call(w, method, path, simulation, body=None, expect=200, version=None):
    headers = {**w.headers, "If-Match": f'"{version or simulation["version"]}"'}
    response = getattr(w.client, method)(
        f"{base(w)}/{simulation['id']}{path}",
        headers=headers,
        **({} if body is None else {"json": body}),
    )
    assert response.status_code == expect, response.text
    if expect < 300:
        assert response.headers["etag"] == f'"{response.json()["version"]}"'
    return response.json()


def send(w, simulation, expect=200, **values):
    return call(w, "post", "/send", simulation, {"cloud_consent": False, **values}, expect)


def count(w, table):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def story_rows(w):
    return (
        count(w, "story_control_revisions"),
        count(w, "story_knowledge_revisions"),
        count(w, "character_trait_revisions"),
        count(w, "story_memory_revisions"),
    )


def frozen(simulation, character_id):
    return next(item for item in simulation["characters"] if item["character_id"] == character_id)


def frozen_text(simulation, character_id):
    return "\n".join(item["text"] for item in frozen(simulation, character_id)["items"])


def keys(simulation, character_id):
    return [item["key"] for item in frozen(simulation, character_id)["items"]]


def omitted(simulation, character_id):
    return {
        item["key"]: item["reason"]
        for item in frozen(simulation, character_id)["manifest"]["items"]
        if item["decision"] == "omitted"
    }


def option(title, actions, **values):
    return {"title": title, "actions": actions, **values}


def action(character_id, text, basis=(), prerequisites=(), motive=""):
    return {
        "character_id": character_id,
        "action": text,
        "motive": motive,
        "basis": list(basis),
        "prerequisites": list(prerequisites),
    }


def reply(*options, summary="推演", quiet=False):
    return GeneratedText(
        json.dumps(
            {"summary": summary, "quiet": quiet, "options": list(options)}, ensure_ascii=False
        ),
        "fake",
    )


@pytest.fixture
def agreement(workflow):
    w = workflow
    volume = volume_of(w)
    c1 = w.chapter
    set_content(w, c1, "甲在赌坊输光了盘缠。乙连夜查看账本。丙在灯下答应母亲。")
    c2 = add_chapter(w, volume, "茶楼签约", 2, "")
    a = character(w, name="甲")
    b = character(w, name="乙")
    c = character(w, name="丙")
    debt_event = event(w, title="甲欠下赌债", chapter_id=c1, character_ids=[a])
    audit = event(w, title="乙核对账本", chapter_id=c1, character_ids=[b])
    vow = event(w, title="丙许诺保密", chapter_id=c1, character_ids=[c])
    talk = event(
        w,
        title="三人茶楼谈签约",
        chapter_id=c2,
        character_ids=[a, b, c],
        viewpoint_character_id=a,
        after_event_ids=[debt_event["id"], audit["id"], vow["id"]],
    )
    debt = state(
        w,
        character_id=a,
        attribute="resource",
        label="赌债",
        value="欠赌坊三百两，三日内必须还清",
        start_event_id=debt_event["id"],
    )
    promise = state(
        w,
        character_id=c,
        attribute="promise",
        label="替家人保密",
        value="答应母亲不让外人知道妹妹的婚约",
        start_event_id=vow["id"],
    )
    fear = w.client.post(
        f"/api/v1{project_path(w)}/character-traits/{b}",
        headers=w.headers,
        json={"fear": "账本被公开", "desire": "保住管事的位置"},
    )
    assert fear.status_code == 201, fear.text
    ledger = proposition(w, text="乙挪用了公款", truth="true")
    knows = stance(
        w,
        proposition_id=ledger["id"],
        holder="character",
        character_id=b,
        attitude="aware",
        channel="witnessed",
        start_event_id=audit["id"],
    )
    planned = w.client.put(
        f"/api/v1/chapters/{c2}/planning",
        headers=w.headers,
        json=document(
            scenes=[
                {
                    "id": "sign",
                    "title": "签约",
                    "setting": "茶楼雅间",
                    "character_ids": [a, b, c],
                    "beats": [{"id": "talk", "action": "三人谈条件", "change": "是否签字"}],
                    "goal": {"opening_situation": "三人在茶楼对坐，协议摆在桌上"},
                }
            ]
        ),
    )
    assert planned.status_code == 200, planned.text
    return SimpleNamespace(
        w=w,
        c1=c1,
        c2=c2,
        a=a,
        b=b,
        c=c,
        debt=debt,
        promise=promise,
        ledger=ledger,
        knows=knows,
        talk=talk["id"],
        audit=audit["id"],
        plan=planned.json(),
    )


def scene_version(w, chapter):
    plan = w.client.get(f"/api/v1/chapters/{chapter}/planning").json()
    return plan, plan["scene_versions"]["sign"]


# ---------------------------------------------------------------------------- preparation


def test_each_character_gets_only_their_reach_and_preparation_sends_nothing(agreement, monkeypatch):
    s, w = agreement, agreement.w
    calls = transport(monkeypatch)
    simulation = prepare(
        w,
        chapter_id=s.c2,
        scene_id="sign",
        character_ids=[s.a, s.b, s.c],
        author_request="谁先让步",
    )
    assert simulation["status"] == "ready" and simulation["attempts"] == 0
    assert simulation["situation"] == "三人在茶楼对坐，协议摆在桌上"  # from the scene goal
    assert simulation["scene"]["scene_id"] == "sign" and simulation["at_event_id"] == s.talk
    # 甲 sees his own debt and the event he took part in, never 乙's secret or 丙's promise.
    a_text = frozen_text(simulation, s.a)
    assert "欠赌坊三百两" in a_text and "挪用" not in a_text and "婚约" not in a_text
    assert f"state:{s.debt['id']}" in keys(simulation, s.a)
    assert "未参与此事件" in omitted(simulation, s.a)[f"event:{s.audit}"]
    assert "整段正文无法按人物认知安全切分" in omitted(simulation, s.a)["source:previous_chapter"]
    # 乙 knows his own secret and has his own fear; 丙 keeps her promise.
    b_text = frozen_text(simulation, s.b)
    assert "乙已获知(尚未表态):乙挪用了公款" in b_text and "账本被公开" in b_text
    assert "欠赌坊" not in b_text
    assert "婚约" in frozen_text(simulation, s.c) and "挪用" not in frozen_text(simulation, s.c)
    manifest = frozen(simulation, s.a)["manifest"]
    assert manifest["purpose"] == "character" and manifest["viewpoint_name"] == "甲"
    assert any("正文事实、设定与作者计划不默认附带" in note for note in manifest["notes"])
    # The preview is exactly what one send transmits; preparing never called a model.
    assert "谁先让步" in simulation["request_preview"]
    assert "欠赌坊三百两" in simulation["request_preview"]
    assert "茶楼签约" not in frozen_text(simulation, s.a)
    estimate = api(w, "get", f"{project_path(w)}/story-simulations/{simulation['id']}/estimate")
    assert estimate["decision"] == "allowed" and estimate["input_characters"] > 0
    listed = api(w, "get", f"{project_path(w)}/story-simulations?chapter_id={s.c2}")
    assert [item["id"] for item in listed["items"]] == [simulation["id"]]
    assert listed["items"][0]["character_names"] == ["甲", "乙", "丙"]
    assert calls == [] and usage(w)["items"] == []
    assert count(w, "story_simulations") == 1


def test_shared_situation_may_not_carry_a_secret_any_participant_lacks(agreement):
    s, w = agreement, agreement.w
    refused = prepare(
        w,
        expect=409,
        chapter_id=s.c2,
        character_ids=[s.a, s.b],
        situation="甲当面说破乙挪用了公款",
    )["error"]
    assert refused["code"] == "AI_SELECTION_SECRET_LEAK"
    assert refused["details"]["sources"] == ["situation"]
    assert refused["details"]["propositions"] == [s.ledger["id"]]
    assert "挪用" not in str(refused["details"])
    # Only 乙, who knows it, may be simulated from that situation.
    allowed = prepare(w, chapter_id=s.c2, character_ids=[s.b], situation="乙想起自己挪用了公款")
    assert allowed["status"] == "ready"
    # Input checks: the situation entry needs a situation, the outcome entry an outcome.
    assert prepare(w, 422, chapter_id=s.c2, character_ids=[s.a])["error"]["code"] == (
        "STORY_SIMULATION_INVALID"
    )
    assert prepare(w, 422, chapter_id=s.c2, character_ids=[s.a], mode="outcome")["error"]
    assert (
        prepare(w, 422, chapter_id=s.c2, character_ids=["nobody"], situation="x")["error"]["code"]
        == "STORY_SIMULATION_INVALID"
    )
    stale = prepare(
        w, 409, chapter_id=s.c2, scene_id="sign", scene_version="0" * 64, character_ids=[s.a]
    )
    assert stale["error"]["code"] == "AI_SCENE_GOAL_CHANGED"
    # A character's own record that spells out a secret the character does not hold.
    state(
        w,
        character_id=s.a,
        attribute="other",
        label="传闻",
        value="甲隐约觉得乙挪用了公款",
        start_event_id=s.talk,
    )
    leaked = prepare(w, 409, chapter_id=s.c2, character_ids=[s.a], situation="甲进门")["error"]
    assert leaked["code"] == "AI_SELECTION_SECRET_LEAK" and leaked["details"]["character"] == "甲"


# ---------------------------------------------------------------------------- send and options


def test_send_is_metered_once_and_options_stay_candidates(agreement, monkeypatch):
    s, w = agreement, agreement.w
    simulation = prepare(w, chapter_id=s.c2, scene_id="sign", character_ids=[s.a, s.b])
    debt_key = f"state:{s.debt['id']}"
    secret_key = f"stance:{s.knows['id']}"
    calls = transport(
        monkeypatch,
        reply(
            option(
                "甲以签字换预支",
                [
                    action(s.a, "要求先预支一百两再签", [debt_key], motive="三日内还债"),
                    action(s.b, "答应预支但要求甲不过问账目", [f"traits:{s.b}"]),
                ],
                cost="甲失去讨价还价的余地",
                expected="协议签成",
                reactions="丙起疑",
                risks="预支被赌坊截走",
                infeasible=["乙手头未必有现银"],
            ),
            option(
                "甲借账本要挟",
                [
                    action(
                        s.a,
                        "拿账本的事要挟乙",
                        [debt_key, secret_key],
                        prerequisites=[
                            {"kind": "knowledge", "need": "知道账本有问题", "met": "no"}
                        ],
                    )
                ],
                cost="与乙结仇",
            ),
        ),
    )
    before = story_rows(w)
    plan_before = count(w, "chapter_plan_revisions")
    sent = send(w, simulation)
    assert sent["status"] == "completed" and sent["attempts"] == 1
    [(_model, messages, attribution)] = calls
    assert attribution.operation == "story_simulation" and attribution.task_id == simulation["id"]
    # Exactly the frozen preview went out.
    assert "\n\n".join(f"[{m.role}]\n{m.content}" for m in messages) == sent["request_preview"]
    [entry] = usage(w)["items"]
    assert entry["operation"] == "story_simulation" and entry["status"] == "completed"
    first, second = sent["choices"]
    assert first["issues"] == []
    # 甲 cited 乙's private knowledge and skipped a prerequisite: both are flagged.
    codes = sorted(item["code"] for item in second["issues"])
    assert codes == ["unreachable_basis", "unsupplied_prerequisite"]
    assert any("引用了乙的资料" in item["detail"] for item in second["issues"])
    # Nothing outside the simulation record changed; unchosen paths are not facts.
    assert story_rows(w) == before and count(w, "chapter_plan_revisions") == plan_before
    # A flagged option cannot be adopted until the author fixes it.
    _, version = scene_version(w, s.c2)
    refused = call(
        w,
        "post",
        "/adopt",
        sent,
        {"choice": "option:1", "scene_id": "sign", "scene_version": version},
        422,
    )
    assert refused["error"]["code"] == "STORY_SIMULATION_OPTION_INVALID"
    fixed = option(
        "甲借账本要挟",
        [
            action(
                s.a,
                "先设法看到账本，再拿此事要挟乙",
                [debt_key],
                prerequisites=[
                    {
                        "kind": "knowledge",
                        "need": "知道账本有问题",
                        "met": "no",
                        "supply": "补写甲在码头听到伙计议论账目的一场",
                    }
                ],
            )
        ],
        cost="与乙结仇",
    )
    reviewed = call(w, "put", "/review", sent, {"edits": {"1": fixed}})
    assert reviewed["choices"][1]["edited"] and reviewed["choices"][1]["issues"] == []
    assert reviewed["options"][1]["title"] == "甲借账本要挟"  # the model's original is kept
    assert reviewed["options"][1]["actions"][0]["basis"] == [debt_key, secret_key]
    # Sending again is refused: one explicit send, no automatic retry.
    assert send(w, reviewed, 409)["error"]["code"] == "STORY_SIMULATION_CONFLICT"
    assert len(calls) == 1


def test_changing_a_characters_interests_changes_the_request_and_blocks_the_old_one(
    agreement, monkeypatch
):
    s, w = agreement, agreement.w
    old = prepare(w, chapter_id=s.c2, scene_id="sign", character_ids=[s.a, s.b])
    assert "欠赌坊三百两" in frozen_text(old, s.a)
    # The author removes 甲's debt (撤掉甲的债务).
    withdrawn = state(
        w,
        state_id=s.debt["id"],
        expect=200,
        **{
            key: s.debt[key]
            for key in ("character_id", "attribute", "label", "value", "start_event_id")
        },
        archived=True,
        withdraw_reason="作者改设定:甲没有欠债",
        expected_version=s.debt["version"],
    )
    assert withdrawn["archived"]
    calls = transport(monkeypatch)
    blocked = send(w, old, 409)["error"]
    assert blocked["code"] == "AI_SELECTION_CHANGED" and calls == []
    assert api(w, "get", f"{project_path(w)}/story-simulations/{old['id']}")["status"] == "ready"
    renewed = prepare(w, chapter_id=s.c2, scene_id="sign", character_ids=[s.a, s.b])
    assert "欠赌坊" not in frozen_text(renewed, s.a)
    # 乙 is given a credible way out: his fear changes, so does his material.
    current = w.client.get(f"/api/v1{project_path(w)}/character-traits/{s.b}")
    changed = w.client.put(
        f"/api/v1{project_path(w)}/character-traits/{s.b}",
        headers={**w.headers, "If-Match": current.headers["etag"]},
        json={"fear": "", "desire": "带着补齐的账目体面辞职"},
    )
    assert changed.status_code == 200, changed.text
    assert send(w, renewed, 409)["error"]["code"] == "AI_SELECTION_CHANGED"
    latest = prepare(w, chapter_id=s.c2, scene_id="sign", character_ids=[s.a, s.b])
    b_text = frozen_text(latest, s.b)
    assert "体面辞职" in b_text and "账本被公开" not in b_text
    assert latest["request_preview"] != old["request_preview"]
    assert calls == [] and usage(w)["items"] == []


# ---------------------------------------------------------------------------- author decisions


def test_only_the_adopted_option_is_written_into_the_scene_goal(agreement, monkeypatch):
    s, w = agreement, agreement.w
    simulation = prepare(w, chapter_id=s.c2, scene_id="sign", character_ids=[s.a, s.b, s.c])
    debt_key = f"state:{s.debt['id']}"
    promise_key = f"state:{s.promise['id']}"
    transport(
        monkeypatch,
        reply(
            option("甲签字换预支", [action(s.a, "先预支再签", [debt_key])], expected="协议签成"),
            option("丙拒绝作保", [action(s.c, "以守密为由拒绝作保", [promise_key])]),
            option("乙拖延", [action(s.b, "借口查账拖到明日", [f"traits:{s.b}"])]),
        ),
    )
    sent = send(w, simulation)
    before = story_rows(w)
    # The author discards one option, merges two and keeps one anomaly unexplained.
    merged = option(
        "甲签字换预支，丙只作见证",
        [
            action(s.a, "先预支再签", [debt_key], motive="三日内还债"),
            action(s.c, "只肯作见证，不肯作保", [promise_key]),
        ],
        expected="协议签成，丙不担保",
    )
    review = {
        "discarded": [2],
        "merged": [{"merged_from": [0, 1], "option": merged}],
        "anomalies": ["丙为何深夜出现在茶楼"],
    }
    reviewed = call(w, "put", "/review", sent, review)
    assert [item["choice"] for item in reviewed["choices"]] == [
        "option:0",
        "option:1",
        "option:2",
        "merged:0",
    ]
    assert reviewed["choices"][2]["discarded"] and reviewed["choices"][3]["merged_from"] == [0, 1]
    stale = call(w, "put", "/review", sent, review, 412)
    assert stale["error"]["code"] == "STORY_SIMULATION_VERSION_CONFLICT"
    plan, version = scene_version(w, s.c2)
    discarded = call(
        w,
        "post",
        "/adopt",
        reviewed,
        {"choice": "option:2", "scene_id": "sign", "scene_version": version},
        422,
    )
    assert discarded["error"]["code"] == "STORY_SIMULATION_OPTION_INVALID"
    wrong = call(
        w,
        "post",
        "/adopt",
        reviewed,
        {"choice": "merged:0", "scene_id": "sign", "scene_version": "0" * 64},
        409,
    )
    assert wrong["error"]["code"] == "STORY_SIMULATION_SCENE_CHANGED"
    adopted = call(
        w,
        "post",
        "/adopt",
        reviewed,
        {"choice": "merged:0", "scene_id": "sign", "scene_version": version},
    )
    receipt = adopted["adoption"]
    assert receipt["choice"] == "merged:0" and receipt["plan_version"] == plan["version"] + 1
    saved, now = scene_version(w, s.c2)
    assert receipt["scene_version"] == now and receipt["plan_revision_id"] == saved["revision_id"]
    goal = saved["scenes"][0]["goal"]
    assert goal["action_purpose"].startswith("【推演选定】甲签字换预支，丙只作见证")
    assert "甲:先预支再签(动机:三日内还债)" in goal["action_purpose"]
    assert "暂不解释的异常(本场不要解释):丙为何深夜出现在茶楼" in goal["open_questions"]
    assert goal["opening_situation"] == "三人在茶楼对坐，协议摆在桌上"
    assert goal["end_condition"] == "协议签成，丙不担保"
    # Unchosen paths stay in the simulation only: no facts, events, states or beliefs.
    assert story_rows(w) == before
    assert "借口查账" not in json.dumps(saved, ensure_ascii=False)
    # Adopting the same choice again changes nothing; another choice is refused.
    again = call(
        w,
        "post",
        "/adopt",
        adopted,
        {"choice": "merged:0", "scene_id": "sign", "scene_version": version},
    )
    assert again["version"] == adopted["version"]
    other = call(
        w,
        "post",
        "/adopt",
        adopted,
        {"choice": "option:0", "scene_id": "sign", "scene_version": now},
        409,
    )
    assert other["error"]["code"] == "STORY_SIMULATION_CONFLICT"
    assert call(w, "put", "/review", adopted, review, 409)["error"]["code"] == (
        "STORY_SIMULATION_CONFLICT"
    )
    # The writer's next request for this scene carries the adopted choice as its goal.
    run = w.client.post(
        f"/api/v1/chapters/{s.c2}/ai/runs",
        headers=w.headers,
        json={"profile_id": "default-local", "scene_id": "sign", "scene_version": now},
    )
    assert run.status_code == 201, run.text
    assert "【推演选定】甲签字换预支" in run.json()["context"]["text"]
    assert "借口查账" not in run.json()["context"]["text"]


def test_outcome_entry_quiet_scene_and_invalid_reply(agreement, monkeypatch):
    s, w = agreement, agreement.w
    # A quiet scene needs no simulation: the writer prepares it directly.
    _, version = scene_version(w, s.c2)
    direct = w.client.post(
        f"/api/v1/chapters/{s.c2}/ai/runs",
        headers=w.headers,
        json={"profile_id": "default-local", "scene_id": "sign", "scene_version": version},
    )
    assert direct.status_code == 201, direct.text
    simulation = prepare(
        w,
        chapter_id=s.c2,
        character_ids=[s.a, s.b],
        mode="outcome",
        outcome="甲乙共同签下协议",
        situation="",
    )
    assert simulation["situation"] == "" and simulation["outcome"] == "甲乙共同签下协议"
    assert "人物并不知道" in simulation["request_preview"]
    debt_key = f"state:{s.debt['id']}"
    transport(
        monkeypatch,
        reply(
            option(
                "乙不签",
                [action(s.b, "拒绝签字", [f"traits:{s.b}"])],
                reaches_outcome="no",
                missing=["乙签字的动机:需要一条可信的退出途径"],
                setups=["前文补写有人愿意接手账目"],
            ),
            option(
                "甲以还债为由促成",
                [
                    action(
                        s.a,
                        "以分成承诺换乙签字",
                        [debt_key],
                        prerequisites=[
                            {
                                "kind": "resource",
                                "need": "能兑现的分成",
                                "met": "unknown",
                                "supply": "补写甲接手渡口生意",
                            }
                        ],
                    )
                ],
                reaches_outcome="partial",
            ),
        ),
    )
    sent = send(w, simulation)
    assert sent["options"][0]["reaches_outcome"] == "no"
    assert sent["options"][0]["missing"] == ["乙签字的动机:需要一条可信的退出途径"]
    assert all(item["issues"] == [] for item in sent["choices"])
    # A quiet reply carries exactly one option; anything else fails and is kept as evidence.
    other = prepare(w, chapter_id=s.c2, character_ids=[s.a], situation="甲独自喝茶")
    bad = reply(
        option("喝茶", [action(s.a, "喝茶")]),
        option("看窗外", [action(s.a, "看窗外")]),
        quiet=True,
    )
    transport(monkeypatch, bad)
    failed = send(w, other)
    assert failed["status"] == "failed" and failed["error"] == "SimulationOutputInvalid"
    assert failed["evidence"] == bad.text and failed["options"] == []
    assert send(w, failed, 409)["error"]["code"] == "STORY_SIMULATION_CONFLICT"
    quiet = prepare(w, chapter_id=s.c2, character_ids=[s.a], situation="甲独自喝茶")
    transport(monkeypatch, reply(option("直接写喝茶", [action(s.a, "喝茶")]), quiet=True))
    calm = send(w, quiet)
    assert calm["status"] == "completed" and calm["quiet"] is True


def test_budget_consent_if_match_and_output_parsing(agreement, monkeypatch):
    s, w = agreement, agreement.w
    simulation = prepare(w, chapter_id=s.c2, character_ids=[s.a], situation="甲进门")
    missing = w.client.post(
        f"{base(w)}/{simulation['id']}/send", headers=w.headers, json={"cloud_consent": False}
    )
    assert missing.status_code == 428
    wrong = call(w, "post", "/send", simulation, {"cloud_consent": False}, 412, version=7)
    assert wrong["error"]["code"] == "STORY_SIMULATION_VERSION_CONFLICT"
    put_budget(w, task_limit="1")
    calls = transport(monkeypatch)
    estimate = api(w, "get", f"{project_path(w)}/story-simulations/{simulation['id']}/estimate")
    assert estimate["decision"] == "refused"
    assert send(w, simulation, 409)["error"]["code"] == "AI_BUDGET_REFUSED"
    reloaded = api(w, "get", f"{project_path(w)}/story-simulations/{simulation['id']}")
    assert reloaded["status"] == "ready" and reloaded["attempts"] == 0
    assert calls == [] and usage(w)["items"] == []
    assert count(w, "model_budget_reservations") == 0
    missing_one = w.client.get(f"{base(w)}/nope")
    assert missing_one.status_code == 404
    # Pure parsing: unknown characters are rejected, unreachable citations only flagged.
    record = Simulation.model_validate(
        {
            key: value
            for key, value in reloaded.items()
            if key not in ("version", "request_preview", "choices")
        }
    )
    with pytest.raises(SimulationOutputInvalid):
        parse_output(record, json.dumps({"options": [option("x", [action("ghost", "走")])]}))
    with pytest.raises(SimulationOutputInvalid):
        parse_output(record, "不是 JSON")
    parsed = parse_output(
        record, json.dumps({"options": [option("x", [action(s.a, "走", ["k"])])]})
    )
    [issue] = option_issues(record, parsed.options[0])
    assert issue.code == "unreachable_basis" and "不在本次冻结的资料中" in issue.detail


@pytest.mark.integration
def test_migration_adds_the_table_and_ledger_operation_and_downgrades(tmp_path):
    path = tmp_path / "data" / "aiwebnovel.sqlite3"
    path.parent.mkdir()

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    def triggers():
        return sorted(
            objects(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name IN "
                "('model_usage_attempts', 'model_budget_reservations')"
            )
        )

    assert _run_alembic(path, "upgrade", "0032_add_story_entities").returncode == 0
    before = triggers()
    upgraded = _run_alembic(path, "upgrade", "0033_add_story_simulations")
    assert upgraded.returncode == 0, upgraded.stderr
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'story_simulation'" in ledger and "'timeline_extraction'" in ledger
    assert triggers() == before and before
    assert objects("SELECT name FROM sqlite_master WHERE name='story_simulations'")
    down = _run_alembic(path, "downgrade", "0032_add_story_entities")
    assert down.returncode == 0, down.stderr
    assert objects("SELECT name FROM sqlite_master WHERE name='story_simulations'") == []
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'story_simulation'" not in ledger and triggers() == before


def test_selected_offstage_plan_is_private_and_versioned(agreement, monkeypatch):
    from tests.backend.test_book_plan import agenda

    s, w = agreement, agreement.w
    values = dict(
        character_id=s.a,
        title="筹钱修桥",
        goal="筹集三百两银子",
        plan="先与钱庄谈判",
        decided=True,
        misjudgments=[{"about": "钱庄", "belief": "钱庄愿意宽限"}],
    )
    saved = agenda(w, **values)
    options = dict(chapter_id=s.c2, scene_id="sign", character_ids=[s.a, s.b])
    calls = transport(monkeypatch)
    baseline = prepare(w, **options)
    assert "三百两银子" not in baseline["request_preview"]
    selected = prepare(w, **options, agenda_versions={saved["id"]: saved["version"]})
    assert "三百两银子" in frozen_text(selected, s.a)
    assert "钱庄愿意宽限" in frozen_text(selected, s.a)
    assert "三百两银子" not in frozen_text(selected, s.b)
    assert "拒绝、谈判" in selected["request_preview"]
    agenda(
        w,
        expect=200,
        agenda_id=saved["id"],
        version=saved["version"],
        **{**values, "goal": "不再借钱"},
    )
    send(w, selected, expect=409)
    assert calls == []
