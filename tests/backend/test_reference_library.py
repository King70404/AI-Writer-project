"""P3-01 whole-book reference library: chunked import, locators, resumable studies,
change-aware re-analysis, coverage labels, evidence tracing and the original-request
boundary. Every model call goes through the composed gateway with a fake transport."""

import hashlib
import json
import sqlite3
from contextlib import closing

import pytest
from tests.backend.test_candidate_edits_budget import put_budget
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_writing_studio import studio

from aiwebnovel.ai_writing.application.models import GeneratedText, GenerationMessage
from aiwebnovel.ai_writing.errors import ReferenceMaterialBlocked
from aiwebnovel.ai_writing.web import map_error
from aiwebnovel.usage.attribution import current_usage_attribution, usage_attribution
from aiwebnovel.writing_studio.application.library import (
    coverage_label,
    parse_finding,
    parse_material,
)
from aiwebnovel.writing_studio.application.library_service import ReferenceLibraryService

__all__ = ["studio"]

BOOK = """第一卷 雨城
第1章 雨夜
沈砚推开旧书店的门，铜铃在潮湿的空气里响了三声。
柜台后面没有人，只有一盏绿罩台灯照着摊开的账本。
沈砚说，“有人吗。我来取那本修好的地图。”
***
顾青从里间走出来，袖口沾着胶水，她先看了一眼窗外的雨。
顾青说，“地图修好了，可是有人昨晚来问过它。”
沈砚把伞靠在门边，没有追问那个人是谁。
第2章 账本
第二天清晨，账本上多了一行陌生的笔迹，写着一个早已拆除的码头。
沈砚说，“这个码头二十年前就没了。”
顾青说，“所以问地图的人，不是想去那里，而是想让我们去。”
第二卷 码头
第3章 旧址
码头旧址只剩下一排生锈的系船柱，潮水退得很远。
沈砚在第三根柱子下面摸到一个用油布包着的铁盒。
铁盒里没有地图，只有一张写着书店地址的旧船票。
"""


def _chunks(text, size):
    return [text[i : i + size] for i in range(0, len(text), size)]


def _fake_reply(messages, *, bad=False):
    data = json.loads(messages[1].content)
    first = data["sentences"][0]["id"]
    last = data["sentences"][-1]["id"]
    evidence = ["p99.s1"] if bad else [first]
    return json.dumps(
        {
            "relevance": "relevant",
            "observations": [
                {
                    "aspect": "铺垫",
                    "claim": "开场先给出可观察的异常细节，再让人物不追问，形成悬念。",
                    "kind": "observation",
                    "evidence": evidence,
                },
                {
                    "aspect": "读者承诺",
                    "claim": "可能是在用结尾的未解问题承诺后文揭示。",
                    "kind": "hypothesis",
                    "evidence": [last],
                },
            ],
        },
        ensure_ascii=False,
    )


@pytest.fixture
def library(studio, monkeypatch):
    service = studio.service.library_service
    assert isinstance(service, ReferenceLibraryService)
    calls = []
    control = {"bad": set(), "hook": None}

    def fake(profile, messages, *, api_key, max_output_tokens):
        attribution = current_usage_attribution()
        calls.append((messages, attribution))
        if control["hook"] is not None:
            control["hook"](len(calls))
        bad = len(calls) in control["bad"]
        if attribution.operation != "reference_analysis":
            return GeneratedText("原创候选。", "study-test")
        return GeneratedText(_fake_reply(messages, bad=bad), "study-test")

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", fake)
    studio.library = service
    studio.transport_calls = calls
    studio.control = control
    return studio


def call(w, method, path, expected=200, **body):
    kwargs = {"headers": w.headers} if method != "get" else {}
    if method != "get":
        kwargs["json"] = body
    response = getattr(w.client, method)(w.base + path, **kwargs)
    assert response.status_code == expected, response.text
    if method == "get":
        assert response.headers["cache-control"] == "no-store"
    return response.json()


def import_book(w, text, work=None, size=120):
    if work is None:
        work = call(
            w,
            "post",
            "/reference-works",
            201,
            title="雨城旧书店",
            rights_declared=True,
            rights_basis="作者自有授权的练习材料",
        )
    parts = _chunks(text, size)
    work = call(
        w,
        "post",
        f"/reference-works/{work['id']}/materials",
        201,
        expected_version=work["version"],
        chunk_count=len(parts),
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        characters=len(text),
    )
    number = work["upload"]["material_number"]
    for ordinal in reversed(range(1, len(parts) + 1)):
        call(
            w,
            "put",
            f"/reference-works/{work['id']}/materials/{number}/chunks/{ordinal}",
            text=parts[ordinal - 1],
        )
    return call(
        w,
        "post",
        f"/reference-works/{work['id']}/materials/{number}/finalize",
        expected_version=work["version"],
    )


def ledger_rows(w):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(
            "SELECT operation, task_id FROM model_usage_attempts ORDER BY rowid"
        ).fetchall()


def create_study(w, work, **extra):
    return call(
        w,
        "post",
        f"/reference-works/{work['id']}/studies",
        201,
        question="为什么读者会想翻下一章",
        profile_id="default-local",
        **extra,
    )


def run(w, study, expected=200, **extra):
    body = {"expected_version": study["version"], "max_segments": 10, **extra}
    return call(w, "post", f"/reference-studies/{study['id']}/run", expected, **body)


# ------------------------------------------------------------------ import and locators


def test_rights_declaration_chunked_import_and_exact_locators(library):
    w = library
    refused = call(
        w,
        "post",
        "/reference-works",
        422,
        title="无声明",
        rights_declared=False,
        rights_basis="未声明",
    )
    assert refused["error"]["code"] == "REFERENCE_RIGHTS_REQUIRED"
    work = call(
        w,
        "post",
        "/reference-works",
        201,
        title="雨城旧书店",
        rights_declared=True,
        rights_basis="公版作品练习",
    )
    assert work["rights"]["declared"] is True and work["current_material"] is None
    parts = _chunks(BOOK, 100)
    started = call(
        w,
        "post",
        f"/reference-works/{work['id']}/materials",
        201,
        expected_version=work["version"],
        chunk_count=len(parts),
        sha256=hashlib.sha256(BOOK.encode()).hexdigest(),
        characters=len(BOOK),
    )
    base = f"/reference-works/{work['id']}/materials/1"
    first = call(w, "put", base + "/chunks/2", text=parts[1])
    assert first == {"stored": True, "received": [2]}
    again = call(w, "put", base + "/chunks/2", text=parts[1])
    assert again["stored"] is False  # same chunk again is a no-op (resumable upload)
    clash = call(w, "put", base + "/chunks/2", 409, text="不同的内容")
    assert clash["error"]["code"] == "REFERENCE_CONFLICT"
    call(w, "put", base + "/chunks/99", 422, text="越界")
    early = call(w, "post", base + "/finalize", 409, expected_version=started["version"])
    assert early["error"]["code"] == "REFERENCE_CONFLICT"
    progress = call(w, "get", f"/reference-works/{work['id']}")
    assert progress["upload"]["received"] == [2]
    for ordinal, text in enumerate(parts, 1):
        if ordinal != 2:
            call(w, "put", base + f"/chunks/{ordinal}", text=text)
    done = call(w, "post", base + "/finalize", expected_version=started["version"])
    assert done["current_material"] == 1 and done["upload"] is None
    counts = done["materials"][0]["counts"]
    assert counts["volumes"] == 2 and counts["chapters"] == 3 and counts["scenes"] == 4
    assert counts["segments"] == 4 and counts["characters"] > 0
    assert "沈砚" in done["suggested_terms"] and "顾青" in done["suggested_terms"]
    assert done["protected_terms"] == []  # suggestions are never enforced unconfirmed
    outline = done["outline"]
    assert [c["chapter_title"] for c in outline] == ["第1章 雨夜", "第2章 账本", "第3章 旧址"]
    assert [c["volume_index"] for c in outline] == [1, 1, 2]
    assert len(outline[0]["segments"]) == 2  # scene break splits chapter one
    segment = call(
        w, "get", f"/reference-works/{work['id']}/segments/{outline[0]['segments'][1]['id']}"
    )
    first_sentence = segment["sentences"][0]
    assert first_sentence["volume_index"] == 1 and first_sentence["chapter_index"] == 1
    assert first_sentence["scene_index"] == 2 and first_sentence["paragraph_index"] == 4
    assert first_sentence["sentence_index"] == 1 and first_sentence["key"] == "p1.s1"
    assert BOOK[first_sentence["start"] : first_sentence["end"]] == first_sentence["text"]
    assert first_sentence["text"].startswith("顾青从里间走出来")
    for item in segment["sentences"]:
        assert BOOK[item["start"] : item["end"]] == item["text"]
    assert w.transport_calls == [] and ledger_rows(w) == []  # importing never calls a model


def test_parser_covers_every_line_and_splits_long_scenes():
    long_paragraph = "这是一个很长的句子，用于测试切分。" * 500
    structure = parse_material("第1章 长\n" + long_paragraph + "\n第二段。\n")
    assert len(structure.segments) >= 2
    assert all(s.end - s.start <= 6000 for s in structure.segments)
    flat = parse_material("没有标题的一段。\n第二段。\n")
    assert flat.segments[0].chapter_title == "正文" and flat.chapters == 1
    assert coverage_label(1, 4) == "仅基于 1/4 段，不代表全书"
    assert coverage_label(4, 4) == "已覆盖全书全部段落"


# ------------------------------------------------------------------ studies


def test_paused_study_resumes_without_repeating_finished_segments(library):
    w = library
    work = import_book(w, BOOK)
    study = create_study(w, work)
    assert study["progress"] == {
        "selected": 4,
        "analyzed": 0,
        "reused": 0,
        "failed": 0,
        "pending": 4,
        "in_flight": None,
    }
    preview = call(w, "get", f"/reference-studies/{study['id']}/estimate")
    assert preview["remaining_requests"] == 4 and preview["next"]["decision"] == "allowed"
    assert preview["next"]["input_tokens_upper"] > 0

    # The author pauses while the second request is in flight; the run stops after it.
    def pause_on_second(count):
        if count == 2:
            current = w.library._store.get_study(w.project, study["id"])
            w.library.pause(w.project, study["id"], expected_version=current["version"])

    w.control["hook"] = pause_on_second
    paused = run(w, study)
    assert len(w.transport_calls) == 2
    assert paused["status"] == "paused" and paused["progress"]["analyzed"] == 2
    w.control["hook"] = None
    resumed = run(w, paused)
    assert len(w.transport_calls) == 4 and resumed["status"] == "complete"
    sent = [json.loads(m[1].content)["sentences"][0]["text"] for m, _ in w.transport_calls]
    assert len(set(sent)) == 4  # every segment exactly once
    again = run(w, resumed)
    assert len(w.transport_calls) == 4 and again["progress"]["analyzed"] == 4
    rows = ledger_rows(w)
    assert rows == [("reference_analysis", study["id"])] * 4
    assert all(a.operation == "reference_analysis" for _, a in w.transport_calls)
    assert again["cost"]["attempts"] == 4
    assert again["coverage"]["whole_book"] is True
    assert again["summary"]["book"]["label"] == "已覆盖全书全部段落"


def test_material_change_reanalyses_only_affected_segments(library):
    w = library
    work = import_book(w, BOOK)
    study = run(w, create_study(w, work))
    assert len(w.transport_calls) == 4
    changed = BOOK.replace("铁盒里没有地图", "铁盒里依然没有地图")
    work = call(w, "get", f"/reference-works/{work['id']}")
    second = import_book(w, changed, work=work)
    assert second["current_material"] == 2
    assert second["materials"][1]["changes"] == {
        "from_material": 1,
        "unchanged": 3,
        "new_or_changed": 1,
        "removed": 1,
    }
    rebased = call(
        w,
        "post",
        f"/reference-studies/{study['id']}/rebase",
        expected_version=study["version"],
    )
    assert rebased["material_number"] == 2
    assert rebased["rebases"][-1]["reused"] == 3 and rebased["rebases"][-1]["to_analyze"] == 1
    assert rebased["progress"]["pending"] == 1 and rebased["progress"]["reused"] == 3
    finished = run(w, rebased)
    assert len(w.transport_calls) == 5
    resent = json.loads(w.transport_calls[-1][0][1].content)
    assert any("依然没有地图" in s["text"] for s in resent["sentences"])
    assert finished["status"] == "complete" and finished["coverage"]["whole_book"] is True
    # Reused findings point at the new version's locations.
    for chapter in finished["summary"]["chapters"]:
        for observation in chapter["observations"]:
            for evidence in observation["evidence"]:
                assert evidence["material_number"] == 2
                assert changed[evidence["start"] : evidence["end"]] == evidence["text"]


def test_partial_scope_never_claims_the_whole_book(library):
    w = library
    work = import_book(w, BOOK)
    study = run(w, create_study(w, work, chapter_from=1, chapter_to=1))
    assert study["status"] == "complete"
    coverage = study["coverage"]
    assert coverage["whole_book"] is False and coverage["analyzed_segments"] == 2
    assert coverage["book_segments"] == 4 and coverage["not_selected_segments"] == 2
    assert coverage["label"] == "仅基于 2/4 段，不代表全书"
    assert study["summary"]["book"]["label"] == "仅基于 2/4 段，不代表全书"
    assert study["summary"]["book"]["whole_book"] is False
    keyword = create_study(w, work, keywords=["码头"])
    assert keyword["progress"]["selected"] == 2
    selection = w.library._store.get_study(w.project, keyword["id"])["selection"]
    assert all("含关键词 码头" in item["reason"] for item in selection)


def test_summaries_trace_every_claim_back_to_a_sentence(library):
    w = library
    work = import_book(w, BOOK)
    study = run(w, create_study(w, work))
    book = study["summary"]["book"]
    assert set(book["aspects"]) == {"铺垫", "读者承诺"}
    chapters = {c["chapter_index"]: c for c in study["summary"]["chapters"]}
    refs = {o["ref"]: o for c in chapters.values() for o in c["observations"]}
    for aspect in book["aspects"].values():
        for item in aspect["items"]:
            assert item["ref"] in refs  # book layer → chapter layer
            for evidence in item["evidence"]:
                segment = call(
                    w, "get", f"/reference-works/{work['id']}/segments/{evidence['segment_id']}"
                )
                sentence = next(s for s in segment["sentences"] if s["key"] == evidence["key"])
                assert sentence["chapter_index"] == item["chapter_index"]
                assert BOOK[sentence["start"] : sentence["end"]] == sentence["text"]
    volumes = {v["volume_index"]: v for v in study["summary"]["volumes"]}
    assert volumes[1]["chapters_touched"] == 2 and volumes[2]["chapters_touched"] == 1
    assert chapters[1]["coverage"] == "已覆盖本章全部段落"
    kinds = {o["kind"] for o in refs.values()}
    assert kinds == {"observation", "hypothesis"}


def test_invalid_evidence_is_a_missed_segment_and_retry_resends_only_it(library):
    w = library
    work = import_book(w, BOOK)
    w.control["bad"] = {2}
    study = run(w, create_study(w, work))
    assert len(w.transport_calls) == 2  # the failure stops the batch; nothing auto-resent
    assert study["last_error"] == "LibraryOutputInvalid"
    assert study["progress"]["failed"] == 1 and study["progress"]["pending"] == 2
    assert [m["status"] for m in study["missed"]] == ["failed", "pending", "pending"]
    assert study["missed"][0]["error"] == "LibraryOutputInvalid"
    w.control["bad"] = set()
    rest = run(w, study)
    assert len(w.transport_calls) == 4 and rest["status"] == "partial"
    retried = run(w, rest, retry_failed=True)
    assert len(w.transport_calls) == 5 and retried["status"] == "complete"
    assert retried["missed"] == []


def test_strict_budget_refusal_sends_nothing_and_keeps_the_segment_pending(library):
    w = library
    work = import_book(w, BOOK)
    study = create_study(w, work)
    put_budget(w, task_limit="1")
    preview = call(w, "get", f"/reference-studies/{study['id']}/estimate")
    assert preview["next"]["decision"] == "refused"
    refused = run(w, study, 409)
    assert refused["error"]["code"] == "AI_BUDGET_REFUSED"
    assert w.transport_calls == [] and ledger_rows(w) == []
    reread = call(w, "get", f"/reference-studies/{study['id']}")
    assert reread["progress"]["pending"] == 4 and reread["progress"]["in_flight"] is None
    assert reread["last_error"] == "BudgetRefused"


def test_interrupted_request_is_recorded_failed_and_not_resent(library):
    w = library
    work = import_book(w, BOOK)
    study = create_study(w, work)
    store = w.library._store
    first = study["missed"][0]
    content_hash = next(
        item["content_hash"]
        for item in store.get_study(w.project, study["id"])["selection"]
        if item["segment_id"] == first["segment_id"]
    )
    store.mutate_study(
        w.project,
        study["id"],
        None,
        lambda p: {
            **p,
            "in_flight": {"content_hash": content_hash, "attempt": 1, "started_at": "x"},
        },
    )
    busy = run(w, call(w, "get", f"/reference-studies/{study['id']}"), 409)
    assert busy["error"]["code"] == "REFERENCE_CONFLICT"
    w.library.recover_interrupted()
    recovered = call(w, "get", f"/reference-studies/{study['id']}")
    assert recovered["progress"]["failed"] == 1 and recovered["progress"]["in_flight"] is None
    assert recovered["missed"][0]["error"] == "Interrupted"
    assert w.transport_calls == []


# ------------------------------------------------------------------ boundary


def test_original_requests_never_carry_reference_sentences_or_protected_names(library):
    w = library
    work = import_book(w, BOOK)
    composed = w.library._provider  # the shared metered provider used by every service
    snapshot = w.service._model_reader("default-local")

    def send(operation, text):
        with usage_attribution(operation, "task-1", project_id=w.project):
            return composed(
                snapshot.id,
                (GenerationMessage("system", "写作"), GenerationMessage("user", text)),
                1000,
                snapshot,
            )

    copied = json.dumps(
        {"draft": "前情，码头旧址只剩下一排生锈的系船柱，潮水退得很远。"}, ensure_ascii=False
    )
    for operation in ("method_trial", "generation", "chapter_draft", "revision"):
        with pytest.raises(ReferenceMaterialBlocked):
            send(operation, copied)
    assert w.transport_calls == [] and ledger_rows(w) == []  # refused before ledger/network
    assert send("method_trial", "沈砚的名字在作者确认前仍可使用。").text  # not yet protected
    assert len(w.transport_calls) == 1
    work = call(w, "get", f"/reference-works/{work['id']}")
    call(
        w,
        "put",
        f"/reference-works/{work['id']}/protected-terms",
        expected_version=work["version"],
        terms=["沈砚", "顾青"],
    )
    with pytest.raises(ReferenceMaterialBlocked):
        send("generation", "主角沈砚走进雨里。")
    assert len(w.transport_calls) == 1
    assert send("generation", "原创主角林岚走进雪夜，短句不会误伤。").text
    assert len(w.transport_calls) == 2
    # Reference study requests themselves are exempt (they analyse the material).
    study = run(w, create_study(w, work))
    assert study["progress"]["analyzed"] == 4
    error = map_error(ReferenceMaterialBlocked())
    assert error.status_code == 422 and error.code == "REFERENCE_MATERIAL_BLOCKED"


def test_finding_parser_rejects_foreign_sentences_and_unknown_aspects():
    segment = parse_material("第1章 一\n第一句。第二句。\n").segments[0]
    good = {
        "relevance": "partial",
        "observations": [
            {"aspect": "节奏", "claim": "短句加速", "kind": "observation", "evidence": ["p1.s2"]}
        ],
    }
    assert parse_finding(json.dumps(good), segment).observations[0].evidence == ("p1.s2",)
    for change in (
        {"evidence": ["p2.s1"]},
        {"aspect": "作者本意"},
        {"kind": "fact"},
        {"evidence": []},
        {"claim": ""},
    ):
        bad = {**good, "observations": [{**good["observations"][0], **change}]}
        with pytest.raises(Exception, match="cite existing"):
            parse_finding(json.dumps(bad), segment)


# ------------------------------------------------------------------ migration


def test_migration_adds_library_tables_and_triggers_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "library.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0042_add_revision_rounds").returncode == 0
    triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'"))
    tables = set(objects("SELECT name FROM sqlite_master WHERE type='table'"))
    upgraded = _run_alembic(path, "upgrade", "0043_add_reference_library")
    assert upgraded.returncode == 0, upgraded.stderr
    new_tables = set(objects("SELECT name FROM sqlite_master WHERE type='table'")) - tables
    assert {name for (name,) in new_tables} == {
        "reference_works",
        "reference_material_chunks",
        "reference_segments",
        "reference_studies",
        "reference_findings",
    }
    new_triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) - triggers
    assert len(new_triggers) == 10
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("INSERT INTO reference_works VALUES ('w', 'p', 1, '', '', '{}')")
        connection.execute("INSERT INTO reference_segments VALUES ('s', 'w', 1, 1, 'h', '{}')")
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM reference_works")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE reference_segments SET content_hash = 'x'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE reference_works SET project_id = 'q'")
        connection.execute("UPDATE reference_works SET version = 2")
    refused = _run_alembic(path, "downgrade", "0042_add_revision_rounds")
    assert refused.returncode != 0 and "must be retained" in refused.stderr
    path = tmp_path / "empty.sqlite3"
    assert _run_alembic(path, "upgrade", "0043_add_reference_library").returncode == 0
    down = _run_alembic(path, "downgrade", "0042_add_revision_rounds")
    assert down.returncode == 0, down.stderr
    assert set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
    assert set(objects("SELECT name FROM sqlite_master WHERE type='table'")) == tables
