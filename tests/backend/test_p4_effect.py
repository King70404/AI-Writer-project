"""P4-03: the creative-effect comparison instrument (plans, preflight, blind review, report).

Only controlled fake models are used: the built-in fake sender, and the real composed
gateway path with the outgoing transport (``generate_text``) replaced. Nothing here
measures creative effect; every run is a tool self-test.
"""

# ruff: noqa: RUF001

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from tests.backend.test_ai_workflow import TEXT, workflow

from aiwebnovel.ai_writing.application.models import GeneratedText, ProviderUsage
from aiwebnovel.usage.attribution import current_usage_attribution

__all__ = ["workflow"]

_ROOT = Path(__file__).resolve().parents[2]
_TOOL = _ROOT / "scripts" / "p4_effect.py"


@pytest.fixture(scope="module")
def tool() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("p4_effect_under_test", _TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


@pytest.fixture(scope="module")
def scenes(tool: ModuleType) -> Any:
    return tool.load_scenes()


def make_plan(tool: ModuleType, comparison: str = "character_simulation", **changes: Any) -> Any:
    plan = tool.self_test_plan(comparison, ["P4-H01", "P4-H02"], [])
    plan["plan_id"] = "E-SIM-001"
    plan["registered_at"] = "2027-01-01T10:00:00+08:00"
    plan["registered_on_commit"] = "abcdef1"
    for key, value in changes.items():
        plan[key] = value
    return plan


def material(tmp_path: Path, tool: ModuleType, kind: str, confirmed: bool = True) -> Any:
    text = "测试用占位方法：动作先于台词。"
    path = tmp_path / f"{kind}.txt"
    path.write_text(text, encoding="utf-8")
    return {
        "name": kind,
        "kind": kind,
        "path": str(path),
        "sha256": tool.text_sha256(text),
        "author_confirmed": confirmed,
    }


def authorization(tool: ModuleType, plan: Any, **changes: Any) -> Any:
    auth = {
        "plan_id": plan["plan_id"],
        "plan_sha256": tool.canonical_sha256(plan),
        "granted_by": "作者",
        "granted_at": "2027-01-02T10:00:00+08:00",
        "cost_cap": plan["budget"]["cap"],
        "currency": plan["budget"]["currency"],
        "cloud_consent": False,
        "test_copy": True,
        "content_scope": "仅锁定场景设定",
    }
    auth.update(changes)
    return auth


def registry_file(tmp_path: Path, plans: list[Any], auths: list[Any]) -> Path:
    path = tmp_path / "plans.json"
    path.write_text(
        json.dumps(
            {"registry_format": "p4-effect-registry/1", "plans": plans, "authorizations": auths},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


# -- plans -----------------------------------------------------------------------------


@pytest.mark.unit
def test_committed_registry_and_template_are_valid_and_nothing_is_authorized(
    tool: ModuleType, scenes: Any
) -> None:
    registry = tool.load_registry()
    assert registry.errors == []
    assert registry.plans == {} and registry.authorizations == {}
    template = json.loads(
        (_ROOT / "sample_data/p4/effect/plan-template.json").read_text(encoding="utf-8")
    )
    template.pop("_说明")
    assert tool.validate_plan(template, scenes) == []
    assert tool.main(["validate"]) == 0


@pytest.mark.unit
@pytest.mark.parametrize("comparison", ["character_simulation", "team_review"])
def test_each_boolean_comparison_changes_exactly_one_factor(
    tool: ModuleType, scenes: Any, comparison: str
) -> None:
    plan = make_plan(tool, comparison)
    assert tool.validate_plan(plan, scenes) == []
    second = copy.deepcopy(plan)
    second["arms"]["A"]["context_window"] = "short"
    second["arms"]["B"]["context_window"] = "long"
    assert any("只能改变" in item for item in tool.validate_plan(second, scenes))
    lopsided = copy.deepcopy(plan)
    lopsided["arms"]["B"]["extra"] = 1
    assert any("设置项必须相同" in item for item in tool.validate_plan(lopsided, scenes))
    swapped = copy.deepcopy(plan)
    factor = tool.FACTORS[comparison]
    swapped["arms"]["A"][factor], swapped["arms"]["B"][factor] = True, False
    assert any("对照组" in item for item in tool.validate_plan(swapped, scenes))
    same = copy.deepcopy(plan)
    same["arms"]["B"][factor] = False
    assert any("只能改变" in item for item in tool.validate_plan(same, scenes))


@pytest.mark.unit
@pytest.mark.parametrize("comparison", ["single_method", "author_preferences"])
def test_material_comparisons_need_one_author_confirmed_registered_material(
    tool: ModuleType, scenes: Any, tmp_path: Path, comparison: str
) -> None:
    kind = tool.FACTORS[comparison]
    plan = tool.self_test_plan(comparison, ["P4-H03"], [material(tmp_path, tool, kind)])
    assert tool.validate_plan(plan, scenes, materials_root=tmp_path) == []
    unconfirmed = tool.self_test_plan(
        comparison, ["P4-H03"], [material(tmp_path, tool, kind, confirmed=False)]
    )
    assert any("作者已确认" in item for item in tool.validate_plan(unconfirmed, scenes))
    (tmp_path / f"{kind}.txt").write_text("被改过的资料", encoding="utf-8")
    assert any(
        "哈希不符" in item for item in tool.validate_plan(plan, scenes, materials_root=tmp_path)
    )
    unknown = copy.deepcopy(plan)
    unknown["arms"]["B"][kind] = "nope"
    assert any("须引用" in item for item in tool.validate_plan(unknown, scenes))


@pytest.mark.unit
def test_plan_rules_samples_question_cost_cap_and_calibers(tool: ModuleType, scenes: Any) -> None:
    for sample in ("P4-A", "P4-P3-METHOD", "P4-X1"):
        plan = make_plan(tool)
        plan["fixed"]["samples"] = [sample]
        assert any("锁定场景" in item for item in tool.validate_plan(plan, scenes))
    plan = make_plan(tool)
    plan["evaluation"]["primary_question"] = " "
    assert any("评价问题" in item for item in tool.validate_plan(plan, scenes))
    plan = make_plan(tool)
    del plan["evaluation"]["acceptable_cost"]
    assert any("可接受代价" in item for item in tool.validate_plan(plan, scenes))
    plan = make_plan(tool)
    plan["budget"]["cap"] = "0"
    assert any("budget.cap" in item for item in tool.validate_plan(plan, scenes))
    plan = make_plan(tool, calibers=["same_task"])
    assert any("same_cost_cap" in item for item in tool.validate_plan(plan, scenes))


@pytest.mark.unit
def test_authorization_binds_plan_hash_cap_consent_and_test_copy(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    plan = make_plan(tool)
    assert tool.validate_authorization(authorization(tool, plan), plan) == []
    changed = copy.deepcopy(plan)
    changed["fixed"]["target_characters"] = 3000
    assert any(
        "计划哈希" in e for e in tool.validate_authorization(authorization(tool, plan), changed)
    )
    assert any(
        "费用上限" in e
        for e in tool.validate_authorization(authorization(tool, plan, cost_cap="999.00"), plan)
    )
    assert any(
        "测试副本" in e
        for e in tool.validate_authorization(authorization(tool, plan, test_copy=False), plan)
    )
    assert any(
        "早于" in e
        for e in tool.validate_authorization(
            authorization(tool, plan, granted_at="2026-01-01T00:00:00+08:00"), plan
        )
    )
    cloud = make_plan(tool)
    cloud["fixed"]["model"]["kind"] = "cloud"
    assert any("云端" in e for e in tool.validate_authorization(authorization(tool, cloud), cloud))


@pytest.mark.unit
def test_unregistered_or_unauthorized_plans_are_refused(tool: ModuleType, tmp_path: Path) -> None:
    plan = make_plan(tool)
    empty = registry_file(tmp_path, [], [])
    with pytest.raises(tool.EffectError, match="未登记"):
        tool.runnable_plan("E-SIM-001", registry_path=empty, require_committed=False)
    registered = registry_file(tmp_path, [plan], [])
    with pytest.raises(tool.EffectError, match="没有作者授权"):
        tool.runnable_plan("E-SIM-001", registry_path=registered, require_committed=False)
    stale = copy.deepcopy(plan)
    stale["budget"]["cap"] = "5.00"
    bad = registry_file(tmp_path, [stale], [authorization(tool, plan)])
    with pytest.raises(tool.EffectError, match="登记有误"):
        tool.runnable_plan("E-SIM-001", registry_path=bad, require_committed=False)
    good = registry_file(tmp_path, [plan], [authorization(tool, plan)])
    found, auth = tool.runnable_plan("E-SIM-001", registry_path=good, require_committed=False)
    assert found == plan and auth["granted_by"] == "作者"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.mark.unit
def test_registry_is_append_only_and_runs_need_the_committed_authorization(
    tool: ModuleType, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    shutil.copytree(_ROOT / "sample_data" / "p4", repo / "sample_data" / "p4")
    (repo / "scripts").mkdir()
    shutil.copy(_ROOT / "scripts" / "p4_baseline.py", repo / "scripts" / "p4_baseline.py")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    plan = make_plan(tool)
    path = repo / tool.REGISTRY_RELATIVE
    path.write_text(
        json.dumps(
            {"registry_format": "p4-effect-registry/1", "plans": [plan], "authorizations": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "plan")
    # Authorized only in the working tree: refused until committed.
    path.write_text(
        json.dumps(
            {
                "registry_format": "p4-effect-registry/1",
                "plans": [plan],
                "authorizations": [authorization(tool, plan)],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(tool.EffectError, match="已提交"):
        tool.runnable_plan("E-SIM-001", repo)
    _git(repo, "commit", "-qam", "authorize")
    assert tool.runnable_plan("E-SIM-001", repo)[0] == plan
    assert tool.check_history(repo) == []
    edited = copy.deepcopy(plan)
    edited["budget"]["cap"] = "500.00"
    path.write_text(
        json.dumps(
            {"registry_format": "p4-effect-registry/1", "plans": [edited], "authorizations": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    errors = tool.check_history(repo)
    assert any("plans E-SIM-001" in e for e in errors)
    assert any("authorizations E-SIM-001" in e for e in errors)


# -- preflight and run (fake sender) ---------------------------------------------------


@pytest.mark.unit
def test_preflight_refuses_unknown_price_budget_refusal_and_over_cap_without_sending(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    plan = make_plan(tool)
    unknown = tool.FakeSender(price_per_million=None)
    planned = tool.plan_run(plan, unknown, scenes)
    assert any("价格未知" in r for r in planned.refusals)
    with pytest.raises(tool.EffectError, match="发送前预估拒绝"):
        tool.execute(planned, unknown, tmp_path / "r1", authorization=None)
    assert unknown.calls == [] and not (tmp_path / "r1").exists()

    class Refusing(tool.FakeSender):  # type: ignore[name-defined,misc]
        def estimate(self, operation: str, task_id: str, messages: Any) -> Any:
            value = super().estimate(operation, task_id, messages)
            return tool.Estimate(value.cost_upper, "CNY", "refused", ("TASK_LIMIT_EXCEEDED",))

    refusing = Refusing()
    assert any("预算" in r for r in tool.plan_run(plan, refusing, scenes).refusals)
    small = make_plan(tool)
    small["budget"]["cap"] = "0.000001"
    sender = tool.FakeSender()
    planned = tool.plan_run(small, sender, scenes)
    assert any("超过费用上限" in r for r in planned.refusals)
    with pytest.raises(tool.EffectError):
        tool.execute(planned, sender, tmp_path / "r2", authorization=None)
    assert sender.calls == []
    usd = tool.plan_run(plan, tool.FakeSender(currency="USD"), scenes)
    assert any("币种" in r for r in usd.refusals)


@pytest.mark.unit
def test_measured_runs_need_authorization_and_a_new_directory_outside_samples(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    plan = make_plan(tool)
    sender = tool.FakeSender()
    sender.evidence = "measured"
    planned = tool.plan_run(plan, sender, scenes)
    with pytest.raises(tool.EffectError, match="授权"):
        tool.execute(planned, sender, tmp_path / "r", authorization=None)
    fake = tool.FakeSender()
    with pytest.raises(tool.EffectError, match="样本目录"):
        tool.execute(
            tool.plan_run(plan, fake, scenes),
            fake,
            _ROOT / "sample_data" / "p4" / "effect" / "run",
            authorization=None,
        )
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "x").write_text("x", encoding="utf-8")
    with pytest.raises(tool.EffectError, match="空目录"):
        tool.execute(tool.plan_run(plan, fake, scenes), fake, tmp_path / "busy", authorization=None)
    assert fake.calls == []


@pytest.mark.unit
def test_run_sends_in_random_order_keeps_failures_and_same_cost_repeats(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    plan = make_plan(tool, "team_review")
    plan["fixed"]["samples"] = ["P4-H01", "P4-H02", "P4-H03", "P4-H04"]
    sender = tool.FakeSender(fail_on=lambda operation, index: index == 9)
    planned = tool.plan_run(plan, sender, scenes)
    assert planned.refusals == []
    # The control (single rewrite) is cheaper, so it gets repeats for the same-cost caliber.
    assert all(k > 1 for k in planned.repeats.values())
    run = tool.execute(planned, sender, tmp_path / "run", authorization=None, seed=3)
    assert run["evidence"] == "fake_model_self_test" and run["random_seed"] == 3
    statuses = [t["status"] for t in run["trials"]]
    assert statuses.count("failed") == 1 and "completed" in statuses
    arms = {t["trial_id"]: (t["sample_id"], t["arm"]) for t in run["trials"]}
    sequence = [arms[o["trial_id"]] for o in run["send_order"]]
    # Shared initial drafts go first; afterwards arms and samples are interleaved.
    later = [arm for _, arm in sequence if arm != "shared"]
    assert later != sorted(later) and later != sorted(later, reverse=True)
    assert len(sender.calls) == len(run["send_order"])
    shared_ops = [r for r in run["requests"] if arms[r["trial_id"]][1] == "shared"]
    assert {r["operation"] for r in shared_ops} == {"chapter_draft"}
    b_ops = {r["operation"] for r in run["requests"] if arms[r["trial_id"]][1] == "B"}
    assert b_ops == {"character_review", "continuity_review", "language_review", "revision"}
    # No prose in the request log.
    assert all("content" not in r and "text" not in r for r in run["requests"])


@pytest.mark.unit
def test_cost_cap_is_enforced_again_during_the_run(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    plan = make_plan(tool)
    sender = tool.FakeSender()
    planned = tool.plan_run(plan, sender, scenes)
    # The cap moves below what the run needs after preflight passed (e.g. a price change).
    planned.plan["budget"]["cap"] = tool._money(planned.total_upper / 3)
    run = tool.execute(planned, sender, tmp_path / "run", authorization=None, seed=1)
    assert run["stopped"] == "达到计划费用上限"
    assert any(t["status"] == "not_run" for t in run["trials"])
    assert Decimal(run["spent_upper"]) <= Decimal(planned.plan["budget"]["cap"])
    assert any(r["status"] == "not_sent" for r in run["requests"])


# -- blind review ----------------------------------------------------------------------


def _blind(
    tool: ModuleType, scenes: Any, tmp_path: Path, comparison: str = "character_simulation"
) -> Any:
    plan = make_plan(tool, comparison)
    sender = tool.FakeSender()
    run_dir = tmp_path / "run"
    run = tool.execute(tool.plan_run(plan, sender, scenes), sender, run_dir, authorization=None)
    packet = tool.blind_export(run_dir, scenes, seed=5)
    return run, run_dir, packet


@pytest.mark.unit
def test_blind_packet_and_html_leak_no_arm_trial_order_or_time(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    run, run_dir, packet = _blind(tool, scenes, tmp_path)
    exported = (run_dir / "blind" / "packet.json").read_text(encoding="utf-8")
    page = (run_dir / "blind" / "packet.html").read_text(encoding="utf-8")
    for trial in run["trials"]:
        assert trial["trial_id"] not in exported and trial["trial_id"] not in page
    for word in ('"arm"', "send_order", "started_at", "repeat", "基础起草", "人物推演（作为参考"):
        assert word not in exported
    assert set(packet["items"][0]) == {"item_id", "scene", "left", "right"}
    assert "假模型/工具自检，不代表创作效果" in page and "<script" not in page
    key = json.loads((run_dir / "sealed" / "key.json").read_text(encoding="utf-8"))
    assert packet["key_commitment"] == tool.canonical_sha256(key)
    assert {pair["left"] for pair in key["pairs"] if pair["shown"]} <= {"A", "B"}
    with pytest.raises(tool.EffectError, match="不重复导出"):
        tool.blind_export(run_dir, scenes)


@pytest.mark.unit
def test_html_escapes_model_output(tool: ModuleType) -> None:
    page = tool.packet_html(
        {
            "notice": "",
            "instructions": "说明",
            "items": [{"item_id": "x", "scene": "s", "left": "<script>x</script>", "right": "r"}],
        }
    )
    assert "<script>x" not in page and "&lt;script&gt;" in page


@pytest.mark.unit
def test_left_right_assignment_is_randomized(tool: ModuleType, scenes: Any, tmp_path: Path) -> None:
    plan = make_plan(tool)
    plan["fixed"]["samples"] = sorted(scenes)
    sender = tool.FakeSender()
    run_dir = tmp_path / "run"
    tool.execute(tool.plan_run(plan, sender, scenes), sender, run_dir, authorization=None)
    tool.blind_export(run_dir, scenes, seed=2)
    key = json.loads((run_dir / "sealed" / "key.json").read_text(encoding="utf-8"))
    assert {pair["left"] for pair in key["pairs"]} == {"A", "B"}


@pytest.mark.unit
def test_judging_requires_passages_from_the_shown_text_and_locks_after_reveal(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    _, run_dir, packet = _blind(tool, scenes, tmp_path)
    first, *rest = packet["items"]
    with pytest.raises(tool.EffectError, match="具体句段"):
        tool.judge(run_dir, first["item_id"], "left", [])
    with pytest.raises(tool.EffectError, match="左版"):
        tool.judge(run_dir, first["item_id"], "left", [f"right:{first['right'][:6]}"])
    with pytest.raises(tool.EffectError, match="不在该版原文"):
        tool.judge(run_dir, first["item_id"], "left", ["left:不存在的句段内容"])
    with pytest.raises(tool.EffectError, match="原因"):
        tool.judge(run_dir, first["item_id"], "invalid", [])
    with pytest.raises(tool.EffectError, match="没有编号"):
        tool.judge(run_dir, "nope", "same", [])
    tool.judge(run_dir, first["item_id"], "left", [f"left:{first['left'][:6]}"])
    with pytest.raises(tool.EffectError, match="未判定"):
        tool.reveal(run_dir)
    for item in rest:
        tool.judge(run_dir, item["item_id"], "cannot_judge", [])
    revealed = tool.reveal(run_dir)
    assert {p["outcome"] for p in revealed["pairs"]} <= set(tool.OUTCOMES)
    with pytest.raises(tool.EffectError, match="已揭晓"):
        tool.judge(run_dir, first["item_id"], "same", [])
    with pytest.raises(tool.EffectError, match="已揭晓"):
        tool.reveal(run_dir)


@pytest.mark.unit
def test_reveal_refuses_a_tampered_key(tool: ModuleType, scenes: Any, tmp_path: Path) -> None:
    _, run_dir, packet = _blind(tool, scenes, tmp_path)
    for item in packet["items"]:
        tool.judge(run_dir, item["item_id"], "same", [])
    path = run_dir / "sealed" / "key.json"
    key = json.loads(path.read_text(encoding="utf-8"))
    for pair in key["pairs"]:
        pair["left"] = "B" if pair.get("left") == "A" else "A"
    path.write_text(json.dumps(key, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(tool.EffectError, match="承诺不符"):
        tool.reveal(run_dir)


@pytest.mark.unit
def test_outcome_mapping_counts_win_tie_loss_invalid_abstain_and_failure(tool: ModuleType) -> None:
    assert tool._outcome("left", "left") == ("win", "left")
    assert tool._outcome("left", "right") == ("loss", "left")
    for choice in ("both_good", "both_bad", "same"):
        assert tool._outcome(choice, "left")[0] == "tie"
    for choice in ("cannot_judge", "abstain"):
        assert tool._outcome(choice, "left")[0] == "abstain"
    assert tool._outcome("invalid", "left")[0] == "invalid"
    rows = tool._same_cost_cap_rows(
        [
            {"sample_id": "s1", "calibers": ["same_cost_cap", "same_task"], "outcome": "win"},
            {"sample_id": "s1", "calibers": ["same_cost_cap"], "outcome": "loss"},
            {"sample_id": "s2", "calibers": ["same_cost_cap", "same_task"], "outcome": "win"},
            {"sample_id": "s2", "calibers": ["same_cost_cap"], "outcome": "win"},
            {"sample_id": "s3", "calibers": ["same_cost_cap", "same_task"], "outcome": "failure"},
        ]
    )
    assert {r["sample_id"]: r["outcome"] for r in rows} == {
        "s1": "loss",
        "s2": "win",
        "s3": "failure",
    }


# -- metrics and report ----------------------------------------------------------------


@pytest.mark.unit
def test_report_without_reveal_or_metrics_says_unmeasured_and_fake(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    _, run_dir, _ = _blind(tool, scenes, tmp_path)
    report = tool.write_report(run_dir, scenes)
    assert report["status"] == "fake_model_self_test"
    assert "假模型/工具自检，不代表创作效果" in report["conclusion"]
    assert "未测，不得宣告提升" in report["conclusion"]
    assert report["results"]["same_task"] is None
    assert "active_edit_minutes" in report["metrics"]["A"]["unmeasured_fields"]
    assert report["metrics"]["A"]["minutes_per_1k"] is None
    markdown = (run_dir / "report.md").read_text(encoding="utf-8")
    assert markdown.splitlines()[2] == "> **假模型/工具自检，不代表创作效果**"
    assert "同任务：未测" in markdown and "同费用上限：未测" in markdown


@pytest.mark.unit
def test_metrics_are_recorded_after_reveal_and_validated(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    run, run_dir, packet = _blind(tool, scenes, tmp_path)
    trial = next(t for t in run["trials"] if t["arm"] == "B")
    with pytest.raises(tool.EffectError, match="揭晓后"):
        tool.record_metrics(run_dir, [{"trial_id": trial["trial_id"]}])
    for item in packet["items"]:
        tool.judge(run_dir, item["item_id"], "same", [])
    tool.reveal(run_dir)
    for bad in (
        {"trial_id": "x"},
        {"trial_id": trial["trial_id"], "speed": 1},
        {"trial_id": trial["trial_id"], "character_distinctiveness": 9},
        {"trial_id": trial["trial_id"], "unresolved_hard_errors": 1.5},
        {"trial_id": trial["trial_id"], "original_suggestion_usable": 1},
    ):
        with pytest.raises(tool.EffectError):
            tool.record_metrics(run_dir, [bad])
    tool.record_metrics(
        run_dir,
        [{"trial_id": trial["trial_id"], "active_edit_minutes": 6, "final_characters": 2000}],
    )
    report = tool.build_report(run_dir, scenes)
    assert report["metrics"]["B"]["minutes_per_1k"] == 3.0
    assert report["metrics"]["A"]["minutes_per_1k"] is None


def _measured_run(tool: ModuleType, scenes: Any, tmp_path: Path, choices: list[str]) -> Any:
    """A measured-looking run directory built with the fake sender (for report rules only)."""
    plan = make_plan(tool)
    plan["fixed"]["samples"] = ["P4-H01", "P4-H05", "P4-H09", "P4-H12"]
    sender = tool.FakeSender()
    run_dir = tmp_path / "run"
    tool.execute(tool.plan_run(plan, sender, scenes), sender, run_dir, authorization=None)
    path = run_dir / "sealed" / "run.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    run["evidence"] = "measured"
    path.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
    packet = tool.blind_export(run_dir, scenes, seed=9)
    key = json.loads((run_dir / "sealed" / "key.json").read_text(encoding="utf-8"))
    pairs = {pair["item_id"]: pair for pair in key["pairs"] if pair["shown"]}
    sides = {item_id: pair["left"] for item_id, pair in pairs.items()}
    samples = plan["fixed"]["samples"]
    for item in packet["items"]:
        pair = pairs[item["item_id"]]
        # Same-task pairs get the scripted choice; extra same-cost-cap pairs are "same".
        wanted = choices[samples.index(pair["sample_id"])] if pair["A_repeat"] == 0 else "same"
        if wanted in ("B", "A"):
            side = "left" if sides[item["item_id"]] == wanted else "right"
            tool.judge(run_dir, item["item_id"], side, [f"{side}:{item[side][:6]}"])
        else:
            tool.judge(run_dir, item["item_id"], wanted, [])
    tool.reveal(run_dir)
    return run, run_dir


@pytest.mark.unit
def test_measured_report_keeps_small_sample_wording_strata_and_no_difference(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    _, run_dir = _measured_run(tool, scenes, tmp_path, ["B", "A", "same", "abstain"])
    report = tool.write_report(run_dir, scenes)
    assert report["status"] == "measured_small_sample" and report["banner"] is None
    counts = report["results"]["same_task"]
    assert (counts["win"], counts["loss"], counts["tie"], counts["abstain"], counts["n"]) == (
        1,
        1,
        1,
        1,
        4,
    )
    assert "小样本" in report["conclusion"] and "不得据单次胜出默认全书启用" in report["conclusion"]
    assert "保留为可选实验或退回修订" in report["conclusion"]  # wins do not exceed losses
    assert "返工指标未测" in report["conclusion"]
    assert "提升" not in report["conclusion"].replace("不得宣告提升", "")
    assert set(report["results"]["strata"]) == {"genre", "pov", "scene_type", "category"}
    assert sum(c["n"] for c in report["results"]["strata"]["genre"].values()) == 4


@pytest.mark.unit
def test_cost_or_error_increase_beyond_the_agreement_keeps_it_optional(
    tool: ModuleType, scenes: Any, tmp_path: Path
) -> None:
    run, run_dir = _measured_run(tool, scenes, tmp_path, ["B", "B", "B", "B"])
    a = next(t for t in run["trials"] if t["arm"] == "A" and t["repeat"] == 0)
    b = next(t for t in run["trials"] if t["arm"] == "B")
    tool.record_metrics(
        run_dir,
        [
            {"trial_id": a["trial_id"], "new_errors_introduced": 0, "character_distinctiveness": 4},
            {"trial_id": b["trial_id"], "new_errors_introduced": 2, "character_distinctiveness": 2},
        ],
    )
    report = tool.build_report(run_dir, scenes)
    assert "改出新错增加超过约定" in report["concerns"]
    assert any("人物趋同" in c for c in report["concerns"])
    assert "保留为可选实验或退回修订" in report["conclusion"]


@pytest.mark.unit
def test_repeated_pattern_count_is_a_rough_tool_measure(tool: ModuleType) -> None:
    text = "他说好。他说不。他说算了。门开了。"
    assert tool.repeated_patterns(text)["repeated_openings"] == 0
    assert tool.repeated_patterns("他没有说。他没有走。他没有停。")["repeated_openings"] == 1


@pytest.mark.unit
@pytest.mark.parametrize(
    "comparison", ["character_simulation", "team_review", "single_method", "author_preferences"]
)
def test_self_test_cli_runs_the_whole_pipeline_marked_fake(
    tool: ModuleType, tmp_path: Path, comparison: str
) -> None:
    out = tmp_path / comparison
    assert tool.main(["self-test", "--out", str(out), "--comparison", comparison]) == 0
    report = json.loads((out / "run" / "report.json").read_text(encoding="utf-8"))
    assert report["banner"] == "假模型/工具自检，不代表创作效果"
    assert report["results"]["same_task"]["n"] >= 1
    judgments = json.loads((out / "run" / "blind" / "judgments.json").read_text(encoding="utf-8"))
    assert {e["judge"] for e in judgments["entries"]} == {"自检脚本（非作者）"}


@pytest.mark.unit
def test_cli_refuses_unregistered_plan_and_bad_arguments(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert tool.main(["preflight", "--plan-id", "E-NOPE-1", "--data-root", str(tmp_path)]) == 1
    assert "未登记" in capsys.readouterr().err
    assert tool.main(["judge"]) == 2


@pytest.mark.unit
def test_test_copy_services_refuse_a_root_without_the_copy_marker(
    tool: ModuleType, tmp_path: Path
) -> None:
    with pytest.raises(tool.EffectError, match="P4_TEST_COPY"), tool.test_copy_services(tmp_path):
        pass


# -- the real composed gateway with a fake transport ------------------------------------


def _transport(monkeypatch: pytest.MonkeyPatch, text: str = TEXT) -> list[Any]:
    calls: list[Any] = []

    def fake(profile: Any, messages: Any, *, api_key: Any, max_output_tokens: Any) -> Any:
        attribution = current_usage_attribution()
        assert attribution is not None
        calls.append((profile.model, attribution.operation, attribution.task_id))
        return GeneratedText(text, profile.model, ProviderUsage(100, 50, 150))

    monkeypatch.setattr("aiwebnovel.model_gateway.service.generate_text", fake)
    return calls


def _price(w: Any, inp: str = "2", out: str = "8") -> None:
    response = w.client.put(
        "/api/v1/ai/models/default-local/price",
        headers=w.headers,
        json={
            "expected_version": 0,
            "currency": "CNY",
            "input_per_million": inp,
            "output_per_million": out,
        },
    )
    assert response.status_code == 200, response.text


def _gateway_plan(tool: ModuleType, w: Any, **model: Any) -> Any:
    profile = w.app.state.model_gateway_service.get_profile("default-local")
    plan = make_plan(tool)
    plan["fixed"]["project_id"] = w.project
    plan["fixed"]["model"] = {
        "profile_id": profile.id,
        "kind": profile.kind,
        "base_url": profile.base_url,
        "model": profile.model,
        "max_output_tokens": profile.max_output_tokens,
        **model,
    }
    return plan


def _gateway_sender(tool: ModuleType, w: Any, plan: Any, *, consent: bool = False) -> Any:
    # The real composed provider (request guards, ledger, strict budget, gateway).
    w.service._provider = w.app.state.story_memory_service._provider
    return tool.GatewaySender(
        w.service,
        w.app.state.usage_budget_service,
        w.project,
        plan["fixed"]["model"],
        cloud_consent=consent,
        evidence="fake_model_self_test",
    )


def _ledger(w: Any) -> list[Any]:
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(
            "SELECT operation, task_id, status FROM model_usage_attempts ORDER BY rowid"
        ).fetchall()


@pytest.mark.integration
def test_gateway_sender_goes_through_the_existing_estimate_ledger_and_gateway(
    tool: ModuleType, scenes: Any, workflow: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    w = workflow
    calls = _transport(monkeypatch)
    _price(w)
    plan = _gateway_plan(tool, w)
    sender = _gateway_sender(tool, w, plan)
    planned = tool.plan_run(plan, sender, scenes)
    assert planned.refusals == [] and planned.total_upper > 0
    run = tool.execute(planned, sender, tmp_path / "run", authorization=None, seed=4)
    assert run["stopped"] is None
    # Per sample: control draft (k versions for the same-cost caliber) + simulate + draft.
    expected = sum(k + 2 for k in planned.repeats.values())
    assert len(calls) == len(run["send_order"]) == expected >= 6
    rows = _ledger(w)
    assert len(rows) == len(calls)
    trial_ids = {t["trial_id"] for t in run["trials"]}
    assert {row[1] for row in rows} <= trial_ids
    assert {row[0] for row in rows} == {"chapter_draft", "story_simulation"}
    sent = [r for r in run["requests"] if r["status"] == "sent"]
    assert all(r["actual_cost"] is not None and r["estimate_upper"] for r in sent)


@pytest.mark.integration
def test_strict_budget_refuses_before_any_request_leaves(
    tool: ModuleType, scenes: Any, workflow: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    w = workflow
    calls = _transport(monkeypatch)
    _price(w)
    response = w.client.put(
        f"/api/v1/projects/{w.project}/budget",
        headers=w.headers,
        json={
            "expected_version": 0,
            "mode": "strict",
            "currency": "CNY",
            "task_limit": "0.000001",
        },
    )
    assert response.status_code == 200, response.text
    plan = _gateway_plan(tool, w)
    sender = _gateway_sender(tool, w, plan)
    planned = tool.plan_run(plan, sender, scenes)
    assert any("预算" in r for r in planned.refusals)
    with pytest.raises(tool.EffectError):
        tool.execute(planned, sender, tmp_path / "run", authorization=None)
    assert calls == [] and _ledger(w) == []


@pytest.mark.integration
def test_missing_price_refuses_and_cloud_needs_consent_and_changed_profile_fails(
    tool: ModuleType, scenes: Any, workflow: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    w = workflow
    calls = _transport(monkeypatch)
    plan = _gateway_plan(tool, w)
    sender = _gateway_sender(tool, w, plan)
    assert any("价格未知" in r for r in tool.plan_run(plan, sender, scenes).refusals)
    cloud = _gateway_sender(tool, w, _gateway_plan(tool, w, kind="cloud"))
    message = (tool.Message("user", "测试"),)
    with pytest.raises(tool.SendRefused, match="云端"):
        cloud.send("chapter_draft", "0" * 32, message)
    _price(w)
    changed = _gateway_plan(tool, w, model="another-model")
    changed_sender = _gateway_sender(tool, w, changed)
    run = tool.execute(
        tool.plan_run(changed, changed_sender, scenes),
        changed_sender,
        tmp_path / "run",
        authorization=None,
    )
    assert calls == []
    assert {t["status"] for t in run["trials"]} == {"failed"}
    assert {t["error"] for t in run["trials"]} == {"AIContextChanged"}
