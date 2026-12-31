"""P4-04: observation points, the read-only completion report and the author record format.

Every book here is synthetic (built through the real application in a temporary folder)
and every report is a tool self-test: "合成数据自检，不代表作品质量". No model is called.
"""

# ruff: noqa: RUF001

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_TOOL = _ROOT / "scripts" / "p4_completion.py"


@pytest.fixture(scope="module")
def tool() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("p4_completion_under_test", _TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


@pytest.fixture(scope="module")
def synthetic(tool: ModuleType, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The CLI self-test once: a 3-volume synthetic book plus its report."""
    work = tmp_path_factory.mktemp("p4-04") / "work"
    assert tool.main(["self-test", "--work-root", str(work)]) == 0
    database = work / "root" / "data" / "aiwebnovel.sqlite3"
    report = json.loads((work / "report" / "report.json").read_text(encoding="utf-8"))
    with closing(sqlite3.connect(database)) as connection:
        project = connection.execute("SELECT id FROM projects").fetchone()[0]
    return {
        "work": work,
        "database": database,
        "project": project,
        "report": report,
        "markdown": (work / "report" / "report.md").read_text(encoding="utf-8"),
    }


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ledger(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["title"]: row for row in report["metrics"]["completion_ledger"]["rows"]}


def _authorized_feedback() -> dict[str, Any]:
    return {
        "enabled": True,
        "authorization": {
            "authorized_by": "作者",
            "authorized_at": "2027-01-05T10:00:00+08:00",
            "scope": "第 1–3 章试读",
            "channels": ["私下邀请"],
            "retention": "核对后 30 天删除",
            "invite_others": True,
            "no_identities": True,
        },
        "subjective_answers": [
            {
                "reader": "R1",
                "chapter": 3,
                "would_continue": "yes",
                "at": "2027-01-06T10:00:00+08:00",
            },
            {
                "reader": "R2",
                "chapter": 3,
                "would_continue": "unsure",
                "at": "2027-01-06T11:00:00+08:00",
            },
        ],
        "reading_logs": [
            {"reader": "R1", "from_chapter": 1, "to_chapter": 3, "at": "2027-01-06T12:00:00+08:00"},
        ],
    }


# ---------------------------------------------------------------------------- points


@pytest.mark.unit
def test_points_cover_the_five_checkpoints_and_every_required_evidence(tool: ModuleType) -> None:
    points = tool.load_points()
    assert [p["id"] for p in points["points"]] == [
        "short_trial",
        "ten_chapters",
        "c100k",
        "multi_volume_mid",
        "c1m_complete",
    ]
    labels = " ".join(item["label"] for p in points["points"] for item in p["evidence"])
    for required in (
        "承接",
        "人物首次选择与后果",
        "伏笔兑现",
        "改早章后局部修复",
        "配角离场再回归",
        "视角切换",
        "能力代价",
        "跨卷承诺",
        "重复冲突",
        "角色退化",
        "主线漂移",
        "作者手工补设定/纠错频次",
        "返工与费用",
        "长期重复句式",
        "开篇承诺 ↔ 结局 ↔ 有意留白",
        "主角转变",
        "结局的因果基础",
        "实际阅读反馈",
    ):
        assert required in labels, required
    # The million-character checkpoint needs the author's declaration, not only a size.
    final = points["points"][-1]["reach"]
    assert final == {"non_whitespace_characters": 1_000_000, "author_declared_complete": True}


@pytest.mark.unit
def test_points_validation_rejects_unknown_metrics_and_missing_questions(tool: ModuleType) -> None:
    base = tool.load_points()
    broken = copy.deepcopy(base)
    broken["points"][0]["evidence"][0] = {
        "id": "short_trial.x",
        "label": "x",
        "mode": "auto",
        "metric": "prose_quality",
    }
    broken["points"][1]["evidence"][0].pop("question")
    broken["points"][1]["evidence"].append(
        {
            "id": "ten_chapters.y",
            "label": "y",
            "mode": "author",
            "metric": "repetition",
            "question": "?",
        }
    )
    broken["points"][2]["reach"] = {"chapters_with_content": 0}
    broken["points"][3]["evidence"].append(copy.deepcopy(broken["points"][3]["evidence"][0]))
    errors = " ".join(tool.validate_points(broken))
    assert "prose_quality" in errors
    assert "question" in errors
    assert "不应带 metric" in errors
    assert "正整数" in errors
    assert "证据重复" in errors
    assert tool.validate_points(base) == []
    assert tool.validate_points({"format": "other"})


# ---------------------------------------------------------------------------- report


@pytest.mark.integration
def test_synthetic_self_test_report_is_marked_and_keeps_conclusions_unmeasured(
    synthetic: dict[str, Any],
) -> None:
    report = synthetic["report"]
    assert report["synthetic"] is True
    assert report["banner"] == "合成数据自检，不代表作品质量"
    assert report["models_called"] == 0
    assert report["read_only"] is True
    assert "合成数据自检，不代表作品质量" in synthetic["markdown"]
    conclusions = report["conclusions"]
    assert list(conclusions) == ["software", "work_completed", "author_benefit", "readers_continue"]
    assert [c["label"] for c in conclusions.values()] == [
        "软件能力",
        "作品是否完成",
        "作者是否获益",
        "读者是否愿意继续",
    ]
    assert conclusions["software"]["status"] == "部分（只读数据核对）"
    assert "P4-02" in conclusions["software"]["text"]
    assert conclusions["work_completed"]["status"] == "未测"
    assert conclusions["author_benefit"]["status"] == "未测"
    assert conclusions["readers_continue"]["status"] == "未授权、未收集"
    for point in report["observation_points"]:
        for item in point["evidence"]:
            if item["mode"] != "auto":
                assert item["author_verdict_label"] == "未测（合成数据）"
    reached = {p["id"]: p["reached"] for p in report["observation_points"]}
    assert reached == {
        "short_trial": True,
        "ten_chapters": True,
        "c100k": False,
        "multi_volume_mid": True,
        "c1m_complete": False,
    }


@pytest.mark.integration
def test_report_computes_what_the_data_allows(synthetic: dict[str, Any]) -> None:
    metrics = synthetic["report"]["metrics"]
    ledger = _ledger(synthetic["report"])
    assert ledger["铜钥匙"]["status"] == "paid_off" and ledger["铜钥匙"]["ending_chapter"] == 9
    assert ledger["沉船真相"]["status"] == "open"
    assert ledger["茶楼的信"]["status"] == "abandoned_pending"
    assert ledger["茶楼的信"]["needs_author"] is True
    assert "留给读者想象" in ledger["茶楼的信"]["reason"]
    assert ledger["查清沉船"]["status"] == "partial"  # outcome decided, one stage still planned
    assert ledger["许棠的去留"]["status"] == "ending_undecided"
    assert not any(row["dangling_at_completion"] for row in ledger.values())  # not declared
    first = list(ledger)[:2]
    assert first == ["查清沉船", "许棠的去留"]  # main line, then sub line
    fs = metrics["foreshadowing"]
    assert fs["threads"] == 3 and fs["paid_off_with_setup"] == 1 and fs["payoff_rate"] == 0.3333
    assert fs["long_range_payoffs"] == 1 and fs["cross_volume_payoffs"] == 1
    assert metrics["chapter_continuity"]["chapters_with_content"] == 11
    fixes = metrics["early_chapter_fixes"]
    assert fixes["early_chapter_revisions"] == 1 and fixes["local"] == 1
    assert fixes["examples"][0]["chapter"] == 2
    rep = metrics["repetition"]
    assert rep["method"] == "工具粗算" and rep["repeated_fragments"] > 0
    assert rep["chapters_touched"] == 11
    back = metrics["supporting_return"]
    assert back["returns"] >= 1
    assert any(row["character"] == "许棠" and row["returns_at"] == 10 for row in back["examples"])
    view = metrics["viewpoints"]
    assert view["distinct_viewpoints"] == 2 and view["switches_between_chapters"] == 1
    assert metrics["repeated_conflicts"]["similar_pairs"] == 3  # same conflict in three volumes
    drift = metrics["mainline_drift"]
    assert drift["main_goals"] == 1 and drift["recent_linked"] == 2
    assert metrics["cross_volume_promises"]["threads_open_from_earlier_volumes"] == 1
    assert metrics["author_fixes"]["story_record_edits"] == {"event": 1}
    cost = metrics["rework_cost"]
    assert cost["attempts"] == 11 and cost["unpriced_attempts"] == 2
    assert cost["total_cost"]["CNY"]["known_actual"] == cost["total_cost"]["CNY"]["upper"]
    assert sum(row["attempts"] for row in cost["curve_by_chapter_position"]) == 11
    integrity = synthetic["report"]["software_integrity"]
    assert integrity["quotes_checked"] == 4 and integrity["quote_found_in_current_text"] == 4


@pytest.mark.integration
def test_report_never_writes_the_database(
    tool: ModuleType, synthetic: dict[str, Any], tmp_path: Path
) -> None:
    before = _digest(synthetic["database"])
    out = tmp_path / "out"
    code = tool.main(
        [
            "report",
            "--database",
            str(synthetic["database"]),
            "--project-id",
            synthetic["project"],
            "--out-dir",
            str(out),
            "--synthetic",
        ]
    )
    assert code == 0
    assert _digest(synthetic["database"]) == before
    connection = tool.open_readonly(synthetic["database"])
    with closing(connection), pytest.raises(sqlite3.OperationalError):
        connection.execute("DELETE FROM projects")
    # Existing report files are never overwritten.
    assert (
        tool.main(["report", "--database", str(synthetic["database"]), "--out-dir", str(out)]) == 1
    )


@pytest.mark.integration
def test_author_record_declares_completion_and_marks_intentional_gaps(
    tool: ModuleType, synthetic: dict[str, Any]
) -> None:
    points = tool.load_points()
    book = tool.load_book(synthetic["database"], synthetic["project"])
    record = tool.empty_record(
        points, book.project_id, [row["id"] for row in tool.opening_promises(book, 2)]
    )
    record["declared_complete"] = True
    record["promises"]["thread:t-letter"] = {
        "decision": "intentional_open",
        "reason": "信的内容留白",
    }
    record["promises"]["thread:t-key"] = {"decision": "confirmed_paid_off", "reason": ""}
    record["promises"]["thread:t-missing"] = {"decision": "not_resolved", "reason": ""}
    record["extra_promises"] = [
        {
            "id": "author:a1",
            "title": "雾港的钟声",
            "chapter": 1,
            "resolution": "intentional_open",
            "resolution_chapter": None,
            "reason": "有意不解释",
        }
    ]
    record["evidence"]["ten_chapters.first_choice"] = {
        "verdict": "partial",
        "note": "第3章选择后果偏弱",
        "chapters": [3],
    }
    record["author_benefit"] = {"less_rework": True, "satisfied_with_text": False, "note": ""}
    record["author_effort"] = {"hours": 12.5, "note": ""}
    report = tool.build_report(book, points, record, opening=2)
    ledger = _ledger(report)
    assert ledger["茶楼的信"]["status"] == "intentional_open"
    assert ledger["茶楼的信"]["status_label"] == "有意留白（作者确认）"
    assert ledger["茶楼的信"]["dangling_at_completion"] is False
    assert ledger["铜钥匙"]["needs_author"] is False
    assert ledger["沉船真相"]["dangling_at_completion"] is True
    assert ledger["雾港的钟声"]["source"] == "作者补充"
    warnings = report["metrics"]["completion_ledger"]["warnings"]
    assert any("t-missing" in w for w in warnings)
    work = report["conclusions"]["work_completed"]
    assert work["status"] == "作者声明完结，仍有悬空承诺"
    assert "有意留白 2" in work["text"]
    benefit = report["conclusions"]["author_benefit"]
    assert (
        benefit["status"] == "作者自评"
        and "不是对照实验" in benefit["text"]
        and "12.5" in benefit["text"]
    )
    assert report["conclusions"]["readers_continue"]["status"] == "未授权、未收集"
    first_choice = next(
        item
        for p in report["observation_points"]
        for item in p["evidence"]
        if item["id"] == "ten_chapters.first_choice"
    )
    assert first_choice["author_verdict_label"] == "部分"
    assert "作者已声明完结" in tool.markdown(report)
    # A record for another book is refused.
    other = copy.deepcopy(record)
    other["project_id"] = "prj_other"
    with pytest.raises(tool.CompletionError, match="另一本书"):
        tool.build_report(book, points, other)


@pytest.mark.integration
def test_authorized_reader_feedback_keeps_answers_and_reading_logs_apart(
    tool: ModuleType, synthetic: dict[str, Any]
) -> None:
    points = tool.load_points()
    book = tool.load_book(synthetic["database"], synthetic["project"])
    record = tool.empty_record(points, book.project_id, [])
    record["reader_feedback"] = _authorized_feedback()
    assert tool.validate_record(record, points) == []
    readers = tool.build_report(book, points, record)["conclusions"]["readers_continue"]
    assert readers["status"] == "已授权、已收集（小样本）"
    assert "主观回答（愿意翻下一章）2 条" in readers["text"]
    assert "实际连续阅读记录 1 条" in readers["text"]
    assert "不推断商业收益" in readers["text"]
    # Synthetic reports never turn into work/author conclusions even with a record.
    synthetic_report = tool.build_report(book, points, record, synthetic=True)
    assert synthetic_report["conclusions"]["work_completed"]["status"] == "未测"


@pytest.mark.unit
def test_reader_feedback_is_off_by_default_and_needs_a_full_authorization(tool: ModuleType) -> None:
    points = tool.load_points()
    record = tool.empty_record(points, "prj_x", ["thread:a"])
    assert record["reader_feedback"] == {
        "enabled": False,
        "authorization": None,
        "subjective_answers": [],
        "reading_logs": [],
    }
    assert tool.validate_record(record, points) == []

    smuggled = copy.deepcopy(record)
    smuggled["reader_feedback"]["subjective_answers"] = _authorized_feedback()["subjective_answers"]
    assert any("未启用" in e for e in tool.validate_record(smuggled, points))

    unauthorized = copy.deepcopy(record)
    unauthorized["reader_feedback"] = {**_authorized_feedback(), "authorization": None}
    assert any("须有作者授权" in e for e in tool.validate_record(unauthorized, points))

    partial = copy.deepcopy(record)
    partial["reader_feedback"] = _authorized_feedback()
    partial["reader_feedback"]["authorization"]["invite_others"] = False
    partial["reader_feedback"]["authorization"]["authorized_at"] = "2027-01-05T10:00:00"
    errors = tool.validate_record(partial, points)
    assert any("invite_others" in e for e in errors) and any("带时区" in e for e in errors)

    early = copy.deepcopy(record)
    early["reader_feedback"] = _authorized_feedback()
    early["reader_feedback"]["reading_logs"][0]["at"] = "2027-01-01T10:00:00+08:00"
    early["reader_feedback"]["subjective_answers"][0]["reader"] = "张三 13800000000"
    early["reader_feedback"]["reading_logs"].append(
        {"reader": "R3", "from_chapter": 5, "to_chapter": 2, "at": "2027-01-07T10:00:00+08:00"}
    )
    errors = tool.validate_record(early, points)
    assert any("早于作者授权" in e for e in errors)
    assert any("匿名代号" in e for e in errors)
    assert any("结束章早于开始章" in e for e in errors)

    claimed = copy.deepcopy(record)
    claimed["evidence"]["c1m_complete.reader_feedback"]["verdict"] = "yes"
    assert any("未授权读者反馈" in e for e in tool.validate_record(claimed, points))


@pytest.mark.unit
def test_record_validation_rejects_unknown_items_and_unexplained_gaps(tool: ModuleType) -> None:
    points = tool.load_points()
    record = tool.empty_record(points, "prj_x", ["thread:a"])
    assert "c100k.long_range_payoff" not in record["evidence"]  # auto items are not author-filled
    bad = copy.deepcopy(record)
    bad["evidence"]["c100k.long_range_payoff"] = {"verdict": "yes", "note": "", "chapters": []}
    bad["evidence"]["ten_chapters.first_choice"] = {"verdict": "great", "note": "", "chapters": [0]}
    bad["promises"]["thread:a"] = {"decision": "intentional_open", "reason": " "}
    bad["extra_promises"] = [
        {
            "id": "x",
            "title": "",
            "chapter": 1,
            "resolution": "done",
            "resolution_chapter": None,
            "reason": "",
        }
    ]
    bad["declared_complete"] = "yes"
    bad["author_effort"]["hours"] = -1
    bad["surprise"] = 1
    errors = " ".join(tool.validate_record(bad, points))
    for fragment in (
        "c100k.long_range_payoff",
        "verdict",
        "chapters",
        "有意留白须写理由",
        "author:<代号>",
        "title 必填",
        "resolution",
        "declared_complete",
        "hours",
        "surprise",
    ):
        assert fragment in errors, fragment


@pytest.mark.integration
def test_template_and_cli_refusals(
    tool: ModuleType, synthetic: dict[str, Any], tmp_path: Path
) -> None:
    out = tmp_path / "record.json"
    assert tool.main(["template", "--database", str(synthetic["database"]), "--out", str(out)]) == 0
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["project_id"] == synthetic["project"]
    assert record["reader_feedback"]["enabled"] is False
    assert {
        "thread:t-key",
        "thread:t-wreck",
        "thread:t-letter",
        "goal:g-main",
        "goal:g-sub",
    } <= set(record["promises"])
    assert tool.main(["validate-record", str(out)]) == 0
    assert (
        tool.main(["template", "--database", str(synthetic["database"]), "--out", str(out)]) == 1
    )  # no overwrite
    sample = _ROOT / "sample_data" / "p4" / "completion" / "should-not-exist.json"
    assert (
        tool.main(["template", "--database", str(synthetic["database"]), "--out", str(sample)]) == 1
    )
    assert not sample.exists()
    report_in_samples = _ROOT / "sample_data" / "p4" / "completion" / "out"
    assert (
        tool.main(
            [
                "report",
                "--database",
                str(synthetic["database"]),
                "--out-dir",
                str(report_in_samples),
            ]
        )
        == 1
    )
    assert not report_in_samples.exists()
    assert (
        tool.main(
            [
                "report",
                "--database",
                str(synthetic["database"]),
                "--data-root",
                str(tmp_path),
                "--out-dir",
                str(tmp_path / "r"),
            ]
        )
        == 1
    )
    assert (
        tool.main(
            [
                "report",
                "--database",
                str(tmp_path / "missing.sqlite3"),
                "--out-dir",
                str(tmp_path / "r"),
            ]
        )
        == 1
    )
    assert (
        tool.main(
            [
                "report",
                "--database",
                str(synthetic["database"]),
                "--project-id",
                "prj_nope",
                "--out-dir",
                str(tmp_path / "r2"),
            ]
        )
        == 1
    )
    assert not (tmp_path / "r2").exists()
    with pytest.raises(SystemExit) as exit_info:
        tool.main(
            [
                "report",
                "--database",
                str(synthetic["database"]),
                "--bucket",
                "0",
                "--out-dir",
                str(tmp_path / "r3"),
            ]
        )
    assert exit_info.value.code == 2
    bad_record = tmp_path / "bad.json"
    bad_record.write_text(json.dumps({"format": "x"}), encoding="utf-8")
    assert tool.main(["validate-record", str(bad_record)]) == 1


@pytest.mark.unit
def test_formal_data_root_is_refused(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    formal = tmp_path / "local" / "AIWebNovel" / "data"
    formal.mkdir(parents=True)
    (formal / "aiwebnovel.sqlite3").write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    with pytest.raises(tool.CompletionError, match="正式数据目录"):
        tool.resolve_database(tmp_path / "local" / "AIWebNovel", None)
    with pytest.raises(tool.CompletionError, match="之一"):
        tool.resolve_database(None, None)


@pytest.mark.integration
def test_older_databases_without_p1_tables_read_as_unknown(
    tool: ModuleType, synthetic: dict[str, Any], tmp_path: Path
) -> None:
    copy_path = tmp_path / "old.sqlite3"
    shutil.copyfile(synthetic["database"], copy_path)
    with closing(sqlite3.connect(copy_path)) as connection:
        for table in (
            "story_agenda_revisions",
            "story_impact_reviews",
            "model_budget_reservations",
        ):
            connection.execute(f"DROP TABLE IF EXISTS {table}")
        connection.commit()
    points = tool.load_points()
    report = tool.build_report(tool.load_book(copy_path, None), points, None)
    integrity = report["software_integrity"]
    assert set(integrity["missing_tables"]) == {
        "story_agenda_revisions",
        "story_impact_reviews",
        "model_budget_reservations",
    }
    assert report["metrics"]["early_chapter_fixes"]["impact_reviews"]["available"] is False
    assert report["metrics"]["rework_cost"]["unpriced_attempts"] == 11  # no prices: never estimated
    assert report["metrics"]["rework_cost"]["total_cost"] == {}
    assert report["conclusions"]["work_completed"]["status"] == "未测"  # not declared


@pytest.mark.unit
def test_change_span_and_repetition_helpers(tool: ModuleType) -> None:
    span, ratio = tool._change_span("甲乙丙丁戊己庚辛", "甲乙丙X戊己庚辛")
    assert span == 1 and ratio == pytest.approx(1 / 8)
    span, ratio = tool._change_span("abc", "xyz")
    assert span == 3 and ratio == 1.0
    assert tool._change_span("", "") == (0, 0.0)
    progress_bucket = (
        tool._bucket_label(10, 10),
        tool._bucket_label(11, 10),
        tool._bucket_label(None, 10),
    )
    assert progress_bucket == ("1-10", "11-20", "时间未知")
