"""P3-03 transferable methods: complete fields, author confirmation before use, versions
and disabling, match reasons with zero-match allowed, unmet preconditions refused, the
request block without reference sentences or names, and migration up/down.

No model is called by these routes; the P3-02 conclusion used as a source is produced
through the composed gateway with a fake transport, as in the P3-02 tests."""

import json
import sqlite3
from contextlib import closing

import pytest
from tests.backend.test_ai_workflow import create_run, generate, workflow
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_reference_library import BOOK, call, import_book
from tests.backend.test_reference_mechanics import create, mech, run
from tests.backend.test_writing_studio import studio

from aiwebnovel.writing_studio.application.transfer import (
    MethodInputInvalid,
    Situation,
    clean_fields,
    match,
    missing_fields,
    request_block,
)
from aiwebnovel.writing_studio.application.transfer_service import TransferableMethodService

__all__ = ["mech", "studio", "workflow"]

OPERATION = "让角色说出一句真诚的承诺，同时让读者已知的危险使这句承诺显得不祥。"
PROMISE = {
    "name": "误信中的承诺",
    "purpose": "用一句话同时传达善意与危险，制造读者与角色之间的信息张力。",
    "preconditions": [
        {"key": "读者知情", "note": "读者已知某个危险或真相"},
        {"key": "角色误信", "note": "说话的角色对此不知情或误判"},
    ],
    "operation": OPERATION,
    "cost": "过度使用会让读者提前预判结局，削弱后续揭示。",
    "disable_conditions": [{"key": "信息对称", "note": "读者与角色掌握相同信息时无张力"}],
    "positive_example": "",
    "negative_example": "角色与读者都知道陷阱时，承诺只剩下普通的对白。",
    "sources": [{"kind": "author", "note": "作者自己的改稿经验"}],
    "layers": ["drafting", "review"],
}


def _fields(**changes):
    return {**PROMISE, "positive_example": "她说明天一定回来，读者却知道桥已经断了。", **changes}


def methods(w, method, path, expected=200, **body):
    return call(w, method, path, expected, **body)


def confirm(w, method, expected=200):
    return methods(
        w,
        "post",
        f"/transferable-methods/{method['id']}/confirm",
        expected,
        expected_version=method["version"],
        confirmed=True,
    )


def preview(w, features, layer="drafting"):
    return methods(w, "post", "/transferable-methods/match", layer=layer, features=features)


def rows(w, sql):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql).fetchall()


def analysed(w):
    work = import_book(w, BOOK)
    done = run(w, create(w, [{"work_id": work["id"]}], focus_chapter=2))
    return work, done["result"]["conclusions"][0]


# ------------------------------------------------------------------ fields and candidates


def test_field_completeness_and_shape_rules():
    empty = clean_fields({})
    assert missing_fields(empty) == [
        "name",
        "purpose",
        "preconditions",
        "operation",
        "cost",
        "disable_conditions",
        "positive_example",
        "negative_example",
        "sources",
        "layers",
    ]
    assert missing_fields(clean_fields(_fields())) == []
    for bad in (
        {"unknown": "x"},
        {"name": "名" * 41},
        {"layers": ["publish"]},
        {"preconditions": [{"key": ""}]},
        {"preconditions": [{"key": "甲"}, {"key": " 甲 "}]},
        {"sources": [{"kind": "mechanism"}]},
        {"sources": [{"kind": "web", "note": "网上看的"}]},
        # One condition cannot be both required and forbidden.
        {"preconditions": [{"key": "信息对称"}], "disable_conditions": [{"key": "信息对称"}]},
    ):
        with pytest.raises(MethodInputInvalid):
            clean_fields(bad)


def test_candidate_from_conclusion_is_unusable_until_complete_and_confirmed(mech):
    w = mech
    _, conclusion = analysed(w)
    draft = methods(w, "post", "/transferable-methods/drafts", 201, conclusion_id=conclusion["id"])
    assert draft["status"] == "candidate" and draft["usable"] is False
    assert draft["current"] is None and draft["versions"] == []
    # Pre-filled only from the conclusion: hypothesis as purpose, sentences as examples.
    assert draft["draft"]["purpose"] == conclusion["parts"]["interpretive_hypothesis"]["text"]
    assert conclusion["evidence"][0]["text"] in draft["draft"]["positive_example"]
    source = draft["draft"]["sources"][0]
    assert source["kind"] == "mechanism" and source["conclusion_id"] == conclusion["id"]
    assert source["text_observation"] == conclusion["parts"]["text_observation"]["text"]
    for item in source["evidence"]:
        assert BOOK[item["start"] : item["end"]] == item["text"]  # back to the real sentence
    assert set(draft["missing"]) == {
        "name",
        "preconditions",
        "operation",
        "cost",
        "disable_conditions",
        "layers",
    }

    found = preview(w, ["读者知情", "角色误信"])
    assert found["matched"] == [] and found["excluded"][0]["reason"].startswith("候选尚未")
    refused = methods(
        w,
        "post",
        "/method-applications",
        422,
        layer="planning",
        features=[],
        method_ids=[draft["id"]],
    )
    assert refused["error"]["code"] == "WRITING_METHOD_NOT_APPLICABLE"

    incomplete = confirm(w, draft, 422)
    assert incomplete["error"]["code"] == "WRITING_METHOD_INCOMPLETE"
    assert "操作" in incomplete["error"]["details"]["labels"]
    not_confirmed = methods(
        w,
        "post",
        f"/transferable-methods/{draft['id']}/confirm",
        422,
        expected_version=draft["version"],
        confirmed=False,
    )
    assert not_confirmed["error"]["code"] == "WRITING_METHOD_INPUT_INVALID"
    assert rows(w, "SELECT COUNT(*) FROM writing_method_versions") == [(0,)]

    edited = methods(
        w,
        "put",
        f"/transferable-methods/{draft['id']}/draft",
        expected_version=draft["version"],
        fields={
            **{k: v for k, v in _fields().items() if k not in ("sources", "positive_example")},
            "positive_example": draft["draft"]["positive_example"],
            "sources": [{"kind": "mechanism", "conclusion_id": conclusion["id"]}],
        },
    )
    done = confirm(w, edited)
    assert done["status"] == "active" and done["usable"] is True
    assert done["current"]["number"] == 1
    stored = done["current"]["fields"]["sources"][0]
    assert stored["conclusion_id"] == conclusion["id"] and stored["evidence"]
    missing = methods(w, "post", "/transferable-methods/drafts", 404, conclusion_id="nope")
    assert missing["error"]["code"] == "WRITING_METHOD_NOT_FOUND"


def test_confirm_versions_disable_enable_and_immutable_rows(studio):
    w = studio
    method = methods(w, "post", "/transferable-methods", 201, **_fields())
    first = confirm(w, method)
    assert first["current"]["number"] == 1 and first["rule_preview"]["instruction"] == OPERATION
    assert "读者知情" in first["rule_preview"]["applies_to"]
    stale = confirm(w, method, 409)
    assert stale["error"]["code"] == "WRITING_METHOD_CONFLICT"

    changed = methods(
        w,
        "put",
        f"/transferable-methods/{method['id']}/draft",
        expected_version=first["version"],
        fields=_fields(operation="让角色许下承诺，读者已知的代价让承诺带上阴影。"),
    )
    # Editing the draft never changes the confirmed version in use.
    assert changed["current"]["number"] == 1
    assert changed["current"]["fields"]["operation"] == OPERATION
    second = confirm(w, changed)
    assert [v["number"] for v in second["versions"]] == [1, 2]
    assert second["current"]["fields"]["operation"].startswith("让角色许下承诺")

    disabled = methods(
        w,
        "post",
        f"/transferable-methods/{method['id']}/disable",
        expected_version=second["version"],
    )
    assert disabled["status"] == "disabled" and disabled["usable"] is False
    found = preview(w, ["读者知情", "角色误信"])
    assert found["matched"] == [] and found["excluded"][0]["reason"] == "已停用，不参与匹配"
    enabled = methods(
        w,
        "post",
        f"/transferable-methods/{method['id']}/enable",
        expected_version=disabled["version"],
    )
    assert enabled["status"] == "active"
    assert [m["number"] for m in preview(w, ["读者知情", "角色误信"])["matched"]] == [2]

    candidate = methods(w, "post", "/transferable-methods", 201, name="未完成")
    refused = methods(
        w,
        "post",
        f"/transferable-methods/{candidate['id']}/disable",
        422,
        expected_version=candidate["version"],
    )
    assert refused["error"]["code"] == "WRITING_METHOD_INPUT_INVALID"
    for sql in (
        "UPDATE writing_method_versions SET number = 9",
        "DELETE FROM writing_method_versions",
        "DELETE FROM writing_methods",
        "UPDATE writing_methods SET current_number = 0",
    ):
        with pytest.raises(sqlite3.DatabaseError), closing(sqlite3.connect(w.db)) as connection:
            connection.execute(sql)
            connection.commit()


# ------------------------------------------------------------------ matching


def test_match_reasons_preconditions_disable_conditions_layers_and_zero_match():
    fields = clean_fields(_fields())
    fits, reason = match(fields, Situation("drafting", ("读者知情", "角色误信")))
    assert fits and "满足前提: 读者知情、角色误信" in reason and "主笔" in reason
    fits, reason = match(fields, Situation("drafting", ("读者知情", "角色误信", "信息对称")))
    assert not fits and "触发禁用条件: 信息对称" in reason and "需重新判断" in reason
    fits, reason = match(fields, Situation("review", ("读者知情",)))
    assert not fits and "前提未满足或未确认: 角色误信" in reason
    fits, reason = match(fields, Situation("planning", ("读者知情", "角色误信")))
    assert not fits and "不适用于情节规划" in reason


def test_application_records_reasons_allows_none_and_refuses_unmet(studio):
    w = studio
    method = confirm(w, methods(w, "post", "/transferable-methods", 201, **_fields()))
    chapter = w.client.post(
        f"/api/v1/projects/{w.project}/volumes",
        headers=w.headers,
        json={"title": "卷", "summary": "", "position": 1},
    ).json()["volume_id"]
    chapter = w.client.post(
        f"/api/v1/projects/{w.project}/volumes/{chapter}/chapters",
        headers=w.headers,
        json={"title": "章", "summary": "", "position": 1},
    ).json()["chapter_id"]

    symmetric = preview(w, ["信息对称"])
    assert symmetric["matched"] == [] and symmetric["none_allowed"] is True
    assert "触发禁用条件" in symmetric["unmatched"][0]["reason"]
    refused = methods(
        w,
        "post",
        "/method-applications",
        422,
        layer="drafting",
        chapter_id=chapter,
        features=["信息对称", "读者知情", "角色误信"],
        method_ids=[method["id"]],
    )
    details = refused["error"]["details"]["refused"][0]
    assert details["method_id"] == method["id"] and "信息对称" in details["reason"]

    none = methods(
        w,
        "post",
        "/method-applications",
        201,
        layer="drafting",
        chapter_id=chapter,
        features=["读者知情", "角色误信"],
        method_ids=[],
    )
    assert none["chosen"] == [] and none["request_block"] == ""
    assert none["matched"][0]["method_id"] == method["id"]  # offered, author chose none

    used = methods(
        w,
        "post",
        "/method-applications",
        201,
        layer="drafting",
        chapter_id=chapter,
        features=["读者知情", "角色误信"],
        note="新题材, 太空站",
        method_ids=[method["id"]],
    )
    assert used["chosen"][0]["reason"].startswith("满足前提")
    listed = methods(w, "get", f"/method-applications?layer=drafting&chapter_id={chapter}")
    assert [item["id"] for item in listed] == [used["id"], none["id"]]
    for bad in (
        {"layer": "drafting", "chapter_id": None},
        {"layer": "planning", "chapter_id": chapter},
    ):
        error = methods(w, "post", "/method-applications", 422, features=[], method_ids=[], **bad)
        assert error["error"]["code"] == "WRITING_METHOD_INPUT_INVALID"
    with pytest.raises(sqlite3.DatabaseError), closing(sqlite3.connect(w.db)) as connection:
        connection.execute("DELETE FROM writing_method_applications")
        connection.commit()


# ------------------------------------------------------------------ the request boundary


def test_request_block_carries_only_abstract_fields():
    fields = clean_fields(_fields(positive_example="沈砚把伞靠在门边，没有追问那个人是谁。"))
    block = request_block([(fields, "满足前提")])
    data = json.loads(block)
    assert set(data["methods"][0]) == {
        "name",
        "purpose",
        "preconditions",
        "operation",
        "cost",
        "disable_when",
        "match_reason",
    }
    assert "沈砚" not in block and "例" not in "".join(data["methods"][0])
    assert "不借用任何范文的句子、人名" in data["usage"]


def test_confirm_refuses_reference_sentences_or_names_in_abstract_fields(mech):
    w = mech
    work, conclusion = analysed(w)
    call(
        w,
        "put",
        f"/reference-works/{work['id']}/protected-terms",
        expected_version=call(w, "get", f"/reference-works/{work['id']}")["version"],
        terms=["沈砚", "顾青"],
    )
    sentence = conclusion["evidence"][0]["text"]
    for bad in ({"operation": "让沈砚说一句承诺。"}, {"purpose": sentence}):
        method = methods(w, "post", "/transferable-methods", 201, **_fields(**bad))
        blocked = confirm(w, method, 422)
        assert blocked["error"]["code"] == "REFERENCE_MATERIAL_BLOCKED"
    # Examples and sources may hold the reference's own sentence and names: they stay local.
    method = methods(
        w,
        "post",
        "/transferable-methods",
        201,
        **_fields(
            positive_example=sentence,
            sources=[{"kind": "mechanism", "conclusion_id": conclusion["id"]}],
        ),
    )
    assert confirm(w, method)["status"] == "active"


def test_drafting_planning_and_review_requests_carry_methods_without_examples(
    workflow, monkeypatch
):
    w = workflow
    w.base_writing = f"/api/v1/projects/{w.project}/writing"

    def api(method, path, expected=200, **body):
        kwargs = {"headers": w.headers} if method != "get" else {}
        if method != "get":
            kwargs["json"] = body
        response = getattr(w.client, method)(w.base_writing + path, **kwargs)
        assert response.status_code == expected, response.text
        return response.json()

    example = "她说明天一定回来，读者却知道桥已经断了。"
    method = api(
        "post", "/transferable-methods", 201, **_fields(layers=["planning", "drafting", "review"])
    )
    method = api(
        "post",
        f"/transferable-methods/{method['id']}/confirm",
        expected_version=method["version"],
        confirmed=True,
    )

    # Drafting: zero methods chosen -> nothing added; chosen -> one writing_rules source.
    api(
        "post",
        "/method-applications",
        201,
        layer="drafting",
        chapter_id=w.chapter,
        features=["读者知情", "角色误信"],
        method_ids=[],
    )
    before = create_run(w, max_steps=2, max_output_characters=600)
    assert "writing_rules" not in before["context"]["manifest"]["included_sources"]
    api(
        "post",
        "/method-applications",
        201,
        layer="drafting",
        chapter_id=w.chapter,
        features=["读者知情", "角色误信"],
        method_ids=[method["id"]],
    )
    prepared = create_run(w, max_steps=2, max_output_characters=600)
    manifest = prepared["context"]["manifest"]
    assert "writing_rules" in manifest["included_sources"]
    source = next(s for s in manifest["sources"] if s["source"] == "writing_rules")
    assert source["references"] == [[method["id"], method["current"]["id"]]]
    assert "满足前提" in source["reason"]
    generate(w, prepared)
    sent = "".join(message.content for message in w.calls[-1][1])
    assert OPERATION in sent and "不借用任何范文的句子" in sent
    assert example not in sent and PROMISE["negative_example"] not in sent
    assert "作者自己的改稿经验" not in sent  # sources stay in the library

    # Disabling the method drops it from new requests (history keeps its record).
    current = api("get", f"/transferable-methods/{method['id']}")
    api(
        "post",
        f"/transferable-methods/{method['id']}/disable",
        expected_version=current["version"],
    )
    after = create_run(w, max_steps=2, max_output_characters=600)
    assert "writing_rules" not in after["context"]["manifest"]["included_sources"]
    history = api("get", f"/method-applications?layer=drafting&chapter_id={w.chapter}")
    assert history[0]["chosen"][0]["method_id"] == method["id"]
    assert history[0]["in_use"] == [] and history[0]["dropped"][0]["reason"].startswith(
        "方法已停用"
    )
    current = api("get", f"/transferable-methods/{method['id']}")
    api("post", f"/transferable-methods/{method['id']}/enable", expected_version=current["version"])

    # Plot planning: the frozen proposal request carries the abstract block only.
    api(
        "post",
        "/method-applications",
        201,
        layer="planning",
        features=["读者知情", "角色误信"],
        method_ids=[method["id"]],
    )
    goal = w.client.post(
        f"/api/v1/projects/{w.project}/arc-plans",
        headers=w.headers,
        json={"scope": "book", "title": "全书目标", "expected_version": 0},
    )
    assert goal.status_code == 201, goal.text
    proposal = w.client.post(
        f"/api/v1/projects/{w.project}/plan-proposals",
        headers=w.headers,
        json={"goal_id": goal.json()["id"], "profile_id": "default-local"},
    ).json()
    assert OPERATION in proposal["request_preview"]
    assert "transferable_methods" in proposal["request_preview"]
    assert example not in proposal["request_preview"]

    # Review: reviewers read the same layer-specific application.
    transfer = w.app.state.writing_studio_service.transfer_service
    assert isinstance(transfer, TransferableMethodService)
    assert w.app.state.story_memory_service.team_reviews.method_reader == transfer.current
    assert transfer.current(w.project, "review", w.chapter) is None  # never chosen for review
    api(
        "post",
        "/method-applications",
        201,
        layer="review",
        chapter_id=w.chapter,
        features=["读者知情", "角色误信"],
        method_ids=[method["id"]],
    )
    review = transfer.current(w.project, "review", w.chapter)
    assert review is not None and OPERATION in review["text"] and example not in review["text"]


# ------------------------------------------------------------------ migration


def test_migration_adds_method_tables_and_triggers_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "methods.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0044_add_reference_mechanics").returncode == 0
    triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'"))
    tables = set(objects("SELECT name FROM sqlite_master WHERE type='table'"))
    upgraded = _run_alembic(path, "upgrade", "0046_add_transferable_methods")
    assert upgraded.returncode == 0, upgraded.stderr
    new_tables = set(objects("SELECT name FROM sqlite_master WHERE type='table'")) - tables
    assert {name for (name,) in new_tables} == {
        "writing_methods",
        "writing_method_versions",
        "writing_method_applications",
    }
    new_triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) - triggers
    assert len(new_triggers) == 6
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO writing_methods VALUES ('m', 'p', 'active', 1, 1, '', '', '{}')"
        )
        connection.execute("INSERT INTO writing_method_versions VALUES ('v', 'm', 1, '', '{}')")
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM writing_methods")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE writing_methods SET project_id = 'q'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE writing_methods SET current_number = 0")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE writing_methods SET status = 'gone'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE writing_method_versions SET fields = '[]'")
        connection.execute("UPDATE writing_methods SET status = 'disabled', version = 2")
        connection.commit()
    refused = _run_alembic(path, "downgrade", "0044_add_reference_mechanics")
    assert refused.returncode != 0 and "must be retained" in refused.stderr
    path = tmp_path / "empty.sqlite3"
    assert _run_alembic(path, "upgrade", "0046_add_transferable_methods").returncode == 0
    down = _run_alembic(path, "downgrade", "0044_add_reference_mechanics")
    assert down.returncode == 0, down.stderr
    assert set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
    assert set(objects("SELECT name FROM sqlite_master WHERE type='table'")) == tables
