"""P2-05 chief editor role (总编裁决).

What the chief editor guarantees, independent of the model's reply:

* ``prepare`` calls no model and reads only its dependencies: the completed, current
  reviewer records of the same review target named in ``RoleContext.dependencies``, the
  frozen target and the reviewers' frozen material. Every reviewer opinion gets a stable
  id (``<role>#<n>``) and a server-judged evidence strength.
* ``send`` reuses the reviewer request path: one request per record through the metered
  gateway under ``chief_editor_review``, the frozen snapshot as expected configuration,
  never retried, never resent.
* The reply is parsed strictly: every reviewer opinion is ruled exactly once (duplicates
  merged into one ruling), unknown ids, double rulings or a request for evidence without
  saying what is needed fail the whole reply and keep the raw text.
* Evidence, not votes: a certain conflict needs an accepted opinion with independent
  evidence; merged opinions without evidence are downgraded however many roles agree.
  Reader expectation and commercial effect are marked as assumptions. A problem no
  reviewer raised is a chief-editor addition that asks for evidence. Nothing is a pass.
"""

import json
from collections.abc import Callable, Mapping
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot
from aiwebnovel.story_memory.models import snapshot_model
from aiwebnovel.team_review.chief_models import (
    ADDITION_DOWNGRADE_NOTE,
    ADDITION_NOTE,
    CATEGORY_LABELS,
    CHIEF_DEPENDENCIES,
    CHIEF_KIND,
    CHIEF_NOTE,
    DECISION_LABELS,
    MAX_CHIEF_MATERIAL,
    NOT_ACCEPTED_NOTE,
    STRENGTH_LABELS,
    UNSUPPORTED_NOTE,
    AdditionView,
    ChiefReply,
    ChiefRulingView,
    ReviewerInput,
    RuledOpinion,
    RulingView,
)
from aiwebnovel.team_review.reviewer_models import (
    ASSUMPTION_DOWNGRADE_NOTE,
    ASSUMPTION_NOTE,
    ASSUMPTION_WORDS,
    DISPOSITION_LABELS,
    JUDGEMENT_LABELS,
    LABELS,
    MAX_REPLY_CHARACTERS,
    NATURE_LABELS,
    OPERATIONS,
    SOURCE_LABELS,
    VERDICT_LABELS,
    TargetSummary,
    TeamReviewConflict,
    TeamReviewNotFound,
    TeamReviewOutputInvalid,
)
from aiwebnovel.team_review.reviewer_persistence import ReviewRow, SqlAlchemyTeamReviewStore
from aiwebnovel.team_review.reviewer_service import Provider, TeamReviewerService, _now
from aiwebnovel.team_review.roles import PreparedCall, RoleContext, RoleResult, RoleSpec
from aiwebnovel.team_review.target_models import (
    KIND_LABELS,
    ReviewTargetRef,
    ReviewTargetView,
    TargetLocation,
    TargetPiece,
    locate,
)

CHIEF_PROMPT = """你是长篇小说写作团队的「总编」。你只根据 reviewer_opinions(人物与因果、\
连续性、语言叙事三个岗位各自独立提交的意见)、review_target 和岗位冻结的 story_material /\
 confirmed_facts 做裁决，不重新做一遍审阅。
只输出一个 JSON 对象，不要任何其他文字:
{"summary":"一两句话","rulings":[{"opinion_ids":["岗位意见 id"],\
"decision":"accept|reject|author|needs_evidence","category":"certain_conflict|possible_risk|\
aesthetic","reason":"裁决理由","evidence_request":"要求补证时写明需要什么证据，否则空串",\
"assumption":false,"assumption_note":""}],"additions":[{"quote":"逐字摘自 review_target.text",\
"occurrence":null,"concern":"岗位都未提到的问题","category":"possible_risk|aesthetic",\
"evidence_request":"需要补什么证据"}]}
规则:
- 每条岗位意见 id 必须且只能出现在一条 ruling 里; 不同岗位说的是同一个问题时合并到同一条 ruling。
- decision: accept=采信; reject=驳回(写明理由); author=留给作者(审美取舍或作者意图); \
needs_evidence=要求补证(evidence_request 必填)。
- category 区分确定冲突、可能风险、审美建议。按证据而不是按票数: 一条有事实或资料证据的少数意见\
可以胜过两条没有证据的意见; evidence_strength=none 的意见再多也不能凭数量定为确定冲突。
- 读者期待、追读、留存、商业效果只能是假设: assumption=true，不能是 certain_conflict。
- 角色故意说谎、角色误信、作者留白是情节，不要当成事实冲突。安静章节可以合理收束，不要求每章反转。
- 不得新造岗位意见里没有的硬伤; 你自己的新发现只能放进 additions，且必须要求补证。
- 不给分数，不给"通过"结论。你的裁决只是建议，由作者决定。
"""


def _strength(opinion: Mapping[str, Any]) -> str:
    """How an already validated reviewer opinion is supported (server judgement)."""
    kinds = {str(item["kind"]) for item in opinion["evidence"]}
    if kinds & {"fact", "material"}:
        return "fact"
    for item in opinion["evidence"]:
        quote = item.get("quote")
        if item["kind"] == "text" and quote and quote not in opinion["quote"]:
            return "text"
    return "none"


class ChiefEditorService(TeamReviewerService):
    """The chief editor's records share the reviewer store and request path."""

    def __init__(
        self,
        store: SqlAlchemyTeamReviewStore,
        target_reader: Callable[[str, str], ReviewTargetView],
        model_reader: Callable[[str | None], ModelSnapshot],
        provider: Provider,
    ) -> None:
        super().__init__(store, target_reader, None, None, model_reader, provider)

    @staticmethod
    def _handles(kind: str) -> bool:
        return kind == CHIEF_KIND

    # ------------------------------------------------------------------ prepare

    def prepare_ruling(self, context: RoleContext) -> ReviewRow:
        """Freeze the reviewers' opinions for one ruling. Calls no model."""
        if context.target_id is None:
            raise TeamReviewConflict(("总编裁决需要审稿对象",))
        target = self._target(context.chapter_id, context.target_id)
        if target.status != "current":
            raise TeamReviewConflict(("审稿对象已改变，不再是当前稿", *target.reasons))
        missing = [
            LABELS[key]
            for key in CHIEF_DEPENDENCIES
            if key not in context.dependencies or context.dependencies[key].state != "completed"
        ]
        if missing:
            raise TeamReviewConflict((f"等待岗位意见: {'、'.join(missing)}",))
        reviewers: list[dict[str, Any]] = []
        opinions: list[dict[str, Any]] = []
        material: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        facts_text = ""
        fact_ids: list[str] = []
        for key in CHIEF_DEPENDENCIES:
            ref = context.dependencies[key].ref
            try:
                row = self._store.get(context.chapter_id, ref)
            except TeamReviewNotFound:
                raise TeamReviewConflict((f"{LABELS[key]}的意见记录不可读取",)) from None
            payload = row.payload
            result = payload.get("result")
            if row.kind != key or payload["status"] != "completed" or result is None:
                raise TeamReviewConflict((f"{LABELS[key]}没有已完成的意见",))
            if (
                payload["target"]["id"] != target.id
                or payload["target"]["fingerprint"] != target.fingerprint
            ):
                raise TeamReviewConflict((f"{LABELS[key]}的意见针对的不是同一审稿对象或当前稿",))
            reviewers.append(
                {
                    "role": key,
                    "review_id": row.id,
                    "verdict": result["verdict"],
                    "summary": result["summary"],
                    "opinions": len(result["opinions"]),
                    "model": dict(payload["model"]),
                }
            )
            for index, item in enumerate(result["opinions"], start=1):
                opinions.append(
                    {
                        "id": f"{key}#{index}",
                        "role": key,
                        "review_id": row.id,
                        "quote": item["quote"],
                        "occurrence": item["occurrence"],
                        "aspect": item["aspect"],
                        "nature": item["nature"],
                        "judgement": item["judgement"],
                        "evidence": item["evidence"],
                        "impact": item["impact"],
                        "suggestion": item["suggestion"],
                        "disposition": item["disposition"],
                        "uncertainty": item["uncertainty"],
                        "uncertainty_note": item["uncertainty_note"],
                        "strength": _strength(item),
                    }
                )
            for source in payload["material"]:
                marker = (source["source"], source["text"])
                if marker not in seen:
                    seen.add(marker)
                    material.append(source)
            if payload["facts_text"] and not facts_text:
                facts_text = payload["facts_text"]
            fact_ids.extend(item for item in payload["fact_ids"] if item not in fact_ids)
        size = sum(len(item["text"]) for item in material) + len(facts_text)
        if size > MAX_CHIEF_MATERIAL:
            raise TeamReviewConflict(
                (f"岗位资料合计 {size} 字超出总编上限 {MAX_CHIEF_MATERIAL} 字，请拆分审稿对象",)
            )
        now = _now()
        row = ReviewRow(
            id=str(uuid4()),
            project_id=target.project_id,
            chapter_id=context.chapter_id,
            kind=CHIEF_KIND,
            version=1,
            created_at=now,
            updated_at=now,
            payload={
                "status": "ready",
                "attempts": 0,
                "team_task_id": context.team_task_id,
                "role_key": context.role_key,
                "model": snapshot_model(self._model(context.profile_id)),
                "target": ReviewTargetRef.of(target).model_dump(),
                "target_text": target.text,
                "target_characters": target.characters,
                "reviewers": reviewers,
                "opinions": opinions,
                "material": material,
                "facts_text": facts_text,
                "fact_ids": fact_ids,
                "manifest": None,
                "stats": [],
                "result": None,
                "error": None,
                "raw_reply": None,
                "raw_reply_truncated": False,
            },
        )
        return self._store.add(row)

    # ------------------------------------------------------------------ request

    @staticmethod
    def messages(row: ReviewRow) -> tuple[GenerationMessage, ...]:
        payload = row.payload
        target = ReviewTargetRef.model_validate(payload["target"])
        data: dict[str, Any] = {
            "review_target": {
                "kind": KIND_LABELS[target.kind],
                "label": target.label,
                "text": payload["target_text"],
                "protected_excerpts": target.protected,
            },
            "reviewer_verdicts": [
                {
                    "role": LABELS[item["role"]],
                    "verdict": item["verdict"],
                    "summary": item["summary"],
                }
                for item in payload["reviewers"]
            ],
            "reviewer_opinions": [
                {
                    "id": item["id"],
                    "role": LABELS[item["role"]],
                    "quote": item["quote"],
                    "occurrence": item["occurrence"],
                    "aspect": item["aspect"],
                    "nature": item["nature"],
                    "judgement": item["judgement"],
                    "evidence": item["evidence"],
                    "evidence_strength": item["strength"],
                    "impact": item["impact"],
                    "suggestion": item["suggestion"],
                    "disposition": item["disposition"],
                    "uncertainty": item["uncertainty"],
                    "uncertainty_note": item["uncertainty_note"],
                }
                for item in payload["opinions"]
            ],
        }
        if payload["material"]:
            data["story_material"] = "".join(
                f"\n[{SOURCE_LABELS.get(item['source'], item['source'])}]\n{item['text']}"
                for item in payload["material"]
            )
        if payload["facts_text"]:
            data["confirmed_facts"] = payload["facts_text"]
            data["confirmed_fact_ids"] = payload["fact_ids"]
        return (
            GenerationMessage("system", CHIEF_PROMPT),
            GenerationMessage("user", json.dumps(data, ensure_ascii=False)),
        )

    # ------------------------------------------------------------------ parsing

    def _parse(self, row: ReviewRow, text: str) -> dict[str, Any]:
        if len(text) > MAX_REPLY_CHARACTERS:
            raise TeamReviewOutputInvalid
        try:
            reply = ChiefReply.model_validate_json(text)
        except (ValidationError, ValueError):
            raise TeamReviewOutputInvalid from None
        payload = row.payload
        by_id = {item["id"]: item for item in payload["opinions"]}
        ruled: set[str] = set()
        rulings: list[dict[str, Any]] = []
        for ruling in reply.rulings:
            ids = ruling.opinion_ids
            if len(set(ids)) != len(ids) or any(item not in by_id or item in ruled for item in ids):
                raise TeamReviewOutputInvalid
            if ruling.decision == "needs_evidence" and not ruling.evidence_request.strip():
                raise TeamReviewOutputInvalid
            ruled.update(ids)
            merged = [by_id[item] for item in ids]
            evidenced = sum(1 for item in merged if item["strength"] != "none")
            notes: list[str] = []
            category = ruling.category
            assumption = ruling.assumption
            assumption_note = ruling.assumption_note
            words = (
                ruling.reason
                + " "
                + " ".join(f"{item['impact']} {item['suggestion']}" for item in merged)
            )
            if not assumption and (
                any(item["aspect"] == "追读理由" for item in merged)
                or any(word in words for word in ASSUMPTION_WORDS)
            ):
                assumption = True
                assumption_note = assumption_note or ASSUMPTION_NOTE
                notes.append(ASSUMPTION_NOTE)
            if category == "certain_conflict":
                if ruling.decision != "accept":
                    category = "possible_risk"
                    notes.append(NOT_ACCEPTED_NOTE)
                elif not evidenced:
                    category = "possible_risk"
                    notes.append(UNSUPPORTED_NOTE)
                elif assumption:
                    category = "possible_risk"
                    notes.append(ASSUMPTION_DOWNGRADE_NOTE)
            rulings.append(
                {
                    "opinion_ids": list(ids),
                    "decision": ruling.decision,
                    "category": category,
                    "model_category": ruling.category,
                    "reason": ruling.reason,
                    "evidence_request": ruling.evidence_request,
                    "assumption": assumption,
                    "assumption_note": assumption_note,
                    "evidenced": evidenced,
                    "unsupported": len(merged) - evidenced,
                    "notes": notes,
                }
            )
        if ruled != set(by_id):
            # Every reviewer opinion is ruled on; a silently dropped opinion fails the reply.
            raise TeamReviewOutputInvalid
        target = payload["target_text"]
        pieces = [TargetPiece.model_validate(item) for item in payload["target"]["pieces"]]
        additions: list[dict[str, Any]] = []
        for addition in reply.additions:
            count = target.count(addition.quote)
            if not count or (addition.occurrence is not None and addition.occurrence > count):
                raise TeamReviewOutputInvalid
            notes = [ADDITION_NOTE]
            category = addition.category
            if category == "certain_conflict":
                category = "possible_risk"
                notes.append(ADDITION_DOWNGRADE_NOTE)
            locations = locate(target, pieces, addition.quote)
            if addition.occurrence is not None:
                locations = [item for item in locations if item.occurrence == addition.occurrence]
            additions.append(
                {
                    "quote": addition.quote,
                    "occurrence": addition.occurrence,
                    "concern": addition.concern,
                    "category": category,
                    "model_category": addition.category,
                    "evidence_request": addition.evidence_request,
                    "notes": notes,
                    "locations": [item.model_dump() for item in locations],
                }
            )
        return {"summary": reply.summary, "rulings": rulings, "additions": additions}

    @staticmethod
    def _findings(result: Mapping[str, Any]) -> int:
        return len(result["rulings"]) + len(result["additions"])

    @staticmethod
    def _summary_of(result: Mapping[str, Any]) -> str:
        counts = _counts(result)
        parts = "/".join(
            f"{DECISION_LABELS[key]} {counts[key]}" for key in DECISION_LABELS if counts.get(key)
        )
        added = (
            f" · 总编新增 {len(result['additions'])} 条(要求补证)" if result["additions"] else ""
        )
        return f"{len(result['rulings'])} 项裁决" + (f"({parts})" if parts else "") + added

    # ------------------------------------------------------------------ reads

    def reusable_rulings(
        self, context: RoleContext, model: Mapping[str, str | int]
    ) -> tuple[RoleResult, ...]:
        if context.target_id is None:
            return ()
        refs = {key: result.ref for key, result in context.dependencies.items()}
        found: list[RoleResult] = []
        for row in self._store.list_kind(context.chapter_id, CHIEF_KIND):
            payload = row.payload
            frozen = {item["role"]: item["review_id"] for item in payload["reviewers"]}
            if (
                payload["status"] != "completed"
                or payload["target"]["id"] != context.target_id
                or dict(payload["model"]) != dict(model)
                or frozen != refs
            ):
                continue
            result = self._result(row)
            if not result.stale:
                found.append(result)
        return tuple(found)

    def ruling_view(self, chapter_id: str, ruling_id: str) -> ChiefRulingView:
        row = self._store.get(chapter_id, ruling_id)
        if row.kind != CHIEF_KIND:
            raise TeamReviewNotFound
        payload = row.payload
        current, note = self._current(row)
        target = payload["target"]
        result = payload.get("result")
        opinions = {item["id"]: _ruled(item) for item in payload["opinions"]}
        rulings = [] if result is None else result["rulings"]
        additions = [] if result is None else result["additions"]
        models = {
            f"{item['model']['name']} · {item['model']['model']}" for item in payload["reviewers"]
        }
        chief_model = f"{payload['model']['name']} · {payload['model']['model']}"
        if models == {chief_model}:
            model_note = (
                f"三个岗位与总编都使用同一模型({chief_model})的独立请求; "
                "同一模型的多次回答不是独立专家共识。"
            )
        else:
            model_note = (
                f"岗位使用 {'、'.join(sorted(models))}，总编使用 {chief_model}; "
                "各自是独立请求，仍不等同于独立专家共识。"
            )
        return ChiefRulingView(
            target_text=payload["target_text"],
            id=row.id,
            chapter_id=row.chapter_id,
            kind="chief_editor",
            label=LABELS[CHIEF_KIND],
            operation=OPERATIONS[CHIEF_KIND],
            status=payload["status"],
            version=row.version,
            model=dict(payload["model"]),
            target=TargetSummary(
                id=target["id"],
                kind=target["kind"],
                label=f"{KIND_LABELS[target['kind']]}: {target['label']}",
                fingerprint=target["fingerprint"],
                characters=int(payload["target_characters"]),
                pieces=len(target["pieces"]),
                stale=not current,
                stale_note=note,
            ),
            reviewers=[
                ReviewerInput(
                    role=item["role"],
                    role_label=LABELS[item["role"]],
                    review_id=item["review_id"],
                    verdict_label=VERDICT_LABELS[item["verdict"]],
                    summary=item["summary"],
                    opinions=int(item["opinions"]),
                    model=dict(item["model"]),
                )
                for item in payload["reviewers"]
            ],
            opinions=list(opinions.values()),
            summary=None if result is None else result["summary"],
            rulings=[
                RulingView(
                    opinions=[opinions[key] for key in item["opinion_ids"]],
                    merged=len(item["opinion_ids"]) > 1,
                    roles=list(
                        dict.fromkeys(opinions[key].role_label for key in item["opinion_ids"])
                    ),
                    decision=item["decision"],
                    decision_label=DECISION_LABELS[item["decision"]],
                    category=item["category"],
                    category_label=CATEGORY_LABELS[item["category"]],
                    model_category=item["model_category"],
                    reason=item["reason"],
                    evidence_request=item["evidence_request"],
                    assumption=bool(item["assumption"]),
                    assumption_note=item["assumption_note"],
                    evidenced=int(item["evidenced"]),
                    unsupported=int(item["unsupported"]),
                    notes=list(item["notes"]),
                )
                for item in rulings
            ],
            additions=[
                AdditionView(
                    quote=item["quote"],
                    occurrence=item["occurrence"],
                    concern=item["concern"],
                    category=item["category"],
                    category_label=CATEGORY_LABELS[item["category"]],
                    decision="needs_evidence",
                    decision_label=DECISION_LABELS["needs_evidence"],
                    evidence_request=item["evidence_request"],
                    notes=list(item["notes"]),
                    locations=[TargetLocation.model_validate(loc) for loc in item["locations"]],
                )
                for item in additions
            ],
            counts={} if result is None else _counts(result),
            error=payload.get("error"),
            raw_reply=payload.get("raw_reply"),
            raw_reply_truncated=bool(payload.get("raw_reply_truncated")),
            model_note=model_note,
            note=CHIEF_NOTE,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


def _counts(result: Mapping[str, Any]) -> dict[str, int]:
    counts = dict.fromkeys(DECISION_LABELS, 0)
    for item in result["rulings"]:
        counts[item["decision"]] += 1
    counts["additions"] = len(result["additions"])
    counts["merged"] = sum(1 for item in result["rulings"] if len(item["opinion_ids"]) > 1)
    return counts


def _ruled(item: Mapping[str, Any]) -> RuledOpinion:
    return RuledOpinion(
        id=item["id"],
        role=item["role"],
        role_label=LABELS[item["role"]],
        review_id=item["review_id"],
        quote=item["quote"],
        aspect=item["aspect"],
        nature_label=NATURE_LABELS[item["nature"]],
        judgement_label=JUDGEMENT_LABELS[item["judgement"]],
        disposition_label=DISPOSITION_LABELS[item["disposition"]],
        strength=item["strength"],
        strength_label=STRENGTH_LABELS[item["strength"]],
        evidence=[dict(evidence) for evidence in item["evidence"]],
        suggestion=item["suggestion"],
    )


class ChiefEditorRole:
    """The chief editor, registered on the P2-02 role registry (full team only)."""

    def __init__(self, service: ChiefEditorService) -> None:
        self.spec = RoleSpec(
            kind=CHIEF_KIND,
            label=LABELS[CHIEF_KIND],
            description="核对三岗证据，合并重复意见，逐条采信、驳回、留给作者或要求补证",
        )
        self._service = service

    def prepare(self, context: RoleContext) -> PreparedCall:
        row = self._service.prepare_ruling(context)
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
        return self._service.reusable_rulings(context, model)
