"""P2-06 revision cycle (返修轮次) over one full team task: what the author sees and does.

The cycle reads the team task (rounds, roles, attempts, author decisions) and the round
records; it never calls a model. Starting a round validates the chosen issues against the
latest ruling and appends the round's three roles through the coordinator, so every round
request still needs its own preparation, estimate and permission. Author decisions (reject a
version, keep an objection, edit by hand, choose a version to adopt) are recorded on the
task; none of them writes manuscript text or facts.
"""

from collections.abc import Callable
from typing import Any

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.team_review.reviewer_persistence import ReviewRow
from aiwebnovel.team_review.revision_models import (
    AUTHOR_ACTION_LABELS,
    CATEGORY_LABELS,
    ISSUE_DECISION_LABELS,
    RECHECK_LABELS,
    REVISION_NOTE,
    SOFT_NOTE,
    STOP_NOTE,
    AuthorDecision,
    DecisionView,
    IssueView,
    NewIssueView,
    PatchView,
    RecheckItemView,
    ReruleView,
    RevisionCycleView,
    RoundRoleView,
    RoundView,
    StartRound,
    VersionView,
)
from aiwebnovel.team_review.revision_service import RevisionService
from aiwebnovel.team_review.roles import MAX_REVISION_ROUNDS
from aiwebnovel.team_review.target_models import ReviewTargetView, TargetLocation
from aiwebnovel.team_review.team_models import (
    TeamRolesMissing,
    TeamTaskConflict,
    TeamTaskInvalid,
    TeamTaskView,
)
from aiwebnovel.team_review.team_persistence import AttemptRow, TaskRow
from aiwebnovel.team_review.team_service import SENT, TeamTaskService

COST_NOTE = (
    "每轮返修 1 次、独立复核 1 次、总编再裁决 1 次，各自单独许可; 最多三轮。"
    "加上主笔含自检 1、三岗 3、总编 1，完整团队最多合计 14 次(指定审稿对象时无主笔，13 次)。"
    "重试另计，实际费用以用量账本为准。"
)


class RevisionCycleService:
    def __init__(
        self,
        team: TeamTaskService,
        revisions: RevisionService,
        target_reader: Callable[[str, str], ReviewTargetView],
    ) -> None:
        self._team = team
        self._revisions = revisions
        self._target = target_reader

    # ------------------------------------------------------------------ helpers

    def _record(self, chapter_id: str, ref: str | None) -> ReviewRow | None:
        return None if ref is None else self._revisions.record_view(chapter_id, ref)

    @staticmethod
    def _authored(task: TaskRow) -> dict[str, str]:
        """Issue id -> the author's latest issue action (keep objection / hand edit)."""
        found: dict[str, str] = {}
        for item in task.payload.get("revision_decisions", []):
            if item.get("issue_id") and item["action"] in ("keep_objection", "manual_edit"):
                found[item["issue_id"]] = item["action"]
        return found

    @staticmethod
    def _rejected(task: TaskRow) -> set[int]:
        return {
            int(item["version_number"])
            for item in task.payload.get("revision_decisions", [])
            if item["action"] == "reject_version"
        }

    @staticmethod
    def _chosen(task: TaskRow) -> int | None:
        chosen = [
            int(item["version_number"])
            for item in task.payload.get("revision_decisions", [])
            if item["action"] == "choose_version"
        ]
        return chosen[-1] if chosen else None

    def _catalog(
        self, task: TaskRow, attempts: list[AttemptRow]
    ) -> tuple[str | None, list[dict[str, Any]]]:
        key = self._team.ruling_role(task)
        ref = self._team.done_ref(attempts, key)
        if ref is None:
            return None, []
        try:
            return ref, self._revisions.issues(task.chapter_id, ref)
        except DomainError:
            return ref, []

    def _versions(
        self, task: TaskRow, attempts: list[AttemptRow]
    ) -> list[tuple[int, str, int | None, ReviewRow | None]]:
        """(number, target id, round, revision record) from the original onward."""
        chief = self._record(task.chapter_id, self._team.done_ref(attempts, "chief_editor"))
        if chief is None:
            return []
        found: list[tuple[int, str, int | None, ReviewRow | None]] = [
            (0, str(chief.payload["target"]["id"]), None, None)
        ]
        for entry in task.payload.get("revision_rounds", []):
            number = int(entry["round"])
            row = self._record(task.chapter_id, self._team.done_ref(attempts, f"revision_{number}"))
            if row is not None and row.payload.get("output_target_id"):
                found.append((number, str(row.payload["output_target_id"]), number, row))
        return found

    # ------------------------------------------------------------------ view

    def view(self, chapter_id: str, task_id: str) -> RevisionCycleView:
        task, attempts = self._team.snapshot(chapter_id, task_id)
        return self._view(task, attempts, self._team.get(chapter_id, task_id))

    def _view(
        self, task: TaskRow, attempts: list[AttemptRow], team: TeamTaskView
    ) -> RevisionCycleView:
        chapter_id = task.chapter_id
        authored = self._authored(task)
        rejected = self._rejected(task)
        chosen = self._chosen(task)
        _, catalog = self._catalog(task, attempts)
        issues = [_issue(item, authored.get(item["id"])) for item in catalog]
        versions: list[VersionView] = []
        for number, target_id, round_, row in self._versions(task, attempts):
            try:
                target = self._target(chapter_id, target_id)
                v_status, reasons, text = target.status, list(target.reasons), target.text
                characters = target.characters
            except DomainError:
                v_status, reasons, text, characters = "changed", ["版本不可读取"], "", 0
            patches = (
                [] if row is None else [_patch(item) for item in row.payload["result"]["patches"]]
            )
            versions.append(
                VersionView(
                    number=number,
                    label="原稿(总编裁决所审版本)" if number == 0 else f"第 {number} 轮返修版本",
                    target_id=target_id,
                    status=v_status,
                    reasons=reasons,
                    text=text,
                    characters=characters,
                    round=round_,
                    patches=patches,
                    rejected=number in rejected,
                    chosen=chosen == number,
                )
            )
        roles = {role.key: role for role in team.roles}
        rounds: list[RoundView] = []
        last_outcome = "pending"
        for entry in task.payload.get("revision_rounds", []):
            number = int(entry["round"])
            keys = (f"revision_{number}", f"recheck_{number}", f"rerule_{number}")
            records = {
                key: self._record(chapter_id, self._latest_ref(attempts, key)) for key in keys
            }
            role_views = []
            for key in keys:
                role = roles.get(key)
                record = records[key]
                payload = None if record is None else record.payload
                role_views.append(
                    RoundRoleView(
                        key=key,
                        kind="" if role is None else role.kind,
                        label=key if role is None else role.label,
                        state="unknown" if role is None else role.state,
                        reason=None if role is None else role.reason,
                        sendable=False if role is None else role.sendable,
                        ref=None if record is None else record.id,
                        model=None if payload is None else dict(payload["model"]),
                        status=None if payload is None else payload["status"],
                        error=None if payload is None else payload.get("error"),
                        failure_reason=None if payload is None else payload.get("failure_reason"),
                        raw_reply=None if payload is None else payload.get("raw_reply"),
                    )
                )
            revision = _completed(records[keys[0]])
            recheck = _completed(records[keys[1]])
            rerule = _completed(records[keys[2]])
            outcome = "pending" if rerule is None else rerule["outcome"]
            last_outcome = outcome
            rounds.append(
                RoundView(
                    round=number,
                    issue_ids=list(entry["issue_ids"]),
                    auto_hard=bool(entry.get("auto_hard")),
                    skipped_soft=list(entry.get("skipped_soft", [])),
                    started_at=entry["started_at"],
                    roles=role_views,
                    revision_summary=None if revision is None else revision["summary"],
                    patches=[]
                    if revision is None
                    else [_patch(item) for item in revision["patches"]],
                    unaddressed=[] if revision is None else list(revision["unaddressed"]),
                    recheck_summary=None if recheck is None else recheck["summary"],
                    recheck_items=[]
                    if recheck is None
                    else [
                        RecheckItemView(
                            issue_id=item["issue_id"],
                            status=item["status"],
                            status_label=RECHECK_LABELS[item["status"]],
                            quote=item["quote"],
                            note=item["note"],
                            locations=[
                                TargetLocation.model_validate(loc) for loc in item["locations"]
                            ],
                        )
                        for item in recheck["items"]
                    ],
                    new_issues=[]
                    if recheck is None
                    else [
                        NewIssueView(
                            id=f"r{number}-{item['id']}",
                            quote=item["quote"],
                            aspect=item["aspect"],
                            problem=item["problem"],
                            evidence_quote=item["evidence_quote"],
                            category=item["category"],
                            category_label=CATEGORY_LABELS[item["category"]],
                            introduced_by_revision=bool(item["introduced_by_revision"]),
                            note=item["note"],
                            locations=[
                                TargetLocation.model_validate(loc) for loc in item["locations"]
                            ],
                        )
                        for item in recheck["new_issues"]
                    ],
                    rerule_summary=None if rerule is None else rerule["summary"],
                    rulings=[]
                    if rerule is None
                    else [
                        ReruleView(
                            issue_id=item["issue_id"],
                            decision=item["decision"],
                            decision_label=ISSUE_DECISION_LABELS[item["decision"]],
                            category=item["category"],
                            category_label=CATEGORY_LABELS[item["category"]],
                            model_decision=item["model_decision"],
                            reason=item["reason"],
                            evidence_request=item["evidence_request"],
                            notes=list(item["notes"]),
                        )
                        for item in rerule["rulings"]
                    ],
                    outcome=outcome,  # type: ignore[arg-type]
                    outcome_note={
                        "pending": "本轮尚未完成: 返修、复核与再裁决各需单独准备并许可发送",
                        "resolved": "本轮选中的问题经复核与再裁决均已解决; 这不是通过结论，仍由作者决定是否采用",
                        "unresolved": "仍有未解决的问题",
                    }[outcome],
                )
            )
        used = len(rounds)
        blockers = self._team.revision_blockers(task, attempts)
        missing = self._team.revision_missing(task)
        if missing:
            blockers.append("缺少岗位: " + "、".join(missing))
        latest = versions[-1].number if versions else None
        if latest is not None and latest in rejected:
            blockers.append("最新版本已被作者退回; 不能在其上继续返修")
        if not blockers and not [item for item in issues if item.selectable]:
            blockers.append("没有可选的未解决问题")
        if not versions:
            status, note = "awaiting_ruling", "总编裁决完成后才能选问题返修"
        elif latest in rejected:
            status, note = "rejected", "作者已退回最新返修版本; 原稿与各版本保留"
        elif rounds and last_outcome == "pending":
            status, note = "in_round", f"第 {used} 轮进行中"
        elif rounds and last_outcome == "resolved":
            status = "resolved"
            note = "最近一轮选中的问题均已解决(复核与再裁决); 不是通过结论，请作者选版本或继续手改"
        elif used >= MAX_REVISION_ROUNDS:
            status, note = "stopped", STOP_NOTE
        else:
            status = "open"
            note = (
                "可以勾选问题开始下一轮返修"
                if not rounds
                else "仍有未解决问题，可开始下一轮或由作者手改"
            )
        revision_roles = [
            role
            for role in team.roles
            if role.key.split("_")[0] in ("revision", "recheck", "rerule")
        ]
        sent = sum(
            1
            for row in attempts
            if row.status in SENT
            and row.role_key.split("_")[0] in ("revision", "recheck", "rerule")
        )
        model_names = {
            f"{role.model.name} · {role.model.model}"
            for role in revision_roles
            if role.model is not None
        }
        model_note = (
            "返修、复核与再裁决使用同一模型(" + next(iter(model_names)) + ")的独立请求; "
            "同一模型的多次回答不是独立专家共识。"
            if len(model_names) == 1
            else "返修轮次使用 "
            + "、".join(sorted(model_names))
            + "; 各自独立请求，仍不等同于独立专家共识。"
            if model_names
            else "尚未开始返修。"
        )
        return RevisionCycleView(
            task_id=task.id,
            chapter_id=chapter_id,
            task_version=task.version,
            status=status,  # type: ignore[arg-type]
            status_note=note,
            max_rounds=MAX_REVISION_ROUNDS,
            rounds_used=used,
            can_start=status == "open" and not blockers,
            blockers=blockers,
            issues=issues,
            versions=versions,
            rounds=rounds,
            decisions=[
                DecisionView(
                    at=item["at"],
                    action=item["action"],
                    action_label=AUTHOR_ACTION_LABELS[item["action"]],
                    version_number=item.get("version_number"),
                    issue_id=item.get("issue_id"),
                    note=item.get("note", ""),
                )
                for item in task.payload.get("revision_decisions", [])
            ],
            chosen_version=chosen,
            requests_sent=sent,
            planned_requests=3 * used,
            cost_note=COST_NOTE,
            model_note=model_note,
            note=REVISION_NOTE,
            soft_note=SOFT_NOTE,
        )

    @staticmethod
    def _latest_ref(attempts: list[AttemptRow], key: str) -> str | None:
        mine = sorted(
            (row for row in attempts if row.role_key == key and row.status != "discarded"),
            key=lambda row: row.sequence,
        )
        return None if not mine else str(mine[-1].payload.get("ref"))

    # ------------------------------------------------------------------ actions

    def start_round(
        self, chapter_id: str, task_id: str, version: int, request: StartRound
    ) -> RevisionCycleView:
        task, attempts = self._team.snapshot(chapter_id, task_id)
        if task.mode != "full_team":
            raise TeamTaskConflict(("只有完整团队在总编裁决后可以定向返修",))
        if request.auto_hard == bool(request.issue_ids):
            # Either the author's own choice or "hard issues by permission", never both/none.
            raise TeamTaskInvalid
        missing = self._team.revision_missing(task)
        if missing:
            raise TeamRolesMissing(missing)
        blockers = self._team.revision_blockers(task, attempts)
        if blockers:
            raise TeamTaskConflict(tuple(blockers))
        versions = self._versions(task, attempts)
        if versions and versions[-1][0] in self._rejected(task):
            raise TeamTaskConflict(("最新版本已被作者退回; 不能在其上继续返修",))
        ruling_ref, catalog = self._catalog(task, attempts)
        authored = self._authored(task)
        selectable = {
            item["id"]: item
            for item in catalog
            if item["selectable"] and item["id"] not in authored
        }
        skipped_soft: list[str] = []
        if request.auto_hard:
            chosen = [key for key, item in selectable.items() if item["hard"]]
            skipped_soft = [key for key, item in selectable.items() if not item["hard"]]
            if not chosen:
                raise TeamTaskConflict(("没有可按许可自动返修的确定冲突; " + SOFT_NOTE,))
        else:
            chosen = list(dict.fromkeys(request.issue_ids))
            unknown = [key for key in chosen if key not in selectable]
            if unknown:
                raise TeamTaskConflict(
                    (
                        "这些问题不能返修(不存在、已解决、作者保留异议或作者手改): "
                        + "、".join(unknown),
                    )
                )
        entry = {
            "issue_ids": chosen,
            "auto_hard": request.auto_hard,
            "skipped_soft": skipped_soft,
        }

        def check(task_now: TaskRow, attempts_now: list[AttemptRow]) -> None:
            key = self._team.ruling_role(task_now)
            if self._team.done_ref(attempts_now, key) != ruling_ref:
                raise TeamTaskConflict(("裁决已变化，请刷新后重新勾选",))
            now_authored = self._authored(task_now)
            if any(key in now_authored for key in chosen):
                raise TeamTaskConflict(("所选问题已被作者保留异议或手改",))

        view = self._team.add_revision_round(
            chapter_id, task_id, version, entry, request.profile_id, check
        )
        task, attempts = self._team.snapshot(chapter_id, task_id)
        return self._view(task, attempts, view)

    def decide(
        self, chapter_id: str, task_id: str, version: int, request: AuthorDecision
    ) -> RevisionCycleView:
        task, attempts = self._team.snapshot(chapter_id, task_id)
        numbers = {number for number, _, _, _ in self._versions(task, attempts)}
        if request.action in ("reject_version", "choose_version"):
            if request.version_number is None or request.issue_id is not None:
                raise TeamTaskInvalid
            if request.version_number not in numbers:
                raise TeamTaskConflict(("没有这个版本",))
            if request.action == "reject_version" and request.version_number == 0:
                raise TeamTaskConflict(("原稿不能退回; 不采用即可",))
            if request.action == "choose_version" and request.version_number in self._rejected(
                task
            ):
                raise TeamTaskConflict(("该版本已被作者退回",))
        else:
            if request.issue_id is None or request.version_number is not None:
                raise TeamTaskInvalid
            known = {item["id"] for item in self._catalog(task, attempts)[1]}
            for entry in task.payload.get("revision_rounds", []):
                known.update(entry["issue_ids"])
            if request.issue_id not in known:
                raise TeamTaskConflict(("没有这个问题",))
        decision: dict[str, Any] = {
            "action": request.action,
            "version_number": request.version_number,
            "issue_id": request.issue_id,
            "note": request.note,
        }

        def check(task_now: TaskRow, _: list[AttemptRow]) -> None:
            if request.action == "choose_version" and request.version_number in self._rejected(
                task_now
            ):
                raise TeamTaskConflict(("该版本已被作者退回",))

        view = self._team.add_revision_decision(chapter_id, task_id, version, decision, check)
        task, attempts = self._team.snapshot(chapter_id, task_id)
        return self._view(task, attempts, view)


def _completed(row: ReviewRow | None) -> dict[str, Any] | None:
    if row is None or row.payload["status"] != "completed":
        return None
    result: dict[str, Any] | None = row.payload.get("result")
    return result


def _patch(item: dict[str, Any]) -> PatchView:
    return PatchView(
        issue_id=item["issue_id"],
        find=item["find"],
        replace=item["replace"],
        note=item["note"],
        old_start=item["old_start"],
        old_end=item["old_end"],
        new_start=item["new_start"],
        new_end=item["new_end"],
        piece_label=item["piece_label"],
        paragraph=item["paragraph"],
    )


def _issue(item: dict[str, Any], action: str | None) -> IssueView:
    selectable = bool(item["selectable"]) and action is None
    note = item["note"]
    if action is not None:
        note = AUTHOR_ACTION_LABELS[action] + ("; " + note if note else "")
    return IssueView(
        id=item["id"],
        source=item["source"],
        opinion_ids=list(item["opinion_ids"]),
        quote=item["quote"],
        aspect=item["aspect"],
        problem=item["problem"],
        suggestion=item["suggestion"],
        decision=item["decision"],
        decision_label=ISSUE_DECISION_LABELS[item["decision"]],
        category=item["category"],
        category_label=CATEGORY_LABELS[item["category"]],
        hard=bool(item["hard"]),
        selectable=selectable,
        note=note,
        introduced_by_revision=bool(item["introduced_by_revision"]),
        author_action=action,
        author_action_label=None if action is None else AUTHOR_ACTION_LABELS[action],
    )
