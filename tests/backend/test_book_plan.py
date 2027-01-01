"""P1-06 "全书、分卷与配角行动" over real migrated SQLite and HTTP; only the transport is fake.

Changing the protagonist's choice marks exactly the dependent stages and supporting
characters' agendas for review; those characters can refuse, negotiate or leave. Plot
threads can be delayed, transformed, partially paid off, paid off or abandoned with a
reason. Long-dormant promises, threads and characters are listed. A whole-book blueprint
from one idea or an old manuscript is a candidate: only the cards the author adopts are
written, and no card ever decides the ending or an off-screen fact.
"""

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_candidate_edits_budget import put_budget
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import (
    add_chapter,
    api,
    character,
    error,
    event,
    goal,
    project_path,
    revision,
    set_content,
    state,
    thread,
    volume_of,
)
from tests.backend.test_usage_ledger import transport, usage

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.story_control.blueprint import parse_output
from aiwebnovel.story_control.blueprint_models import BlueprintOutputInvalid
from aiwebnovel.story_control.models import GoalStage, stage_version

__all__ = ["workflow"]


# ---------------------------------------------------------------------------- helpers


def count(w, table):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def board(w, **params):
    response = w.client.get(f"/api/v1{project_path(w)}/book-plan", params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def impact(w, key, expect=200):
    response = w.client.get(f"/api/v1{project_path(w)}/book-plan/impact", params={"key": key})
    assert response.status_code == expect, response.text
    return response.json()


def stage(stage_id, title, **values):
    return {"id": stage_id, "title": title, **values}


def save_goal(w, saved, expect=200, **changes):
    body = {
        key: saved[key]
        for key in (
            "scope",
            "volume_id",
            "parent_goal_ids",
            "title",
            "conflict",
            "desire",
            "obstacle",
            "turn",
            "outcome",
            "opening_state",
            "target_characters",
            "status",
            "links",
        )
    }
    return goal(w, expect, saved["id"], **{**body, "expected_version": saved["version"], **changes})


def agenda(w, expect=201, agenda_id=None, version=None, **values):
    path = f"/api/v1{project_path(w)}/story-agendas" + (f"/{agenda_id}" if agenda_id else "")
    headers = dict(w.headers)
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    response = getattr(w.client, "put" if agenda_id else "post")(path, headers=headers, json=values)
    assert response.status_code == expect, response.text
    if expect < 300:
        assert response.headers["etag"] == f'"{response.json()["version"]}"'
    return response.json()


def dispose(w, saved, expect=200, version=None, **values):
    response = w.client.post(
        f"/api/v1{project_path(w)}/plot-threads/{saved['id']}/dispositions",
        headers={**w.headers, "If-Match": f'"{version or saved["version"]}"'},
        json=values,
    )
    assert response.status_code == expect, response.text
    return response.json()


def lines_by_title(data):
    return {item["title"]: item for item in data["lines"]}


def stage_view(data, goal_title, stage_id):
    line = lines_by_title(data)[goal_title]
    return next(item for item in line["stages"] if item["stage"]["id"] == stage_id)


def agenda_view(data, agenda_id):
    return next(item for item in data["agendas"] if item["agenda"]["id"] == agenda_id)


# ---------------------------------------------------------------------------- plan nodes


@pytest.fixture
def plan(workflow):
    w = workflow
    hero = character(w, name="林舟")
    elder = character(w, name="二当家")
    clerk = character(w, name="账房")
    hermit = character(w, name="渔翁")
    main = goal(
        w,
        title="林舟夺回渡口",
        line="main",
        conflict="船帮与官府争渡口",
        stages=[
            stage(
                "choice",
                "林舟选择与官府合作",
                change="从单打独斗到借官府之力",
                payoff_conditions=["官府承认林舟的船契"],
                required_scenes=[{"title": "码头夜谈", "chapter_id": w.chapter}],
            ),
            stage("push", "合作后清查船帮"),
        ],
    )
    return SimpleNamespace(w=w, hero=hero, elder=elder, clerk=clerk, hermit=hermit, main=main)


def test_stage_basis_marks_only_dependents_and_impact_lists_them(plan):
    p, w = plan, plan.w
    # A stage names a sibling by the goal id; a new goal's own stages resolve too.
    assert p.main["line"] == "main" and p.main["ending_options"] == []
    assert (
        error(
            w,
            "post",
            project_path(w) + "/arc-plans",
            {
                "expected_version": 0,
                "scope": "book",
                "title": "坏引用",
                "stages": [stage("a", "甲", depends_on=["stage:nowhere/x"])],
            },
        )
        == "STORY_CONTROL_INVALID"
    )
    main = save_goal(
        w,
        p.main,
        stages=[
            p.main["stages"][0],
            {**p.main["stages"][1], "depends_on": [f"stage:{p.main['id']}/choice"]},
        ],
    )
    choice_key = f"stage:{main['id']}/choice"
    push_key = f"stage:{main['id']}/push"
    sub = goal(
        w,
        title="账房的账本",
        line="sub",
        stages=[
            stage("ledger", "账本被翻出", depends_on=[push_key]),
            stage("calm", "账房离开渡口"),
        ],
    )
    quiet = goal(w, title="渔翁的旧网", line="sub", stages=[stage("net", "补网")])
    elder = agenda(
        w,
        character_id=p.elder,
        title="二当家暗中联络盐商",
        plan="趁乱接手船帮",
        goal="当上帮主",
        alliances=[{"character_id": p.clerk, "kind": "uses", "note": "借账房的账"}],
        misjudgments=[{"about": "林舟", "belief": "林舟不会向官府低头"}],
        depends_on=[choice_key],
        reaction={"kind": "comply", "text": "表面支持", "reason": "以为林舟会失败"},
    )
    unrelated = agenda(
        w, character_id=p.hermit, title="渔翁守着旧网", depends_on=[f"stage:{quiet['id']}/net"]
    )
    data = board(w)
    assert not any(item["needs_review"] for line in data["lines"] for item in line["stages"])
    assert not agenda_view(data, elder["id"])["needs_review"]
    # Stages and dependency keys are validated: no self-goal dependency, no cycles.
    assert save_goal(w, main, 422, stages=[stage("x", "自依赖", depends_on=[f"goal:{main['id']}"])])
    cycle = save_goal(
        w,
        main,
        422,
        stages=[
            {**main["stages"][0], "depends_on": [f"stage:{sub['id']}/ledger"]},
            main["stages"][1],
        ],
    )
    assert cycle["error"]["code"] == "STORY_CONTROL_CYCLE"
    # Impact preview before changing the protagonist's choice: only its dependents.
    preview = impact(w, choice_key)
    affected = {item["key"]: item for item in preview["affected"]}
    assert affected[push_key]["depth"] == 1 and affected[push_key]["via"] == choice_key
    assert affected[f"stage:{sub['id']}/ledger"]["depth"] == 2
    assert affected[f"agenda:{elder['id']}"]["kind"] == "agenda"
    assert f"stage:{sub['id']}/calm" not in affected and f"agenda:{unrelated['id']}" not in affected
    assert preview["unaffected_stages"] == 2 and preview["unaffected_agendas"] == 1
    assert impact(w, "stage:nope/x", 422)["error"]["code"] == "STORY_CONTROL_INVALID"
    bad = w.client.get(f"/api/v1{project_path(w)}/book-plan/impact", params={"key": "x"})
    assert bad.status_code == 422
    # The author changes the protagonist's choice.
    changed = save_goal(
        w,
        main,
        stages=[
            {**main["stages"][0], "title": "林舟拒绝官府,改与盐商结盟"},
            main["stages"][1],
        ],
    )
    data = board(w)
    push = stage_view(data, "林舟夺回渡口", "push")
    assert push["needs_review"] and push["changed"] == [
        {
            "key": choice_key,
            "title": "《林舟夺回渡口》阶段“林舟拒绝官府,改与盐商结盟”",
            "change": "changed",
        }
    ]
    # The edited stage itself was restamped; deeper and unrelated nodes keep their basis.
    assert not stage_view(data, "林舟夺回渡口", "choice")["needs_review"]
    assert not stage_view(data, "账房的账本", "ledger")["needs_review"]
    assert not stage_view(data, "渔翁的旧网", "net")["needs_review"]
    assert agenda_view(data, elder["id"])["needs_review"]
    assert not agenda_view(data, unrelated["id"])["needs_review"]
    assert stage_view(data, "林舟夺回渡口", "choice")["scenes"][0]["chapter_id"] == w.chapter
    # An old client that saves only the original goal fields keeps the stages.
    kept = goal(
        w,
        goal_id=changed["id"],
        expect=200,
        expected_version=changed["version"],
        scope="book",
        title="林舟夺回渡口",
        conflict="船帮、盐商与官府争渡口",
    )
    assert [item["id"] for item in kept["stages"]] == ["choice", "push"]
    assert kept["line"] == "main"
    assert stage_view(board(w), "林舟夺回渡口", "push")["needs_review"]
    # The author confirms the dependent stage still holds; only then the flag clears.
    confirmed = save_goal(w, kept, reconfirm_stage_ids=["push"])
    assert not stage_view(board(w), "林舟夺回渡口", "push")["needs_review"]
    assert confirmed["stages"][1]["basis"][0]["key"] == choice_key
    assert save_goal(w, confirmed, 422, reconfirm_stage_ids=["ghost"])
    # A goal's stage version is its content only.
    model = GoalStage.model_validate(confirmed["stages"][0])
    assert stage_version(model) == stage_version(model.model_copy(update={"basis": []}))


def test_supporting_characters_refuse_negotiate_or_leave_after_the_choice_changes(plan):
    p, w = plan, plan.w
    choice_key = f"stage:{p.main['id']}/choice"
    elder = agenda(
        w,
        character_id=p.elder,
        title="二当家暗中联络盐商",
        depends_on=[choice_key],
        reaction={"kind": "comply", "text": "表面支持合作", "reason": "盐商也想压官府"},
        decided=True,
    )
    clerk = agenda(
        w,
        character_id=p.clerk,
        title="账房替林舟管账",
        depends_on=[choice_key],
        reaction={"kind": "comply", "text": "继续管账", "reason": "林舟救过他"},
    )
    hermit = agenda(w, character_id=p.hermit, title="渔翁看潮")
    assert hermit["reaction"]["kind"] == "undecided" and hermit["decided"] is False
    data = board(w)
    # Tentative off-screen plans are never treated as facts; the ending waits for the author.
    assert any("账房替林舟管账》仍是暂定" in item for item in data["open_decisions"])
    assert any("结局尚未由作者决定" in item for item in data["open_decisions"])
    assert not any("二当家暗中联络盐商》仍是暂定" in item for item in data["open_decisions"])
    # The protagonist changes his choice: both dependents need review, nothing is rewritten.
    save_goal(
        w,
        p.main,
        stages=[{**p.main["stages"][0], "title": "林舟拒绝官府"}, p.main["stages"][1]],
    )
    data = board(w)
    assert agenda_view(data, elder["id"])["needs_review"]
    assert agenda_view(data, clerk["id"])["needs_review"]
    assert agenda_view(data, elder["id"])["agenda"]["reaction"]["kind"] == "comply"
    # Editing the plan text alone does not silently clear the review.
    edited = agenda(
        w,
        200,
        elder["id"],
        elder["version"],
        **{**_document(elder), "plan": "改为观望"},
    )
    assert agenda_view(board(w), elder["id"])["needs_review"]
    # The author decides: 二当家 negotiates, 账房 refuses then leaves.
    negotiated = agenda(
        w,
        200,
        elder["id"],
        edited["version"],
        **{
            **_document(edited),
            "reaction": {
                "kind": "negotiate",
                "text": "要求分走一半船契",
                "reason": "盐商的路被堵死,只能和林舟谈",
            },
        },
    )
    refused = agenda(
        w,
        200,
        clerk["id"],
        clerk["version"],
        **{
            **_document(clerk),
            "reaction": {"kind": "refuse", "text": "不再替他做假账", "reason": "怕牵连家人"},
        },
    )
    left = agenda(
        w,
        200,
        clerk["id"],
        refused["version"],
        **{
            **_document(refused),
            "status": "departed",
            "reaction": {"kind": "leave", "text": "连夜离开渡口", "reason": "谈不拢就走"},
        },
    )
    data = board(w)
    assert not agenda_view(data, negotiated["id"])["needs_review"]
    assert agenda_view(data, left["id"])["agenda"]["status"] == "departed"
    # Departure needs the leave reaction, a reaction needs a reason, references must exist.
    base = _document(left)
    assert agenda(
        w,
        422,
        left["id"],
        left["version"],
        **{**base, "reaction": {"kind": "comply", "reason": "x"}},
    )
    assert agenda(w, 422, **{**base, "reaction": {"kind": "refuse"}, "status": "active"})
    assert (
        agenda(w, 422, character_id="nobody", title="x")["error"]["code"] == "STORY_AGENDA_INVALID"
    )
    assert agenda(w, 422, character_id=p.elder, title="x", depends_on=["event:nope"])
    assert agenda(w, 422, character_id=p.elder, title="x", alliances=[{"character_id": p.elder}])
    # If-Match on update; history keeps every revision; triggers forbid rewriting.
    missing = w.client.put(
        f"/api/v1{project_path(w)}/story-agendas/{left['id']}",
        headers=w.headers,
        json=base,
    )
    assert missing.status_code == 428
    assert agenda(w, 412, left["id"], 1, **base)["error"]["code"] == "STORY_AGENDA_VERSION_CONFLICT"
    history = api(w, "get", f"{project_path(w)}/story-agendas/{clerk['id']}/revisions")
    assert [item["item"]["reaction"]["kind"] for item in history["revisions"]] == [
        "comply",
        "refuse",
        "leave",
    ]
    withdrawn = agenda(
        w,
        200,
        hermit["id"],
        hermit["version"],
        **{**_document(hermit), "archived": True, "withdraw_reason": "删去此人"},
    )
    assert withdrawn["archived"] and hermit["id"] not in {
        item["agenda"]["id"] for item in board(w)["agendas"]
    }
    with closing(sqlite3.connect(w.db)) as connection:
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("UPDATE story_agenda_revisions SET version = 9")
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("DELETE FROM story_agenda_revisions")
    assert count(w, "model_usage_attempts") == 0


def _document(saved):
    return {
        key: saved[key]
        for key in (
            "character_id",
            "title",
            "plan",
            "goal",
            "alliances",
            "misjudgments",
            "depends_on",
            "reaction",
            "decided",
            "status",
            "note",
            "archived",
            "withdraw_reason",
        )
    }


# ---------------------------------------------------------------------------- threads


def test_threads_delay_transform_partially_pay_off_pay_off_or_are_abandoned_with_reason(workflow):
    w = workflow
    volume = volume_of(w)
    set_content(w, w.chapter, "船夫左臂有一道旧伤。他总在雨夜摸那道伤。")
    later = add_chapter(w, volume, "旧伤", 2, "官差看见旧伤,认出了当年的逃兵。")
    last = add_chapter(w, volume, "雨夜", 3)
    planted = thread(
        w,
        title="船夫的旧伤",
        content="旧伤来自当年的逃亡",
        status="planted",
        planned_payoff_chapter_id=later,
        anchors=[
            {
                "role": "setup",
                "chapter_id": w.chapter,
                "chapter_revision_id": revision(w),
                "quote": "船夫左臂有一道旧伤。",
            }
        ],
    )
    assert planted["dispositions"] == []
    assert (
        dispose(w, planted, 412, version=9, kind="delayed", reason="x", payoff_chapter_id=last)[
            "error"
        ]["code"]
        == "PLOT_THREAD_VERSION_CONFLICT"
    )
    # Delay: the payoff moves, the reason and the earlier plan are kept.
    delayed = dispose(w, planted, kind="delayed", reason="先让官差起疑", payoff_chapter_id=last)
    assert delayed["planned_payoff_chapter_id"] == last
    [turn] = delayed["dispositions"]
    assert turn["kind"] == "delayed" and turn["previous_payoff_chapter_id"] == later
    assert dispose(w, delayed, 422, kind="delayed", reason="同一章", payoff_chapter_id=last)
    # Transform: the thread changes shape, the original wording stays in its history.
    transformed = dispose(
        w,
        delayed,
        kind="transformed",
        reason="改为替人顶罪留下的伤",
        content="旧伤是替兄长顶罪时留下的",
    )
    assert transformed["content"] == "旧伤是替兄长顶罪时留下的"
    assert transformed["dispositions"][-1]["previous_content"] == "旧伤来自当年的逃亡"
    # Partial payoff needs verbatim evidence and keeps the thread open.
    later_revision = revision(w, later)
    wrong = dispose(
        w,
        transformed,
        422,
        kind="partial_payoff",
        reason="官差认出一半",
        evidence={"chapter_id": later, "chapter_revision_id": later_revision, "quote": "不在正文"},
    )
    assert wrong["error"]["code"] == "STORY_CONTROL_INVALID"
    partial = dispose(
        w,
        transformed,
        kind="partial_payoff",
        reason="官差认出了逃兵,但不知顶罪",
        evidence={
            "chapter_id": later,
            "chapter_revision_id": later_revision,
            "quote": "官差看见旧伤",
        },
    )
    assert partial["status"] == "advancing"
    assert partial["anchors"][-1]["role"] == "partial_payoff"
    # A normal save cannot rewrite the recorded turns; omitting them keeps them.
    body = {
        key: partial[key]
        for key in (
            "title",
            "content",
            "character_ids",
            "planned_setup_chapter_id",
            "planned_payoff_chapter_id",
            "planned_payoff_volume_id",
            "priority",
            "status",
            "note",
            "anchors",
        )
    }
    assert thread(
        w, 422, partial["id"], **body, expected_version=partial["version"], dispositions=[]
    )
    kept = thread(
        w, 200, partial["id"], **{**body, "note": "补注"}, expected_version=partial["version"]
    )
    assert len(kept["dispositions"]) == 3
    # Pay off (回收) with evidence; a closed thread takes no further turn.
    set_content(w, last, "雨夜里,船夫终于说出替兄顶罪的旧事。")
    paid = dispose(
        w,
        kept,
        kind="paid_off",
        reason="真相揭开",
        evidence={
            "chapter_id": last,
            "chapter_revision_id": revision(w, last),
            "quote": "替兄顶罪",
        },
    )
    assert paid["status"] == "paid_off" and [item["kind"] for item in paid["dispositions"]] == [
        "delayed",
        "transformed",
        "partial_payoff",
        "paid_off",
    ]
    assert dispose(w, paid, 422, kind="abandoned", reason="x")
    # Abandon needs a reason, and the reason is written where the thread shows why.
    other = thread(w, title="船票的去向")
    assert dispose(w, other, 422, kind="abandoned", reason="  ")
    abandoned = dispose(w, other, kind="abandoned", reason="主线不再需要船票")
    assert abandoned["status"] == "abandoned" and abandoned["note"] == "主线不再需要船票"
    turns = {item["thread_id"]: item for item in board(w)["threads"]}
    assert turns[paid["id"]]["dispositions"][0]["reason"] == "先让官差起疑"
    # Request shape: a delay names a payoff, only a payoff quotes evidence.
    assert dispose(w, thread(w, title="空"), 422, kind="delayed", reason="x")


# ---------------------------------------------------------------------------- dormancy


def test_long_dormant_promises_threads_and_characters(workflow):
    w = workflow
    volume = volume_of(w)
    set_content(w, w.chapter, "阿青答应三年后回来接妹妹。门后的铜铃响了一下。")
    chapters = [w.chapter] + [
        add_chapter(w, volume, f"第{n}章", n, f"第{n}章的正文。") for n in range(2, 13)
    ]
    a_qing = character(w, name="阿青")
    sister = character(w, name="妹妹")
    stranger = character(w, name="路人")
    first = revision(w)
    opening = event(w, title="阿青离家", chapter_id=w.chapter, character_ids=[a_qing])
    event(w, title="妹妹出嫁", chapter_id=chapters[-1], character_ids=[sister])
    state(
        w,
        character_id=a_qing,
        attribute="promise",
        label="三年后回来",
        value="接妹妹",
        start_event_id=opening["id"],
        evidence=[
            {
                "chapter_id": w.chapter,
                "chapter_revision_id": first,
                "quote": "阿青答应三年后回来接妹妹。",
            }
        ],
    )
    bell = thread(
        w,
        title="门后的铜铃",
        status="planted",
        anchors=[
            {
                "role": "setup",
                "chapter_id": w.chapter,
                "chapter_revision_id": first,
                "quote": "门后的铜铃响了一下。",
            }
        ],
    )
    thread(w, title="无证据的伏笔")
    data = board(w)
    assert data["dormant_after"] == 10 and data["last_written_chapter_id"] == chapters[-1]
    dormant = {item["key"]: item for item in data["dormant"]}
    assert dormant[f"thread:{bell['id']}"]["gap"] == 11
    assert dormant[f"character:{a_qing}"]["last_chapter_id"] == w.chapter
    assert any(item["kind"] == "promise" and item["gap"] == 11 for item in data["dormant"])
    assert f"character:{sister}" not in dormant
    unknown = {item["key"]: item["reason"] for item in data["dormant_unknown"]}
    assert "无法判断" in unknown[f"character:{stranger}"]
    assert any("没有原文证据" in reason for reason in unknown.values())
    assert board(w, dormant_after=12)["dormant"] == []
    bad = w.client.get(f"/api/v1{project_path(w)}/book-plan", params={"dormant_after": "0"})
    assert bad.status_code == 422
    assert count(w, "model_usage_attempts") == 0


# ---------------------------------------------------------------------------- blueprint


def blueprints(w):
    return f"/api/v1{project_path(w)}/book-blueprints"


def prepare(w, expect=201, **values):
    body = {"profile_id": "default-local", "source": "inspiration", **values}
    response = w.client.post(blueprints(w), headers=w.headers, json=body)
    assert response.status_code == expect, response.text
    return response.json()


def call(w, method, path, blueprint, body=None, expect=200, version=None):
    response = getattr(w.client, method)(
        f"{blueprints(w)}/{blueprint['id']}{path}",
        headers={**w.headers, "If-Match": f'"{version or blueprint["version"]}"'},
        **({} if body is None else {"json": body}),
    )
    assert response.status_code == expect, response.text
    if expect < 300:
        assert response.headers["etag"] == f'"{response.json()["version"]}"'
    return response.json()


def reply(**values):
    output = {
        "summary": "一个渡口少年的复仇",
        "conflicts": [
            {
                "title": "渡口之争",
                "conflict": "船帮与官府争渡口",
                "desire": "夺回父亲的船契",
                "obstacle": "官府账册",
            }
        ],
        "expectations": [{"title": "父亲死因揭晓", "content": "读者期待知道父亲为何溺亡"}],
        "growth": [
            {
                "character_id": None,
                "name": "林舟",
                "start": "只信拳头",
                "end": "学会结盟",
                "turning_points": ["码头夜谈"],
            }
        ],
        "endings": [
            {"title": "夺回渡口", "text": "林舟当上帮主"},
            {"title": "放弃渡口", "text": "林舟烧了船契远走"},
        ],
        "lines": [
            {
                "line": "main",
                "title": "夺回渡口",
                "conflict": "船帮与官府",
                "stages": [
                    {
                        "title": "失去船契",
                        "change": "从少东家到苦力",
                        "payoff_conditions": ["船契落入官府"],
                        "required_scenes": ["父亲溺亡"],
                    },
                    {
                        "title": "码头结盟",
                        "change": "从孤身到有帮手",
                        "payoff_conditions": [],
                        "required_scenes": ["码头夜谈"],
                    },
                ],
            }
        ],
        "questions": ["结局是夺回还是放弃,由作者决定", "二当家是否早已投靠盐商"],
        **values,
    }
    return GeneratedText(json.dumps(output, ensure_ascii=False), "fake")


def story_rows(w):
    return (
        count(w, "story_control_revisions"),
        count(w, "character_trait_revisions"),
        count(w, "story_agenda_revisions"),
    )


def test_blueprint_from_one_idea_is_a_candidate_and_never_decides_the_ending(workflow, monkeypatch):
    w = workflow
    hero = character(w, name="林舟")
    calls = transport(monkeypatch, reply())
    before = story_rows(w)
    prepared = prepare(w, inspiration="父亲溺亡的渡口少年要夺回船契", author_request="番茄男频节奏")
    assert prepared["status"] == "ready" and prepared["cards"] == []
    assert calls == [] and usage(w)["items"] == []
    assert (
        "父亲溺亡的渡口少年" in prepared["request_preview"]
        and "林舟" in prepared["request_preview"]
    )
    estimate = api(w, "get", f"{project_path(w)}/book-blueprints/{prepared['id']}/estimate")
    assert estimate["decision"] == "allowed"
    sent = call(w, "post", "/send", prepared, {"cloud_consent": False})
    assert sent["status"] == "completed" and sent["attempts"] == 1
    [(_model, messages, attribution)] = calls
    assert attribution.operation == "book_blueprint" and attribution.task_id == prepared["id"]
    assert "\n\n".join(f"[{m.role}]\n{m.content}" for m in messages) == sent["request_preview"]
    [entry] = usage(w)["items"]
    assert entry["operation"] == "book_blueprint"
    # Cards are candidates: nothing in the story changed; open questions are kept for the author.
    assert story_rows(w) == before
    assert "二当家是否早已投靠盐商" in sent["questions"]
    cards = {item["key"]: item for item in sent["cards"]}
    assert [item["code"] for item in cards["growth:0"]["issues"]] == ["needs_character"]
    assert call(w, "post", "/send", sent, {"cloud_consent": False}, 409)["error"]["code"] == (
        "BOOK_BLUEPRINT_CONFLICT"
    )
    # Growth for a character who does not exist yet cannot be adopted as is.
    refused = call(w, "post", "/adopt", sent, {"cards": ["growth:0"]}, 422)
    assert refused["error"]["code"] == "BOOK_BLUEPRINT_CARD_INVALID" and story_rows(w) == before
    # An ending needs a book goal to hang on; it is refused when none is named or adopted.
    assert call(w, "post", "/adopt", sent, {"cards": ["ending:0"]}, 422)
    edited_growth = {**cards["growth:0"]["card"], "character_id": hero}
    adopted = call(
        w,
        "post",
        "/adopt",
        sent,
        {
            "cards": ["conflict:0", "line:0", "expectation:0", "growth:0", "ending:0", "ending:1"],
            "edits": {"growth:0": edited_growth},
        },
    )
    receipts = {item["key"]: item["receipt"] for item in adopted["cards"] if item["receipt"]}
    assert set(receipts) == {
        "conflict:0",
        "line:0",
        "expectation:0",
        "growth:0",
        "ending:0",
        "ending:1",
    }
    assert receipts["growth:0"]["edited"] is True
    plan = {item["title"]: item for item in board(w)["lines"]}
    core = plan["渡口之争"]
    # The ending stays undecided: both endings are options, the outcome is empty.
    assert core["ending"] == "undecided" and core["outcome"] == ""
    assert [item["title"] for item in core["ending_options"]] == ["夺回渡口", "放弃渡口"]
    assert all(item["source"] == "blueprint" for item in core["ending_options"])
    line = plan["夺回渡口"]
    assert line["line"] == "main" and [item["stage"]["title"] for item in line["stages"]] == [
        "失去船契",
        "码头结盟",
    ]
    assert line["stages"][1]["stage"]["depends_on"] == [f"stage:{line['goal_id']}/s1"]
    assert line["stages"][0]["stage"]["required_scenes"][0]["title"] == "父亲溺亡"
    arc = api(w, "get", f"{project_path(w)}/arc-plans")
    line_goal = next(item["goal"] for item in arc["goals"] if item["goal"]["id"] == line["goal_id"])
    assert line_goal["parent_goal_ids"] == [core["goal_id"]]
    turns = {item["title"]: item for item in board(w)["threads"]}
    assert turns["父亲死因揭晓"]["status"] == "planned"
    traits = api(w, "get", f"{project_path(w)}/character-traits/{hero}")
    assert "只信拳头 → 学会结盟" in traits["traits"]["growth_nodes"][0]["description"]
    # Adopting again writes nothing twice; adopted cards cannot be edited afterwards.
    rows = story_rows(w)
    again = call(w, "post", "/adopt", adopted, {"cards": ["conflict:0", "ending:0"]})
    assert story_rows(w) == rows and again["version"] >= adopted["version"]
    assert (
        call(
            w,
            "post",
            "/adopt",
            again,
            {"cards": ["conflict:0"], "edits": {"conflict:0": {"title": "改"}}},
            409,
        )["error"]["code"]
        == "BOOK_BLUEPRINT_CONFLICT"
    )
    # Only the author decides the ending, through the normal goal save.
    goal_row = next(item["goal"] for item in arc["goals"] if item["goal"]["id"] == core["goal_id"])
    goal_now = next(
        item["goal"]
        for item in api(w, "get", f"{project_path(w)}/arc-plans")["goals"]
        if item["goal"]["id"] == goal_row["id"]
    )
    save_goal(w, goal_now, outcome="林舟烧了船契远走")
    assert {item["title"]: item for item in board(w)["lines"]}["渡口之争"]["ending"] == "decided"
    listed = api(w, "get", f"{project_path(w)}/book-blueprints")
    assert listed["items"][0]["adopted"] == 6


def test_blueprint_from_old_manuscript_checks_quotes_staleness_failures_and_budget(
    workflow, monkeypatch
):
    w = workflow
    volume = volume_of(w)
    set_content(w, w.chapter, "林舟在渡口捞起父亲的船契。")
    second = add_chapter(w, volume, "码头", 2, "二当家在码头数银子。")
    assert prepare(w, 422, source="manuscript")["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    assert prepare(w, 422, source="manuscript", chapter_ids=["nope"])["error"]["code"] == (
        "BOOK_BLUEPRINT_INVALID"
    )
    empty = add_chapter(w, volume, "空章", 3)
    assert prepare(w, 422, source="manuscript", chapter_ids=[empty])
    prepared = prepare(w, source="manuscript", chapter_ids=[w.chapter, second])
    assert [item["chapter_id"] for item in prepared["chapters"]] == [w.chapter, second]
    assert "二当家在码头数银子。" in prepared["request_preview"]
    # Missing and wrong If-Match; strict budget refuses locally and keeps it ready.
    missing = w.client.post(
        f"{blueprints(w)}/{prepared['id']}/send", headers=w.headers, json={"cloud_consent": False}
    )
    assert missing.status_code == 428
    assert call(w, "post", "/send", prepared, {}, 412, version=7)["error"]["code"] == (
        "BOOK_BLUEPRINT_VERSION_CONFLICT"
    )
    reloaded = prepared
    # Quotes are checked verbatim against the frozen manuscript.
    transport(
        monkeypatch,
        reply(
            conflicts=[
                {
                    "title": "船契之争",
                    "evidence": {"chapter_id": w.chapter, "quote": "林舟在渡口捞起父亲的船契。"},
                },
                {
                    "title": "编造的矛盾",
                    "evidence": {"chapter_id": second, "quote": "正文没有这句"},
                },
            ]
        ),
    )
    sent = call(w, "post", "/send", reloaded, {})
    cards = {item["key"]: item for item in sent["cards"]}
    assert cards["conflict:0"]["issues"] == []
    assert [item["code"] for item in cards["conflict:1"]["issues"]] == ["quote_not_found"]
    assert call(w, "post", "/adopt", sent, {"cards": ["conflict:1"]}, 422)
    # The author may repair the card while adopting it.
    fixed = {
        "title": "码头上的银子",
        "evidence": {"chapter_id": second, "quote": "二当家在码头数银子。"},
    }
    # A quoted chapter edited after preparation blocks adoption: prepare again.
    set_content(w, w.chapter, "林舟在渡口捞起父亲的船契。雨停了。")
    stale = call(w, "post", "/adopt", sent, {"cards": ["conflict:0"]}, 409)
    assert stale["error"]["code"] == "BOOK_BLUEPRINT_STALE"
    adopted = call(
        w, "post", "/adopt", sent, {"cards": ["conflict:1"], "edits": {"conflict:1": fixed}}
    )
    card = next(item for item in adopted["cards"] if item["key"] == "conflict:1")
    assert card["edited"] and card["original"]["title"] == "编造的矛盾"
    assert card["receipt"]["action"] == "created"
    # An invalid reply fails the blueprint, is kept as evidence and is never retried.
    retry = prepare(w, inspiration="一句灵感")
    calls = transport(monkeypatch, GeneratedText("这不是 JSON", "fake"))
    failed = call(w, "post", "/send", retry, {})
    assert failed["status"] == "failed" and failed["error"] == "BlueprintOutputInvalid"
    assert failed["evidence"] == "这不是 JSON" and len(calls) == 1
    assert call(w, "post", "/send", failed, {}, 409)
    assert w.client.get(f"{blueprints(w)}/nope").status_code == 404
    # Strict budget refuses locally before sending; the blueprint stays ready.
    last = prepare(w, inspiration="另一句灵感")
    put_budget(w, task_limit="1")
    calls = transport(monkeypatch)
    assert call(w, "post", "/send", last, {}, 409)["error"]["code"] == "AI_BUDGET_REFUSED"
    again = api(w, "get", f"{project_path(w)}/book-blueprints/{last['id']}")
    assert again["status"] == "ready" and again["attempts"] == 0 and calls == []
    assert count(w, "model_budget_reservations") == 0
    with pytest.raises(BlueprintOutputInvalid):
        parse_output(json.dumps({"summary": "只有总结"}))
    with pytest.raises(BlueprintOutputInvalid):
        parse_output(json.dumps({"endings": [{"title": "x", "text": "y"}], "extra": 1}))


@pytest.mark.integration
def test_migration_adds_agendas_blueprints_and_ledger_operation_and_downgrades(tmp_path):
    path = tmp_path / "plan.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0033_add_story_simulations").returncode == 0
    upgraded = _run_alembic(path, "upgrade", "0034_add_book_plan")
    assert upgraded.returncode == 0, upgraded.stderr
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'book_blueprint'" in ledger and "'story_simulation'" in ledger
    assert objects("SELECT name FROM sqlite_master WHERE name='book_blueprints'")
    assert (
        len(
            objects(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='story_agenda_revisions'"
            )
        )
        == 2
    )
    down = _run_alembic(path, "downgrade", "0033_add_story_simulations")
    assert down.returncode == 0, down.stderr
    assert (
        objects(
            "SELECT name FROM sqlite_master WHERE name IN ('book_blueprints','story_agenda_revisions')"
        )
        == []
    )
    ledger = objects("SELECT sql FROM sqlite_master WHERE name='model_usage_attempts'")[0][0]
    assert "'book_blueprint'" not in ledger


def test_consequence_chain(plan):
    p, w = plan, plan.w
    first = f"stage:{p.main['id']}/choice"
    second = f"goal:{p.main['id']}"
    actor = agenda(w, character_id=p.elder, title="封桥", consequences=[first])
    peer = agenda(w, character_id=p.clerk, title="绕路", depends_on=[first], consequences=[second])
    result = impact(w, "agenda:" + actor["id"])
    reached = {row["key"]: row for row in result["affected"]}
    assert reached["agenda:" + peer["id"]]["via"] == first
    assert reached[second]["depth"] == 3
    assert len(result["affected"]) == len(reached)
    assert not result["unaffected_agendas"]
    agenda(w, 422, character_id=p.elder, title="无效", consequences=["goal:missing"])
