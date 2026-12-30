"""P4-01: versioned P4 sample manifest, its validator and the old/candidate comparison tool.

No model is called; everything runs on the committed sample files, copies of them in a
temporary folder, and temporary Git repositories.
"""

# ruff: noqa: RUF001, RUF003

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_TOOL = _REPOSITORY_ROOT / "scripts" / "p4_baseline.py"
_A_TO_L = [f"P4-{letter}" for letter in "ABCDEFGHIJKL"]


@pytest.fixture(scope="module")
def tool() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("p4_baseline_under_test", _TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@pytest.fixture
def repo(tool: ModuleType, tmp_path: Path) -> Path:
    """A minimal copy of the repository: the sample folder, the two generators and every
    test file the manifest references (so referenced checks resolve)."""
    root = tmp_path / "repo"
    shutil.copytree(_REPOSITORY_ROOT / "sample_data" / "p4", root / "sample_data" / "p4")
    for script in ("longform_eval.py", "large_book_generate.py"):
        target = root / "scripts" / script
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(_REPOSITORY_ROOT / "scripts" / script, target)
    manifest = _read(root / "sample_data" / "p4" / "manifest.json")
    files = set(manifest["extraction_sources"])
    for entry in manifest["samples"]:
        content = _read(root / "sample_data" / "p4" / entry["path"])
        files.update(n.split("::", 1)[0] for n in content.get("checks", []))
    for relative in files:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(_REPOSITORY_ROOT / relative, target)
    return root


def _rehash(tool: ModuleType, root: Path, sample_id: str, change: Any) -> None:
    """Edit one sample's content and update its registered hash (a deliberate re-registration)."""
    manifest_path = root / "sample_data" / "p4" / "manifest.json"
    manifest = _read(manifest_path)
    entry = next(e for e in manifest["samples"] if e["id"] == sample_id)
    path = root / "sample_data" / "p4" / entry["path"]
    content = _read(path)
    change(content)
    _write(path, content)
    entry["content_sha256"] = tool.canonical_sha256(content)
    _write(manifest_path, manifest)


# --------------------------------------------------------------------------- manifest


def test_committed_manifest_validates_with_generators_and_holdout_rules(tool: ModuleType) -> None:
    report, summary = tool.validate_manifest(_REPOSITORY_ROOT)

    assert report.errors == []
    assert summary["baseline_sha"].startswith("912a0f8")
    assert summary["by_kind"]["regression_case"] == 12
    assert summary["by_usage"]["locked_holdout"] == 12
    assert set(summary["holdout_categories"].values()) == {2}
    manifest = _read(_REPOSITORY_ROOT / "sample_data" / "p4" / "manifest.json")
    for entry in manifest["samples"]:
        assert set(entry["strata"]) == {"genre", "pov", "scene_type", "scale"}
        assert "seed" in entry["generator"] and "script" in entry["generator"]
    # Every A–L case points at at least one existing fix assertion.
    for sample_id in _A_TO_L:
        entry = next(e for e in manifest["samples"] if e["id"] == sample_id)
        content = _read(_REPOSITORY_ROOT / "sample_data" / "p4" / entry["path"])
        assert content["checks"] and content["expected_behavior"]


def test_corpus_fingerprints_match_the_existing_generators(tool: ModuleType) -> None:
    # RF-16 recorded fingerprint f1790e10dc6c7ca6… in docs/LONGFORM_EVALUATION.md.
    assert tool.FINGERPRINTS["longform_eval.sample_fingerprint"](
        _REPOSITORY_ROOT, {"scale": "full"}
    ).startswith("f1790e10dc6c7ca6")


def test_editing_a_registered_sample_fails_until_it_is_reregistered(
    tool: ModuleType, repo: Path
) -> None:
    holdout = repo / "sample_data" / "p4" / "holdout" / "H01.json"
    content = _read(holdout)
    content["constraints"].append("事后加的一条约束")
    _write(holdout, content)

    report, _ = tool.validate_manifest(repo, recompute_generators=False)

    assert any("P4-H01" in e and "内容哈希不符" in e for e in report.errors)


def test_crlf_and_key_order_do_not_change_the_hash(tool: ModuleType, repo: Path) -> None:
    path = repo / "sample_data" / "p4" / "cases" / "A.json"
    content = _read(path)
    reordered = dict(reversed(list(content.items())))
    path.write_bytes(
        json.dumps(reordered, ensure_ascii=False, indent=4).replace("\n", "\r\n").encode()
    )

    report, _ = tool.validate_manifest(repo, recompute_generators=False)

    assert report.errors == []


def test_changed_generator_output_fails_validation(
    tool: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        tool.FINGERPRINTS, "large_book_generate.chapter_text_sha256", lambda *_: "0" * 64
    )

    report, _ = tool.validate_manifest(repo)

    assert any("P4-C1M" in e and "指纹变化" in e for e in report.errors)


def test_missing_check_and_bad_usage_marks_are_refused(tool: ModuleType, repo: Path) -> None:
    _rehash(tool, repo, "P4-A", lambda c: c["checks"].append("tests/backend/x.py::test_nope"))
    manifest_path = repo / "sample_data" / "p4" / "manifest.json"
    manifest = _read(manifest_path)
    by_id = {e["id"]: e for e in manifest["samples"]}
    by_id["P4-B"]["usage"] = "locked_holdout"
    by_id["P4-H02"]["usage"] = "creative_effect"
    by_id["P4-C"]["strata"] = {"genre": "合成"}
    _write(manifest_path, manifest)

    report, _ = tool.validate_manifest(repo, recompute_generators=False)
    text = "\n".join(report.errors)

    assert "引用的检查不存在 tests/backend/x.py::test_nope" in text
    assert "P4-B：只有锁定场景可标为 locked_holdout" in text
    assert "P4-H02：锁定场景的用途必须是 locked_holdout" in text
    assert "P4-C：分层标签必须恰好包含" in text


def test_holdout_must_stay_original_unwritten_and_two_per_category(
    tool: ModuleType, repo: Path
) -> None:
    # Borrow a sentence from a method-extraction fixture (P3 tests) into a hold-out scene.
    source = (repo / "tests" / "backend" / "test_author_edit_learning.py").read_text(
        encoding="utf-8"
    )
    borrowed = next(
        line.split('"')[1]
        for line in source.splitlines()
        if line.count('"') >= 2
        and len(tool._normalized(line.split('"')[1])) >= 10
        and any("\u4e00" <= ch <= "\u9fff" for ch in line.split('"')[1])
    )
    _rehash(tool, repo, "P4-H03", lambda c: c.update(setting=c["setting"] + borrowed))
    _rehash(tool, repo, "P4-H04", lambda c: c.update(prose="模型写好的正文"))
    _rehash(tool, repo, "P4-H05", lambda c: c.update(category="安静过渡"))

    report, _ = tool.validate_manifest(repo, recompute_generators=False)
    text = "\n".join(report.errors)

    assert "P4-H03：与 tests/backend/test_author_edit_learning.py 有 ≥8 字连续重合" in text
    assert "P4-H04：锁定场景正文留给作者" in text
    assert "锁定场景每类至少 2 例" in text


def test_creative_selection_excludes_method_extraction_material(tool: ModuleType) -> None:
    creative = tool.select_samples("creative", _REPOSITORY_ROOT)
    engineering = tool.select_samples("engineering", _REPOSITORY_ROOT)

    assert {s["usage"] for s in creative} == {"locked_holdout"}
    assert len(creative) == 12
    assert "P4-P3-METHOD" not in {s["id"] for s in creative}
    assert "P4-P3-METHOD" in {s["id"] for s in engineering}
    with pytest.raises(tool.ManifestError):
        tool.select_samples("marketing", _REPOSITORY_ROOT)


# --------------------------------------------------------------------------- thresholds


def _thresholds(repo: Path) -> tuple[Path, dict[str, Any]]:
    path = repo / "sample_data" / "p4" / "thresholds.json"
    return path, _read(path)


def test_threshold_registrations_cannot_loosen_or_follow_measurement(
    tool: ModuleType, repo: Path
) -> None:
    path, data = _thresholds(repo)
    later = copy.deepcopy(data["registrations"][0])
    later["registration_id"] = "p4-01-r2"
    later["registered_at"] = "2027-01-02T10:00:00+08:00"
    later["metrics"][1]["value"] = 2  # regressed max 0 -> 2: looser
    later["metrics"][0]["value"] = 11  # pass min 12 -> 11: looser
    data["registrations"].append(later)
    data["registrations"][0]["first_formal_measurement"] = {"at": "2026-12-30T20:00:00+08:00"}
    _write(path, data)

    report, _ = tool.validate_manifest(repo, recompute_generators=False)
    text = "\n".join(report.errors)

    assert "p4-01-r2/p4-01.regression.regressed：新登记放宽了阈值" in text
    assert "p4-01-r2/p4-01.regression.fix_assertions_pass：新登记放宽了阈值" in text
    assert "p4-01-r1：阈值必须在首次正式测量之前登记" in text


def test_tightening_a_threshold_and_naive_time_are_checked(tool: ModuleType, repo: Path) -> None:
    path, data = _thresholds(repo)
    later = copy.deepcopy(data["registrations"][0])
    later["registration_id"] = "p4-01-r2"
    later["registered_at"] = "2027-01-02T10:00:00+08:00"
    later["metrics"] = [later["metrics"][2] | {"value": 0}]
    data["registrations"].append(later)
    _write(path, data)
    assert tool.validate_manifest(repo, recompute_generators=False)[0].errors == []

    data["registrations"][1]["registered_at"] = "2027-01-02T10:00:00"
    _write(path, data)
    report, _ = tool.validate_manifest(repo, recompute_generators=False)
    assert any("必须带时区" in e for e in report.errors)


# --------------------------------------------------------------------------- history


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True
    ).stdout


def _commit_all(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", message)
    return _git(root, "rev-parse", "HEAD").strip()


@pytest.fixture
def git_repo(repo: Path) -> Path:
    _git(repo, "init", "-q", "-b", "main")
    _commit_all(repo, "register samples")
    return repo


def test_history_refuses_rewriting_or_removing_a_committed_sample(
    tool: ModuleType, git_repo: Path
) -> None:
    clean = tool.Report()
    tool.check_history(git_repo, clean)
    assert clean.errors == []

    # Re-registering with a matching new hash passes the file check but not the history.
    _rehash(tool, git_repo, "P4-H06", lambda c: c.update(title="改过的标题"))
    _commit_all(git_repo, "quietly edit a locked scene")
    report, _ = tool.validate_manifest(git_repo, recompute_generators=False)
    assert report.errors == []
    tool.check_history(git_repo, report)
    assert any("样本 P4-H06" in e and "之后被修改" in e for e in report.errors)


def test_history_allows_appending_and_refuses_dropping_samples_or_registrations(
    tool: ModuleType, git_repo: Path
) -> None:
    manifest_path = git_repo / "sample_data" / "p4" / "manifest.json"
    manifest = _read(manifest_path)
    added = copy.deepcopy(next(e for e in manifest["samples"] if e["id"] == "P4-X2"))
    added["id"] = "P4-X2-v2"
    added["path"] = "experiments/X2-v2.json"
    content = _read(git_repo / "sample_data" / "p4" / "experiments" / "X2.json") | {
        "id": "P4-X2-v2"
    }
    _write(git_repo / "sample_data" / "p4" / "experiments" / "X2-v2.json", content)
    added["content_sha256"] = tool.canonical_sha256(content)
    manifest["samples"].append(added)
    _write(manifest_path, manifest)
    _commit_all(git_repo, "append a new version")
    appended = tool.Report()
    tool.check_history(git_repo, appended)
    assert appended.errors == []

    manifest["samples"] = [e for e in manifest["samples"] if e["id"] != "P4-X2"]
    _write(manifest_path, manifest)
    path, data = _thresholds(git_repo)
    data["registrations"][0]["metrics"][1]["value"] = 5
    _write(path, data)
    _commit_all(git_repo, "drop and loosen")
    report = tool.Report()
    tool.check_history(git_repo, report)
    assert any("样本 P4-X2 " in e and "被删除" in e for e in report.errors)
    assert any("阈值登记 p4-01-r1" in e for e in report.errors)


def test_history_reports_missing_git_instead_of_passing(tool: ModuleType, repo: Path) -> None:
    report = tool.Report()
    tool.check_history(repo, report)
    assert report.errors
    assert "Git 历史" in report.errors[0] or "浅克隆" in report.errors[0]


# --------------------------------------------------------------------------- run / compare


def test_run_against_a_checkout_without_the_tests_reports_missing(
    tool: ModuleType, tmp_path: Path
) -> None:
    old_checkout = tmp_path / "old"
    old_checkout.mkdir()

    payload = tool.run_checks(old_checkout, label="baseline", python=sys.executable)

    assert payload["pytest_exit"] == {}  # nothing to run, nothing silently skipped
    assert payload["baseline_sha"].startswith("912a0f8")
    statuses = {k: v["status"] for k, v in payload["results"].items()}
    assert all(statuses[s] == "missing" for s in _A_TO_L)
    assert statuses["P4-H01"] == "not_automated"
    assert payload["target"]["head"] is None


def _fake_pytest(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, passing: set[str]
) -> list[dict[str, Any]]:
    """Replace the pytest subprocess: write a JUnit file marking ``passing`` node ids."""
    calls: list[dict[str, Any]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if command[0] == "git":
            raise FileNotFoundError("git")  # the temporary checkout is not a repository
        calls.append({"command": command, **kwargs})
        junit = next(a for a in command if a.startswith("--junitxml=")).split("=", 1)[1]
        cases = []
        for nodeid in (a for a in command if "::" in a):
            module, name = nodeid.split("::", 1)
            classname = module.removesuffix(".py").replace("/", ".")
            body = "" if nodeid in passing else "<failure/>"
            cases.append(
                f'<testcase classname="{classname}" name="{name}" time="0.1">{body}</testcase>'
            )
        Path(junit).write_text(
            "<testsuites><testsuite>" + "".join(cases) + "</testsuite></testsuites>",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 1, "", "")

    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    return calls


def test_default_run_uses_the_candidate_assertions_on_the_old_code(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_checkout = tmp_path / "old"
    (old_checkout / "backend" / "src").mkdir(parents=True)
    (old_checkout / "tests" / "backend").mkdir(parents=True)
    # The old checkout has a same-named but older test; it must not be the one that runs.
    (old_checkout / "tests" / "backend" / "test_chapter_drafts.py").write_text(
        "def test_adopt_one_segment_then_whole_draft_idempotently():\n    pass\n",
        encoding="utf-8",
    )
    d_check = (
        "tests/backend/test_chapter_drafts.py::test_adopt_one_segment_then_whole_draft_idempotently"
    )
    seen: dict[str, str] = {}
    calls = _fake_pytest(tool, monkeypatch, passing={d_check})
    real_overlay = tool._overlay

    def spy(target: Path, assertions: Path, scratch: Path) -> Path:
        root: Path = real_overlay(target, assertions, scratch)
        seen["test"] = (root / "tests/backend/test_chapter_drafts.py").read_text(encoding="utf-8")
        seen["backend"] = str((root / "backend").resolve())
        return root

    monkeypatch.setattr(tool, "_overlay", spy)

    payload = tool.run_checks(old_checkout, label="baseline", python=sys.executable)

    assert seen["test"] == (_REPOSITORY_ROOT / "tests/backend/test_chapter_drafts.py").read_text(
        encoding="utf-8"
    )
    assert seen["backend"] == str((old_checkout / "backend").resolve())
    assert calls[0]["env"]["PYTHONPATH"].startswith(str(old_checkout / "backend" / "src"))
    assert payload["checks_from"] == "tool"
    # One pytest process per check file, each with its own exit code.
    assert len(calls) == len(payload["pytest_exit"]) > 1
    assert all(sum("::" in a for a in c["command"]) >= 1 for c in calls)
    assert len({a.split("::")[0] for a in calls[0]["command"] if "::" in a}) == 1
    assert payload["results"]["P4-D"]["status"] == "pass"
    assert payload["results"]["P4-A"]["status"] == "fail"
    target_own = tool.run_checks(
        old_checkout, label="baseline-own", python=sys.executable, checks_from="target"
    )
    assert target_own["checks_sha256"] != payload["checks_sha256"]
    assert target_own["results"]["P4-A"]["status"] == "missing"
    assert target_own["results"]["P4-D"]["status"] == "pass"


def test_junit_outcomes_and_parametrized_matching(tool: ModuleType, tmp_path: Path) -> None:
    junit = tmp_path / "junit.xml"
    junit.write_text(
        """<testsuites><testsuite>
        <testcase classname="tests.backend.test_a" name="test_x[1]" time="0.5"/>
        <testcase classname="tests.backend.test_a" name="test_x[2]" time="0.25"><failure/></testcase>
        <testcase classname="tests.backend.test_a" name="test_y" time="0.1"><skipped/></testcase>
        </testsuite></testsuites>""",
        encoding="utf-8",
    )
    outcomes = tool._junit_outcomes(junit)

    matched = tool._match("tests/backend/test_a.py::test_x", outcomes)
    assert sorted(o for o, _ in matched) == ["fail", "pass"]
    assert tool._match("tests/backend/test_a.py::test_y", outcomes) == [("skipped", 0.1)]
    assert tool._status([{"outcome": "pass"}, {"outcome": "missing"}]) == "partial_missing"
    assert tool._status([{"outcome": "pass"}, {"outcome": "fail"}]) == "fail"
    assert tool._status([]) == "not_automated"


def _payload(tool: ModuleType, label: str, statuses: dict[str, str]) -> dict[str, Any]:
    _, summary = tool.validate_manifest(_REPOSITORY_ROOT, recompute_generators=False)
    manifest = _read(_REPOSITORY_ROOT / "sample_data" / "p4" / "manifest.json")
    return {
        "label": label,
        "formal": False,
        "manifest_digest": summary["manifest_digest"],
        "checks_sha256": "c" * 64,
        "target": {"head": label},
        "results": {
            e["id"]: {"status": statuses.get(e["id"], "not_automated"), "checks": []}
            for e in manifest["samples"]
        },
    }


def test_compare_shows_transitions_keeps_original_observations_and_checks_thresholds(
    tool: ModuleType,
) -> None:
    old = _payload(tool, "baseline", dict.fromkeys(_A_TO_L, "missing"))
    automated = ["P4-X1", "P4-X3", "P4-X4", "P4-P3-METHOD", "P4-C100K-SMALL"]
    new = _payload(tool, "candidate", dict.fromkeys(_A_TO_L + automated, "pass"))

    comparison = tool.compare_runs(old, new, _REPOSITORY_ROOT)
    rows = {r["sample"]: r for r in comparison["rows"]}

    assert rows["P4-A"]["transition"] == "fixed"
    assert rows["P4-A"]["original_observation"]["old_behavior"] == "发送原稿"
    assert rows["P4-H01"]["transition"] == "not_automated"
    assert {t["result"] for t in comparison["thresholds"]} == {"PASS"}
    assert "原始观察（基线，只读）" in tool.comparison_markdown(comparison)

    # A regression on the next candidate is a threshold FAIL.
    worse = _payload(
        tool, "candidate-2", dict.fromkeys(_A_TO_L + automated, "pass") | {"P4-J": "fail"}
    )
    second = tool.compare_runs(new, worse, _REPOSITORY_ROOT)
    results = {t["metric"]: t["result"] for t in second["thresholds"]}
    assert results["p4-01.regression.regressed"] == "FAIL"
    assert results["p4-01.regression.fix_assertions_pass"] == "FAIL"


def test_compare_refuses_different_sample_sets_or_assertions(tool: ModuleType) -> None:
    old = _payload(tool, "baseline", {})
    new = _payload(tool, "candidate", {}) | {"manifest_digest": "0" * 64}
    with pytest.raises(tool.ManifestError, match="不同的样本清单"):
        tool.compare_runs(old, new, _REPOSITORY_ROOT)
    other_assertions = _payload(tool, "candidate", {}) | {"checks_sha256": "d" * 64}
    with pytest.raises(tool.ManifestError, match="断言文件不同"):
        tool.compare_runs(old, other_assertions, _REPOSITORY_ROOT)


def test_results_never_overwrite_files_or_land_in_the_sample_folder(
    tool: ModuleType, repo: Path, tmp_path: Path
) -> None:
    observations = repo / "sample_data" / "p4" / "observations" / "new.json"
    with pytest.raises(tool.ManifestError, match="样本目录"):
        tool.write_result({}, observations, repo)
    existing = tmp_path / "run.json"
    existing.write_text("{}", encoding="utf-8")
    with pytest.raises(tool.ManifestError, match="不覆盖"):
        tool.write_result({"x": 1}, existing, repo)
    assert existing.read_text(encoding="utf-8") == "{}"


def test_formal_run_needs_a_clean_checkout_containing_the_registration(
    tool: ModuleType, git_repo: Path, tmp_path: Path
) -> None:
    path, data = _thresholds(git_repo)
    head = _git(git_repo, "rev-parse", "HEAD").strip()
    for registration in data["registrations"]:
        registration["registered_on_commit"] = head
    _write(path, data)
    with pytest.raises(tool.ManifestError, match="干净"):
        tool.check_formal_preconditions(git_repo, git_repo)
    _commit_all(git_repo, "record registration commit")
    tool.check_formal_preconditions(git_repo, git_repo)

    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q", "-b", "main")
    (other / "f").write_text("x", encoding="utf-8")
    _commit_all(other, "unrelated")
    with pytest.raises(tool.ManifestError, match="不包含阈值登记所在提交"):
        tool.check_formal_preconditions(other, git_repo)


def test_cli_validate_hash_and_bad_arguments(
    tool: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tool.main(["validate", "--no-generators"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    case = _REPOSITORY_ROOT / "sample_data" / "p4" / "cases" / "L.json"
    assert tool.main(["hash", str(case)]) == 0
    manifest = _read(_REPOSITORY_ROOT / "sample_data" / "p4" / "manifest.json")
    registered = next(e for e in manifest["samples"] if e["id"] == "P4-L")["content_sha256"]
    assert capsys.readouterr().out.strip() == registered
    assert tool.main(["unknown"]) == 2
