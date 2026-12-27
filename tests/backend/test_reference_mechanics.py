"""P3-02 longform mechanics: cross-chapter mechanism chains, five separately stored
conclusion parts, comparisons across works and within one work, locatable evidence
gaps, rejection of unsupported or over-claiming conclusions, budget and migration.
Every model call goes through the composed gateway with a fake transport."""

import json
import sqlite3
from contextlib import closing

import pytest
from tests.backend.test_candidate_edits_budget import put_budget
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_reference_library import BOOK, call, import_book, ledger_rows
from tests.backend.test_writing_studio import studio

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.usage.attribution import current_usage_attribution
from aiwebnovel.writing_studio.application.library import LibraryOutputInvalid, parse_material
from aiwebnovel.writing_studio.application.mechanism import (
    Tagged,
    forbidden_assertion,
    parse_mechanism,
)
from aiwebnovel.writing_studio.application.mechanism_service import ReferenceMechanismService

__all__ = ["studio"]

OTHER = """第1章 灯塔
林照在灯塔顶层发现日志缺了最后一页，撕口还很新。
守塔人说，“那一页记的是三十年前的一次停电。”
第2章 停电
当晚灯塔真的停电了，海面上出现一艘没有灯的船。
林照数着船身的划痕，发现它们和日志封面上的刻痕一样。
第3章 来船
船上的人递来那一页日志，上面只写着林照自己的名字。
"""


def _segments(data):
    return {item["tag"]: item for item in data["segments"]}


def _first(data, chapter, scope="A"):
    for item in data["segments"]:
        if item["scope"] == scope and item["location"]["chapter"] == chapter:
            return item["sentences"]
    return None


def _conclusion(evidence, scopes=("A",), chain="c1", **changes):
    base = {
        "chain": chain,
        "scopes": list(scopes),
        "text_observation": "第一章末尾留下未解的问题，第三章用实物回应它。",
        "evidence": evidence,
        "interpretive_hypothesis": "可能是用前章的悬念把注意力推向后章。",
        "alternative_explanation": "也可能只是在交代地点，悬念是附带效果。",
        "counterexample": "材料中未见反例",
        "counter_evidence": [],
        "expected_reader_response": "可能会想知道问地图的人是谁。",
    }
    return {**base, **changes}


def _last(data, chapter, scope="A"):
    found = None
    for item in data["segments"]:
        if item["scope"] == scope and item["location"]["chapter"] == chapter:
            found = item["sentences"]
    return found


def chain_reply(data):
    one, two, three = _last(data, 1), _first(data, 2), _first(data, 3)
    links = []
    if one:
        links.append({"stage": "读者承诺", "evidence": [one[-1]["id"]]})
    if two:
        links.append({"stage": "阻碍升级", "evidence": [two[0]["id"]]})
    if three:
        links.append({"stage": "兑现", "evidence": [three[-1]["id"]]})
    evidence = [links[0]["evidence"][0], links[-1]["evidence"][0]]
    return {
        "chains": [{"key": "c1", "scope": "A", "label": "地图之谜", "links": links}],
        "conclusions": [_conclusion(evidence)],
    }


def compare_reply(data):
    a = next(i for i in data["segments"] if i["scope"] == "A")["sentences"][0]["id"]
    b = next(i for i in data["segments"] if i["scope"] == "B")["sentences"][0]["id"]
    return {
        "chains": [
            {
                "key": "c1",
                "scope": "A",
                "label": "甲",
                "links": [{"stage": "铺垫", "evidence": [a]}],
            },
            {
                "key": "c2",
                "scope": "B",
                "label": "乙",
                "links": [{"stage": "铺垫", "evidence": [b]}],
            },
        ],
        "conclusions": [_conclusion([a, b], scopes=("A", "B"), chain=None)],
    }


@pytest.fixture
def mech(studio, monkeypatch):
    service = studio.service.mechanism_service
    assert isinstance(service, ReferenceMechanismService)
    calls = []
    control = {"reply": None}

    def fake(profile, messages, *, api_key, max_output_tokens):
        attribution = current_usage_attribution()
        calls.append((messages, attribution))
        data = json.loads(messages[1].content)
        reply = control["reply"] or (chain_reply if data["mode"] == "chain" else compare_reply)
        produced = reply(data)
        text = produced if isinstance(produced, str) else json.dumps(produced, ensure_ascii=False)
        return GeneratedText(text, "study-test")

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", fake)
    studio.mechanisms = service
    studio.transport_calls = calls
    studio.control = control
    return studio


def create(w, scopes, expected=201, **extra):
    body = {
        "question": "为什么第2章能让人想翻下一章",
        "mode": "chain",
        "profile_id": "default-local",
        "scopes": scopes,
        **extra,
    }
    return call(w, "post", "/reference-mechanisms", expected, **body)


def run(w, analysis, expected=200, **extra):
    body = {"expected_version": analysis["version"], **extra}
    return call(w, "post", f"/reference-mechanisms/{analysis['id']}/run", expected, **body)


def rows(w, sql):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql).fetchall()


def other_work(w):
    work = call(
        w,
        "post",
        "/reference-works",
        201,
        title="灯塔日志",
        rights_declared=True,
        rights_basis="作者自有授权的练习材料",
    )
    return import_book(w, OTHER, work)


# ------------------------------------------------------------------ chains and page turn


def test_page_turn_answer_points_back_to_previous_and_next_chapter(mech):
    w = mech
    work = import_book(w, BOOK)
    analysis = create(w, [{"work_id": work["id"]}], focus_chapter=2)
    assert analysis["result"] is None and analysis["page_turn"]["answerable"] is False
    preview = call(w, "get", f"/reference-mechanisms/{analysis['id']}/estimate")
    assert preview["next"]["decision"] in ("allowed", "warning", "unpriced")
    assert preview["segments_sent"] == 4 and preview["segments_left_out"] == 0
    assert w.transport_calls == []

    done = run(w, analysis)
    assert len(w.transport_calls) == 1
    assert ledger_rows(w) == [("reference_analysis", analysis["id"])]
    chain = done["result"]["chains"][0]
    assert chain["chapters"] == [1, 2, 3] and chain["cross_chapter"] is True
    assert chain["starts_at"] == "读者承诺" and chain["pays_off_at"] == 3
    turn = done["page_turn"]
    assert turn["answerable"] is True and turn["missing"] == []
    assert [e["chapter_index"] for e in turn["prior"]] == [1]
    assert [e["chapter_index"] for e in turn["next"]] == [3]
    assert turn["prior"][0]["text"] == "沈砚把伞靠在门边，没有追问那个人是谁。"
    assert turn["next"][0]["text"] == "铁盒里没有地图，只有一张写着书店地址的旧船票。"
    for item in turn["prior"] + turn["focus"] + turn["next"]:
        assert BOOK[item["start"] : item["end"]] == item["text"]  # back to the real sentence
    assert done["gaps"]["missing_stages"][0]["stages"] == [
        "开篇信息",
        "铺垫",
        "误导",
        "揭示",
        "高潮",
        "余波",
    ]
    assert done["gaps"]["unanalyzed_segments"] == []
    stale = run(w, analysis, 409)
    assert stale["error"]["code"] == "REFERENCE_CONFLICT" and len(w.transport_calls) == 1


def test_five_conclusion_parts_are_stored_separately_and_labelled_as_hypotheses(mech):
    w = mech
    work = import_book(w, BOOK)
    done = run(w, create(w, [{"work_id": work["id"]}], focus_chapter=2))
    stored = rows(
        w,
        "SELECT text_observation, interpretive_hypothesis, alternative_explanation, "
        "counterexample, expected_reader_response FROM reference_mechanism_conclusions",
    )
    assert stored == [
        (
            "第一章末尾留下未解的问题，第三章用实物回应它。",
            "可能是用前章的悬念把注意力推向后章。",
            "也可能只是在交代地点，悬念是附带效果。",
            "材料中未见反例",
            "可能会想知道问地图的人是谁。",
        )
    ]
    assert rows(
        w, "SELECT count(*), min(chapter_index), max(chapter_index) FROM reference_mechanism_links"
    ) == [(3, 1, 3)]
    parts = done["result"]["conclusions"][0]["parts"]
    assert [parts[name]["kind"] for name in parts] == [
        "observation",
        "hypothesis",
        "hypothesis",
        "observation",
        "hypothesis",
    ]
    assert parts["expected_reader_response"]["label"] == "预期读者反应\uff08假设\uff09"
    assert "不代表真实读者留存或作者本意" in done["epistemic_notice"]
    assert done["gaps"]["counterexamples_without_evidence"] == [1]
    with closing(sqlite3.connect(w.db)) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE reference_mechanism_conclusions SET counterexample = 'x'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM reference_mechanism_links")


# ------------------------------------------------------------------ comparisons


def test_compare_two_works_and_worked_versus_failed_parts_of_one_work(mech):
    w = mech
    work = import_book(w, BOOK)
    lighthouse = other_work(w)
    same = create(w, [{"work_id": work["id"]}, {"work_id": work["id"]}], 422, mode="compare_works")
    assert same["error"]["code"] == "REFERENCE_INPUT_INVALID"
    compared = run(
        w,
        create(
            w,
            [{"work_id": work["id"]}, {"work_id": lighthouse["id"]}],
            mode="compare_works",
            question="两部作品如何用旧物件提出悬念",
        ),
    )
    sides = compared["result"]["comparisons"][0]["sides"]
    assert [s["work_title"] for s in sides] == ["雨城旧书店", "灯塔日志"]
    assert all(s["evidence"] and s["evidence"][0]["work_id"] for s in sides)
    assert sides[1]["evidence"][0]["text"] == "林照在灯塔顶层发现日志缺了最后一页，撕口还很新。"

    unlabeled = create(
        w,
        [{"work_id": work["id"], "chapter_to": 1}, {"work_id": work["id"], "chapter_from": 3}],
        422,
        mode="compare_outcomes",
    )
    assert unlabeled["error"]["code"] == "REFERENCE_INPUT_INVALID"
    outcomes = run(
        w,
        create(
            w,
            [
                {"work_id": work["id"], "chapter_to": 1, "outcome": "worked"},
                {"work_id": work["id"], "chapter_from": 3, "outcome": "failed"},
            ],
            mode="compare_outcomes",
            question="同一作品里悬念成立和落空的段落差在哪",
        ),
    )
    labels = [s["outcome_label"] for s in outcomes["result"]["comparisons"][0]["sides"]]
    assert labels == ["作者标注\uff1a成功段落", "作者标注\uff1a失效段落"]
    chapters = [
        s["evidence"][0]["chapter_index"] for s in outcomes["result"]["comparisons"][0]["sides"]
    ]
    assert chapters == [1, 3]


# ------------------------------------------------------------------ gaps


def test_evidence_gaps_name_missing_links_neighbours_and_unsent_segments(mech, monkeypatch):
    w = mech
    work = import_book(w, BOOK)
    narrow = run(
        w, create(w, [{"work_id": work["id"], "chapter_from": 2, "chapter_to": 2}], focus_chapter=2)
    )
    turn = narrow["page_turn"]
    assert turn["answerable"] is False
    assert turn["missing"] == ["缺少前章证据", "缺少后章证据"]
    assert [g["chapter_index"] for g in narrow["gaps"]["missing_neighbour_chapters"]] == [1, 3]

    monkeypatch.setattr(
        "aiwebnovel.writing_studio.application.mechanism_service.MAX_REQUEST_CHARS", 120
    )
    capped = create(w, [{"work_id": work["id"]}], focus_chapter=2)
    sent = [i["chapter_index"] for i in capped["selection"] if i["included"]]
    assert sent == [2]  # the focus chapter goes first under the cap
    left = capped["gaps"]["unanalyzed_segments"]
    assert {g["chapter_index"] for g in left} == {1, 2, 3}  # nothing analysed yet
    done = run(w, capped)
    left = done["gaps"]["unanalyzed_segments"]
    assert [g["chapter_index"] for g in left] == [1, 1, 3]
    assert {g["reason"] for g in left} == {"超出单次分析上限，未发送"}
    assert done["page_turn"]["missing"] == ["缺少前章证据", "缺少后章证据"]
    assert [g["chapter_index"] for g in done["gaps"]["missing_neighbour_chapters"]] == [1, 3]


# ------------------------------------------------------------------ rejection


def test_unsupported_or_overclaiming_conclusions_are_rejected_and_not_retried(mech):
    w = mech
    work = import_book(w, BOOK)
    analysis = create(w, [{"work_id": work["id"]}], focus_chapter=2)

    def no_evidence(data):
        reply = chain_reply(data)
        reply["conclusions"][0]["evidence"] = []
        return reply

    w.control["reply"] = no_evidence
    failed = run(w, analysis)
    assert failed["result"] is None and failed["last_error"] == "LibraryOutputInvalid"
    assert failed["attempts"][0]["raw_reply"] and len(w.transport_calls) == 1
    assert failed["gaps"]["failed_attempts"] == [{"attempt": 1, "error": "LibraryOutputInvalid"}]
    assert rows(w, "SELECT count(*) FROM reference_mechanism_conclusions") == [(0,)]
    assert rows(w, "SELECT count(*) FROM reference_mechanism_links") == [(0,)]

    def claims_retention(data):
        reply = chain_reply(data)
        reply["conclusions"][0]["expected_reader_response"] = "读者确实会因此追读下一章。"
        return reply

    w.control["reply"] = claims_retention
    again = run(w, failed)
    assert again["result"] is None and len(again["attempts"]) == 2
    w.control["reply"] = None
    ok = run(w, again)
    assert ok["current_attempt"] == 3 and ok["result"]["attempt"] == 3
    assert len(w.transport_calls) == 3


def _tagged():
    structure = parse_material(BOOK)
    return [Tagged(f"S{i}", "A", f"seg{i}", s) for i, s in enumerate(structure.segments, 1)]


def test_parser_rejects_foreign_sentences_intent_claims_and_one_sided_comparisons():
    tagged = _tagged()
    good = {
        "chains": [
            {
                "key": "c1",
                "scope": "A",
                "label": "x",
                "links": [{"stage": "兑现", "evidence": ["S1:p1.s1"]}],
            }
        ],
        "conclusions": [_conclusion(["S1:p1.s1"])],
    }
    assert parse_mechanism(json.dumps(good), tagged, "chain").conclusions[0].evidence == (
        "S1:p1.s1",
    )
    variants = [
        {**good, "conclusions": [_conclusion(["S9:p1.s1"])]},  # unknown segment
        {**good, "conclusions": [_conclusion(["S1:p9.s1"])]},  # unknown sentence
        {
            **good,
            "conclusions": [
                _conclusion(["S1:p1.s1"], interpretive_hypothesis="作者本意是制造悬念。")
            ],
        },
        {**good, "conclusions": [_conclusion(["S1:p1.s1"], chain="zz")]},
        {**good, "conclusions": [{**_conclusion(["S1:p1.s1"]), "extra": 1}]},
        {
            **good,
            "chains": [
                {**good["chains"][0], "links": [{"stage": "伏笔回收", "evidence": ["S1:p1.s1"]}]}
            ],
        },
        {**good, "conclusions": []},
    ]
    for variant in variants:
        with pytest.raises(LibraryOutputInvalid):
            parse_mechanism(json.dumps(variant, ensure_ascii=False), tagged, "chain")
    with pytest.raises(LibraryOutputInvalid):
        parse_mechanism("not json", tagged, "chain")
    with pytest.raises(LibraryOutputInvalid):  # a comparison must cite both sides
        parse_mechanism(json.dumps(good), tagged, "compare_works")
    assert forbidden_assertion("真实留存会提高") and forbidden_assertion("作者想要读者哭")
    assert not forbidden_assertion("可能让读者想知道答案")


# ------------------------------------------------------------------ budget and recovery


def test_strict_budget_refusal_sends_nothing_and_interruption_is_not_resent(mech):
    w = mech
    work = import_book(w, BOOK)
    analysis = create(w, [{"work_id": work["id"]}], focus_chapter=2)
    put_budget(w, task_limit="1")
    preview = call(w, "get", f"/reference-mechanisms/{analysis['id']}/estimate")
    assert preview["next"]["decision"] == "refused"
    refused = run(w, analysis, 409)
    assert refused["error"]["code"] == "AI_BUDGET_REFUSED"
    assert w.transport_calls == [] and ledger_rows(w) == []
    reread = call(w, "get", f"/reference-mechanisms/{analysis['id']}")
    assert reread["in_flight"] is None and reread["last_error"] == "BudgetRefused"
    assert reread["attempts"] == []

    store = w.mechanisms._store
    store.mutate(w.project, analysis["id"], None, lambda p: {**p, "in_flight": {"attempt": 1}})
    busy = run(w, call(w, "get", f"/reference-mechanisms/{analysis['id']}"), 409)
    assert busy["error"]["code"] == "REFERENCE_CONFLICT"
    w.mechanisms.recover_interrupted()
    recovered = call(w, "get", f"/reference-mechanisms/{analysis['id']}")
    assert recovered["in_flight"] is None and recovered["last_error"] == "Interrupted"
    assert w.transport_calls == []
    listed = call(w, "get", "/reference-mechanisms")
    assert [item["id"] for item in listed] == [analysis["id"]]


def test_cloud_model_requires_consent(mech, monkeypatch):
    w = mech
    work = import_book(w, BOOK)
    analysis = create(w, [{"work_id": work["id"]}])
    snapshot = {**analysis["model_snapshot"], "kind": "cloud"}
    w.mechanisms._store.mutate(
        w.project, analysis["id"], None, lambda p: {**p, "model_snapshot": snapshot}
    )
    fresh = call(w, "get", f"/reference-mechanisms/{analysis['id']}")
    refused = run(w, fresh, 422)
    assert refused["error"]["code"] == "REFERENCE_CONSENT_REQUIRED" and w.transport_calls == []


# ------------------------------------------------------------------ migration


def test_migration_adds_mechanism_tables_and_triggers_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "mechanics.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0043_add_reference_library").returncode == 0
    triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'"))
    tables = set(objects("SELECT name FROM sqlite_master WHERE type='table'"))
    upgraded = _run_alembic(path, "upgrade", "0044_add_reference_mechanics")
    assert upgraded.returncode == 0, upgraded.stderr
    new_tables = set(objects("SELECT name FROM sqlite_master WHERE type='table'")) - tables
    assert {name for (name,) in new_tables} == {
        "reference_mechanism_analyses",
        "reference_mechanism_links",
        "reference_mechanism_conclusions",
    }
    new_triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) - triggers
    assert len(new_triggers) == 6
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO reference_mechanism_analyses VALUES ('a', 'p', 1, '', '', '{}')"
        )
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM reference_mechanism_analyses")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE reference_mechanism_analyses SET project_id = 'q'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO reference_mechanism_conclusions VALUES "
                "('c', 'a', 1, 1, NULL, '[]', '', 'h', 'a', 'c', 'r', '[]', '[]', '')"
            )
        connection.execute("UPDATE reference_mechanism_analyses SET version = 2")
        connection.commit()
    refused = _run_alembic(path, "downgrade", "0043_add_reference_library")
    assert refused.returncode != 0 and "must be retained" in refused.stderr
    path = tmp_path / "empty.sqlite3"
    assert _run_alembic(path, "upgrade", "0044_add_reference_mechanics").returncode == 0
    down = _run_alembic(path, "downgrade", "0043_add_reference_library")
    assert down.returncode == 0, down.stderr
    assert set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
    assert set(objects("SELECT name FROM sqlite_master WHERE type='table'")) == tables
