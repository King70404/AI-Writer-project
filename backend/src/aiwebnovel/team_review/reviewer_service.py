"""P2-04 three independent reviewer roles: 人物与因果、连续性、语言叙事.

What every reviewer guarantees, independent of the model's reply:

* ``prepare`` calls no model. It freezes the review target (text, pieces, surrounding
  text, protected range, scene goal), the role's own share of the P1-04 reviewer material
  selection (with its manifest for the pre-send check), confirmed facts for the roles that
  check facts, the model snapshot and, for the language role, local structure statistics.
* Independence: preparing a reviewer never reads other roles' results (not the task's
  dependencies, not other reviewer records), so no request contains another role's opinion.
* ``send`` makes exactly one request per record through the metered gateway under the
  role's own usage operation, with the frozen snapshot as the expected configuration. It
  never retries, never changes model and never sends a record twice.
* The reply is parsed strictly: JSON shape, verbatim quotes from the target, evidence from
  the target, the frozen material, frozen fact ids or the statistics. A failed parse keeps
  the (bounded) raw reply and raises; nothing is repaired or resent automatically.
* Opinions are records only: no pass/veto, no score, and nothing is written to the
  manuscript, facts or rules. An opinion whose only evidence is the structure statistics
  cannot be a certain conflict; it is downgraded to a possible risk and says so.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from aiwebnovel.ai_writing.application.models import (
    GeneratedText,
    GenerationMessage,
    SelectionManifest,
)
from aiwebnovel.ai_writing.application.selection import (
    SelectionReader,
    SelectionRequest,
    SelectionVerifier,
)
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot
from aiwebnovel.ai_writing.errors import AIProviderUnavailable
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_memory.models import snapshot_model
from aiwebnovel.team_review.reviewer_models import (
    ARC_KINDS,
    ASPECTS,
    ASSUMPTION_DOWNGRADE_NOTE,
    ASSUMPTION_NOTE,
    ASSUMPTION_WORDS,
    DISPOSITION_LABELS,
    JUDGEMENT_LABELS,
    LABELS,
    MAX_OUTPUT,
    MAX_RAW_REPLY,
    MAX_REPLY_CHARACTERS,
    NATURE_LABELS,
    OPERATIONS,
    PACING_LABELS,
    QUIET_ASPECTS,
    QUIET_DEMANDS,
    QUIET_NOTE,
    QUIET_PACING,
    ROLE_FACTS,
    ROLE_SOURCES,
    SOURCE_LABELS,
    STATS_DOWNGRADE_NOTE,
    VERDICT_LABELS,
    ArcReviewReply,
    EvidenceView,
    MaterialSummary,
    OpinionView,
    ReviewReply,
    StatsLine,
    TargetSummary,
    TeamReviewConflict,
    TeamReviewNotFound,
    TeamReviewOutputInvalid,
    TeamReviewView,
)
from aiwebnovel.team_review.reviewer_persistence import ReviewRow, SqlAlchemyTeamReviewStore
from aiwebnovel.team_review.reviewer_stats import NOTE as STATS_NOTE
from aiwebnovel.team_review.reviewer_stats import structure_stats
from aiwebnovel.team_review.roles import PreparedCall, RoleContext, RoleResult, RoleSpec
from aiwebnovel.team_review.target_models import (
    KIND_LABELS,
    ReviewTargetRef,
    ReviewTargetView,
    TargetLocation,
    TargetPiece,
    locate,
)
from aiwebnovel.usage.attribution import usage_attribution

Provider = Callable[
    [str | None, tuple[GenerationMessage, ...], int, ModelSnapshot | None], GeneratedText
]
# P2-05: (chapter id, "chapter" | "volume") -> plan, outline and summary material, each
# ``{"source", "text", "references"}``; reads saved author data only, never a model.
ArcReader = Callable[[str, str], list[dict[str, Any]]]
MAX_MATERIAL = 20_000

COMMON_PROMPT = """你是长篇小说写作团队里的「{label}」审稿岗。你独立审阅 review_target.text，\
看不到也不要猜测其他岗位的意见。只检查本岗方面: {aspects}。
只输出一个 JSON 对象，不要任何其他文字:
{{"verdict":"issues|no_issues|insufficient_evidence","summary":"一两句话",\
"opinions":[{{"quote":"逐字摘自 review_target.text 的原句","occurrence":null,\
"aspect":"本岗方面之一","nature":"fact_conflict|deliberate_lie|character_misbelief|\
author_gap|craft|uncertain","judgement":"certain_conflict|possible_risk|aesthetic",\
"evidence":[{{"kind":"text|material|fact|stats","quote":"逐字引文或 null",\
"fact_id":"事实 id 或 null"}}],"impact":"影响","suggestion":"建议",\
"disposition":"revise|keep|needs_evidence","uncertainty":"low|medium|high",\
"uncertainty_note":"不确定的原因"}}]}}
规则:
- quote 必须逐字出自 review_target.text; 同一句出现多次时 occurrence 写第几处(从 1 起)，\
不写表示全部出现处。context_before/context_after 只用于定位，不要评审或引用。
- nature 区分性质: fact_conflict=与已确认事实或资料冲突; deliberate_lie=角色故意说谎(情节);\
 character_misbelief=角色误信(情节); author_gap=作者有意留白; craft=写法问题; uncertain=难以判断。\
谎言、误信与留白不是事实冲突，必须分开标记。
- judgement 区分把握: certain_conflict=确定冲突; possible_risk=可能风险; aesthetic=审美建议。
- evidence: text 引审稿对象原文; material 引 story_material 原文; fact 给 confirmed_facts 中的 id;\
 stats 引 structure_stats(只作线索，不能单独支撑确定冲突)。
- disposition: revise=建议修改; keep=建议保留(如刻意的反复或留白); needs_evidence=需补证。
- 没有问题时 verdict=no_issues 且 opinions 为空; 资料不足以判断时用 insufficient_evidence。
- 不给分数，不给通过或否决。protected_excerpts 是作者保护范围。你的意见只是候选记录，由作者决定。
"""
ROLE_PROMPTS = {
    "character_causality": (
        "本岗查人物的动机、利益、选择和代价是否成立，前因后果是否接得上。story_material 里"
        "角色的认知可能是误信或被骗，客观真相标记只供你判断，不得要求正文提前泄露未公开的真相。"
    ),
    "continuity": (
        "本岗查时间、位置、资源、关系、人物认知与信息传播是否与已确认事实、资料和上文连续:"
        "谁在何时从谁那里知道了什么。角色误信或说谎时按情节标记，不要当成事实冲突。"
    ),
    "language_narrative": (
        "本岗查人物口吻、节奏、视角、套话、解释过度、重复动作、重复句和与上章重复的句式。"
        "structure_stats 是本地确定性统计，只是线索; 刻意的反复可建议保留。"
    ),
    "chapter_review": (
        "本岗是作者在章末显式发起的章评: 结合 story_material 里的本卷章节、全书分卷计划、"
        "分层摘要与到期伏笔，查本章对开篇承诺的回应、有效推进、紧张与舒缓、高潮的代价、"
        "伏笔兑现、追读理由和同类套路重复。"
    ),
    "volume_review": (
        "本岗是作者在卷末显式发起的卷评: 结合 story_material 里的本卷章节、卷纲、全书分卷"
        "计划、分层摘要与伏笔，查本卷对开篇承诺的兑现、有效推进、紧张与舒缓的节奏、"
        "高潮代价、伏笔兑现、追读理由和全卷同类套路重复。"
    ),
}
ARC_PROMPT = """
章卷评审另外的要求:
- 顶层再加 "pacing":"quiet|transition|rising|climax|unknown"，说明这一章(卷末)的收尾属于\
安静收束、过渡、推进升级、高潮还是难以判断。
- 安静章节可以合理收束，不能要求每章都有反转、爆点或钩子; 这类意见最多是审美建议。
- 每条意见可加 "assumption":true|false 与 "assumption_note"。凡涉及读者期待、追读、留存、\
商业效果的判断都只是假设，assumption 必须为 true，且不能是 certain_conflict。
- story_material 中标"需重新核对"的摘要可能已过期; 资料缺失时用 insufficient_evidence。
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _snapshot(model: Mapping[str, Any]) -> ModelSnapshot:
    return ModelSnapshot(
        id=str(model["id"]),
        name=str(model["name"]),
        kind=str(model["kind"]),
        base_url=str(model["base_url"]),
        model=str(model["model"]),
        max_output_tokens=int(model["max_output_tokens"]),
    )


class TeamReviewerService:
    def __init__(
        self,
        store: SqlAlchemyTeamReviewStore,
        target_reader: Callable[[str, str], ReviewTargetView],
        material_reader: SelectionReader | None,
        material_verifier: SelectionVerifier | None,
        model_reader: Callable[[str | None], ModelSnapshot],
        provider: Provider,
        arc_reader: ArcReader | None = None,
    ) -> None:
        self._arc = arc_reader
        self._store = store
        self._target = target_reader
        self._material = material_reader
        self._verify = material_verifier
        self._model = model_reader
        self.provider = provider
        # P3-03: the chapter's latest review application of transferable methods,
        # attached at composition: (project, layer, chapter) -> {"text", ...} | None.
        self.method_reader: Callable[[str, str, str | None], dict[str, Any] | None] | None = None

    # ------------------------------------------------------------------ prepare

    def prepare(self, kind: str, context: RoleContext) -> ReviewRow:
        """Freeze one reviewer request. Reads no other role's result; calls no model."""
        if kind not in ROLE_SOURCES:
            raise TeamReviewConflict(("未知审稿岗位",))
        if context.target_id is None:
            raise TeamReviewConflict(("审阅岗位需要审稿对象",))
        target = self._target(context.chapter_id, context.target_id)
        if target.status != "current":
            raise TeamReviewConflict(("审稿对象已改变，不再是当前稿", *target.reasons))
        scene = None if target.scene_target is None else target.scene_target.target()
        material: list[dict[str, Any]] = []
        facts_text = ""
        fact_ids: list[str] = []
        manifest: dict[str, Any] | None = None
        if self._material is not None:
            selected = self._material(SelectionRequest(context.chapter_id, "reviewer", scene))
            manifest = asdict(selected.manifest)
            wanted = ROLE_SOURCES[kind]
            for source in selected.lead_sources:
                if source.source in wanted and source.text and source.omitted_reason is None:
                    material.append(
                        {
                            "source": source.source,
                            "text": source.text,
                            "references": [list(item) for item in source.references],
                        }
                    )
            memory = selected.memory_source
            if (
                ROLE_FACTS[kind]
                and memory is not None
                and memory.text
                and memory.omitted_reason is None
            ):
                facts_text = memory.text
                fact_ids = list(dict.fromkeys(str(item[0]) for item in memory.references))
        if kind in ARC_KINDS and self._arc is not None:
            # P2-05: the book/volume plan (P1-06), layered summaries (P1-07) and the
            # volume's chapter outline, as saved by the author; nothing is generated.
            scope = "volume" if kind == "volume_review" else "chapter"
            material.extend(self._arc(context.chapter_id, scope))
        if self.method_reader is not None:
            methods = self.method_reader(target.project_id, "review", context.chapter_id)
            if methods is not None:
                material.append(
                    {
                        "source": "transferable_methods",
                        "text": methods["text"],
                        "references": [list(item) for item in methods["references"]],
                    }
                )
        size = sum(len(item["text"]) for item in material) + len(facts_text)
        if size > MAX_MATERIAL:
            raise TeamReviewConflict(
                (
                    f"评审资料 {size} 字超出上限 {MAX_MATERIAL} 字，请拆分场景或排除部分资料后重新准备",
                )
            )
        stats: list[dict[str, Any]] = []
        if kind == "language_narrative":
            previous = "".join(
                item["text"] for item in material if item["source"] == "previous_chapter"
            )
            stats = structure_stats(target.text, previous)
        now = _now()
        row = ReviewRow(
            id=str(uuid4()),
            project_id=target.project_id,
            chapter_id=context.chapter_id,
            kind=kind,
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
                "scene_goal": None if scene is None else scene.prompt_text(),
                "material": material,
                "facts_text": facts_text,
                "fact_ids": fact_ids,
                "manifest": manifest,
                "stats": stats,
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
                "pieces": [
                    {"label": piece.label, "start": piece.start, "end": piece.end}
                    for piece in target.pieces
                ],
                "protected_excerpts": target.protected,
                "protection_note": target.protection_note,
            },
            "context_before": target.context.before,
            "context_after": target.context.after,
        }
        if payload.get("scene_goal"):
            data["scene_goal"] = payload["scene_goal"]
        if payload["material"]:
            data["story_material"] = "".join(
                f"\n[{SOURCE_LABELS.get(item['source'], item['source'])}]\n{item['text']}"
                for item in payload["material"]
            )
        if ROLE_FACTS[row.kind]:
            data["confirmed_facts"] = payload["facts_text"]
            data["confirmed_fact_ids"] = payload["fact_ids"]
        if row.kind == "language_narrative":
            data["structure_stats"] = {"note": STATS_NOTE, "lines": payload["stats"]}
        system = (
            COMMON_PROMPT.format(label=LABELS[row.kind], aspects="、".join(ASPECTS[row.kind]))
            + ROLE_PROMPTS[row.kind]
            + (ARC_PROMPT if row.kind in ARC_KINDS else "")
        )
        return (
            GenerationMessage("system", system),
            GenerationMessage("user", json.dumps(data, ensure_ascii=False)),
        )

    def _current(self, row: ReviewRow) -> tuple[bool, str | None]:
        target = row.payload["target"]
        try:
            view = self._target(row.chapter_id, target["id"])
        except DomainError:
            return False, "审稿对象已不可读取"
        if view.status == "current" and view.fingerprint == target["fingerprint"]:
            return True, None
        return False, "; ".join(view.reasons) or "审稿对象已改变"

    def _save(self, row: ReviewRow, **changes: Any) -> ReviewRow:
        expected = row.version
        row.payload.update(changes)
        row.version += 1
        row.updated_at = _now()
        return self._store.save(row, expected)

    @staticmethod
    def _handles(kind: str) -> bool:
        return kind in ROLE_SOURCES

    def send(self, chapter_id: str, review_id: str, cloud_consent: bool) -> ReviewRow:
        row = self._store.get(chapter_id, review_id)
        if not self._handles(row.kind):
            raise TeamReviewNotFound
        if row.payload["status"] != "ready" or row.payload["attempts"]:
            raise TeamReviewConflict(("每条审阅记录只能发送一次; 请重新准备",))
        model = row.payload["model"]
        if model["kind"] == "cloud" and not cloud_consent:
            raise TeamReviewConflict(("云端模型需要本次同意",))
        current, note = self._current(row)
        if not current:
            raise TeamReviewConflict((note or "审稿对象已改变",))
        if row.payload.get("manifest") is not None and self._verify is not None:
            # P1-04: every selected record must still be the version that was frozen.
            self._verify(chapter_id, SelectionManifest.from_payload(row.payload["manifest"]))

        def unchanged(stored: ReviewRow) -> None:
            if stored.payload["status"] != "ready" or stored.payload["attempts"]:
                raise TeamReviewConflict(("每条审阅记录只能发送一次; 请重新准备",))

        expected = row.version
        row.payload.update(status="running", attempts=1)
        row.version += 1
        row.updated_at = _now()
        row = self._store.save(row, expected, unchanged)
        generated: GeneratedText | None = None
        try:
            with usage_attribution(
                OPERATIONS[row.kind],
                row.id,
                project_id=row.project_id,
                chapter_id=row.chapter_id,
            ):
                generated = self.provider(
                    str(model["id"]), self.messages(row), MAX_OUTPUT, _snapshot(model)
                )
        except DomainError as error:
            self._save(row, status="failed", error=type(error).__name__)
            raise
        except Exception:  # noqa: BLE001 - provider failures persist a safe failure state.
            self._save(row, status="failed", error=AIProviderUnavailable.__name__)
            raise AIProviderUnavailable from None
        text = generated.text
        try:
            result = self._parse(row, text)
        except TeamReviewOutputInvalid:
            self._save(
                row,
                status="failed",
                error=TeamReviewOutputInvalid.__name__,
                raw_reply=text[:MAX_RAW_REPLY],
                raw_reply_truncated=len(text) > MAX_RAW_REPLY,
            )
            raise
        return self._save(row, status="completed", result=result, error=None)

    # ------------------------------------------------------------------ parsing

    def _parse(self, row: ReviewRow, text: str) -> dict[str, Any]:
        if len(text) > MAX_REPLY_CHARACTERS:
            raise TeamReviewOutputInvalid
        arc = row.kind in ARC_KINDS
        try:
            reply: ReviewReply | ArcReviewReply = (
                ArcReviewReply.model_validate_json(text)
                if arc
                else ReviewReply.model_validate_json(text)
            )
        except (ValidationError, ValueError):
            raise TeamReviewOutputInvalid from None
        pacing = reply.pacing if isinstance(reply, ArcReviewReply) else None
        if (reply.verdict == "issues" and not reply.opinions) or (
            reply.verdict == "no_issues" and reply.opinions
        ):
            raise TeamReviewOutputInvalid
        payload = row.payload
        target = payload["target_text"]
        pieces = [TargetPiece.model_validate(item) for item in payload["target"]["pieces"]]
        material = "\n".join(item["text"] for item in payload["material"])
        facts = payload["facts_text"]
        fact_ids = set(payload["fact_ids"])
        stats = "\n".join(str(line["text"]) for line in payload["stats"])
        opinions: list[dict[str, Any]] = []
        for opinion in reply.opinions:
            count = target.count(opinion.quote)
            if not count or (opinion.occurrence is not None and opinion.occurrence > count):
                raise TeamReviewOutputInvalid
            if opinion.aspect not in ASPECTS[row.kind]:
                raise TeamReviewOutputInvalid
            for evidence in opinion.evidence:
                quote = evidence.quote
                if evidence.kind == "text":
                    valid = quote is not None and quote != "" and quote in target
                elif evidence.kind == "material":
                    valid = (
                        quote is not None and quote != "" and (quote in material or quote in facts)
                    )
                elif evidence.kind == "fact":
                    valid = evidence.fact_id is not None and evidence.fact_id in fact_ids
                else:
                    valid = bool(payload["stats"]) and (quote is None or quote in stats)
                if not valid:
                    raise TeamReviewOutputInvalid
            judgement = opinion.judgement
            downgraded = judgement == "certain_conflict" and all(
                item.kind == "stats" for item in opinion.evidence
            )
            if downgraded:
                judgement = "possible_risk"
            locations = locate(target, pieces, opinion.quote)
            if opinion.occurrence is not None:
                locations = [item for item in locations if item.occurrence == opinion.occurrence]
            entry = {
                **opinion.model_dump(),
                "judgement": judgement,
                "model_judgement": opinion.judgement,
                "downgraded": downgraded,
                "downgrade_note": STATS_DOWNGRADE_NOTE if downgraded else None,
                "locations": [item.model_dump() for item in locations],
            }
            if arc:
                _arc_rules(entry, pacing or "unknown")
            opinions.append(entry)
        result: dict[str, Any] = {
            "verdict": reply.verdict,
            "summary": reply.summary,
            "opinions": opinions,
        }
        if pacing is not None:
            result["pacing"] = pacing
        return result

    # ------------------------------------------------------------------ reads

    def record(self, chapter_id: str, review_id: str) -> ReviewRow:
        return self._store.get(chapter_id, review_id)

    def result(self, chapter_id: str, review_id: str) -> RoleResult:
        try:
            row = self._store.get(chapter_id, review_id)
        except TeamReviewNotFound:
            return RoleResult(ref=review_id, state="missing")
        return self._result(row)

    def _result(self, row: ReviewRow) -> RoleResult:
        status = row.payload["status"]
        state = {
            "ready": "ready",
            "running": "running",
            "completed": "completed",
        }.get(status, "failed")
        current, note = self._current(row)
        result = row.payload.get("result")
        findings = None if result is None else self._findings(result)
        summary = "" if result is None else self._summary_of(result)
        return RoleResult(
            ref=row.id,
            state=state,  # type: ignore[arg-type]
            summary=summary,
            findings=findings,
            error=row.payload.get("error"),
            stale=not current,
            stale_note=note,
            model=dict(row.payload["model"]),
            created_at=row.updated_at,
        )

    @staticmethod
    def _findings(result: Mapping[str, Any]) -> int:
        return len(result["opinions"])

    @staticmethod
    def _summary_of(result: Mapping[str, Any]) -> str:
        return f"{VERDICT_LABELS[result['verdict']]} · {len(result['opinions'])} 条意见"

    def reusable(
        self, kind: str, context: RoleContext, model: Mapping[str, str | int]
    ) -> tuple[RoleResult, ...]:
        if context.target_id is None:
            return ()
        found: list[RoleResult] = []
        for row in self._store.list_kind(context.chapter_id, kind):
            if (
                row.payload["status"] != "completed"
                or row.payload["target"]["id"] != context.target_id
                or dict(row.payload["model"]) != dict(model)
            ):
                continue
            result = self._result(row)
            if not result.stale:
                found.append(result)
        return tuple(found)

    def view(self, chapter_id: str, review_id: str) -> TeamReviewView:
        row = self._store.get(chapter_id, review_id)
        if row.kind not in ROLE_SOURCES:
            raise TeamReviewNotFound
        payload = row.payload
        current, note = self._current(row)
        target = payload["target"]
        pieces = [TargetPiece.model_validate(item) for item in target["pieces"]]
        result = payload.get("result")
        opinions = [] if result is None else result["opinions"]
        stats: list[StatsLine] = []
        for line in payload["stats"]:
            locations: list[TargetLocation] = []
            if line["kind"] == "repeated_sentence":
                locations = locate(payload["target_text"], pieces, str(line["text"]))
            stats.append(
                StatsLine(
                    kind=str(line["kind"]),
                    text=str(line["text"]),
                    count=int(line["count"]),
                    locations=locations,
                )
            )
        material = [
            MaterialSummary(
                source=item["source"],
                label=SOURCE_LABELS.get(item["source"], item["source"]),
                characters=len(item["text"]),
                references=len(item["references"]),
            )
            for item in payload["material"]
        ]
        if payload["facts_text"]:
            material.append(
                MaterialSummary(
                    source="story_memory",
                    label=SOURCE_LABELS["story_memory"],
                    characters=len(payload["facts_text"]),
                    references=len(payload["fact_ids"]),
                )
            )
        return TeamReviewView(
            id=row.id,
            chapter_id=row.chapter_id,
            kind=row.kind,
            label=LABELS[row.kind],
            operation=OPERATIONS[row.kind],
            status=payload["status"],
            version=row.version,
            model=dict(payload["model"]),
            target=TargetSummary(
                id=target["id"],
                kind=target["kind"],
                label=f"{KIND_LABELS[target['kind']]}: {target['label']}",
                fingerprint=target["fingerprint"],
                characters=int(payload["target_characters"]),
                pieces=len(pieces),
                stale=not current,
                stale_note=note,
            ),
            material=material,
            fact_ids=list(payload["fact_ids"]),
            stats=stats,
            stats_note=STATS_NOTE if row.kind == "language_narrative" else None,
            verdict=None if result is None else result["verdict"],
            verdict_label=None if result is None else VERDICT_LABELS[result["verdict"]],
            summary=None if result is None else result["summary"],
            opinions=[
                OpinionView(
                    quote=item["quote"],
                    occurrence=item["occurrence"],
                    aspect=item["aspect"],
                    nature=item["nature"],
                    nature_label=NATURE_LABELS[item["nature"]],
                    judgement=item["judgement"],
                    judgement_label=JUDGEMENT_LABELS[item["judgement"]],
                    evidence=[
                        EvidenceView(
                            kind=evidence["kind"],
                            quote=evidence.get("quote"),
                            fact_id=evidence.get("fact_id"),
                        )
                        for evidence in item["evidence"]
                    ],
                    impact=item["impact"],
                    suggestion=item["suggestion"],
                    disposition=item["disposition"],
                    disposition_label=DISPOSITION_LABELS[item["disposition"]],
                    uncertainty=item["uncertainty"],
                    uncertainty_note=item["uncertainty_note"],
                    downgraded=bool(item["downgraded"]),
                    downgrade_note=item.get("downgrade_note"),
                    locations=[TargetLocation.model_validate(loc) for loc in item["locations"]],
                    assumption=bool(item.get("assumption", False)),
                    assumption_note=str(item.get("assumption_note", "")),
                    notes=list(item.get("notes", [])),
                )
                for item in opinions
            ],
            pacing=None if result is None else result.get("pacing"),
            pacing_label=(
                None
                if result is None or result.get("pacing") is None
                else PACING_LABELS[result["pacing"]]
            ),
            error=payload.get("error"),
            raw_reply=payload.get("raw_reply"),
            raw_reply_truncated=bool(payload.get("raw_reply_truncated")),
            independence_note=(
                "本岗准备与发送时未读取其他岗位的意见; 同一模型的多次回答不是独立专家共识。"
            ),
            note="意见只是记录，不代表通过或否决; 是否修改正文或事实由作者决定。",
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    # ------------------------------------------------------------------ recovery

    def recover(self) -> int:
        """Mark requests left in flight by an earlier process as interrupted; never resends."""
        count = 0
        for row in self._store.running():
            self._save(
                row,
                status="interrupted",
                error="Interrupted",
            )
            count += 1
        return count


def _arc_rules(item: dict[str, Any], pacing: str) -> None:
    """P2-05 chapter/volume rules the server enforces whatever the model replied."""
    notes: list[str] = []
    words = " ".join(str(item.get(key, "")) for key in ("impact", "suggestion", "uncertainty_note"))
    if not item.get("assumption") and (
        item["aspect"] == "追读理由" or any(word in words for word in ASSUMPTION_WORDS)
    ):
        item["assumption"] = True
        item["assumption_note"] = item.get("assumption_note") or ASSUMPTION_NOTE
        notes.append(ASSUMPTION_NOTE)
    if item.get("assumption") and item["judgement"] == "certain_conflict":
        item["judgement"] = "possible_risk"
        notes.append(ASSUMPTION_DOWNGRADE_NOTE)
    if (
        pacing in QUIET_PACING
        and (
            item["aspect"] in QUIET_ASPECTS
            or any(word in str(item.get("suggestion", "")) for word in QUIET_DEMANDS)
        )
        and item["judgement"] != "aesthetic"
    ):
        item["judgement"] = "aesthetic"
        notes.append(QUIET_NOTE)
    item["notes"] = notes


class ReviewerRole:
    """A single reviewer role (P2-04 three reviewers, P2-05 chapter/volume reviews)."""

    def __init__(self, kind: str, service: TeamReviewerService) -> None:
        descriptions = {
            "character_causality": "查动机、利益、选择、代价与因果",
            "continuity": "查时间、位置、资源、关系、认知与信息传播",
            "language_narrative": "查口吻、节奏、视角、套话、解释过度、重复与跨章句式",
            "chapter_review": "章末按需查开篇承诺、推进、张弛、高潮代价、伏笔、追读理由与套路",
            "volume_review": "卷末按需查开篇承诺、推进、张弛、高潮代价、伏笔、追读理由与套路",
        }
        self.spec = RoleSpec(kind=kind, label=LABELS[kind], description=descriptions[kind])
        self._service = service

    def prepare(self, context: RoleContext) -> PreparedCall:
        # Only the target, chapter and profile are read: never ``context.dependencies``.
        row = self._service.prepare(self.spec.kind, context)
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
        return self._service.reusable(self.spec.kind, context, model)
