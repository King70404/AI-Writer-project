"""P2-06 revision round roles: 定向返修、返修复核、总编再裁决.

All three share the P2-04 reviewer record store and request path (``TeamReviewerService
.send``): ``prepare`` freezes everything without calling a model, ``send`` makes exactly
one metered request under the role's own usage operation with the frozen model snapshot,
never retries and keeps the raw reply of a reply that fails strict validation.

* Reviser (``revision``): reads the previous ruling (the chief editor's, or the previous
  round's re-ruling), the issues the author chose for this round and the current version.
  Each chosen issue may only be patched inside its own paragraph; protected excerpts and
  the quotes of issues the author did not choose are frozen as untouchable spans. After a
  valid reply the server applies the patches, checks every character outside them is
  identical and freezes the result as a new review target (a ``revision`` version).
* Recheck (``revision_recheck``): reads only the issues, the version before, the version
  after and the patch spans (not the reviser's notes or summary), and reports for every
  issue whether it is solved plus new contradictions. A new issue inside a patched span is
  flagged as introduced by the revision.
* Re-ruling (``revision_rerule``): the chief editor rules again on every issue and every
  new issue; it cannot call an issue solved that the recheck did not confirm.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_memory.models import snapshot_model
from aiwebnovel.team_review.chief_models import CHIEF_KIND, DECISION_LABELS
from aiwebnovel.team_review.reviewer_models import (
    ASSUMPTION_NOTE,
    ASSUMPTION_WORDS,
    LABELS,
    MAX_REPLY_CHARACTERS,
    TeamReviewConflict,
    TeamReviewNotFound,
    TeamReviewOutputInvalid,
)
from aiwebnovel.team_review.reviewer_persistence import ReviewRow, SqlAlchemyTeamReviewStore
from aiwebnovel.team_review.reviewer_service import Provider, TeamReviewerService, _now
from aiwebnovel.team_review.revision_models import (
    CATEGORY_LABELS,
    INTRODUCED_NOTE,
    ISSUE_DECISION_LABELS,
    MAX_SELECTED,
    NOT_OPEN_NOTE,
    RECHECK_ASPECTS,
    RECHECK_KIND,
    RECHECK_OVERRIDE_NOTE,
    RERULE_KIND,
    REVISION_KIND,
    REVISION_KINDS,
    RecheckReply,
    ReruleReply,
    RevisionOutputInvalid,
    RevisionReply,
)
from aiwebnovel.team_review.roles import PreparedCall, RoleContext, RoleResult, RoleSpec
from aiwebnovel.team_review.target_models import (
    KIND_LABELS,
    ReviewTargetChanged,
    ReviewTargetRef,
    ReviewTargetView,
    TargetPiece,
    locate,
)

REVISION_PROMPT = """你是长篇小说写作团队的「返修」岗位。你只为 issues 里作者选中的问题写最小补丁，\
不重写全文，不处理没选中的问题，也不判断问题是否已经解决(那由独立复核和总编决定)。
只输出一个 JSON 对象，不要任何其他文字:
{"summary":"一两句说明改了什么","patches":[{"issue_id":"问题 id","find":"要替换的原文，\
逐字摘自该问题的 editable_region 且在其中只出现一次","replace":"替换后的文字","note":"为什么这样改"}],\
"unaddressed":[{"issue_id":"问题 id","reason":"无法用最小补丁处理的原因"}]}
规则:
- find 必须逐字来自该问题的 editable_region，且在其中只出现一次; 不能跨段，不能增删换行。
- 不得改动 protected_spans 里的任何文字(作者要求原样保留的片段、作者没选中的问题原句)。
- 每个选中的问题必须出现在 patches 或 unaddressed 中，且不能同时出现; 至少给出一个补丁。
- 只改必要的字句，选区外的文字由服务端逐字核对，改动了就整条作废。
- 不要输出"通过""已解决"之类的结论字段; 多出的字段会使整条回复作废。
"""

RECHECK_PROMPT = """你是长篇小说写作团队的「返修复核」岗位，独立于返修者。你对照 original_text(返修前)、\
revised_text(返修后) 和 changes(补丁位置)，逐条核对 issues 是否真正解决，并检查补丁是否引入新的矛盾\
(时间、位置、资源、关系、认知、信息传播、人物动机、口吻等)。
只输出一个 JSON 对象，不要任何其他文字:
{"summary":"一两句话","items":[{"issue_id":"问题 id","status":"resolved|unresolved|uncertain",\
"quote":"问题仍未解决时，逐字摘自 revised_text 的所在句; 否则空串","note":"依据"}],\
"new_issues":[{"quote":"逐字摘自 revised_text","aspect":"方面","problem":"新问题",\
"evidence_quote":"逐字摘自 revised_text 或 original_text 的证据","category":\
"certain_conflict|possible_risk|aesthetic"}]}
规则:
- 每个问题 id 必须且只能出现一次。unresolved 必须给出 quote。
- 补丁修好了旧问题却制造了新的冲突(例如时间先后矛盾)时，原问题可以是 resolved，新冲突必须写进 new_issues。
- 不给分数，不给"通过"结论。
"""

RERULE_PROMPT = """你是长篇小说写作团队的「总编再裁决」。你根据 recheck(独立复核的结论)对本轮每个问题和每个\
新问题重新裁决，不重新审阅全文。
只输出一个 JSON 对象，不要任何其他文字:
{"summary":"一两句话","rulings":[{"issue_id":"问题或新问题 id","decision":\
"resolved|unresolved|author|needs_evidence|dismissed","category":"certain_conflict|possible_risk|\
aesthetic","reason":"理由","evidence_request":"要求补证时写明需要什么证据，否则空串"}]}
规则:
- 每个 id 必须且只能出现一次。resolved 只用于原问题; dismissed(新问题不成立)只用于新问题。
- 复核没有确认解决的问题不能判为 resolved。只有 unresolved 才能是 certain_conflict。
- 读者期待、追读、商业效果只能是假设，不能定为确定冲突。不给"通过"结论，裁决只是建议，由作者决定。
"""


def line_span(text: str, start: int, end: int) -> tuple[int, int]:
    """The paragraph (line) span holding ``text[start:end]``."""
    begin = text.rfind("\n", 0, start) + 1
    finish = text.find("\n", end)
    return begin, len(text) if finish < 0 else finish


def occurrences(text: str, quote: str) -> list[int]:
    found: list[int] = []
    if not quote:
        return found
    index = text.find(quote)
    while index >= 0:
        found.append(index)
        index = text.find(quote, index + 1)
    return found


def apply_patches(text: str, patches: Sequence[tuple[int, int, str]]) -> str:
    """Apply sorted, disjoint (start, end, replacement) patches to ``text``."""
    parts: list[str] = []
    cursor = 0
    for start, end, replacement in patches:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def outside_identical(old: str, new: str, patches: Sequence[tuple[int, int, str]]) -> bool:
    """Every character of ``old`` outside the patches is in ``new`` unchanged, in place."""
    old_cursor = new_cursor = 0
    for start, end, replacement in patches:
        gap = old[old_cursor:start]
        if new[new_cursor : new_cursor + len(gap)] != gap:
            return False
        new_cursor += len(gap)
        if new[new_cursor : new_cursor + len(replacement)] != replacement:
            return False
        new_cursor += len(replacement)
        old_cursor = end
    return old[old_cursor:] == new[new_cursor:]


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


class RevisionService(TeamReviewerService):
    """Records of the three revision round roles share the reviewer store."""

    def __init__(
        self,
        store: SqlAlchemyTeamReviewStore,
        target_reader: Callable[[str, str], ReviewTargetView],
        model_reader: Callable[[str | None], ModelSnapshot],
        provider: Provider,
        freeze_revision: Callable[
            [str, str, str, str, str, Sequence[tuple[int, int, int]]], ReviewTargetView
        ],
    ) -> None:
        super().__init__(store, target_reader, None, None, model_reader, provider)
        self._freeze = freeze_revision
        self._failures: dict[str, str] = {}

    @staticmethod
    def _handles(kind: str) -> bool:
        return kind in REVISION_KINDS

    # ------------------------------------------------------------------ issues

    def issues(self, chapter_id: str, ruling_ref: str) -> list[dict[str, Any]]:
        """Every issue a completed ruling (chief editor or re-ruling) offers. No model call."""
        try:
            row = self._store.get(chapter_id, ruling_ref)
        except TeamReviewNotFound:
            raise TeamReviewConflict(("裁决记录不可读取",)) from None
        result = row.payload.get("result")
        if row.payload["status"] != "completed" or result is None:
            raise TeamReviewConflict(("裁决尚未完成",))
        if row.kind == CHIEF_KIND:
            return self._chief_issues(row.payload, result)
        if row.kind == RERULE_KIND:
            return self._carried_issues(row.payload, result)
        raise TeamReviewConflict(("不是裁决记录",))

    @staticmethod
    def _chief_issues(
        payload: Mapping[str, Any], result: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        by_id = {item["id"]: item for item in payload["opinions"]}
        found: list[dict[str, Any]] = []
        for ruling in result["rulings"]:
            merged = [by_id[key] for key in ruling["opinion_ids"]]
            first = merged[0]
            found.append(
                {
                    "id": first["id"],
                    "source": "ruling",
                    "opinion_ids": list(ruling["opinion_ids"]),
                    "quote": first["quote"],
                    "occurrence": first["occurrence"],
                    "aspect": first["aspect"],
                    "problem": "; ".join(dict.fromkeys(item["impact"] for item in merged))
                    or ruling["reason"],
                    "suggestion": "; ".join(
                        dict.fromkeys(item["suggestion"] for item in merged if item["suggestion"])
                    ),
                    "decision": ruling["decision"],
                    "category": ruling["category"],
                    "hard": ruling["decision"] == "accept"
                    and ruling["category"] == "certain_conflict",
                    "selectable": True,
                    "note": None,
                    "introduced_by_revision": False,
                }
            )
        for index, addition in enumerate(result["additions"], start=1):
            found.append(
                {
                    "id": f"addition#{index}",
                    "source": "addition",
                    "opinion_ids": [],
                    "quote": addition["quote"],
                    "occurrence": addition["occurrence"],
                    "aspect": "总编新增",
                    "problem": addition["concern"],
                    "suggestion": addition["evidence_request"],
                    "decision": "needs_evidence",
                    "category": addition["category"],
                    "hard": False,
                    "selectable": True,
                    "note": "总编新增，要求补证",
                    "introduced_by_revision": False,
                }
            )
        return found

    @staticmethod
    def _carried_issues(
        payload: Mapping[str, Any], result: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        frozen = {item["id"]: item for item in payload["issues"]}
        text = payload["target_text"]
        found: list[dict[str, Any]] = []
        for ruling in result["rulings"]:
            issue = frozen[ruling["issue_id"]]
            open_ = ruling["decision"] in ("unresolved", "needs_evidence")
            quote = issue.get("current_quote") or ""
            if not quote and issue["quote"] in text:
                quote = issue["quote"]
            note = None
            selectable = open_
            if open_ and (not quote or quote not in text):
                selectable = False
                note = "原句已不在新版本中，无法定位; 请作者手改"
            elif not open_:
                note = f"本轮裁决: {ISSUE_DECISION_LABELS[ruling['decision']]}"
            found.append(
                {
                    "id": issue["id"],
                    "source": "new" if "-new#" in issue["id"] else "carried",
                    "opinion_ids": list(issue.get("opinion_ids") or []),
                    "quote": quote or issue["quote"],
                    "occurrence": None,
                    "aspect": issue["aspect"],
                    "problem": issue["problem"],
                    "suggestion": issue.get("suggestion") or "",
                    "decision": ruling["decision"],
                    "category": ruling["category"],
                    "hard": ruling["decision"] == "unresolved"
                    and ruling["category"] == "certain_conflict",
                    "selectable": selectable,
                    "note": note,
                    "introduced_by_revision": bool(issue.get("introduced_by_revision")),
                }
            )
        return found

    # ------------------------------------------------------------------ prepare

    def _round(self, context: RoleContext) -> dict[str, Any]:
        settings = dict(context.settings)
        if "round" not in settings or "issue_ids" not in settings:
            raise TeamReviewConflict(("返修轮次未设置",))
        return settings

    def _dependency(self, context: RoleContext, key: str, kind: str) -> ReviewRow:
        result = context.dependencies.get(key)
        if result is None or result.state != "completed":
            raise TeamReviewConflict((f"等待岗位完成: {key}",))
        try:
            row = self._store.get(context.chapter_id, result.ref)
        except TeamReviewNotFound:
            raise TeamReviewConflict((f"{key} 的记录不可读取",)) from None
        if row.kind != kind or row.payload["status"] != "completed":
            raise TeamReviewConflict((f"{key} 没有已完成的记录",))
        return row

    def _current_target(self, context: RoleContext) -> ReviewTargetView:
        if context.target_id is None:
            raise TeamReviewConflict(("返修需要审稿对象",))
        target = self._target(context.chapter_id, context.target_id)
        if target.status != "current":
            raise TeamReviewConflict(("审稿对象已改变，不再是当前稿", *target.reasons))
        return target

    def _base_payload(
        self, context: RoleContext, target: ReviewTargetView, settings: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {
            "status": "ready",
            "attempts": 0,
            "team_task_id": context.team_task_id,
            "role_key": context.role_key,
            "round": int(settings["round"]),
            "model": snapshot_model(self._model(context.profile_id)),
            "target": ReviewTargetRef.of(target).model_dump(),
            "target_text": target.text,
            "target_characters": target.characters,
            "material": [],
            "facts_text": "",
            "fact_ids": [],
            "manifest": None,
            "stats": [],
            "result": None,
            "error": None,
            "failure_reason": None,
            "raw_reply": None,
            "raw_reply_truncated": False,
        }

    def _add(self, context: RoleContext, kind: str, payload: dict[str, Any]) -> ReviewRow:
        now = _now()
        target = payload["target"]
        return self._store.add(
            ReviewRow(
                id=str(uuid4()),
                project_id=self._target(context.chapter_id, target["id"]).project_id,
                chapter_id=context.chapter_id,
                kind=kind,
                version=1,
                created_at=now,
                updated_at=now,
                payload=payload,
            )
        )

    def prepare_revision(self, context: RoleContext) -> ReviewRow:
        settings = self._round(context)
        number = int(settings["round"])
        prior_key = "chief_editor" if number == 1 else f"rerule_{number - 1}"
        prior = context.dependencies.get(prior_key)
        if prior is None or prior.state != "completed":
            raise TeamReviewConflict(("等待上一轮裁决完成",))
        target = self._current_target(context)
        catalog = self.issues(context.chapter_id, prior.ref)
        chosen = set(settings["issue_ids"])
        if not chosen or not chosen <= {item["id"] for item in catalog}:
            raise TeamReviewConflict(("选中的问题不在上一轮裁决中",))
        text = target.text
        selected: list[dict[str, Any]] = []
        missing: list[str] = []
        quote_spans: list[tuple[int, int]] = []
        for issue in catalog:
            if issue["id"] not in chosen:
                continue
            starts = occurrences(text, issue["quote"])
            if issue.get("occurrence") is not None:
                index = int(issue["occurrence"]) - 1
                starts = starts[index : index + 1]
            if not starts:
                missing.append(issue["id"])
                continue
            spans = [(start, start + len(issue["quote"])) for start in starts]
            quote_spans.extend(spans)
            regions = sorted({line_span(text, start, end) for start, end in spans})
            selected.append(
                {
                    "id": issue["id"],
                    "opinion_ids": issue["opinion_ids"],
                    "quote": issue["quote"],
                    "aspect": issue["aspect"],
                    "problem": issue["problem"],
                    "suggestion": issue["suggestion"],
                    "category": issue["category"],
                    "decision": issue["decision"],
                    "hard": issue["hard"],
                    "new": issue["source"] == "new",
                    "introduced_by_revision": issue["introduced_by_revision"],
                    "regions": [list(item) for item in regions],
                }
            )
        if missing:
            raise TeamReviewConflict(
                (f"问题原句在当前版本中找不到，无法定向返修: {'、'.join(missing)}",)
            )
        protected: list[dict[str, Any]] = []
        for excerpt in target.protected:
            for start in occurrences(text, excerpt):
                protected.append(
                    {
                        "start": start,
                        "end": start + len(excerpt),
                        "reason": "作者要求原样保留的片段",
                    }
                )
        for issue in catalog:
            # Unchosen open issues are guarded; settled ones (solved, not locatable) are not.
            if issue["id"] in chosen or not issue["selectable"]:
                continue
            for start in occurrences(text, issue["quote"]):
                span = (start, start + len(issue["quote"]))
                # The same sentence as a chosen issue is that issue's text, not a guard.
                if any(_overlaps(span, other) for other in quote_spans):
                    continue
                protected.append(
                    {"start": span[0], "end": span[1], "reason": f"未选问题 {issue['id']} 的原句"}
                )
        payload = self._base_payload(context, target, settings)
        payload.update(
            {
                "ruling_ref": prior.ref,
                "issues": selected,
                "unselected": [item["id"] for item in catalog if item["id"] not in chosen],
                "protected_spans": protected,
                "output_target_id": None,
            }
        )
        return self._add(context, REVISION_KIND, payload)

    def prepare_recheck(self, context: RoleContext) -> ReviewRow:
        settings = self._round(context)
        number = int(settings["round"])
        revision = self._dependency(context, f"revision_{number}", REVISION_KIND)
        output = revision.payload.get("output_target_id")
        if output is None:
            raise TeamReviewConflict(("本轮返修版本未冻结，不能复核",))
        target = self._current_target(context)
        if target.id != output:
            raise TeamReviewConflict(("复核对象不是本轮返修版本",))
        result = revision.payload["result"]
        payload = self._base_payload(context, target, settings)
        payload.update(
            {
                "revision_ref": revision.id,
                "base_text": revision.payload["target_text"],
                # Only the facts of the change, never the reviser's notes or summary.
                "changes": [
                    {
                        "issue_id": item["issue_id"],
                        "before": item["find"],
                        "after": item["replace"],
                        "new_start": item["new_start"],
                        "new_end": item["new_end"],
                    }
                    for item in result["patches"]
                ],
                "issues": [
                    {
                        key: item[key]
                        for key in ("id", "quote", "aspect", "problem", "suggestion", "category")
                    }
                    for item in revision.payload["issues"]
                ],
            }
        )
        return self._add(context, RECHECK_KIND, payload)

    def prepare_rerule(self, context: RoleContext) -> ReviewRow:
        settings = self._round(context)
        number = int(settings["round"])
        recheck = self._dependency(context, f"recheck_{number}", RECHECK_KIND)
        target = self._current_target(context)
        if target.id != recheck.payload["target"]["id"]:
            raise TeamReviewConflict(("再裁决对象不是本轮复核的版本",))
        revision = self._store.get(context.chapter_id, recheck.payload["revision_ref"])
        result = recheck.payload["result"]
        items = {item["issue_id"]: item for item in result["items"]}
        issues: list[dict[str, Any]] = []
        for issue in revision.payload["issues"]:
            item = items[issue["id"]]
            issues.append(
                {
                    "id": issue["id"],
                    # A chosen issue is an original issue of this round, even if an earlier
                    # recheck found it; only this round's recheck findings are new here.
                    "new": False,
                    "opinion_ids": issue["opinion_ids"],
                    "quote": issue["quote"],
                    "aspect": issue["aspect"],
                    "problem": issue["problem"],
                    "suggestion": issue["suggestion"],
                    "category": issue["category"],
                    "introduced_by_revision": bool(issue.get("introduced_by_revision")),
                    "recheck_status": item["status"],
                    "recheck_note": item["note"],
                    "current_quote": item["quote"],
                }
            )
        for new in result["new_issues"]:
            issues.append(
                {
                    "id": f"r{number}-{new['id']}",
                    "new": True,
                    "opinion_ids": [],
                    "quote": new["quote"],
                    "aspect": new["aspect"],
                    "problem": new["problem"],
                    "suggestion": "",
                    "category": new["category"],
                    "introduced_by_revision": new["introduced_by_revision"],
                    "recheck_status": "new",
                    "recheck_note": new["evidence_quote"],
                    "current_quote": new["quote"],
                }
            )
        payload = self._base_payload(context, target, settings)
        payload.update(
            {
                "recheck_ref": recheck.id,
                "revision_ref": revision.id,
                "recheck_summary": result["summary"],
                "issues": issues,
            }
        )
        return self._add(context, RERULE_KIND, payload)

    # ------------------------------------------------------------------ requests

    def messages(self, row: ReviewRow) -> tuple[GenerationMessage, ...]:  # type: ignore[override]
        payload = row.payload
        target = ReviewTargetRef.model_validate(payload["target"])
        text = payload["target_text"]
        if row.kind == REVISION_KIND:
            data: dict[str, Any] = {
                "review_target": {
                    "kind": KIND_LABELS[target.kind],
                    "label": target.label,
                    "text": text,
                },
                "issues": [
                    {
                        "id": item["id"],
                        "quote": item["quote"],
                        "aspect": item["aspect"],
                        "problem": item["problem"],
                        "suggestion": item["suggestion"],
                        "editable_region": [text[start:end] for start, end in item["regions"]],
                    }
                    for item in payload["issues"]
                ],
                "protected_spans": [
                    {"text": text[item["start"] : item["end"]], "reason": item["reason"]}
                    for item in payload["protected_spans"]
                ],
            }
            prompt = REVISION_PROMPT
        elif row.kind == RECHECK_KIND:
            data = {
                "original_text": payload["base_text"],
                "revised_text": text,
                "changes": [
                    {"issue_id": item["issue_id"], "before": item["before"], "after": item["after"]}
                    for item in payload["changes"]
                ],
                "issues": payload["issues"],
            }
            prompt = RECHECK_PROMPT
        else:
            data = {
                "revised_text": text,
                "recheck_summary": payload["recheck_summary"],
                "issues": [
                    {
                        "id": item["id"],
                        "new_issue": item["new"],
                        "introduced_by_revision": item["introduced_by_revision"],
                        "quote": item["current_quote"] or item["quote"],
                        "aspect": item["aspect"],
                        "problem": item["problem"],
                        "category_before": item["category"],
                        "recheck": item["recheck_status"],
                        "recheck_note": item["recheck_note"],
                    }
                    for item in payload["issues"]
                ],
            }
            prompt = RERULE_PROMPT
        return (
            GenerationMessage("system", prompt),
            GenerationMessage("user", json.dumps(data, ensure_ascii=False)),
        )

    def send(self, chapter_id: str, review_id: str, cloud_consent: bool) -> ReviewRow:
        try:
            row = super().send(chapter_id, review_id, cloud_consent)
        except TeamReviewOutputInvalid:
            reason = self._failures.pop(review_id, None)
            if reason is not None:
                stored = self._store.get(chapter_id, review_id)
                self._save(stored, failure_reason=reason)
            raise
        if row.kind != REVISION_KIND:
            return row
        result = row.payload["result"]
        spans = [
            (int(item["old_start"]), int(item["old_end"]), len(item["replace"]))
            for item in result["patches"]
        ]
        try:
            frozen = self._freeze(
                chapter_id,
                row.payload["target"]["id"],
                row.id,
                f"第 {row.payload['round']} 轮返修版本",
                result["new_text"],
                spans,
            )
        except (ReviewTargetChanged, DomainError) as error:
            reasons = getattr(error, "reasons", ()) or ("返修版本无法冻结",)
            self._save(
                row,
                status="failed",
                error="RevisionTargetMissing",
                failure_reason="; ".join(reasons),
            )
            raise TeamReviewConflict(tuple(reasons)) from None
        return self._save(row, output_target_id=frozen.id)

    # ------------------------------------------------------------------ parsing

    def _parse(self, row: ReviewRow, text: str) -> dict[str, Any]:
        try:
            if len(text) > MAX_REPLY_CHARACTERS:
                raise RevisionOutputInvalid("回复过长")
            if row.kind == REVISION_KIND:
                return self._parse_revision(row, text)
            if row.kind == RECHECK_KIND:
                return self._parse_recheck(row, text)
            return self._parse_rerule(row, text)
        except RevisionOutputInvalid as error:
            self._failures[row.id] = error.reason
            raise TeamReviewOutputInvalid from None

    @staticmethod
    def _parse_revision(row: ReviewRow, text: str) -> dict[str, Any]:
        try:
            reply = RevisionReply.model_validate_json(text)
        except (ValidationError, ValueError):
            raise RevisionOutputInvalid(
                "不是要求的 JSON 或含多余字段(返修者不能给出通过或已解决结论)"
            ) from None
        payload = row.payload
        old = payload["target_text"]
        issues = {item["id"]: item for item in payload["issues"]}
        mentioned = [item.issue_id for item in reply.patches] + [
            item.issue_id for item in reply.unaddressed
        ]
        if not set(mentioned) <= set(issues):
            raise RevisionOutputInvalid("补丁指向了未选中的问题")
        patched = {item.issue_id for item in reply.patches}
        skipped = [item.issue_id for item in reply.unaddressed]
        if len(set(skipped)) != len(skipped) or patched & set(skipped):
            raise RevisionOutputInvalid("同一问题既有补丁又标为未处理，或重复标注")
        if patched | set(skipped) != set(issues):
            raise RevisionOutputInvalid("有选中的问题既没有补丁也没有说明")
        guards = [(int(item["start"]), int(item["end"])) for item in payload["protected_spans"]]
        spans: list[tuple[int, int, str, Any]] = []
        for patch in reply.patches:
            if patch.find == patch.replace:
                raise RevisionOutputInvalid("补丁没有改动文字")
            if "\n" in patch.find or "\n" in patch.replace:
                raise RevisionOutputInvalid("补丁不能增删换行")
            hits: list[int] = []
            for start, end in issues[patch.issue_id]["regions"]:
                hits.extend(start + offset for offset in occurrences(old[start:end], patch.find))
            if len(hits) != 1:
                raise RevisionOutputInvalid(
                    f"问题 {patch.issue_id} 的补丁原文须在其所在段中恰好出现一次"
                )
            span = (hits[0], hits[0] + len(patch.find))
            if any(_overlaps(span, guard) for guard in guards):
                raise RevisionOutputInvalid("补丁改动了受保护的片段或未选问题的原句")
            if any(_overlaps(span, (start, end)) for start, end, _, _ in spans):
                raise RevisionOutputInvalid("补丁之间相互重叠")
            spans.append((span[0], span[1], patch.replace, patch))
        spans.sort(key=lambda item: item[0])
        plain = [(start, end, replacement) for start, end, replacement, _ in spans]
        new = apply_patches(old, plain)
        if not outside_identical(old, new, plain):
            raise RevisionOutputInvalid("选区外文字不一致")
        if not new.strip() or len(new) > 24_000:
            raise RevisionOutputInvalid("返修后文本为空或超出上限")
        pieces = [TargetPiece.model_validate(item) for item in payload["target"]["pieces"]]
        patches: list[dict[str, Any]] = []
        shift = 0
        for start, end, replacement, patch in spans:
            located = locate(old, pieces, patch.find)
            owner = next(
                (
                    item
                    for item in located
                    if item.start + _piece_start(pieces, item.piece) == start
                ),
                None,
            )
            patches.append(
                {
                    "issue_id": patch.issue_id,
                    "find": patch.find,
                    "replace": replacement,
                    "note": patch.note,
                    "old_start": start,
                    "old_end": end,
                    "new_start": start + shift,
                    "new_end": start + shift + len(replacement),
                    "piece_label": owner.piece_label if owner else "",
                    "paragraph": owner.paragraph if owner else None,
                }
            )
            shift += len(replacement) - (end - start)
        return {
            "summary": reply.summary,
            "patches": patches,
            "unaddressed": [item.model_dump() for item in reply.unaddressed],
            "new_text": new,
            "changed_characters": sum(len(item.replace) for item in reply.patches),
        }

    @staticmethod
    def _parse_recheck(row: ReviewRow, text: str) -> dict[str, Any]:
        try:
            reply = RecheckReply.model_validate_json(text)
        except (ValidationError, ValueError):
            raise RevisionOutputInvalid("不是要求的 JSON 或含多余字段") from None
        payload = row.payload
        new_text = payload["target_text"]
        old_text = payload["base_text"]
        ids = [item.issue_id for item in reply.items]
        if len(set(ids)) != len(ids) or set(ids) != {item["id"] for item in payload["issues"]}:
            raise RevisionOutputInvalid("复核须对每个问题恰好给出一次结论")
        pieces = [TargetPiece.model_validate(item) for item in payload["target"]["pieces"]]
        items: list[dict[str, Any]] = []
        for item in reply.items:
            if item.status == "unresolved" and not item.quote:
                raise RevisionOutputInvalid("未解决的问题须给出在新版本中的原句")
            if item.quote and item.quote not in new_text:
                raise RevisionOutputInvalid("复核引用的原句不在返修后的版本中")
            items.append(
                {
                    **item.model_dump(),
                    "locations": [loc.model_dump() for loc in locate(new_text, pieces, item.quote)],
                }
            )
        changed = [(int(item["new_start"]), int(item["new_end"])) for item in payload["changes"]]
        new_issues: list[dict[str, Any]] = []
        for index, issue in enumerate(reply.new_issues, start=1):
            if issue.quote not in new_text:
                raise RevisionOutputInvalid("新问题的原句不在返修后的版本中")
            if issue.aspect not in RECHECK_ASPECTS:
                raise RevisionOutputInvalid("新问题的方面不在审阅方面之内")
            if issue.evidence_quote not in new_text and issue.evidence_quote not in old_text:
                raise RevisionOutputInvalid("新问题的证据不在返修前后的文本中")
            spans = [
                (start, start + len(issue.quote)) for start in occurrences(new_text, issue.quote)
            ]
            introduced = any(
                _overlaps(span, change)
                or (change[0] == change[1] and span[0] <= change[0] <= span[1])
                for span in spans
                for change in changed
            )
            new_issues.append(
                {
                    "id": f"new#{index}",
                    **issue.model_dump(),
                    "introduced_by_revision": introduced,
                    "note": INTRODUCED_NOTE if introduced else None,
                    "locations": [
                        loc.model_dump() for loc in locate(new_text, pieces, issue.quote)
                    ],
                }
            )
        return {"summary": reply.summary, "items": items, "new_issues": new_issues}

    @staticmethod
    def _parse_rerule(row: ReviewRow, text: str) -> dict[str, Any]:
        try:
            reply = ReruleReply.model_validate_json(text)
        except (ValidationError, ValueError):
            raise RevisionOutputInvalid("不是要求的 JSON 或含多余字段") from None
        issues = {item["id"]: item for item in row.payload["issues"]}
        ids = [item.issue_id for item in reply.rulings]
        if len(set(ids)) != len(ids) or set(ids) != set(issues):
            raise RevisionOutputInvalid("再裁决须对每个问题和新问题恰好裁决一次")
        rulings: list[dict[str, Any]] = []
        for ruling in reply.rulings:
            issue = issues[ruling.issue_id]
            if issue["new"] and ruling.decision == "resolved":
                raise RevisionOutputInvalid(
                    "新问题不能判为已解决，应为未解决、留给作者、要求补证或不成立"
                )
            if not issue["new"] and ruling.decision == "dismissed":
                raise RevisionOutputInvalid("原问题不能判为“新问题不成立”")
            if ruling.decision == "needs_evidence" and not ruling.evidence_request.strip():
                raise RevisionOutputInvalid("要求补证须写明补证内容")
            notes: list[str] = []
            decision = ruling.decision
            category = ruling.category
            status = issue["recheck_status"]
            if decision == "resolved" and status != "resolved":
                decision = "unresolved" if status == "unresolved" else "needs_evidence"
                notes.append(RECHECK_OVERRIDE_NOTE)
            words = ruling.reason + " " + issue["problem"]
            if any(word in words for word in ASSUMPTION_WORDS) and category == "certain_conflict":
                category = "possible_risk"
                notes.append(ASSUMPTION_NOTE)
            if category == "certain_conflict" and decision != "unresolved":
                category = "possible_risk"
                notes.append(NOT_OPEN_NOTE)
            rulings.append(
                {
                    "issue_id": ruling.issue_id,
                    "decision": decision,
                    "model_decision": ruling.decision,
                    "category": category,
                    "reason": ruling.reason,
                    "evidence_request": ruling.evidence_request
                    or ("复核无法确认是否解决，请补证" if decision == "needs_evidence" else ""),
                    "notes": notes,
                }
            )
        open_ = [
            item["issue_id"]
            for item in rulings
            if item["decision"] in ("unresolved", "needs_evidence")
        ]
        return {
            "summary": reply.summary,
            "rulings": rulings,
            "open": open_,
            "outcome": "unresolved" if open_ else "resolved",
        }

    # ------------------------------------------------------------------ reads

    def _result(self, row: ReviewRow) -> RoleResult:
        result = super()._result(row)
        if row.kind != REVISION_KIND:
            return result
        output = row.payload.get("output_target_id")
        state = result.state
        if state == "completed" and output is None:
            # Completed reply but the version was never frozen: not usable downstream.
            state = "failed"
        return RoleResult(
            ref=result.ref,
            state=state,
            summary=result.summary,
            findings=result.findings,
            error=result.error or (None if state == "completed" else "RevisionTargetMissing"),
            stale=result.stale,
            stale_note=result.stale_note,
            output_target_id=output,
            model=result.model,
            created_at=result.created_at,
        )

    @staticmethod
    def _findings(result: Mapping[str, Any]) -> int:
        if "patches" in result:
            return len(result["patches"])
        if "items" in result:
            return len(result["items"]) + len(result["new_issues"])
        return len(result["rulings"])

    @staticmethod
    def _summary_of(result: Mapping[str, Any]) -> str:
        if "patches" in result:
            skipped = (
                f" · {len(result['unaddressed'])} 个问题未处理" if result["unaddressed"] else ""
            )
            return f"{len(result['patches'])} 处补丁{skipped}(是否解决由复核与再裁决决定)"
        if "items" in result:
            counts = {key: 0 for key in ("resolved", "unresolved", "uncertain")}
            for item in result["items"]:
                counts[item["status"]] += 1
            introduced = sum(1 for item in result["new_issues"] if item["introduced_by_revision"])
            return (
                f"已解决 {counts['resolved']} / 未解决 {counts['unresolved']} / "
                f"无法确认 {counts['uncertain']} · 新问题 {len(result['new_issues'])}"
                + (f"(返修引入 {introduced})" if introduced else "")
            )
        return f"{len(result['rulings'])} 项再裁决 · 仍未解决 {len(result['open'])}" + (
            "" if result["open"] else " · 本轮问题均已解决(仍需作者决定是否采用)"
        )

    def record_view(self, chapter_id: str, ref: str) -> ReviewRow | None:
        try:
            row = self._store.get(chapter_id, ref)
        except TeamReviewNotFound:
            return None
        return row if row.kind in REVISION_KINDS or row.kind == CHIEF_KIND else None


def _piece_start(pieces: Sequence[TargetPiece], index: int | None) -> int:
    return 0 if index is None else pieces[index].start


class RevisionRole:
    """One of the three revision round roles on the P2-02 registry."""

    def __init__(self, kind: str, service: RevisionService) -> None:
        descriptions = {
            REVISION_KIND: "为作者选中的问题写最小补丁，保护未选句段，不判断是否解决",
            RECHECK_KIND: "独立复核原问题是否解决，并查补丁引入的新矛盾",
            RERULE_KIND: "总编按复核结论对本轮问题与新问题重新裁决",
        }
        self.spec = RoleSpec(kind=kind, label=LABELS[kind], description=descriptions[kind])
        self._service = service

    def prepare(self, context: RoleContext) -> PreparedCall:
        if self.spec.kind == REVISION_KIND:
            row = self._service.prepare_revision(context)
        elif self.spec.kind == RECHECK_KIND:
            row = self._service.prepare_recheck(context)
        else:
            row = self._service.prepare_rerule(context)
        return PreparedCall(row.id, dict(row.payload["model"]))

    def messages(self, context: RoleContext, ref: str) -> tuple[GenerationMessage, ...]:
        return self._service.messages(self._service.record(context.chapter_id, ref))

    def send(self, context: RoleContext, ref: str, cloud_consent: bool) -> RoleResult:
        self._service.send(context.chapter_id, ref, cloud_consent)
        return self._service.result(context.chapter_id, ref)

    def read(self, context: RoleContext, ref: str) -> RoleResult:
        return self._service.result(context.chapter_id, ref)

    def reusable(
        self, context: RoleContext, model: Mapping[str, str | int]
    ) -> tuple[RoleResult, ...]:
        # Every round is a fresh request on the current version; nothing is reused.
        return ()


__all__ = [
    "CATEGORY_LABELS",
    "DECISION_LABELS",
    "MAX_SELECTED",
    "RevisionRole",
    "RevisionService",
    "apply_patches",
    "outside_identical",
]
