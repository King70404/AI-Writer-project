"""P4-03 creative-effect comparison: registered plans, controlled runs, blind review, reports.

This tool only provides the *instrument*. No real comparison has been measured with it;
every result it produces from the built-in fake sender is a tool self-test and does not
represent creative effect. Running against a real model needs a registered plan with an
evaluation question, an acceptable cost, a cost cap and the author's authorization (see
``docs/product/P4_VALIDATION.md#p4-03``).

Sub-commands:

``validate``      check the plan registry ``sample_data/p4/effect/plans.json`` (single
                  variable per comparison, locked hold-out scenes only, evaluation question,
                  acceptable cost, cost cap, authorization bound to the plan hash). With
                  ``--history`` also check that committed plans/authorizations never changed.
``check-plan``    validate one plan file (for drafting a plan before registering it).
``preflight``     estimate every planned request with the existing budget estimator of an
                  independent test copy and refuse when the plan is not registered, not
                  authorized, a price is unknown, the budget refuses, or the total upper
                  bound exceeds the cap. Sends nothing.
``run``           preflight, then send each request through the existing metered gateway of
                  the test copy (``AIWorkflowService.send_text`` → usage ledger → strict budget
                  → model gateway), in a random order; stops at the cap or on any refusal.
``self-test``     the whole pipeline with a controlled fake sender (never the network) and
                  scripted judgments; every file is marked "假模型/工具自检，不代表创作效果".
``blind-export``  random anonymous pairs (random item ids, random left/right, no arm, trial
                  id, timestamp or send order) as JSON and a static local HTML page.
``judge``         record the author's choice and the exact passages it rests on, before reveal.
``reveal``        only when every shown item is judged; then map choices to win/tie/loss/
                  invalid/abstain/failure and lock the judgments.
``record-metrics``  author-entered rework metrics per trial (after reveal).
``report``        same-task and same-cost-cap results, stratified by genre/POV/scene type,
                  failures and no-difference kept; "未测，不得宣告提升" when nothing was measured.

Exit codes: 0 ok, 1 refused or invalid, 2 invalid arguments.
"""

# Chinese labels use full-width punctuation by design.
# ruff: noqa: RUF001, RUF003

from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import random
import re
import secrets
import subprocess
import sys
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

TOOL_VERSION = "p4-effect/1"
PLAN_FORMAT = "p4-effect-plan/1"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT_RELATIVE = "sample_data/p4"
REGISTRY_RELATIVE = f"{SAMPLE_ROOT_RELATIVE}/effect/plans.json"

FAKE_BANNER = "假模型/工具自检，不代表创作效果"
UNMEASURED = "未测，不得宣告提升"

# comparison -> the single arm key allowed to differ (A = control, B = treatment)
FACTORS: dict[str, str] = {
    "character_simulation": "character_simulation",  # 基础起草 vs 人物推演
    "team_review": "team_review",  # 单次改写 vs 团队审阅返修
    "single_method": "method",  # 无方法 vs 单条指定方法
    "author_preferences": "preferences",  # 关闭 vs 开启已确认偏好
}
COMPARISON_LABELS = {
    "character_simulation": "人物推演有用吗",
    "team_review": "团队值得花费吗",
    "single_method": "从范文提炼的方法有效吗",
    "author_preferences": "系统更懂作者了吗",
}
CALIBERS = ("same_task", "same_cost_cap")
MAX_REPEATS = 5
CHOICES = (
    "left",  # 左版更好
    "right",  # 右版更好
    "both_good",  # 两版都好
    "both_bad",  # 两版都差
    "same",  # 相同
    "cannot_judge",  # 无法判断
    "abstain",  # 弃权
    "invalid",  # 无效（版本不完整、不按要求等）
)
CHOICES_NEED_SPANS = frozenset({"left", "right", "both_good", "both_bad"})
OUTCOMES = ("win", "tie", "loss", "invalid", "abstain", "failure")
OUTCOME_LABELS = {
    "win": "胜",
    "tie": "平",
    "loss": "负",
    "invalid": "无效",
    "abstain": "弃权",
    "failure": "失败",
}
STRATA = ("genre", "pov", "scene_type", "category")
SPAN_MIN, SPAN_MAX = 4, 200
METRIC_FIELDS: dict[str, tuple[type, float | None, float | None]] = {
    "active_edit_minutes": (float, 0, 100_000),  # 主动改稿分钟
    "final_characters": (int, 1, 10_000_000),  # 定稿非空白字数（用于每千字口径）
    "rework_after_adoption_characters": (int, 0, 10_000_000),  # 采用后再次返工量
    "unresolved_hard_errors": (int, 0, 10_000),  # 未解硬伤
    "new_errors_introduced": (int, 0, 10_000),  # 改出新错
    "character_distinctiveness": (int, 1, 5),  # 角色辨识度（作者 1–5）
    "original_suggestion_usable": (bool, None, None),  # 原创建议可用
    "reading_expectation": (int, 1, 5),  # 阅读期待（作者 1–5）
}
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PLAN_ID = re.compile(r"^E-[A-Z0-9][A-Z0-9-]{1,40}$")
_AMOUNT = re.compile(r"^\d{1,9}(\.\d{1,6})?$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_SENTENCE = re.compile(r"[^。！？!?…\n]+[。！？!?…]*")


class EffectError(ValueError):
    """A plan, run directory or judgment breaks a rule; the action is refused."""


# ---------------------------------------------------------------------------
# Shared helpers (P4-01 manifest and hashing are reused, not copied)
# ---------------------------------------------------------------------------


def _baseline(repository: Path = REPOSITORY_ROOT) -> ModuleType:
    name = "p4_baseline_for_effect"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, repository / "scripts" / "p4_baseline.py"
    )
    if spec is None or spec.loader is None:
        raise EffectError("找不到 scripts/p4_baseline.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def canonical_sha256(value: Any) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise EffectError(f"文件不存在：{path.as_posix()}") from error
    except json.JSONDecodeError as error:
        raise EffectError(f"不是合法 JSON：{path.as_posix()}（{error.msg}）") from error


def write_json(path: Path, value: Any, *, overwrite: bool = False) -> None:
    if path.exists() and not overwrite:
        raise EffectError(f"文件已存在，不覆盖：{path.as_posix()}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _moment(value: Any, label: str) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as error:
        raise EffectError(f"{label} 必须是带时区的 ISO 时间") from error
    if moment.tzinfo is None:
        raise EffectError(f"{label} 必须带时区")
    return moment


def _amount(value: Any, label: str) -> Decimal:
    if not isinstance(value, str) or not _AMOUNT.match(value):
        raise EffectError(f'{label} 须为十进制金额字符串，如 "20.00"')
    amount = Decimal(value)
    if amount <= 0:
        raise EffectError(f"{label} 必须大于 0")
    return amount


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def non_space_length(text: str) -> int:
    return sum(1 for char in text if not char.isspace())


def _refuse_protected(path: Path, repository: Path) -> None:
    resolved = path.resolve()
    protected = (repository / SAMPLE_ROOT_RELATIVE).resolve()
    if resolved == protected or protected in resolved.parents:
        raise EffectError("运行目录不能放在样本目录中；样本与登记只读")


# ---------------------------------------------------------------------------
# Scenes (locked hold-out only)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Scene:
    sample_id: str
    content: dict[str, Any]
    strata: dict[str, str]

    @property
    def title(self) -> str:
        return str(self.content.get("title", ""))


def load_scenes(repository: Path = REPOSITORY_ROOT) -> dict[str, Scene]:
    """Locked hold-out scenes whose content still matches the manifest hash."""
    baseline = _baseline(repository)
    root = repository / SAMPLE_ROOT_RELATIVE
    manifest = load_json(root / "manifest.json")
    scenes: dict[str, Scene] = {}
    for entry in manifest["samples"]:
        if entry.get("usage") != "locked_holdout":
            continue
        content = load_json(root / entry["path"])
        if baseline.canonical_sha256(content) != entry["content_sha256"]:
            raise EffectError(f"锁定场景 {entry['id']} 内容与清单哈希不符")
        strata = {
            key: str(entry["strata"].get(key, ""))
            for key in ("genre", "pov", "scene_type")
        }
        strata["category"] = str(content.get("category", ""))
        scenes[entry["id"]] = Scene(entry["id"], content, strata)
    return scenes


# ---------------------------------------------------------------------------
# Plans and the registry
# ---------------------------------------------------------------------------


def validate_plan(
    plan: Any, scenes: dict[str, Scene], *, materials_root: Path | None = None
) -> list[str]:
    """Return every problem with a plan; an empty list means the plan is well formed."""
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["计划必须是 JSON 对象"]
    pid = plan.get("plan_id")
    if plan.get("plan_format") != PLAN_FORMAT:
        errors.append(f"plan_format 必须是 {PLAN_FORMAT}")
    if not isinstance(pid, str) or not _PLAN_ID.match(pid):
        errors.append("plan_id 须形如 E-SIM-001")
    comparison = plan.get("comparison")
    if comparison not in FACTORS:
        errors.append(f"comparison 须为 {', '.join(FACTORS)} 之一")
    try:
        _moment(plan.get("registered_at"), "registered_at")
    except EffectError as error:
        errors.append(str(error))
    if not _SHA.match(str(plan.get("registered_on_commit", ""))):
        errors.append("registered_on_commit 必须是登记时所在的提交")
    evaluation = plan.get("evaluation")
    if (
        not isinstance(evaluation, dict)
        or not str(evaluation.get("primary_question", "")).strip()
    ):
        errors.append("必须预先登记最重要的评价问题 evaluation.primary_question")
    else:
        cost = evaluation.get("acceptable_cost")
        if not isinstance(cost, dict):
            errors.append("必须预先登记可接受代价 evaluation.acceptable_cost")
        else:
            ratio = cost.get("max_cost_ratio")
            if (
                not isinstance(ratio, int | float)
                or isinstance(ratio, bool)
                or ratio < 1
            ):
                errors.append(
                    "acceptable_cost.max_cost_ratio 须为 ≥1 的数（处理组/对照组费用上限比）"
                )
            for key in ("max_new_errors_increase", "max_extra_minutes_per_1k"):
                value = cost.get(key)
                if (
                    not isinstance(value, int | float)
                    or isinstance(value, bool)
                    or value < 0
                ):
                    errors.append(f"acceptable_cost.{key} 须为 ≥0 的数")
    fixed = plan.get("fixed")
    materials: dict[str, dict[str, Any]] = {}
    if not isinstance(fixed, dict):
        errors.append("缺少 fixed（固定不变的模型、场景、资料、字数）")
    else:
        model = fixed.get("model")
        if not isinstance(model, dict):
            errors.append("fixed.model 必须固定一个模型配置")
        else:
            for key in ("profile_id", "kind", "base_url", "model"):
                if not isinstance(model.get(key), str) or not model.get(key):
                    errors.append(f"fixed.model.{key} 缺失")
            if model.get("kind") not in ("local", "cloud"):
                errors.append("fixed.model.kind 须为 local 或 cloud")
            limit = model.get("max_output_tokens")
            if (
                not isinstance(limit, int)
                or isinstance(limit, bool)
                or not 1 <= limit <= 16_384
            ):
                errors.append("fixed.model.max_output_tokens 须为 1–16384 的整数")
        if not isinstance(fixed.get("project_id"), str) or not fixed.get("project_id"):
            errors.append("fixed.project_id 须为独立测试副本中的作品 id")
        samples = fixed.get("samples")
        if not isinstance(samples, list) or not samples:
            errors.append("fixed.samples 至少一个锁定场景")
        else:
            if len(set(samples)) != len(samples):
                errors.append("fixed.samples 有重复")
            for sample in samples:
                if sample not in scenes:
                    errors.append(
                        f"{sample} 不是锁定场景（只能用未参与方法提炼的 H01–H12）"
                    )
        target = fixed.get("target_characters")
        if (
            not isinstance(target, int)
            or isinstance(target, bool)
            or not 200 <= target <= 20_000
        ):
            errors.append("fixed.target_characters 须为 200–20000")
        for item in fixed.get("materials", []) or []:
            name = item.get("name") if isinstance(item, dict) else None
            if not isinstance(name, str) or not name or name in materials:
                errors.append("fixed.materials 每项需唯一 name")
                continue
            if not _SHA256.match(str(item.get("sha256", ""))) or not item.get("path"):
                errors.append(f"资料 {name} 需 path 与内容 sha256")
                continue
            if item.get("kind") not in ("method", "preferences", "note"):
                errors.append(f"资料 {name} 的 kind 须为 method/preferences/note")
            materials[name] = item
            if materials_root is not None:
                path = Path(str(item["path"]))
                path = path if path.is_absolute() else materials_root / path
                if not path.is_file():
                    errors.append(f"资料 {name} 文件不存在")
                elif text_sha256(path.read_text(encoding="utf-8")) != item["sha256"]:
                    errors.append(f"资料 {name} 内容与登记哈希不符")
    arms = plan.get("arms")
    if not isinstance(arms, dict) or set(arms) != {"A", "B"}:
        errors.append("arms 必须恰好有 A（对照）与 B（处理）两组")
    elif comparison in FACTORS:
        factor = FACTORS[comparison]
        a = {k: v for k, v in arms["A"].items() if k != "label"}
        b = {k: v for k, v in arms["B"].items() if k != "label"}
        if set(a) != set(b):
            errors.append("A、B 两组的设置项必须相同，只改变一个值")
        differing = {key for key in set(a) | set(b) if a.get(key) != b.get(key)}
        if differing != {factor}:
            errors.append(
                f"{comparison} 只能改变 {factor}；实际不同的是 {sorted(differing) or '无'}"
            )
        if a.get(factor) not in (False, None):
            errors.append(f"A 组是对照组，{factor} 须为 false/null")
        if factor in ("character_simulation", "team_review"):
            if b.get(factor) is not True:
                errors.append(f"B 组 {factor} 须为 true")
        else:
            ref = b.get(factor)
            if ref not in materials:
                errors.append(f"B 组 {factor} 须引用 fixed.materials 中登记的资料")
            elif materials[ref].get("kind") != factor:
                errors.append(f"B 组 {factor} 引用的资料类型须为 {factor}")
            if materials.get(str(ref), {}).get("author_confirmed") is not True:
                errors.append(
                    f"{factor} 资料须为作者已确认的内容（author_confirmed: true）"
                )
    calibers = plan.get("calibers")
    if not isinstance(calibers, list) or set(calibers) != set(CALIBERS):
        errors.append("calibers 必须同时报告 same_task 与 same_cost_cap")
    budget = plan.get("budget")
    if not isinstance(budget, dict):
        errors.append("必须登记费用上限 budget")
    else:
        try:
            _amount(budget.get("cap"), "budget.cap")
        except EffectError as error:
            errors.append(str(error))
        if not _CURRENCY.match(str(budget.get("currency", ""))):
            errors.append("budget.currency 须为三位大写币种")
    return errors


def validate_authorization(auth: Any, plan: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(auth, dict):
        return ["授权必须是 JSON 对象"]
    if auth.get("plan_sha256") != canonical_sha256(plan):
        errors.append("授权绑定的计划哈希与当前计划不符（计划改动后须重新授权）")
    if not str(auth.get("granted_by", "")).strip():
        errors.append("授权须写明授权人 granted_by")
    try:
        granted = _moment(auth.get("granted_at"), "granted_at")
        if granted < _moment(plan.get("registered_at"), "registered_at"):
            errors.append("授权不能早于计划登记")
    except EffectError as error:
        errors.append(str(error))
    budget = plan.get("budget") or {}
    if auth.get("cost_cap") != budget.get("cap") or auth.get("currency") != budget.get(
        "currency"
    ):
        errors.append("授权的费用上限/币种必须与计划 budget 一致")
    model = (plan.get("fixed") or {}).get("model") or {}
    if model.get("kind") == "cloud" and auth.get("cloud_consent") is not True:
        errors.append("云端模型须在授权中写明同意发送（cloud_consent: true）")
    if auth.get("test_copy") is not True:
        errors.append("授权须确认只在独立测试副本中运行（test_copy: true）")
    if not str(auth.get("content_scope", "")).strip():
        errors.append("授权须写明内容范围 content_scope")
    return errors


@dataclass
class Registry:
    plans: dict[str, dict[str, Any]] = field(default_factory=dict)
    authorizations: dict[str, dict[str, Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def load_registry(
    path: Path | None = None,
    repository: Path = REPOSITORY_ROOT,
    scenes: dict[str, Scene] | None = None,
) -> Registry:
    data = load_json(path or repository / REGISTRY_RELATIVE)
    scenes = load_scenes(repository) if scenes is None else scenes
    registry = Registry()
    if data.get("registry_format") != "p4-effect-registry/1":
        registry.errors.append("registry_format 必须是 p4-effect-registry/1")
    previous = ""
    for plan in data.get("plans", []):
        pid = plan.get("plan_id") if isinstance(plan, dict) else None
        if pid in registry.plans:
            registry.errors.append(f"计划 id 重复：{pid}")
            continue
        problems = validate_plan(plan, scenes)
        registry.errors.extend(f"{pid}：{problem}" for problem in problems)
        if not problems:
            stamp = (
                _moment(plan["registered_at"], "registered_at")
                .astimezone(UTC)
                .isoformat()
            )
            if stamp < previous:
                registry.errors.append(f"{pid}：登记必须按时间追加")
            previous = stamp
            registry.plans[str(pid)] = plan
    for auth in data.get("authorizations", []):
        pid = auth.get("plan_id") if isinstance(auth, dict) else None
        if pid not in registry.plans:
            registry.errors.append(f"授权引用了未登记的计划：{pid}")
            continue
        if pid in registry.authorizations:
            registry.errors.append(f"计划 {pid} 有多份授权；改授权须登记新计划")
            continue
        problems = validate_authorization(auth, registry.plans[str(pid)])
        registry.errors.extend(f"{pid} 授权：{problem}" for problem in problems)
        if not problems:
            registry.authorizations[str(pid)] = auth
    return registry


def _git(repository: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def check_history(repository: Path = REPOSITORY_ROOT) -> list[str]:
    """Committed plans and authorizations are append-only (no later edit or removal)."""
    errors: list[str] = []
    try:
        if _git(repository, "rev-parse", "--is-shallow-repository").strip() == "true":
            return ["浅克隆没有完整历史，无法核对计划登记是否被改写"]
        current = load_json(repository / REGISTRY_RELATIVE)
        commits = _git(
            repository, "log", "--format=%H", "--", REGISTRY_RELATIVE
        ).split()
    except (subprocess.CalledProcessError, FileNotFoundError, EffectError) as error:
        return [f"无法读取 Git 历史：{type(error).__name__}"]
    now = {
        (kind, item.get("plan_id")): canonical_sha256(item)
        for kind in ("plans", "authorizations")
        for item in current.get(kind, [])
    }
    for commit in commits:
        try:
            old = json.loads(_git(repository, "show", f"{commit}:{REGISTRY_RELATIVE}"))
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        for kind in ("plans", "authorizations"):
            for item in old.get(kind, []):
                key = (kind, item.get("plan_id"))
                if now.get(key) != canonical_sha256(item):
                    errors.append(
                        f"{kind} {key[1]} 在 {commit[:7]} 已登记，之后被修改或删除"
                    )
    return errors


def runnable_plan(
    plan_id: str,
    repository: Path = REPOSITORY_ROOT,
    *,
    registry_path: Path | None = None,
    require_committed: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The registered, authorized plan, or EffectError saying why it may not run."""
    registry = load_registry(registry_path, repository)
    if registry.errors:
        raise EffectError("计划登记有误，拒绝运行：" + "；".join(registry.errors[:5]))
    plan = registry.plans.get(plan_id)
    if plan is None:
        raise EffectError(f"计划 {plan_id} 未登记，拒绝运行")
    auth = registry.authorizations.get(plan_id)
    if auth is None:
        raise EffectError(f"计划 {plan_id} 没有作者授权，拒绝运行")
    if require_committed:
        try:
            committed = json.loads(
                _git(repository, "show", f"HEAD:{REGISTRY_RELATIVE}")
            )
        except (subprocess.CalledProcessError, json.JSONDecodeError) as error:
            raise EffectError("计划登记尚未提交，拒绝运行") from error
        if plan not in committed.get("plans", []) or auth not in committed.get(
            "authorizations", []
        ):
            raise EffectError("计划或授权与已提交的登记不一致，拒绝运行")
    return plan, auth


# ---------------------------------------------------------------------------
# Request recipes (the arms)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Message:
    role: str
    content: str


def scene_brief(scene: Scene, target: int) -> str:
    content = scene.content
    lines = [
        f"场景：{content.get('title', '')}（{content.get('genre', '')}，{content.get('pov', '')}）",
        f"设定：{content.get('setting', '')}",
        "人物（各自只知道自己知道的）：",
    ]
    for person in content.get("characters", []):
        lines.append(
            f"- {person.get('name')}（{person.get('role')}）：想要{person.get('wants')}；"
            f"知道{person.get('knows')}；不知道{person.get('does_not_know')}"
        )
    lines.append(f"读者已知：{content.get('reader_knows', '')}")
    lines.append(
        "约束：" + "；".join(str(item) for item in content.get("constraints", []))
    )
    lines.append(f"篇幅：约 {target} 个非空白字符的单场景正文。")
    return "\n".join(lines)


SYSTEM = "你是中文网络小说写作助手。只写原创内容，不引用任何现成作品的句子或人名。"


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    operation: str  # an existing usage operation (ledger attribution)
    build: Callable[[dict[str, str]], tuple[Message, ...]]
    depends: tuple[str, ...] = ()
    shared: bool = False  # generated once per sample, used by both arms (same draft)


def _draft_operation(comparison: str) -> str:
    return "method_trial" if comparison == "single_method" else "chapter_draft"


def recipe(
    comparison: str,
    arm: dict[str, Any],
    scene: Scene,
    target: int,
    materials: dict[str, str],
) -> list[Step]:
    """The ordered requests of one trial. Everything but the factor is identical across A/B."""
    brief = scene_brief(scene, target)
    factor = FACTORS[comparison]

    def draft(extra: str = "") -> Callable[[dict[str, str]], tuple[Message, ...]]:
        def build(_: dict[str, str]) -> tuple[Message, ...]:
            body = (
                f"{brief}\n{extra}\n请直接输出场景正文。"
                if extra
                else f"{brief}\n请直接输出场景正文。"
            )
            return (Message("system", SYSTEM), Message("user", body))

        return build

    if comparison == "character_simulation":
        if not arm.get(factor):
            return [Step("draft", "chapter_draft", draft())]

        def simulate(_: dict[str, str]) -> tuple[Message, ...]:
            return (
                Message("system", SYSTEM),
                Message(
                    "user",
                    f"{brief}\n先不写正文。逐个人物，只依据他自己知道的信息，列出两到三个"
                    "可能的选择、动机与后果，不为预定结局硬拗。",
                ),
            )

        def draft_after(previous: dict[str, str]) -> tuple[Message, ...]:
            return draft(f"人物推演（作为参考，不必照搬）：\n{previous['simulate']}")(
                previous
            )

        return [
            Step("simulate", "story_simulation", simulate),
            Step("draft", "chapter_draft", draft_after, ("simulate",)),
        ]
    if comparison == "team_review":
        goal = "修改目标：守住人物各自的已知信息与约束，修正硬伤，保持篇幅。"

        def initial(_: dict[str, str]) -> tuple[Message, ...]:
            return draft()(_)

        steps = [Step("initial", "chapter_draft", initial, shared=True)]
        if not arm.get(factor):

            def rewrite(previous: dict[str, str]) -> tuple[Message, ...]:
                return (
                    Message("system", SYSTEM),
                    Message(
                        "user",
                        f"{brief}\n{goal}\n初稿：\n{previous['initial']}\n请输出改写后的全文。",
                    ),
                )

            return [*steps, Step("final", "revision", rewrite, ("initial",))]
        reviewers = (
            ("character_review", "人物：动机、已知信息与声音是否一致"),
            ("continuity_review", "连续性：时间、地点、物件与约束是否矛盾"),
            ("language_review", "语言：重复句式、节奏与可读性"),
        )
        for operation, focus in reviewers:

            def review(
                previous: dict[str, str], focus: str = focus
            ) -> tuple[Message, ...]:
                return (
                    Message("system", SYSTEM),
                    Message(
                        "user",
                        f"{brief}\n只从“{focus}”角度独立审读初稿，逐条指出具体句段与理由，不改写。"
                        f"\n初稿：\n{previous['initial']}",
                    ),
                )

            steps.append(Step(operation, operation, review, ("initial",)))

        def revise(previous: dict[str, str]) -> tuple[Message, ...]:
            notes = "\n".join(previous[name] for name, _ in reviewers)
            return (
                Message("system", SYSTEM),
                Message(
                    "user",
                    f"{brief}\n{goal}\n独立审稿意见：\n{notes}\n初稿：\n{previous['initial']}\n"
                    "请据意见返修并输出全文。",
                ),
            )

        steps.append(
            Step("final", "revision", revise, ("initial", *(n for n, _ in reviewers)))
        )
        return steps
    reference = arm.get(factor)
    if not reference:
        return [Step("draft", _draft_operation(comparison), draft())]
    text = materials[str(reference)]
    if comparison == "single_method":
        extra = f"只应用下面这一条写作方法；若判断本场景不适用，照常写并在文末一行说明“方法不适用”。\n方法：{text}"
    else:
        extra = f"作者已确认的写作偏好（同时保留不同人物各自的声音）：\n{text}"
    return [Step("draft", _draft_operation(comparison), draft(extra))]


def final_step(steps: list[Step]) -> str:
    return steps[-1].name


# ---------------------------------------------------------------------------
# Senders: the existing gateway, or a controlled fake for self-tests
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Estimate:
    cost_upper: Decimal | None
    currency: str | None
    decision: str
    reasons: tuple[str, ...]
    input_per_million: Decimal | None = None
    output_per_million: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Sent:
    text: str
    input_tokens: int | None
    output_tokens: int | None


class Sender(Protocol):
    evidence: str  # "measured" (real model) or "fake_model_self_test"

    def estimate(
        self, operation: str, task_id: str, messages: tuple[Message, ...]
    ) -> Estimate: ...

    def send(
        self, operation: str, task_id: str, messages: tuple[Message, ...]
    ) -> Sent: ...


class SendRefused(EffectError):
    """Refused locally before anything left the process (consent, budget, cap)."""


class GatewaySender:
    """Sends through the composed, metered and budget-checked provider of a test copy.

    ``workflow`` is the app's ``AIWorkflowService`` (``send_text`` → request guards → usage
    ledger with strict budget reservation → ``ModelGatewayService.generate``) and ``budgets``
    its ``UsageBudgetService``. Nothing here talks to a provider directly."""

    def __init__(
        self,
        workflow: Any,
        budgets: Any,
        project_id: str,
        model: dict[str, Any],
        *,
        cloud_consent: bool,
        evidence: str = "measured",
    ) -> None:
        from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot

        self._workflow = workflow
        self._budgets = budgets
        self._project = project_id
        self._profile = str(model["profile_id"])
        self._snapshot = ModelSnapshot(
            self._profile,
            str(model.get("name", self._profile)),
            str(model["kind"]),
            str(model["base_url"]),
            str(model["model"]),
            int(model["max_output_tokens"]),
        )
        self._consent = cloud_consent
        self.evidence = evidence

    @staticmethod
    def _messages(messages: tuple[Message, ...]) -> tuple[Any, ...]:
        from aiwebnovel.ai_writing.application.models import GenerationMessage

        return tuple(GenerationMessage(item.role, item.content) for item in messages)  # type: ignore[arg-type]

    def estimate(
        self, operation: str, task_id: str, messages: tuple[Message, ...]
    ) -> Estimate:
        view = self._budgets.estimate(
            chapter_id=None,
            project_id=self._project,
            task_id=task_id,
            profile_id=self._profile,
            messages=self._messages(messages),
        )
        price = view.price
        return Estimate(
            None
            if view.estimated_cost_upper is None
            else Decimal(view.estimated_cost_upper),
            view.currency,
            view.decision,
            tuple(view.reasons),
            None if price is None else Decimal(price.input_per_million),
            None if price is None else Decimal(price.output_per_million),
        )

    def send(self, operation: str, task_id: str, messages: tuple[Message, ...]) -> Sent:
        from aiwebnovel.usage.attribution import usage_attribution
        from aiwebnovel.usage.budget import BudgetRefused

        if self._snapshot.kind == "cloud" and not self._consent:
            raise SendRefused("云端模型需要本次运行明确同意发送（--cloud-consent）")
        try:
            with usage_attribution(operation, task_id, project_id=self._project):  # type: ignore[arg-type]
                generated = self._workflow.send_text(
                    self._messages(messages),
                    profile_id=self._profile,
                    model_snapshot=self._snapshot,
                )
        except BudgetRefused as error:
            raise SendRefused("严格预算在发送前拒绝（BudgetRefused）") from error
        usage = generated.usage
        return Sent(
            generated.text,
            None if usage is None else usage.input_tokens,
            None if usage is None else usage.output_tokens,
        )


class FakeSender:
    """Controlled fake model for tool self-tests: deterministic text, never the network."""

    evidence = "fake_model_self_test"

    def __init__(
        self,
        *,
        price_per_million: str | None = "1",
        currency: str = "CNY",
        fail_on: Callable[[str, int], bool] | None = None,
        report_usage: bool = True,
    ) -> None:
        self._price = None if price_per_million is None else Decimal(price_per_million)
        self._currency = currency
        self._fail_on = fail_on
        self._report_usage = report_usage
        self.calls: list[tuple[str, str]] = []

    @staticmethod
    def _tokens(messages: tuple[Message, ...]) -> int:
        return sum(len(item.content.encode("utf-8")) for item in messages)

    def estimate(
        self, operation: str, task_id: str, messages: tuple[Message, ...]
    ) -> Estimate:
        if self._price is None:
            return Estimate(None, None, "allowed", ("PRICE_MISSING",))
        tokens = self._tokens(messages) + 2048
        return Estimate(
            Decimal(tokens) * self._price / Decimal(1_000_000),
            self._currency,
            "allowed",
            (),
            self._price,
            self._price,
        )

    def send(self, operation: str, task_id: str, messages: tuple[Message, ...]) -> Sent:
        index = len(self.calls)
        self.calls.append((operation, task_id))
        if self._fail_on is not None and self._fail_on(operation, index):
            raise RuntimeError("fake provider failure")
        seed = int(text_sha256(messages[-1].content + task_id)[:8], 16)
        rng = random.Random(seed)
        pieces = [
            "夜色压低了街灯。",
            "他没有回答。",
            "门外的风停了一下。",
            "她把杯子推回去。",
            "远处有人喊了一声。",
        ]
        text = (
            "".join(rng.choice(pieces) for _ in range(12))
            + f"（假模型输出 {seed % 997}）"
        )
        tokens = self._tokens(messages)
        if not self._report_usage:
            return Sent(text, None, None)
        return Sent(text, tokens, len(text.encode("utf-8")))


# ---------------------------------------------------------------------------
# Planning a run
# ---------------------------------------------------------------------------


@dataclass
class Trial:
    trial_id: str
    sample_id: str
    arm: str  # "A" / "B" / "shared"
    repeat: int
    steps: list[Step]


def _materials(plan: dict[str, Any], materials_root: Path | None) -> dict[str, str]:
    texts: dict[str, str] = {}
    for item in plan["fixed"].get("materials", []) or []:
        path = Path(str(item["path"]))
        if not path.is_absolute():
            path = (materials_root or REPOSITORY_ROOT) / path
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as error:
            raise EffectError(f"资料 {item['name']} 文件不存在") from error
        if text_sha256(text) != item["sha256"]:
            raise EffectError(f"资料 {item['name']} 内容与登记哈希不符，拒绝运行")
        texts[str(item["name"])] = text
    return texts


def _placeholder_outputs(steps: list[Step], max_tokens: int) -> dict[str, str]:
    # Conservative stand-in for not-yet-generated inputs: 4 characters per output token.
    return {step.name: "字" * (4 * max_tokens) for step in steps}


def _trial_upper(
    sender: Sender,
    steps: list[Step],
    max_tokens: int,
    task_id: str,
    context: list[Step],
) -> tuple[Decimal | None, list[Estimate]]:
    filler = _placeholder_outputs(context, max_tokens)
    estimates = [
        sender.estimate(step.operation, task_id, step.build(filler)) for step in steps
    ]
    if any(item.cost_upper is None for item in estimates):
        return None, estimates
    return sum(
        (item.cost_upper for item in estimates if item.cost_upper is not None),
        Decimal(0),
    ), estimates


@dataclass
class PlannedRun:
    plan: dict[str, Any]
    trials: list[Trial]
    shared: list[Trial]
    total_upper: Decimal
    per_sample_upper: dict[str, dict[str, str]]
    repeats: dict[str, int]
    refusals: list[str]


def plan_run(
    plan: dict[str, Any],
    sender: Sender,
    scenes: dict[str, Scene],
    *,
    materials_root: Path | None = None,
) -> PlannedRun:
    """Every request, its conservative estimate, and the reasons the run must be refused."""
    comparison = plan["comparison"]
    fixed = plan["fixed"]
    max_tokens = int(fixed["model"]["max_output_tokens"])
    target = int(fixed["target_characters"])
    texts = _materials(plan, materials_root)
    cap = _amount(plan["budget"]["cap"], "budget.cap")
    currency = plan["budget"]["currency"]
    refusals: list[str] = []
    trials: list[Trial] = []
    shared: list[Trial] = []
    total = Decimal(0)
    per_sample: dict[str, dict[str, str]] = {}
    repeats: dict[str, int] = {}

    def check(estimates: list[Estimate]) -> None:
        for item in estimates:
            if item.cost_upper is None:
                refusals.append("价格未知，无法保证费用上限（PRICE_MISSING）")
            if item.decision == "refused":
                refusals.append("现有预算在发送前预估中拒绝：" + ",".join(item.reasons))
            if item.currency is not None and item.currency != currency:
                refusals.append(f"模型价格币种 {item.currency} 与计划 {currency} 不同")

    for sample in fixed["samples"]:
        scene = scenes[sample]
        arms_steps = {
            arm: recipe(comparison, plan["arms"][arm], scene, target, texts)
            for arm in ("A", "B")
        }
        uppers: dict[str, Decimal | None] = {}
        for arm, steps in arms_steps.items():
            own = [step for step in steps if not step.shared]
            upper, estimates = _trial_upper(
                sender, own, max_tokens, f"preflight-{sample}-{arm}", steps
            )
            check(estimates)
            uppers[arm] = upper
        shared_steps = [step for step in arms_steps["A"] if step.shared]
        shared_upper = Decimal(0)
        if shared_steps:
            value, estimates = _trial_upper(
                sender, shared_steps, max_tokens, f"preflight-{sample}-s", shared_steps
            )
            check(estimates)
            shared_upper = value or Decimal(0)
            shared.append(Trial(uuid.uuid4().hex, sample, "shared", 0, shared_steps))
        a_upper, b_upper = uppers["A"], uppers["B"]
        if a_upper is None or b_upper is None:
            continue
        # Same cost cap: the cheaper control may repeat until it costs what B costs.
        k = 1
        if a_upper > 0 and b_upper > a_upper:
            k = min(MAX_REPEATS, int(b_upper // a_upper))
        repeats[sample] = max(1, k)
        for index in range(repeats[sample]):
            trials.append(
                Trial(
                    uuid.uuid4().hex,
                    sample,
                    "A",
                    index,
                    [s for s in arms_steps["A"] if not s.shared],
                )
            )
        trials.append(
            Trial(
                uuid.uuid4().hex,
                sample,
                "B",
                0,
                [s for s in arms_steps["B"] if not s.shared],
            )
        )
        total += shared_upper + a_upper * repeats[sample] + b_upper
        per_sample[sample] = {
            "A_upper": _money(a_upper) or "",
            "B_upper": _money(b_upper) or "",
            "shared_upper": _money(shared_upper) or "",
            "A_repeats_same_cost_cap": str(repeats[sample]),
        }
    if total > cap:
        refusals.append(
            f"预估上限合计 {_money(total)} {currency} 超过费用上限 {plan['budget']['cap']}"
        )
    return PlannedRun(
        plan, trials, shared, total, per_sample, repeats, sorted(set(refusals))
    )


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


def _new_run_directory(path: Path, repository: Path) -> None:
    _refuse_protected(path, repository)
    if path.exists() and any(path.iterdir()):
        raise EffectError("运行目录必须是新的空目录")
    (path / "sealed" / "outputs").mkdir(parents=True, exist_ok=True)
    (path / "blind").mkdir(parents=True, exist_ok=True)


def execute(
    planned: PlannedRun,
    sender: Sender,
    out: Path,
    *,
    authorization: dict[str, Any] | None,
    repository: Path = REPOSITORY_ROOT,
    seed: int | None = None,
) -> dict[str, Any]:
    """Send every request in a random order, stopping at the cap or on any refusal.

    Prose goes to ``sealed/outputs``; the sealed run record keeps the send order and the
    arm of each trial and is never shown to the reviewer."""
    plan = planned.plan
    if planned.refusals:
        raise EffectError("发送前预估拒绝：" + "；".join(planned.refusals))
    if sender.evidence == "measured" and authorization is None:
        raise EffectError("真实模型运行必须有作者授权")
    _new_run_directory(out, repository)
    seed = secrets.randbits(64) if seed is None else seed
    rng = random.Random(seed)
    cap = _amount(plan["budget"]["cap"], "budget.cap")
    spent_upper = Decimal(0)
    order: list[dict[str, Any]] = []
    requests: list[dict[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    shared_outputs: dict[str, dict[str, str]] = {}
    stop: str | None = None

    def send_trial(trial: Trial, inherited: dict[str, str]) -> None:
        nonlocal spent_upper, stop
        outputs = dict(inherited)
        for step in trial.steps:
            if stop is not None:
                break
            messages = step.build(outputs)
            estimate = sender.estimate(step.operation, trial.trial_id, messages)
            record: dict[str, Any] = {
                "trial_id": trial.trial_id,
                "step": step.name,
                "operation": step.operation,
                "input_characters": sum(len(m.content) for m in messages),
                "estimate_upper": _money(estimate.cost_upper),
                "currency": estimate.currency,
            }
            if estimate.cost_upper is None:
                stop = "价格未知（运行中）"
            elif estimate.decision == "refused":
                stop = "预算拒绝：" + ",".join(estimate.reasons)
            elif spent_upper + estimate.cost_upper > cap:
                stop = "达到计划费用上限"
            if stop is not None:
                record["status"] = "not_sent"
                record["reason"] = stop
                requests.append(record)
                break
            assert estimate.cost_upper is not None
            spent_upper += estimate.cost_upper
            order.append({"trial_id": trial.trial_id, "step": step.name})
            try:
                sent = sender.send(step.operation, trial.trial_id, messages)
            except SendRefused as error:
                spent_upper -= estimate.cost_upper
                stop = str(error)
                record.update(status="refused", reason=str(error))
                requests.append(record)
                break
            except (
                Exception
            ) as error:  # provider failure: keep it as a failure, no retry
                record.update(status="failed", error=type(error).__name__)
                requests.append(record)
                results[trial.trial_id] = {
                    "status": "failed",
                    "error": type(error).__name__,
                }
                return
            actual: Decimal | None = None
            if (
                sent.input_tokens is not None
                and sent.output_tokens is not None
                and estimate.input_per_million is not None
                and estimate.output_per_million is not None
            ):
                actual = (
                    Decimal(sent.input_tokens) * estimate.input_per_million
                    + Decimal(sent.output_tokens) * estimate.output_per_million
                ) / Decimal(1_000_000)
            record.update(
                status="sent",
                input_tokens=sent.input_tokens,
                output_tokens=sent.output_tokens,
                actual_cost=_money(actual),
            )
            requests.append(record)
            outputs[step.name] = sent.text
        if trial.trial_id in results:
            return
        last = trial.steps[-1].name
        if last not in outputs:
            results[trial.trial_id] = {"status": "not_run", "reason": stop or "未完成"}
            return
        text = outputs[last]
        (out / "sealed" / "outputs" / f"{trial.trial_id}.txt").write_text(
            text, encoding="utf-8"
        )
        results[trial.trial_id] = {
            "status": "completed",
            "output_sha256": text_sha256(text),
            "output_characters": non_space_length(text),
        }
        if trial.arm == "shared":
            shared_outputs[trial.sample_id] = {
                s.name: outputs[s.name] for s in trial.steps
            }

    shared = list(planned.shared)
    rng.shuffle(shared)
    for trial in shared:
        send_trial(trial, {})
    trials = list(planned.trials)
    rng.shuffle(trials)  # send order does not follow arm or sample
    for trial in trials:
        if stop is not None:
            results[trial.trial_id] = {"status": "not_run", "reason": stop}
            continue
        needs = {name for step in trial.steps for name in step.depends}
        inherited = shared_outputs.get(trial.sample_id, {})
        if needs - {s.name for s in trial.steps} - set(inherited):
            results[trial.trial_id] = {
                "status": "failed",
                "error": "SharedDraftMissing",
            }
            continue
        send_trial(trial, inherited)
    run = {
        "tool_version": TOOL_VERSION,
        "evidence": sender.evidence,
        "evidence_label": FAKE_BANNER
        if sender.evidence != "measured"
        else "真实模型运行（受授权约束）",
        "plan_id": plan["plan_id"],
        "plan_sha256": canonical_sha256(plan),
        "plan": plan,
        "authorization": authorization,
        "started_at": datetime.now(UTC).isoformat(),
        "random_seed": seed,
        "preflight": {
            "total_upper": _money(planned.total_upper),
            "currency": plan["budget"]["currency"],
            "per_sample": planned.per_sample_upper,
        },
        "trials": [
            {
                "trial_id": t.trial_id,
                "sample_id": t.sample_id,
                "arm": t.arm,
                "repeat": t.repeat,
                **results.get(
                    t.trial_id, {"status": "not_run", "reason": stop or "未完成"}
                ),
            }
            for t in [*planned.shared, *planned.trials]
        ],
        "send_order": order,
        "requests": requests,
        "spent_upper": _money(spent_upper),
        "stopped": stop,
    }
    write_json(out / "sealed" / "run.json", run)
    return run


# ---------------------------------------------------------------------------
# Blind review
# ---------------------------------------------------------------------------


def blind_export(
    run_dir: Path, scenes: dict[str, Scene], *, seed: int | None = None
) -> dict[str, Any]:
    run = load_json(run_dir / "sealed" / "run.json")
    if (run_dir / "blind" / "packet.json").exists():
        raise EffectError("盲评包已导出，不重复导出")
    rng = random.Random(secrets.randbits(64) if seed is None else seed)
    trials = [t for t in run["trials"] if t["arm"] in ("A", "B")]
    by_sample: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for trial in trials:
        by_sample[trial["sample_id"]][trial["arm"]].append(trial)
    items: list[dict[str, Any]] = []
    key: list[dict[str, Any]] = []
    for sample, arms in by_sample.items():
        bees = arms.get("B", [])
        for control in sorted(arms.get("A", []), key=lambda t: t["repeat"]):
            for treatment in bees:
                calibers = ["same_cost_cap"] + (
                    ["same_task"] if control["repeat"] == 0 else []
                )
                pair_id = secrets.token_hex(6)
                failed = [
                    t for t in (control, treatment) if t.get("status") != "completed"
                ]
                entry = {
                    "item_id": pair_id,
                    "sample_id": sample,
                    "calibers": calibers,
                    "A_trial": control["trial_id"],
                    "A_repeat": control["repeat"],
                    "B_trial": treatment["trial_id"],
                }
                if failed:
                    entry.update(shown=False, failure=[t.get("status") for t in failed])
                    key.append(entry)
                    continue
                left_is_a = rng.random() < 0.5
                left, right = (
                    (control, treatment) if left_is_a else (treatment, control)
                )
                entry.update(shown=True, left="A" if left_is_a else "B")
                key.append(entry)
                scene = scenes[sample]
                items.append(
                    {
                        "item_id": pair_id,
                        "scene": scene_brief(
                            scene, int(run["plan"]["fixed"]["target_characters"])
                        ),
                        "left": (
                            run_dir / "sealed" / "outputs" / f"{left['trial_id']}.txt"
                        ).read_text(encoding="utf-8"),
                        "right": (
                            run_dir / "sealed" / "outputs" / f"{right['trial_id']}.txt"
                        ).read_text(encoding="utf-8"),
                    }
                )
    rng.shuffle(items)
    key_doc = {
        "run_plan_sha256": run["plan_sha256"],
        "pairs": key,
        "nonce": secrets.token_hex(16),
    }
    write_json(run_dir / "sealed" / "key.json", key_doc)
    packet = {
        "packet_format": "p4-effect-blind/1",
        "notice": (FAKE_BANNER + "。") if run["evidence"] != "measured" else "",
        "instructions": (
            "两版来源已隐藏（不显示组别、生成顺序与时间）。请先独立选择并标注具体句段，再揭晓。"
            "可选：left 左版更好 / right 右版更好 / both_good 两版都好 / both_bad 两版都差 / "
            "same 相同 / cannot_judge 无法判断 / abstain 弃权 / invalid 无效。"
        ),
        "key_commitment": canonical_sha256(key_doc),
        "items": items,
    }
    write_json(run_dir / "blind" / "packet.json", packet)
    (run_dir / "blind" / "packet.html").write_text(
        packet_html(packet), encoding="utf-8"
    )
    return packet


def packet_html(packet: dict[str, Any]) -> str:
    parts = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
        "<title>P4-03 盲评</title>",
        "<style>body{font-family:sans-serif;max-width:1100px;margin:2em auto;line-height:1.7}"
        ".pair{display:grid;grid-template-columns:1fr 1fr;gap:1em}"
        ".pair pre{white-space:pre-wrap;border:1px solid #999;padding:1em}"
        ".notice{background:#fee;padding:.5em 1em;font-weight:bold}</style>",
        "<h1>P4-03 随机匿名盲评</h1>",
    ]
    if packet.get("notice"):
        parts.append(f'<p class="notice">{html.escape(packet["notice"])}</p>')
    parts.append(f"<p>{html.escape(packet['instructions'])}</p>")
    parts.append(
        "<p>此页只读，不保存选择；用命令记录："
        "<code>python scripts/p4_effect.py judge --run-dir 目录 --item 编号 --choice left "
        '--span left:"原文句段"</code></p>'
    )
    for item in packet["items"]:
        parts.append(f"<section><h2>编号 {html.escape(item['item_id'])}</h2>")
        parts.append(
            f"<details><summary>场景</summary><pre>{html.escape(item['scene'])}</pre></details>"
        )
        parts.append(
            '<div class="pair">'
            f"<div><h3>左</h3><pre>{html.escape(item['left'])}</pre></div>"
            f"<div><h3>右</h3><pre>{html.escape(item['right'])}</pre></div></div></section>"
        )
    parts.append("</html>\n")
    return "".join(parts)


def _judgments(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "blind" / "judgments.json"
    if not path.exists():
        return {"judgments_format": "p4-effect-judgments/1", "entries": []}
    document: dict[str, Any] = load_json(path)
    return document


def judge(
    run_dir: Path,
    item_id: str,
    choice: str,
    spans: list[str],
    *,
    note: str = "",
    judge_label: str = "作者",
) -> dict[str, Any]:
    if (run_dir / "reveal.json").exists():
        raise EffectError("已揭晓，判定已锁定，不能再改")
    packet = load_json(run_dir / "blind" / "packet.json")
    item = next((i for i in packet["items"] if i["item_id"] == item_id), None)
    if item is None:
        raise EffectError(f"盲评包里没有编号 {item_id}")
    if choice not in CHOICES:
        raise EffectError(f"choice 须为 {', '.join(CHOICES)}")
    parsed: list[dict[str, str]] = []
    for span in spans:
        side, _, quote = span.partition(":")
        if side not in ("left", "right") or not SPAN_MIN <= len(quote) <= SPAN_MAX:
            raise EffectError(
                f"句段须写成 left:原文 或 right:原文，长度 {SPAN_MIN}–{SPAN_MAX}"
            )
        if quote not in item[side]:
            raise EffectError("标注的句段不在该版原文里")
        parsed.append({"side": side, "quote": quote})
    if choice in CHOICES_NEED_SPANS and not parsed:
        raise EffectError("给出优劣判断时必须标注具体句段")
    if choice == "left" and not any(p["side"] == "left" for p in parsed):
        raise EffectError("判左版更好须至少标注一处左版句段")
    if choice == "right" and not any(p["side"] == "right" for p in parsed):
        raise EffectError("判右版更好须至少标注一处右版句段")
    if choice == "invalid" and not note.strip():
        raise EffectError("判无效须写明原因")
    document = _judgments(run_dir)
    document["entries"].append(
        {
            "item_id": item_id,
            "choice": choice,
            "spans": parsed,
            "note": note,
            "judge": judge_label,
            "at": datetime.now(UTC).isoformat(),
        }
    )
    write_json(run_dir / "blind" / "judgments.json", document, overwrite=True)
    return document


def _outcome(choice: str, treatment_side: str) -> tuple[str, str]:
    if choice in ("left", "right"):
        return ("win" if choice == treatment_side else "loss"), choice
    if choice in ("both_good", "both_bad", "same"):
        return "tie", choice
    if choice in ("cannot_judge", "abstain"):
        return "abstain", choice
    return "invalid", choice


def reveal(run_dir: Path) -> dict[str, Any]:
    if (run_dir / "reveal.json").exists():
        raise EffectError("已揭晓")
    packet = load_json(run_dir / "blind" / "packet.json")
    key = load_json(run_dir / "sealed" / "key.json")
    if canonical_sha256(key) != packet["key_commitment"]:
        raise EffectError("揭晓钥匙与盲评包承诺不符，拒绝揭晓")
    latest: dict[str, dict[str, Any]] = {}
    for entry in _judgments(run_dir)["entries"]:
        latest[entry["item_id"]] = entry
    missing = [i["item_id"] for i in packet["items"] if i["item_id"] not in latest]
    if missing:
        raise EffectError(
            f"还有 {len(missing)} 项未判定（可判 cannot_judge 或 abstain），不能揭晓"
        )
    pairs = []
    for pair in key["pairs"]:
        row = {
            k: pair[k]
            for k in (
                "item_id",
                "sample_id",
                "calibers",
                "A_trial",
                "A_repeat",
                "B_trial",
            )
        }
        if not pair["shown"]:
            row.update(outcome="failure", choice=None, detail=pair.get("failure"))
        else:
            treatment_side = "left" if pair["left"] == "B" else "right"
            outcome, choice = _outcome(
                latest[pair["item_id"]]["choice"], treatment_side
            )
            row.update(outcome=outcome, choice=choice, treatment_side=treatment_side)
        pairs.append(row)
    document = {
        "revealed_at": datetime.now(UTC).isoformat(),
        "judgments_sha256": canonical_sha256(_judgments(run_dir)),
        "pairs": pairs,
    }
    write_json(run_dir / "reveal.json", document)
    return document


def record_metrics(run_dir: Path, entries: list[dict[str, Any]]) -> dict[str, Any]:
    if not (run_dir / "reveal.json").exists():
        raise EffectError("返工指标在揭晓后、按实际修改记录")
    run = load_json(run_dir / "sealed" / "run.json")
    trial_ids = {t["trial_id"] for t in run["trials"] if t["arm"] in ("A", "B")}
    path = run_dir / "metrics.json"
    document: dict[str, Any] = (
        load_json(path)
        if path.exists()
        else {"metrics_format": "p4-effect-metrics/1", "entries": []}
    )
    for entry in entries:
        if entry.get("trial_id") not in trial_ids:
            raise EffectError(f"未知 trial_id：{entry.get('trial_id')}")
        clean: dict[str, Any] = {"trial_id": entry["trial_id"]}
        for name, value in entry.items():
            if name in ("trial_id", "note"):
                continue
            if name not in METRIC_FIELDS:
                raise EffectError(f"未知指标：{name}")
            kind, low, high = METRIC_FIELDS[name]
            if value is None:
                clean[name] = None
                continue
            if kind is bool:
                if not isinstance(value, bool):
                    raise EffectError(f"{name} 须为 true/false/null")
            elif (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or (kind is int and not isinstance(value, int))
            ):
                raise EffectError(f"{name} 须为数值或 null（未测）")
            elif (low is not None and value < low) or (
                high is not None and value > high
            ):
                raise EffectError(f"{name} 超出范围")
            clean[name] = value
        clean["note"] = str(entry.get("note", ""))
        clean["recorded_at"] = datetime.now(UTC).isoformat()
        document["entries"].append(clean)
    write_json(path, document, overwrite=True)
    return document


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def repeated_patterns(text: str) -> dict[str, int]:
    """Rough tool count: sentence openings (first 3 chars) and 6-char phrases used ≥3 times."""
    sentences = [s.strip() for s in _SENTENCE.findall(text) if len(s.strip()) >= 3]
    openings = Counter(s[:3] for s in sentences)
    compact = re.sub(r"\s+", "", text)
    grams = Counter(compact[i : i + 6] for i in range(max(0, len(compact) - 5)))
    return {
        "repeated_openings": sum(1 for _, n in openings.items() if n >= 3),
        "repeated_phrases": sum(1 for _, n in grams.items() if n >= 3),
    }


def _counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counter = Counter(row["outcome"] for row in rows)
    result = {name: counter.get(name, 0) for name in OUTCOMES}
    result["n"] = len(rows)
    return result


def _same_cost_cap_rows(pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per sample: B against every control repeat (best of k for the cheaper arm)."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pair in pairs:
        if "same_cost_cap" in pair["calibers"]:
            grouped[pair["sample_id"]].append(pair)
    rows = []
    for sample, items in grouped.items():
        outcomes = [item["outcome"] for item in items]
        if "loss" in outcomes:
            outcome = "loss"
        elif "failure" in outcomes:
            outcome = "failure"
        elif all(o == "win" for o in outcomes):
            outcome = "win"
        elif all(o in ("abstain",) for o in outcomes):
            outcome = "abstain"
        elif all(o == "invalid" for o in outcomes):
            outcome = "invalid"
        else:
            outcome = "tie"
        rows.append({"sample_id": sample, "outcome": outcome, "repeats": len(items)})
    return rows


def _mean(values: list[float]) -> float | None:
    return None if not values else round(sum(values) / len(values), 3)


def build_report(run_dir: Path, scenes: dict[str, Scene]) -> dict[str, Any]:
    run = load_json(run_dir / "sealed" / "run.json")
    plan = run["plan"]
    revealed = (
        load_json(run_dir / "reveal.json")
        if (run_dir / "reveal.json").exists()
        else None
    )
    metrics = (
        load_json(run_dir / "metrics.json")
        if (run_dir / "metrics.json").exists()
        else None
    )
    fake = run["evidence"] != "measured"
    trials = {t["trial_id"]: t for t in run["trials"]}
    # Costs per arm (estimate upper, known actual, unknown actual listed separately)
    costs: dict[str, dict[str, Any]] = {}

    def group(trial: dict[str, Any]) -> str:
        # Same-task costs use the first control version; the extra control versions
        # exist only for the same-cost-cap caliber and are listed separately.
        if trial["arm"] == "A" and trial["repeat"] > 0:
            return "A_repeats"
        return str(trial["arm"])

    for arm in ("shared", "A", "A_repeats", "B"):
        rows = [
            r
            for r in run["requests"]
            if group(trials[r["trial_id"]]) == arm and r.get("status") == "sent"
        ]
        known = [
            Decimal(r["actual_cost"]) for r in rows if r.get("actual_cost") is not None
        ]
        costs[arm] = {
            "requests": len(rows),
            "estimate_upper": _money(
                sum((Decimal(r["estimate_upper"]) for r in rows), Decimal(0))
            ),
            "actual_known": _money(sum(known, Decimal(0))),
            "actual_unknown_requests": len(rows) - len(known),
        }
    # Metrics per arm
    latest: dict[str, dict[str, Any]] = {}
    for entry in (metrics or {}).get("entries", []):
        latest[entry["trial_id"]] = {**latest.get(entry["trial_id"], {}), **entry}
    arm_metrics: dict[str, dict[str, Any]] = {}
    for arm in ("A", "B"):
        ids = [
            t["trial_id"]
            for t in run["trials"]
            if t["arm"] == arm and t["repeat"] == 0 and t.get("status") == "completed"
        ]
        texts = [
            (run_dir / "sealed" / "outputs" / f"{trial_id}.txt").read_text(
                encoding="utf-8"
            )
            for trial_id in ids
        ]
        patterns = [repeated_patterns(text) for text in texts]
        entries = [latest[i] for i in ids if i in latest]

        def values(name: str, entries: list[dict[str, Any]] = entries) -> list[float]:
            return [float(e[name]) for e in entries if e.get(name) is not None]

        minutes, chars = values("active_edit_minutes"), values("final_characters")
        paired = [
            (float(e["active_edit_minutes"]), float(e["final_characters"]))
            for e in entries
            if e.get("active_edit_minutes") is not None and e.get("final_characters")
        ]
        arm_metrics[arm] = {
            "completed_trials": len(ids),
            "author_metric_entries": len(entries),
            "minutes_per_1k": None
            if not paired
            else round(
                sum(m for m, _ in paired) / (sum(c for _, c in paired) / 1000), 3
            ),
            "rework_after_adoption_characters_mean": _mean(
                values("rework_after_adoption_characters")
            ),
            "unresolved_hard_errors_total": sum(values("unresolved_hard_errors"))
            if values("unresolved_hard_errors")
            else None,
            "new_errors_introduced_total": sum(values("new_errors_introduced"))
            if values("new_errors_introduced")
            else None,
            "character_distinctiveness_mean": _mean(
                values("character_distinctiveness")
            ),
            "reading_expectation_mean": _mean(values("reading_expectation")),
            "original_suggestion_usable": sum(
                1 for e in entries if e.get("original_suggestion_usable") is True
            ),
            "repeated_openings_mean_tool": _mean(
                [float(p["repeated_openings"]) for p in patterns]
            ),
            "repeated_phrases_mean_tool": _mean(
                [float(p["repeated_phrases"]) for p in patterns]
            ),
            "unmeasured_fields": [
                name
                for name in METRIC_FIELDS
                if not any(e.get(name) is not None for e in entries)
            ],
        }
        del minutes, chars
    failures = [t for t in run["trials"] if t.get("status") not in ("completed",)]
    results: dict[str, Any] = {"same_task": None, "same_cost_cap": None, "strata": {}}
    if revealed is not None:
        pairs = revealed["pairs"]
        same_task = [p for p in pairs if "same_task" in p["calibers"]]
        cost_rows = _same_cost_cap_rows(pairs)
        results["same_task"] = _counts(same_task)
        results["same_cost_cap"] = {
            **_counts(cost_rows),
            "rule": "B 须胜过对照组全部重复版本才计胜；任一对照版本胜出计负",
        }
        for stratum in STRATA:
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for pair in same_task:
                groups[scenes[pair["sample_id"]].strata[stratum]].append(pair)
            results["strata"][stratum] = {
                value: _counts(rows) for value, rows in sorted(groups.items())
            }
    # Conclusion: never a claim of improvement from fake or unmeasured runs.
    acceptable = plan["evaluation"]["acceptable_cost"]
    concerns: list[str] = []
    a_cost, b_cost = (
        Decimal(costs["A"]["estimate_upper"] or 0),
        Decimal(costs["B"]["estimate_upper"] or 0),
    )
    if a_cost > 0 and b_cost / a_cost > Decimal(str(acceptable["max_cost_ratio"])):
        concerns.append(
            f"费用比 {_money(b_cost / a_cost)} 超过约定 {acceptable['max_cost_ratio']}"
        )
    a_new, b_new = (
        arm_metrics["A"]["new_errors_introduced_total"],
        arm_metrics["B"]["new_errors_introduced_total"],
    )
    if (
        a_new is not None
        and b_new is not None
        and b_new - a_new > acceptable["max_new_errors_increase"]
    ):
        concerns.append("改出新错增加超过约定")
    a_hard, b_hard = (
        arm_metrics["A"]["unresolved_hard_errors_total"],
        arm_metrics["B"]["unresolved_hard_errors_total"],
    )
    if a_hard is not None and b_hard is not None and b_hard > a_hard:
        concerns.append("未解硬伤增加")
    a_dist, b_dist = (
        arm_metrics["A"]["character_distinctiveness_mean"],
        arm_metrics["B"]["character_distinctiveness_mean"],
    )
    if a_dist is not None and b_dist is not None and b_dist < a_dist:
        concerns.append("角色辨识度下降（人物趋同风险）")
    a_min, b_min = (
        arm_metrics["A"]["minutes_per_1k"],
        arm_metrics["B"]["minutes_per_1k"],
    )
    if (
        a_min is not None
        and b_min is not None
        and b_min - a_min > acceptable["max_extra_minutes_per_1k"]
    ):
        concerns.append("每千字主动改稿分钟增加超过约定")
    if fake:
        status, conclusion = "fake_model_self_test", f"{FAKE_BANNER}；{UNMEASURED}。"
    elif revealed is None:
        status, conclusion = "unmeasured", f"尚未完成盲评揭晓：{UNMEASURED}。"
    else:
        st = results["same_task"]
        status = "measured_small_sample"
        conclusion = (
            f"同任务：B 胜 {st['win']}、平 {st['tie']}、负 {st['loss']}、无效 {st['invalid']}、"
            f"弃权 {st['abstain']}、失败 {st['failure']}（n={st['n']}）。小样本只用于查找问题，"
            "不能代表所有作品，不得据单次胜出默认全书启用。"
        )
        if concerns or st["win"] <= st["loss"]:
            conclusion += " 目标效果无改善或代价/硬伤/人物趋同超出约定：保留为可选实验或退回修订。"
        if not metrics:
            conclusion += " 返工指标未测。"
    return {
        "report_format": "p4-effect-report/1",
        "status": status,
        "banner": FAKE_BANNER if fake else None,
        "conclusion": conclusion,
        "plan_id": plan["plan_id"],
        "comparison": plan["comparison"],
        "question": COMPARISON_LABELS[plan["comparison"]],
        "primary_question": plan["evaluation"]["primary_question"],
        "acceptable_cost": acceptable,
        "cost_cap": {
            "cap": plan["budget"]["cap"],
            "currency": plan["budget"]["currency"],
        },
        "spent_upper": run["spent_upper"],
        "stopped": run["stopped"],
        "costs": costs,
        "metrics": arm_metrics,
        "results": results,
        "failures": [
            {
                "trial_id": t["trial_id"],
                "sample_id": t["sample_id"],
                "arm": t["arm"],
                "status": t.get("status"),
                "reason": t.get("reason") or t.get("error"),
            }
            for t in failures
        ],
        "concerns": concerns,
        "evidence": run["evidence"],
    }


def report_markdown(report: dict[str, Any]) -> str:
    lines = [f"# P4-03 创作效果对照报告 · {report['plan_id']}", ""]
    if report["banner"]:
        lines += [f"> **{report['banner']}**", ""]
    lines += [
        f"- 比较的问题：{report['question']}（{report['comparison']}）",
        f"- 预先登记的评价问题：{report['primary_question']}",
        f"- 结论：{report['conclusion']}",
        f"- 费用上限：{report['cost_cap']['cap']} {report['cost_cap']['currency']}；已占用预估上限 {report['spent_upper']}"
        + (f"；提前停止：{report['stopped']}" if report["stopped"] else ""),
        "",
        "## 费用（预估上限 / 已知实际 / 实际未知的请求数分列）",
        "",
        "| 组 | 请求 | 预估上限 | 已知实际 | 实际未知 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for arm, cost in report["costs"].items():
        lines.append(
            f"| {arm} | {cost['requests']} | {cost['estimate_upper']} | {cost['actual_known']} | {cost['actual_unknown_requests']} |"
        )
    lines += ["", "## 盲评结果", ""]
    results = report["results"]
    for caliber, label in (("same_task", "同任务"), ("same_cost_cap", "同费用上限")):
        counts = results.get(caliber)
        if counts is None:
            lines.append(f"- {label}：未测（尚未揭晓）")
        else:
            lines.append(
                f"- {label}："
                + "、".join(f"{OUTCOME_LABELS[o]} {counts[o]}" for o in OUTCOMES)
                + f"，样本量 {counts['n']}"
            )
    for stratum, groups in results.get("strata", {}).items():
        lines += [
            "",
            f"### 分层：{stratum}",
            "",
            "| 层 | 胜 | 平 | 负 | 无效 | 弃权 | 失败 | n |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for value, counts in groups.items():
            lines.append(
                f"| {value} | "
                + " | ".join(str(counts[o]) for o in OUTCOMES)
                + f" | {counts['n']} |"
            )
    lines += [
        "",
        "## 指标（同任务口径：A 取第一版；未测写“未测”；重复句式为工具粗算）",
        "",
        "| 指标 | A | B |",
        "| --- | --- | --- |",
    ]
    for name in report["metrics"]["A"]:
        if name == "unmeasured_fields":
            continue
        a, b = report["metrics"]["A"][name], report["metrics"]["B"][name]
        lines.append(
            f"| {name} | {'未测' if a is None else a} | {'未测' if b is None else b} |"
        )
    lines += ["", "## 失败与未运行（保留）", ""]
    lines += [
        f"- {f['sample_id']} {f['arm']}：{f['status']} {f['reason'] or ''}"
        for f in report["failures"]
    ] or ["- 无"]
    if report["concerns"]:
        lines += ["", "## 超出约定", ""] + [f"- {c}" for c in report["concerns"]]
    return "\n".join(lines) + "\n"


def write_report(run_dir: Path, scenes: dict[str, Scene]) -> dict[str, Any]:
    report = build_report(run_dir, scenes)
    write_json(run_dir / "report.json", report, overwrite=True)
    (run_dir / "report.md").write_text(report_markdown(report), encoding="utf-8")
    return report


# ---------------------------------------------------------------------------
# Self-test plan and the real test-copy composition
# ---------------------------------------------------------------------------


def self_test_plan(
    comparison: str, samples: list[str], materials: list[dict[str, Any]]
) -> dict[str, Any]:
    factor = FACTORS[comparison]
    a_value: Any = False if factor in ("character_simulation", "team_review") else None
    b_value: Any = (
        True
        if factor in ("character_simulation", "team_review")
        else materials[0]["name"]
    )
    return {
        "plan_format": PLAN_FORMAT,
        "plan_id": f"E-SELFTEST-{comparison.upper().replace('_', '-')}",
        "comparison": comparison,
        "registered_at": datetime.now(UTC).isoformat(),
        "registered_on_commit": "0" * 40,
        "evaluation": {
            "primary_question": "工具自检：流程能否完整跑通（不评价创作效果）",
            "acceptable_cost": {
                "max_cost_ratio": 5,
                "max_new_errors_increase": 0,
                "max_extra_minutes_per_1k": 0,
            },
        },
        "fixed": {
            "model": {
                "profile_id": "default-local",
                "kind": "local",
                "base_url": "http://127.0.0.1:1",
                "model": "fake",
                "max_output_tokens": 256,
            },
            "project_id": "self-test",
            "samples": samples,
            "target_characters": 800,
            "materials": materials,
        },
        "arms": {
            "A": {"label": "对照", factor: a_value},
            "B": {"label": "处理", factor: b_value},
        },
        "calibers": list(CALIBERS),
        "budget": {"cap": "100.00", "currency": "CNY"},
    }


def run_self_test(
    out: Path, comparison: str, repository: Path = REPOSITORY_ROOT
) -> dict[str, Any]:
    scenes = load_scenes(repository)
    samples = sorted(scenes)[:4]
    materials: list[dict[str, Any]] = []
    out.mkdir(parents=True, exist_ok=True)
    if FACTORS[comparison] in ("method", "preferences"):
        kind = FACTORS[comparison]
        text = "（自检用占位资料，不是作者内容）对话先落在动作上，再给台词。"
        path = out / f"self-test-{kind}.txt"
        path.write_text(text, encoding="utf-8")
        materials = [
            {
                "name": kind,
                "kind": kind,
                "path": str(path),
                "sha256": text_sha256(text),
                "author_confirmed": True,
            }
        ]
    plan = self_test_plan(comparison, samples, materials)
    problems = validate_plan(plan, scenes)
    if problems:
        raise EffectError("自检计划无效：" + "；".join(problems))
    sender = FakeSender()
    run_dir = out / "run"
    planned = plan_run(plan, sender, scenes)
    execute(planned, sender, run_dir, authorization=None, repository=repository, seed=7)
    packet = blind_export(run_dir, scenes, seed=11)
    rng = random.Random(13)
    for item in packet["items"]:
        choice = rng.choice(["left", "right", "same", "cannot_judge"])
        spans = [f"{choice}:{item[choice][:6]}"] if choice in ("left", "right") else []
        judge(run_dir, item["item_id"], choice, spans, judge_label="自检脚本（非作者）")
    reveal(run_dir)
    return write_report(run_dir, scenes)


@contextmanager
def test_copy_services(data_root: Path) -> Iterator[tuple[Any, Any]]:
    """The composed app of an independent test copy (never the default data root)."""
    from fastapi.testclient import TestClient

    from aiwebnovel.core.config import Settings
    from aiwebnovel.main import create_app

    default_root = Settings().data_root
    if data_root.resolve() == Path(default_root).resolve():
        raise EffectError("不能在正式数据目录运行；请使用独立测试副本")
    if not (data_root / "P4_TEST_COPY").is_file():
        raise EffectError("测试副本根目录须有 P4_TEST_COPY 标记文件（确认是副本）")
    settings = Settings(environment="production", data_root=data_root)
    with TestClient(create_app(settings)) as client:
        state = client.app.state  # type: ignore[attr-defined]
        workflow = getattr(state, "ai_workflow_service", None)
        budgets = getattr(state, "usage_budget_service", None)
        if workflow is None or budgets is None:
            raise EffectError("测试副本的模型网关或预算服务不可用")
        yield workflow, budgets


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--history", action="store_true")
    check = commands.add_parser("check-plan")
    check.add_argument("plan", type=Path)
    for name in ("preflight", "run"):
        command = commands.add_parser(name)
        command.add_argument("--plan-id", required=True)
        command.add_argument("--data-root", type=Path, required=True)
        command.add_argument("--materials-root", type=Path)
        command.add_argument("--cloud-consent", action="store_true")
        if name == "run":
            command.add_argument("--out", type=Path, required=True)
    selftest = commands.add_parser("self-test")
    selftest.add_argument("--out", type=Path, required=True)
    selftest.add_argument(
        "--comparison", choices=sorted(FACTORS), default="character_simulation"
    )
    export = commands.add_parser("blind-export")
    export.add_argument("--run-dir", type=Path, required=True)
    judging = commands.add_parser("judge")
    judging.add_argument("--run-dir", type=Path, required=True)
    judging.add_argument("--item", required=True)
    judging.add_argument("--choice", required=True, choices=CHOICES)
    judging.add_argument("--span", action="append", default=[])
    judging.add_argument("--note", default="")
    show = commands.add_parser("reveal")
    show.add_argument("--run-dir", type=Path, required=True)
    metric = commands.add_parser("record-metrics")
    metric.add_argument("--run-dir", type=Path, required=True)
    metric.add_argument("--from", dest="source", type=Path, required=True)
    report = commands.add_parser("report")
    report.add_argument("--run-dir", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        arguments = parse_arguments(argv)
    except SystemExit as error:
        return 2 if error.code else 0
    try:
        if arguments.command == "validate":
            registry = load_registry()
            errors = list(registry.errors)
            if arguments.history:
                errors += check_history()
            for line in errors:
                print(f"错误：{line}")
            print(
                f"计划 {len(registry.plans)} 个，已授权 {len(registry.authorizations)} 个"
            )
            return 1 if errors else 0
        if arguments.command == "check-plan":
            problems = validate_plan(load_json(arguments.plan), load_scenes())
            for line in problems:
                print(f"错误：{line}")
            return 1 if problems else 0
        if arguments.command in ("preflight", "run"):
            plan, auth = runnable_plan(arguments.plan_id)
            model = plan["fixed"]["model"]
            if model["kind"] == "cloud" and not arguments.cloud_consent:
                raise EffectError("云端模型：本次运行须加 --cloud-consent 明确同意发送")
            with test_copy_services(arguments.data_root) as (workflow, budgets):
                sender = GatewaySender(
                    workflow,
                    budgets,
                    plan["fixed"]["project_id"],
                    model,
                    cloud_consent=arguments.cloud_consent,
                )
                planned = plan_run(
                    plan, sender, load_scenes(), materials_root=arguments.materials_root
                )
                print(
                    f"预估上限合计 {_money(planned.total_upper)} {plan['budget']['currency']}（上限 {plan['budget']['cap']}）"
                )
                for line in planned.refusals:
                    print(f"拒绝：{line}")
                if planned.refusals:
                    return 1
                if arguments.command == "preflight":
                    return 0
                run = execute(planned, sender, arguments.out, authorization=auth)
                print(
                    f"已发送 {len(run['send_order'])} 个请求；停止原因：{run['stopped'] or '无'}"
                )
                return 0
        if arguments.command == "self-test":
            report = run_self_test(arguments.out, arguments.comparison)
            print(report["conclusion"])
            return 0
        if arguments.command == "blind-export":
            packet = blind_export(arguments.run_dir, load_scenes())
            print(
                f"盲评 {len(packet['items'])} 项：{arguments.run_dir / 'blind' / 'packet.html'}"
            )
            return 0
        if arguments.command == "judge":
            judge(
                arguments.run_dir,
                arguments.item,
                arguments.choice,
                arguments.span,
                note=arguments.note,
            )
            return 0
        if arguments.command == "reveal":
            document = reveal(arguments.run_dir)
            print(f"已揭晓 {len(document['pairs'])} 对")
            return 0
        if arguments.command == "record-metrics":
            record_metrics(arguments.run_dir, load_json(arguments.source)["entries"])
            return 0
        if arguments.command == "report":
            report = write_report(arguments.run_dir, load_scenes())
            print(report["conclusion"])
            return 0
    except EffectError as error:
        print(f"拒绝：{error}", file=sys.stderr)
        return 1
    except InvalidOperation:
        print("拒绝：金额无效", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
