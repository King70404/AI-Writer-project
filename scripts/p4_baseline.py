"""P4-01 comparable starting point: versioned sample manifest, validation and comparison.

The manifest (``sample_data/p4/manifest.json``) lists every P4 sample with its source or
generator, a content hash, expected behaviour, measurement method, strata tags and a usage
mark. This tool never calls a model and never touches author data. Sub-commands:

``validate``   recompute every hash (files and deterministic generators), check the usage
               rules, the locked hold-out scenes and the threshold registrations. With
               ``--history`` also check, through ``git log``, that no committed sample entry,
               observation record or threshold registration was edited or removed later.
``select``     list the samples allowed for a purpose (``engineering`` or ``creative``);
               samples already used for method extraction are refused for ``creative``.
``run``        run the automated checks of every sample against one checkout (old baseline
               or candidate) and write a new result file. A check that does not exist in that
               checkout is reported ``missing``, never skipped silently.
``compare``    compare two result files made from the same manifest digest, put the frozen
               original observations beside them (read-only) and evaluate the registered
               thresholds.

Exit codes: 0 ok, 1 validation failure or threshold failure, 2 invalid arguments.
"""

# Chinese report labels use full-width punctuation by design.
# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

TOOL_VERSION = "p4-baseline/1"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT_RELATIVE = "sample_data/p4"
MANIFEST_NAME = "manifest.json"
THRESHOLDS_NAME = "thresholds.json"

USAGES = (
    "engineering_only",  # 仅测工程
    "creative_effect",  # 可用于创作效果
    "method_extraction_used",  # 已参与方法提炼，不得用于效果评测
    "locked_holdout",  # 锁定，未参与方法提炼
)
CREATIVE_USAGES = frozenset({"creative_effect", "locked_holdout"})
STRATA_KEYS = ("genre", "pov", "scene_type", "scale")
GENERATOR_KINDS = ("hand_written", "transcribed", "script")
HOLDOUT_CATEGORIES = ("信息差", "多人谈判", "伏笔兑现", "安静过渡", "情绪克制", "连续行动")
HOLDOUT_PER_CATEGORY = 2
OVERLAP_WINDOW = 8
# Story material (not evaluator boilerplate such as sources and measurement methods) that a
# locked hold-out scene must not share with any other sample.
STORY_FIELDS = (
    "title",
    "synthetic_input",
    "operations",
    "setting",
    "characters",
    "reader_knows",
    "constraints",
    "prose",
)
ENTRY_KEYS = frozenset(
    {
        "id",
        "kind",
        "title",
        "path",
        "content_sha256",
        "usage",
        "strata",
        "generator",
        "tasks",
    }
)
SAMPLE_KINDS = ("regression_case", "holdout_scene", "story_experiment", "corpus", "fixture_set")
CHECK_STATUSES = ("pass", "fail", "missing", "partial_missing", "not_automated")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_PUNCTUATION = re.compile(r"[\s\W_]+", re.UNICODE)


class ManifestError(ValueError):
    """The manifest or one of its files breaks a rule."""


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------


def canonical_bytes(value: Any) -> bytes:
    """Canonical JSON so CRLF checkouts and key order never change a hash."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ManifestError(f"文件不存在：{path.as_posix()}") from error
    except json.JSONDecodeError as error:
        raise ManifestError(f"不是合法 JSON：{path.as_posix()}（{error.msg}）") from error


def _load_script(repository: Path, relative: str) -> ModuleType:
    path = repository / relative
    name = "p4_generator_" + re.sub(r"\W", "_", relative)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ManifestError(f"无法加载生成脚本：{relative}")
    module = importlib.util.module_from_spec(spec)
    scripts_dir = str(path.parent)
    added = scripts_dir not in sys.path
    if added:
        sys.path.insert(0, scripts_dir)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        if added:
            sys.path.remove(scripts_dir)
    return module


def _longform_fingerprint(repository: Path, arguments: dict[str, Any]) -> str:
    module = _load_script(repository, "scripts/longform_eval.py")
    return str(module.generate_sample(str(arguments["scale"])).fingerprint())


def _large_book_text_digest(repository: Path, arguments: dict[str, Any]) -> str:
    del arguments
    module = _load_script(repository, "scripts/large_book_generate.py")
    digest = hashlib.sha256()
    for chapter in range(module.VOLUMES * module.CHAPTERS_PER_VOLUME):
        digest.update(module.chapter_text(chapter).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _large_book_scale_digest(repository: Path, arguments: dict[str, Any]) -> str:
    """P4-02: chapter texts plus every scale constant and scenario fixture word."""
    del arguments
    module = _load_script(repository, "scripts/large_book_generate.py")
    return str(module.scale_spec_digest())


# Deterministic generator fingerprints the validator can recompute without a model,
# a database or the network. Each one is named in the sample file as ``fingerprint_method``.
FINGERPRINTS = {
    "longform_eval.sample_fingerprint": _longform_fingerprint,
    "large_book_generate.chapter_text_sha256": _large_book_text_digest,
    "large_book_generate.scale_spec_sha256": _large_book_scale_digest,
}


# ---------------------------------------------------------------------------
# Manifest validation
# ---------------------------------------------------------------------------


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def error(self, message: str) -> None:
        self.errors.append(message)

    @property
    def ok(self) -> bool:
        return not self.errors


def _normalized(text: str) -> str:
    return _PUNCTUATION.sub("", text)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return []


def _grams(text: str, window: int = OVERLAP_WINDOW) -> set[str]:
    normalized = _normalized(text)
    return {normalized[i : i + window] for i in range(len(normalized) - window + 1)}


def _story_grams(content: dict[str, Any]) -> set[str]:
    story = [content.get(key) for key in STORY_FIELDS]
    return {gram for text in _strings(story) for gram in _grams(text)}


def _test_exists(repository: Path, nodeid: str) -> bool:
    file_part, _, name = nodeid.partition("::")
    path = repository / file_part
    if not name or not path.is_file():
        return False
    function = name.split("[", 1)[0].split("::")[-1]
    pattern = re.compile(rf"^\s*(async\s+)?def {re.escape(function)}\(", re.MULTILINE)
    return bool(pattern.search(path.read_text(encoding="utf-8")))


def _check_entry_shape(entry: Any, report: Report) -> bool:
    if not isinstance(entry, dict):
        report.error("样本条目必须是对象")
        return False
    label = entry.get("id", "<无 id>")
    missing = sorted(ENTRY_KEYS - set(entry))
    extra = sorted(set(entry) - ENTRY_KEYS)
    if missing:
        report.error(f"{label}：缺少字段 {missing}")
    if extra:
        report.error(f"{label}：未知字段 {extra}")
    if missing:
        return False
    if entry["kind"] not in SAMPLE_KINDS:
        report.error(f"{label}：未知样本类型 {entry['kind']}")
    if entry["usage"] not in USAGES:
        report.error(f"{label}：未知用途标记 {entry['usage']}")
    strata = entry["strata"]
    if not isinstance(strata, dict) or set(strata) != set(STRATA_KEYS):
        report.error(f"{label}：分层标签必须恰好包含 {list(STRATA_KEYS)}")
    elif not all(isinstance(v, str) and v for v in strata.values()):
        report.error(f"{label}：分层标签不能为空")
    generator = entry["generator"]
    if not isinstance(generator, dict) or generator.get("kind") not in GENERATOR_KINDS:
        report.error(f"{label}：generator.kind 必须是 {list(GENERATOR_KINDS)}")
    elif "seed" not in generator or "script" not in generator:
        report.error(f"{label}：generator 必须写明 script 与 seed（无随机数时写 null 并说明）")
    if not isinstance(entry["content_sha256"], str) or not _SHA256.match(entry["content_sha256"]):
        report.error(f"{label}：content_sha256 必须是 64 位小写十六进制")
    if not isinstance(entry["tasks"], list):
        report.error(f"{label}：tasks 必须是列表")
    return True


def _check_content(
    repository: Path, sample_root: Path, entry: dict[str, Any], report: Report
) -> dict[str, Any] | None:
    label = entry["id"]
    relative = entry["path"]
    if not isinstance(relative, str) or relative.startswith("/") or ".." in relative.split("/"):
        report.error(f"{label}：path 必须是 {SAMPLE_ROOT_RELATIVE} 下的相对路径")
        return None
    try:
        content = load_json(sample_root / relative)
    except ManifestError as error:
        report.error(f"{label}：{error}")
        return None
    actual = canonical_sha256(content)
    if actual != entry["content_sha256"]:
        report.error(
            f"{label}：内容哈希不符（登记 {entry['content_sha256'][:16]}…，"
            f"实际 {actual[:16]}…）；样本登记后不得修改，修改请新增版本 id"
        )
    if not isinstance(content, dict) or content.get("id") != label:
        report.error(f"{label}：内容文件的 id 必须与清单一致")
        return None
    for key in ("expected_behavior", "measurement", "source"):
        if not content.get(key):
            report.error(f"{label}：内容缺少 {key}")
    checks = content.get("checks", [])
    if not isinstance(checks, list):
        report.error(f"{label}：checks 必须是列表")
    else:
        for nodeid in checks:
            if not _test_exists(repository, str(nodeid)):
                report.error(f"{label}：引用的检查不存在 {nodeid}")
    generator = entry["generator"]
    if isinstance(generator, dict) and generator.get("kind") == "script":
        method = content.get("fingerprint_method")
        expected = content.get("expected_fingerprint")
        compute = FINGERPRINTS.get(str(method))
        if compute is None:
            report.error(f"{label}：未知指纹方法 {method}")
        else:
            try:
                fingerprint = compute(repository, content.get("arguments", {}))
            except Exception as error:  # noqa: BLE001 - a broken generator fails validation
                report.error(f"{label}：生成脚本无法重算指纹（{type(error).__name__}）")
            else:
                if fingerprint != expected:
                    report.error(
                        f"{label}：生成样本指纹变化（登记 {str(expected)[:16]}…，"
                        f"重算 {fingerprint[:16]}…）；改生成器须登记新样本 id"
                    )
    return content


def _check_usage_rules(entry: dict[str, Any], content: dict[str, Any], report: Report) -> None:
    label = entry["id"]
    usage = entry["usage"]
    if entry["kind"] == "holdout_scene":
        if usage != "locked_holdout":
            report.error(f"{label}：锁定场景的用途必须是 locked_holdout")
        if content.get("prose") is not None:
            report.error(f"{label}：锁定场景正文留给作者，登记时 prose 必须为 null")
        if content.get("category") not in HOLDOUT_CATEGORIES:
            report.error(f"{label}：场景类别必须是 {list(HOLDOUT_CATEGORIES)}")
        if entry["generator"].get("kind") != "hand_written":
            report.error(f"{label}：锁定场景只能人工编写，不能由模型或脚本生成")
    elif usage == "locked_holdout":
        report.error(f"{label}：只有锁定场景可标为 locked_holdout")
    if usage == "method_extraction_used" and not content.get("extraction_record"):
        report.error(f"{label}：标为已参与方法提炼时须写明 extraction_record")


def validate_manifest(
    repository: Path = REPOSITORY_ROOT, *, recompute_generators: bool = True
) -> tuple[Report, dict[str, Any]]:
    """Validate the manifest in ``repository``; returns the report and a summary."""
    report = Report()
    sample_root = repository / SAMPLE_ROOT_RELATIVE
    try:
        manifest = load_json(sample_root / MANIFEST_NAME)
    except ManifestError as error:
        report.error(str(error))
        return report, {}
    for key in ("manifest_version", "baseline", "samples", "observations", "extraction_sources"):
        if key not in manifest:
            report.error(f"清单缺少 {key}")
    if not report.ok:
        return report, {}
    baseline = manifest["baseline"]
    if not isinstance(baseline, dict) or not _SHA.match(str(baseline.get("sha", ""))):
        report.error("baseline.sha 必须是 Git 提交哈希")
    ids: set[str] = set()
    contents: dict[str, dict[str, Any]] = {}
    entries: dict[str, dict[str, Any]] = {}
    for entry in manifest["samples"]:
        if not _check_entry_shape(entry, report):
            continue
        if entry["id"] in ids:
            report.error(f"重复的样本 id：{entry['id']}")
            continue
        ids.add(entry["id"])
        if not recompute_generators and entry["generator"].get("kind") == "script":
            entry = {**entry, "generator": {**entry["generator"], "kind": "transcribed"}}
            report.notes.append(f"{entry['id']}：未重算生成器指纹（--no-generators）")
        content = _check_content(repository, sample_root, entry, report)
        if content is None:
            continue
        _check_usage_rules(entry, content, report)
        contents[entry["id"]] = content
        entries[entry["id"]] = entry

    # Twelve locked hold-out scenes: six categories, two each.
    holdouts = [e for e in entries.values() if e["kind"] == "holdout_scene"]
    counts = {c: 0 for c in HOLDOUT_CATEGORIES}
    for entry in holdouts:
        category = contents[entry["id"]].get("category")
        if category in counts:
            counts[category] += 1
    if any(count < HOLDOUT_PER_CATEGORY for count in counts.values()):
        report.error(f"锁定场景每类至少 {HOLDOUT_PER_CATEGORY} 例，实际 {counts}")

    # Hold-out scenes must not share text with any other sample or the method-extraction
    # fixtures (normalized, >= 8 contiguous characters).
    foreign: dict[str, set[str]] = {}
    for sample_id, content in contents.items():
        if entries[sample_id]["kind"] != "holdout_scene":
            foreign[sample_id] = _story_grams(content)
    for relative in manifest["extraction_sources"]:
        path = repository / str(relative)
        if not path.is_file():
            report.error(f"方法提炼来源文件不存在：{relative}")
            continue
        literals = re.findall(r"[\u4e00-\u9fff][^\"'\n]*", path.read_text(encoding="utf-8"))
        foreign[str(relative)] = {g for text in literals for g in _grams(text)}
    for entry in holdouts:
        own = _story_grams(contents[entry["id"]])
        for other, grams in foreign.items():
            shared = own & grams
            if shared:
                report.error(
                    f"{entry['id']}：与 {other} 有 ≥{OVERLAP_WINDOW} 字连续重合"
                    f"（{sorted(shared)[0]}），不能作为未参与方法提炼的场景"
                )
                break

    # Frozen original observations (old behaviour at the baseline), kept apart.
    observations = manifest["observations"]
    for record in observations if isinstance(observations, list) else []:
        try:
            data = load_json(sample_root / str(record.get("path")))
        except ManifestError as error:
            report.error(str(error))
            continue
        if canonical_sha256(data) != record.get("content_sha256"):
            report.error(f"原始观察 {record.get('path')} 哈希不符；原始观察不得改写")
        if data.get("baseline_sha") != baseline.get("sha"):
            report.error("原始观察的 baseline_sha 必须与清单基线一致")
        for sample_id in data.get("observations", {}):
            if sample_id not in ids:
                report.error(f"原始观察引用了不存在的样本 {sample_id}")

    validate_thresholds(sample_root / THRESHOLDS_NAME, ids, report)
    summary = {
        "manifest_version": manifest["manifest_version"],
        "manifest_digest": canonical_sha256(manifest),
        "baseline_sha": baseline.get("sha"),
        "samples": len(ids),
        "by_usage": {u: sum(1 for e in entries.values() if e["usage"] == u) for u in USAGES},
        "by_kind": {k: sum(1 for e in entries.values() if e["kind"] == k) for k in SAMPLE_KINDS},
        "holdout_categories": counts,
    }
    return report, summary


def validate_thresholds(path: Path, sample_ids: set[str], report: Report) -> None:
    try:
        data = load_json(path)
    except ManifestError as error:
        report.error(str(error))
        return
    registrations = data.get("registrations")
    if not isinstance(registrations, list) or not registrations:
        report.error("阈值文件至少要有一次登记")
        return
    latest: dict[str, tuple[str, float]] = {}
    seen: set[str] = set()
    previous_time = ""
    for registration in registrations:
        rid = registration.get("registration_id")
        if not rid or rid in seen:
            report.error(f"阈值登记 id 缺失或重复：{rid}")
            continue
        seen.add(rid)
        registered_at = str(registration.get("registered_at", ""))
        try:
            moment = datetime.fromisoformat(registered_at)
        except ValueError:
            report.error(f"{rid}：registered_at 必须是带时区的 ISO 时间")
            continue
        if moment.tzinfo is None:
            report.error(f"{rid}：registered_at 必须带时区")
            continue
        stamp = moment.astimezone(UTC).isoformat()
        if stamp < previous_time:
            report.error(f"{rid}：登记必须按时间追加")
        previous_time = stamp
        if not _SHA.match(str(registration.get("registered_on_commit", ""))):
            report.error(f"{rid}：registered_on_commit 必须是登记时所在的提交")
        measured = registration.get("first_formal_measurement")
        if measured is not None:
            try:
                measured_at = datetime.fromisoformat(str(measured.get("at")))
            except (ValueError, AttributeError):
                report.error(f"{rid}：first_formal_measurement.at 无效")
            else:
                if measured_at.astimezone(UTC).isoformat() <= stamp:
                    report.error(f"{rid}：阈值必须在首次正式测量之前登记")
        for metric in registration.get("metrics", []):
            mid = metric.get("id")
            direction = metric.get("direction")
            value = metric.get("value")
            if direction not in ("max", "min") or not isinstance(value, int | float):
                report.error(f"{rid}/{mid}：direction 须为 max/min，value 须为数值")
                continue
            for sample_id in metric.get("samples", []):
                if sample_id not in sample_ids:
                    report.error(f"{rid}/{mid}：引用了不存在的样本 {sample_id}")
            if mid in latest:
                old_direction, old_value = latest[mid]
                loosened = (direction != old_direction) or (
                    value > old_value if direction == "max" else value < old_value
                )
                if loosened:
                    report.error(f"{rid}/{mid}：新登记放宽了阈值（{old_value} → {value}），不允许")
            latest[str(mid)] = (str(direction), float(value))


def current_thresholds(repository: Path = REPOSITORY_ROOT) -> dict[str, Any]:
    data = load_json(repository / SAMPLE_ROOT_RELATIVE / THRESHOLDS_NAME)
    metrics: dict[str, Any] = {}
    for registration in data["registrations"]:
        for metric in registration.get("metrics", []):
            metrics[metric["id"]] = {**metric, "registration_id": registration["registration_id"]}
    return metrics


# ---------------------------------------------------------------------------
# History: committed records are append-only
# ---------------------------------------------------------------------------


def _git(repository: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return completed.stdout


def check_history(repository: Path, report: Report) -> None:
    """Every sample entry, observation record and threshold registration ever committed
    must still be present and identical (canonical JSON), so samples cannot be edited
    after the fact. Shallow clones without history are reported, not passed silently."""
    manifest_path = f"{SAMPLE_ROOT_RELATIVE}/{MANIFEST_NAME}"
    thresholds_path = f"{SAMPLE_ROOT_RELATIVE}/{THRESHOLDS_NAME}"
    try:
        if _git(repository, "rev-parse", "--is-shallow-repository").strip() == "true":
            report.error("浅克隆没有完整历史，无法核对登记后是否被改写（请用完整克隆）")
            return
        current = load_json(repository / manifest_path)
        current_thresholds_data = load_json(repository / thresholds_path)
        commits = _git(repository, "log", "--format=%H", "--", manifest_path, thresholds_path)
    except (subprocess.CalledProcessError, FileNotFoundError, ManifestError) as error:
        report.error(f"无法读取 Git 历史：{type(error).__name__}")
        return
    now_samples = {e["id"]: canonical_sha256(e) for e in current["samples"]}
    now_observations = {r["path"]: canonical_sha256(r) for r in current.get("observations", [])}
    now_registrations = {
        r["registration_id"]: canonical_sha256(r)
        for r in current_thresholds_data.get("registrations", [])
    }
    for commit in commits.split():
        for relative, kind in ((manifest_path, "manifest"), (thresholds_path, "thresholds")):
            try:
                old = json.loads(_git(repository, "show", f"{commit}:{relative}"))
            except (subprocess.CalledProcessError, json.JSONDecodeError):
                continue
            if kind == "manifest":
                for entry in old.get("samples", []):
                    sample_id = entry.get("id")
                    if now_samples.get(sample_id) != canonical_sha256(entry):
                        state = "被删除" if sample_id not in now_samples else "被修改"
                        report.error(f"样本 {sample_id} 在 {commit[:7]} 已登记，之后{state}")
                for record in old.get("observations", []):
                    if now_observations.get(record.get("path")) != canonical_sha256(record):
                        report.error(f"原始观察 {record.get('path')} 在 {commit[:7]} 后被改写")
            else:
                for registration in old.get("registrations", []):
                    rid = registration.get("registration_id")
                    if now_registrations.get(rid) != canonical_sha256(registration):
                        report.error(f"阈值登记 {rid} 在 {commit[:7]} 后被修改或删除")
    report.notes.append(f"已核对 {len(commits.split())} 个历史提交")


# ---------------------------------------------------------------------------
# Running checks against one checkout
# ---------------------------------------------------------------------------


def _junit_outcomes(path: Path) -> dict[str, tuple[str, float]]:
    outcomes: dict[str, tuple[str, float]] = {}
    root = ElementTree.parse(path).getroot()
    for case in root.iter("testcase"):
        classname = case.get("classname", "")
        name = case.get("name", "")
        module = classname.replace(".", "/") + ".py"
        key = f"{module}::{name}"
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "fail"
        elif case.find("skipped") is not None:
            outcome = "skipped"
        else:
            outcome = "pass"
        outcomes[key] = (outcome, float(case.get("time", "0") or 0))
    return outcomes


def _match(nodeid: str, outcomes: dict[str, tuple[str, float]]) -> list[tuple[str, float]]:
    base = nodeid.split("[", 1)[0]
    found = [v for k, v in outcomes.items() if k == nodeid or k.split("[", 1)[0] == base]
    return found


CHECK_SOURCES = ("tool", "target")


def _check_files(nodes: list[str]) -> list[str]:
    return sorted({n.split("::", 1)[0] for n in nodes})


def _files_sha256(root: Path, files: list[str]) -> str:
    digest = hashlib.sha256()
    for relative in files:
        path = root / relative
        digest.update(relative.encode("utf-8") + b"\0")
        if path.is_file():
            # Normalize line endings so Windows and Linux checkouts hash the same.
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
        digest.update(b"\0")
    return digest.hexdigest()


def _overlay(target: Path, assertions: Path, scratch: Path) -> Path:
    """A test root whose ``tests/`` comes from ``assertions`` while every other top-level
    entry (backend code, scripts, migrations) links to ``target``. This runs the same
    assertions against the old or the candidate code."""
    overlay = scratch / "overlay"
    overlay.mkdir()
    for item in target.iterdir():
        if item.name in {"tests", ".git"}:
            continue
        (overlay / item.name).symlink_to(item, target_is_directory=item.is_dir())
    (overlay / "tests").mkdir()
    shutil.copy2(assertions / "tests" / "pytest.ini", overlay / "tests" / "pytest.ini")
    shutil.copytree(
        assertions / "tests" / "backend",
        overlay / "tests" / "backend",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return overlay


def run_checks(
    target: Path,
    *,
    label: str,
    python: str,
    manifest_repository: Path = REPOSITORY_ROOT,
    formal: bool = False,
    checks_from: str = "tool",
) -> dict[str, Any]:
    """Run every sample's checks against ``target``.

    ``checks_from="tool"`` (default) runs the assertions of the manifest's own checkout
    (the candidate's fix assertions) against the target's code, so the old baseline and the
    candidate answer the same assertions. ``"target"`` runs the target's own same-named
    tests, which in an old checkout may be older, weaker assertions; the result says so.
    """
    if checks_from not in CHECK_SOURCES:
        raise ManifestError(f"checks_from 必须是 {list(CHECK_SOURCES)}")
    report, summary = validate_manifest(manifest_repository)
    if not report.ok:
        raise ManifestError("清单校验失败，不能运行：" + "；".join(report.errors[:5]))
    sample_root = manifest_repository / SAMPLE_ROOT_RELATIVE
    manifest = load_json(sample_root / MANIFEST_NAME)
    plan: dict[str, list[str]] = {}
    for entry in manifest["samples"]:
        content = load_json(sample_root / entry["path"])
        plan[entry["id"]] = [str(n) for n in content.get("checks", [])]
    all_nodes = sorted({n for nodes in plan.values() for n in nodes})
    assertions_root = manifest_repository if checks_from == "tool" else target
    files = _check_files(all_nodes)
    outcomes: dict[str, tuple[str, float]] = {}
    pytest_exit: dict[str, int] = {}
    pytest_tail: list[str] = []
    with tempfile.TemporaryDirectory(prefix="p4-baseline-") as scratch_name:
        scratch = Path(scratch_name)
        if checks_from == "tool" and (target / "tests").is_dir():
            run_root = _overlay(target, manifest_repository, scratch)
        else:
            run_root = target
        existing = [n for n in all_nodes if _test_exists(run_root, n)]
        environment = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(target / "backend" / "src"), str(run_root)]),
        }
        environment.pop("AIWEBNOVEL_DATABASE_URL", None)
        # One pytest run per file: a module that cannot be collected on old code (or a
        # node pytest cannot find) must not stop the other files from running.
        for file_index, check_file in enumerate(_check_files(existing)):
            nodes = [n for n in existing if n.split("::", 1)[0] == check_file]
            junit = scratch / f"junit-{file_index}.xml"
            completed = subprocess.run(
                [
                    python,
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "-rfE",
                    "-c",
                    str(run_root / "tests" / "pytest.ini"),
                    "--rootdir",
                    str(run_root),
                    f"--junitxml={junit}",
                    *nodes,
                ],
                cwd=run_root,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            pytest_exit[check_file] = completed.returncode
            pytest_tail.extend(_summary_lines(completed.stdout))
            if junit.is_file():
                outcomes.update(_junit_outcomes(junit))
        results: dict[str, Any] = {}
        for sample_id, nodes in plan.items():
            checks = []
            for nodeid in nodes:
                if not _test_exists(run_root, nodeid):
                    checks.append({"nodeid": nodeid, "outcome": "missing", "seconds": 0.0})
                    continue
                matched = _match(nodeid, outcomes)
                if not matched:
                    # Collected nothing: an import or collection error counts as failing.
                    checks.append(
                        {"nodeid": nodeid, "outcome": "fail", "seconds": 0.0, "collected": False}
                    )
                    continue
                worst = "fail" if any(o == "fail" for o, _ in matched) else matched[0][0]
                checks.append(
                    {
                        "nodeid": nodeid,
                        "outcome": worst,
                        "seconds": round(sum(s for _, s in matched), 3),
                    }
                )
            results[sample_id] = {"status": _status(checks), "checks": checks}
    head, tree, dirty = _revision(target)
    return {
        "tool_version": TOOL_VERSION,
        "label": label,
        "formal": formal,
        "manifest_version": summary["manifest_version"],
        "manifest_digest": summary["manifest_digest"],
        "baseline_sha": summary["baseline_sha"],
        "checks_from": checks_from,
        "checks_sha256": _files_sha256(assertions_root, files),
        "target": {"head": head, "tree": tree, "dirty": dirty},
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "pytest_exit": pytest_exit,
        "pytest_summary": pytest_tail,
        "started_at": datetime.now(UTC).isoformat(),
        "results": results,
    }


def _summary_lines(output: str, limit: int = 40) -> list[str]:
    """The short test summary (FAILED/ERROR lines) only; the samples are synthetic, and
    nothing beyond test ids and exception names is kept."""
    lines = [
        line[:300]
        for line in output.splitlines()
        if line.startswith(("FAILED ", "ERROR ")) or (line.startswith("=") and "passed" in line)
    ]
    return lines[-limit:]


def _status(checks: list[dict[str, Any]]) -> str:
    if not checks:
        return "not_automated"
    outcomes = [c["outcome"] for c in checks]
    if all(o == "missing" for o in outcomes):
        return "missing"
    if any(o == "fail" for o in outcomes):
        return "fail"
    if any(o == "missing" for o in outcomes):
        return "partial_missing"
    return "pass"


def _revision(target: Path) -> tuple[str | None, str | None, bool | None]:
    try:
        head = _git(target, "rev-parse", "HEAD").strip()
        tree = _git(target, "rev-parse", "HEAD^{tree}").strip()
        dirty = bool(_git(target, "status", "--porcelain", "--untracked-files=no").strip())
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None, None, None
    return head, tree, dirty


def check_formal_preconditions(
    target: Path, repository: Path = REPOSITORY_ROOT, *, now: datetime | None = None
) -> None:
    """A formal measurement needs a clean candidate checkout that already contains every
    threshold registration (registered before the measurement, never after)."""
    data = load_json(repository / SAMPLE_ROOT_RELATIVE / THRESHOLDS_NAME)
    head, _tree, dirty = _revision(target)
    if head is None or dirty:
        raise ManifestError("正式测量要求目标是干净的 Git 检出")
    moment = now or datetime.now(UTC)
    for registration in data["registrations"]:
        registered = datetime.fromisoformat(registration["registered_at"])
        if registered >= moment:
            raise ManifestError(f"阈值登记 {registration['registration_id']} 晚于本次测量")
        commit = registration["registered_on_commit"]
        try:
            _git(target, "merge-base", "--is-ancestor", commit, head)
        except subprocess.CalledProcessError as error:
            raise ManifestError(
                f"目标提交不包含阈值登记所在提交 {commit[:7]}，不能作为正式测量"
            ) from error
        try:
            _git(
                target,
                "merge-base",
                "--is-ancestor",
                _first_commit_with(target, registration["registration_id"]),
                head,
            )
        except (subprocess.CalledProcessError, ManifestError) as error:
            raise ManifestError(
                f"阈值登记 {registration['registration_id']} 尚未提交到目标历史中"
            ) from error


def _first_commit_with(repository: Path, registration_id: str) -> str:
    relative = f"{SAMPLE_ROOT_RELATIVE}/{THRESHOLDS_NAME}"
    commits = _git(repository, "log", "--reverse", "--format=%H", "--", relative).split()
    for commit in commits:
        try:
            old = json.loads(_git(repository, "show", f"{commit}:{relative}"))
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        if any(r.get("registration_id") == registration_id for r in old.get("registrations", [])):
            return commit
    raise ManifestError(f"历史中找不到阈值登记 {registration_id}")


def _refuse_protected_output(path: Path, repository: Path) -> None:
    resolved = path.resolve()
    protected = (repository / SAMPLE_ROOT_RELATIVE).resolve()
    if resolved == protected or protected in resolved.parents:
        raise ManifestError("结果不能写入样本目录；原始观察与样本只读")
    if resolved.exists():
        raise ManifestError(f"结果文件已存在，不覆盖：{path}")


def write_result(payload: dict[str, Any], path: Path, repository: Path = REPOSITORY_ROOT) -> None:
    _refuse_protected_output(path, repository)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Comparing two runs
# ---------------------------------------------------------------------------


def _transition(old: str, new: str) -> str:
    if new == "pass" and old != "pass":
        return "fixed"
    if old == "pass" and new != "pass":
        return "regressed"
    if old == new == "pass":
        return "unchanged_pass"
    if new == "not_automated" and old == "not_automated":
        return "not_automated"
    return "still_not_passing"


def compare_runs(
    old: dict[str, Any], new: dict[str, Any], repository: Path = REPOSITORY_ROOT
) -> dict[str, Any]:
    if old.get("manifest_digest") != new.get("manifest_digest"):
        raise ManifestError("两次结果来自不同的样本清单，不可比较")
    if old.get("checks_sha256") != new.get("checks_sha256"):
        raise ManifestError("两次结果使用的断言文件不同，不可比较（请用同一份候选断言重跑）")
    sample_root = repository / SAMPLE_ROOT_RELATIVE
    manifest = load_json(sample_root / MANIFEST_NAME)
    if canonical_sha256(manifest) != new["manifest_digest"]:
        raise ManifestError("结果的清单摘要与当前清单不一致，不可比较")
    frozen: dict[str, Any] = {}
    for record in manifest["observations"]:
        frozen.update(load_json(sample_root / record["path"]).get("observations", {}))
    rows = []
    for sample_id, now in new["results"].items():
        before = old["results"].get(sample_id, {"status": "missing"})
        rows.append(
            {
                "sample": sample_id,
                "old": before["status"],
                "new": now["status"],
                "transition": _transition(before["status"], now["status"]),
                "original_observation": frozen.get(sample_id),
            }
        )
    thresholds = current_thresholds(repository)
    evaluations: list[dict[str, Any]] = []
    for metric_id, metric in sorted(thresholds.items()):
        if metric.get("measure") not in COMPARE_MEASURES:
            # Judged by its own tool (p4-02.* by large_book_scale_check.py), not by compare.
            continue
        value = _metric_value(metric, rows)
        if value is None:
            evaluations.append({"metric": metric_id, "value": None, "result": "未测"})
            continue
        passed = (
            value <= metric["value"] if metric["direction"] == "max" else value >= metric["value"]
        )
        evaluations.append(
            {
                "metric": metric_id,
                "registration_id": metric["registration_id"],
                "value": value,
                "threshold": f"{'≤' if metric['direction'] == 'max' else '≥'} {metric['value']}",
                "result": "PASS" if passed else "FAIL",
            }
        )
    return {
        "tool_version": TOOL_VERSION,
        "manifest_digest": new["manifest_digest"],
        "checks_from": new.get("checks_from"),
        "checks_sha256": new.get("checks_sha256"),
        "old": {"label": old.get("label"), "target": old.get("target")},
        "new": {"label": new.get("label"), "target": new.get("target")},
        "rows": rows,
        "thresholds": evaluations,
        "formal": bool(old.get("formal") and new.get("formal")),
    }


COMPARE_MEASURES = frozenset({"new_pass_count", "regressed_count", "not_passing_count"})


def _metric_value(metric: dict[str, Any], rows: list[dict[str, Any]]) -> float | None:
    selected = [r for r in rows if r["sample"] in set(metric.get("samples", []))]
    if not selected:
        return None
    kind = metric.get("measure")
    if kind == "new_pass_count":
        return float(sum(1 for r in selected if r["new"] == "pass"))
    if kind == "regressed_count":
        return float(sum(1 for r in selected if r["transition"] == "regressed"))
    if kind == "not_passing_count":
        return float(sum(1 for r in selected if r["new"] != "pass"))
    return None


def comparison_markdown(comparison: dict[str, Any]) -> str:
    lines = [
        "# P4 对照结果",
        "",
        f"清单摘要 `{comparison['manifest_digest'][:16]}`；旧版 `{comparison['old']['label']}` "
        f"（{(comparison['old']['target'] or {}).get('head')}），候选版 "
        f"`{comparison['new']['label']}`（{(comparison['new']['target'] or {}).get('head')}）。",
        "",
        "| 样本 | 旧版 | 候选版 | 变化 | 原始观察（基线，只读） |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in comparison["rows"]:
        observation = row["original_observation"] or {}
        lines.append(
            f"| {row['sample']} | {row['old']} | {row['new']} | {row['transition']} | "
            f"{observation.get('old_behavior', '—')} |"
        )
    lines += ["", "| 指标 | 实测 | 阈值 | 结果 |", "| --- | --- | --- | --- |"]
    for item in comparison["thresholds"]:
        lines.append(
            f"| {item['metric']} | {item['value']} | {item.get('threshold', '—')} | {item['result']} |"
        )
    if not comparison["formal"]:
        lines += ["", "非正式运行：结果不计入正式测量。"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def select_samples(purpose: str, repository: Path = REPOSITORY_ROOT) -> list[dict[str, Any]]:
    manifest = load_json(repository / SAMPLE_ROOT_RELATIVE / MANIFEST_NAME)
    if purpose == "creative":
        allowed = CREATIVE_USAGES
    elif purpose == "engineering":
        allowed = frozenset(USAGES)
    else:
        raise ManifestError(f"未知用途：{purpose}")
    return [
        {"id": e["id"], "kind": e["kind"], "usage": e["usage"], "strata": e["strata"]}
        for e in manifest["samples"]
        if e["usage"] in allowed
    ]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--repo", default=str(REPOSITORY_ROOT))
    validate.add_argument("--history", action="store_true")
    validate.add_argument("--no-generators", action="store_true")
    select = commands.add_parser("select")
    select.add_argument("--purpose", choices=("engineering", "creative"), required=True)
    run = commands.add_parser("run")
    run.add_argument("--target", required=True, help="checkout to test (baseline or candidate)")
    run.add_argument("--label", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--python", default=sys.executable)
    run.add_argument("--formal", action="store_true")
    run.add_argument(
        "--checks-from",
        choices=CHECK_SOURCES,
        default="tool",
        help="tool: this checkout's assertions on the target code (default); "
        "target: the target's own same-named tests",
    )
    hash_ = commands.add_parser("hash", help="canonical SHA-256 of a JSON file, for a new entry")
    hash_.add_argument("file")
    compare = commands.add_parser("compare")
    compare.add_argument("old")
    compare.add_argument("new")
    compare.add_argument("--out", required=True, help="new JSON file; a .md is written beside it")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        arguments = parse_arguments(argv)
    except SystemExit as exit_:
        return 2 if exit_.code else 0
    try:
        if arguments.command == "validate":
            repository = Path(arguments.repo).resolve()
            report, summary = validate_manifest(
                repository, recompute_generators=not arguments.no_generators
            )
            if arguments.history:
                check_history(repository, report)
            print(
                json.dumps(
                    {
                        "ok": report.ok,
                        "summary": summary,
                        "errors": report.errors,
                        "notes": report.notes,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0 if report.ok else 1
        if arguments.command == "hash":
            print(canonical_sha256(load_json(Path(arguments.file))))
            return 0
        if arguments.command == "select":
            print(json.dumps(select_samples(arguments.purpose), ensure_ascii=False, indent=2))
            return 0
        if arguments.command == "run":
            if arguments.formal:
                check_formal_preconditions(Path(arguments.target).resolve())
            out = Path(arguments.out)
            _refuse_protected_output(out, REPOSITORY_ROOT)
            payload = run_checks(
                Path(arguments.target).resolve(),
                label=arguments.label,
                python=arguments.python,
                formal=arguments.formal,
                checks_from=arguments.checks_from,
            )
            write_result(payload, out)
            counts: dict[str, int] = {}
            for item in payload["results"].values():
                counts[item["status"]] = counts.get(item["status"], 0) + 1
            print(json.dumps({"out": str(out), "status_counts": counts}, ensure_ascii=False))
            return 0
        old = load_json(Path(arguments.old))
        new = load_json(Path(arguments.new))
        comparison = compare_runs(old, new)
        out = Path(arguments.out)
        markdown_path = out.with_suffix(".md")
        _refuse_protected_output(markdown_path, REPOSITORY_ROOT)
        write_result(comparison, out)
        markdown_path.write_text(comparison_markdown(comparison), encoding="utf-8")
        failed = any(item["result"] == "FAIL" for item in comparison["thresholds"])
        print(
            json.dumps(
                {
                    "out": str(out),
                    "markdown": str(markdown_path),
                    "thresholds": comparison["thresholds"],
                },
                ensure_ascii=False,
            )
        )
        return 1 if failed else 0
    except ManifestError as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
