"""P3-02 longform mechanics over the P3-01 reference library.

An analysis asks one question over chapter ranges ("scopes") of one or more reference
works: trace one work's mechanism chains (optionally around a focus chapter, e.g. "why
does this chapter make readers want the next one"), compare how different works handle
the same problem, or compare a part of one work the author labels as working with one
labelled as failing. One request per run goes through the shared metered provider under
the existing ``reference_analysis`` operation with the analysis id as task id (pre-send
estimate, strict budget, cloud consent). The reply is validated strictly; a failed run
is recorded once with its raw reply and never retried automatically.

The view derives page-turn evidence (previous / focus / next chapter), evidence gaps
(missing chain stages, segments left out, chapters without evidence) and comparisons
locally from the stored rows; it never claims real reader retention or intent.
"""

from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any, Protocol

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot, WorkflowProvider
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.usage.attribution import usage_attribution
from aiwebnovel.usage.budget import BudgetRefused, input_tokens_upper
from aiwebnovel.usage.budget_service import UsageBudgetService
from aiwebnovel.writing_studio.application.library import (
    LibraryConflict,
    LibraryConsentRequired,
    LibraryInputInvalid,
    Segment,
    locate,
    select_segments,
)
from aiwebnovel.writing_studio.application.mechanism import (
    CONCLUSION_FIELDS,
    MAX_REQUEST_CHARS,
    MAX_SCOPES,
    MECHANISM_OUTPUT_LIMIT,
    MODES,
    OUTCOMES,
    SCOPE_KEYS,
    STAGES,
    MechanismResult,
    Tagged,
    mechanism_messages,
    parse_mechanism,
    prioritize,
)

Payload = dict[str, Any]
EPISTEMIC_NOTICE = (
    "文本观察可回到原句\uff1b解释假设、替代解释与预期读者反应都是基于文本的假设，"
    "不代表真实读者留存或作者本意。"
)
FIELD_LABELS = {
    "text_observation": "文本观察",
    "interpretive_hypothesis": "解释假设",
    "alternative_explanation": "替代解释",
    "counterexample": "反例",
    "expected_reader_response": "预期读者反应\uff08假设\uff09",
}
FIELD_KINDS = {
    "text_observation": "observation",
    "interpretive_hypothesis": "hypothesis",
    "alternative_explanation": "hypothesis",
    "counterexample": "observation",
    "expected_reader_response": "hypothesis",
}


class SegmentSource(Protocol):
    def get_work(self, project_id: str, work_id: str) -> Payload: ...
    def segments(self, work_id: str, material: int) -> tuple[tuple[str, Segment], ...]: ...


class MechanismStore(Protocol):
    def create(self, project_id: str, payload: Payload) -> Payload: ...
    def get(self, project_id: str, analysis_id: str) -> Payload: ...
    def list_all(self, project_id: str) -> tuple[Payload, ...]: ...
    def mutate(
        self,
        project_id: str,
        analysis_id: str,
        expected_version: int | None,
        change: Callable[[Payload], Payload],
        *,
        attempt: int | None = None,
        links: list[Payload] | None = None,
        conclusions: list[Payload] | None = None,
    ) -> Payload: ...
    def links(self, analysis_id: str, attempt: int) -> tuple[Payload, ...]: ...
    def conclusions(self, analysis_id: str, attempt: int) -> tuple[Payload, ...]: ...
    def interrupted(self) -> tuple[tuple[str, str], ...]: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _label(segment: Segment) -> str:
    part = f"(第{segment.part}部分)" if segment.part > 1 else ""
    return f"第{segment.chapter_index}章「{segment.chapter_title}」 场景{segment.scene_index}{part}"


def _bound(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 1:
        raise LibraryInputInvalid
    return value


class ReferenceMechanismService:
    def __init__(
        self,
        store: MechanismStore,
        library: SegmentSource,
        provider: WorkflowProvider,
        model_reader: Callable[[str | None], ModelSnapshot],
        budgets: UsageBudgetService,
    ) -> None:
        self._store = store
        self._library = library
        self._provider = provider
        self._models = model_reader
        self._budgets = budgets

    # ================================================================ create
    def create(
        self,
        project_id: str,
        *,
        question: str,
        mode: str,
        profile_id: str,
        scopes: list[Payload],
        focus_chapter: int | None = None,
    ) -> Payload:
        project_id = str(ProjectId.parse(project_id))
        if type(question) is not str or not 2 <= len(question.strip()) <= 300:
            raise LibraryInputInvalid
        if mode not in MODES or not isinstance(scopes, list) or not 1 <= len(scopes) <= MAX_SCOPES:
            raise LibraryInputInvalid
        focus = _bound(focus_chapter)
        prepared: list[Payload] = []
        for key, raw in zip(SCOPE_KEYS, scopes, strict=False):
            work_id = raw.get("work_id")
            low, high = _bound(raw.get("chapter_from")), _bound(raw.get("chapter_to"))
            outcome = raw.get("outcome")
            if type(work_id) is not str or (low is not None and high is not None and low > high):
                raise LibraryInputInvalid
            if outcome is not None and (mode != "compare_outcomes" or outcome not in OUTCOMES):
                raise LibraryInputInvalid
            work = self._library.get_work(project_id, work_id)
            if work["current_material"] is None:
                raise LibraryConflict
            prepared.append(
                {
                    "key": key,
                    "work_id": work_id,
                    "work_title": work["title"],
                    "material_number": work["current_material"],
                    "chapter_from": low,
                    "chapter_to": high,
                    "role": "focus" if key == "A" else "comparison",
                    "outcome": outcome,
                }
            )
        works = {scope["work_id"] for scope in prepared}
        if mode == "compare_works" and (len(prepared) < 2 or len(works) < 2):
            raise LibraryInputInvalid
        if mode == "compare_outcomes" and (
            len(prepared) != 2
            or len(works) != 1
            or {scope["outcome"] for scope in prepared} != set(OUTCOMES)
        ):
            raise LibraryInputInvalid
        first = prepared[0]
        if focus is not None and (
            (first["chapter_from"] is not None and focus < first["chapter_from"])
            or (first["chapter_to"] is not None and focus > first["chapter_to"])
        ):
            raise LibraryInputInvalid
        selection = self._select(prepared, focus)
        model = self._models(profile_id)
        payload = {
            "question": question.strip(),
            "mode": mode,
            "focus_chapter": focus,
            "scopes": prepared,
            "selection": selection,
            "model_snapshot": asdict(model),
            "attempts": [],
            "current_attempt": None,
            "in_flight": None,
            "last_error": None,
        }
        return self.view(self._store.create(project_id, payload))

    def _select(self, scopes: list[Payload], focus: int | None) -> list[Payload]:
        share = MAX_REQUEST_CHARS // len(scopes)
        selection: list[Payload] = []
        for scope in scopes:
            segments = self._library.segments(scope["work_id"], scope["material_number"])
            ids = {segment.ordinal: identifier for identifier, segment in segments}
            chosen = [
                segment
                for segment, _ in select_segments(
                    tuple(segment for _, segment in segments),
                    chapter_from=scope["chapter_from"],
                    chapter_to=scope["chapter_to"],
                    keywords=(),
                )
            ]
            if not chosen:
                raise LibraryInputInvalid
            order = prioritize(
                [(i, s.chapter_index, s.ordinal) for i, s in enumerate(chosen)],
                focus if scope["key"] == "A" else None,
            )
            included: set[int] = set()
            used = 0
            for index in order:
                size = chosen[index].end - chosen[index].start
                if used + size <= share:
                    included.add(index)
                    used += size
            for index, segment in enumerate(chosen):
                selection.append(
                    {
                        "scope": scope["key"],
                        "segment_id": ids[segment.ordinal],
                        "ordinal": segment.ordinal,
                        "chapter_index": segment.chapter_index,
                        "content_hash": segment.content_hash,
                        "label": _label(segment),
                        "included": index in included,
                        "reason": None if index in included else "超出单次分析上限，未发送",
                    }
                )
        return selection

    # ================================================================ read
    def list_all(self, project_id: str) -> list[Payload]:
        return [
            self._summary(item) for item in self._store.list_all(str(ProjectId.parse(project_id)))
        ]

    def get(self, project_id: str, analysis_id: str) -> Payload:
        return self.view(self._store.get(str(ProjectId.parse(project_id)), analysis_id))

    def _summary(self, analysis: Payload) -> Payload:
        return {
            key: analysis[key]
            for key in (
                "id",
                "version",
                "question",
                "mode",
                "focus_chapter",
                "current_attempt",
                "last_error",
                "created_at",
                "updated_at",
            )
        }

    def _tagged(self, analysis: Payload) -> list[Tagged]:
        materials = {scope["key"]: scope for scope in analysis["scopes"]}
        cache: dict[str, dict[str, Segment]] = {}
        tagged: list[Tagged] = []
        for item in analysis["selection"]:
            if not item["included"]:
                continue
            scope = materials[item["scope"]]
            if scope["key"] not in cache:
                cache[scope["key"]] = dict(
                    self._library.segments(scope["work_id"], scope["material_number"])
                )
            tagged.append(
                Tagged(
                    f"S{len(tagged) + 1}",
                    item["scope"],
                    item["segment_id"],
                    cache[scope["key"]][item["segment_id"]],
                )
            )
        return tagged

    def _messages(self, analysis: Payload) -> tuple[list[Tagged], tuple[GenerationMessage, ...]]:
        tagged = self._tagged(analysis)
        return tagged, mechanism_messages(
            analysis["question"],
            analysis["mode"],
            analysis["focus_chapter"],
            analysis["scopes"],
            tagged,
        )

    # ================================================================ run
    def estimate(self, project_id: str, analysis_id: str) -> Payload:
        analysis = self._store.get(str(ProjectId.parse(project_id)), analysis_id)
        model = ModelSnapshot(**analysis["model_snapshot"])
        _, messages = self._messages(analysis)
        estimate = self._budgets.estimate(
            project_id=analysis["project_id"],
            chapter_id=None,
            task_id=analysis["id"],
            profile_id=model.id,
            messages=messages,
        )
        return {
            "next": estimate.model_dump(mode="json"),
            "input_tokens_upper": input_tokens_upper(messages),
            "output_tokens_upper": model.max_output_tokens,
            "segments_sent": sum(1 for i in analysis["selection"] if i["included"]),
            "segments_left_out": sum(1 for i in analysis["selection"] if not i["included"]),
        }

    def run(
        self, project_id: str, analysis_id: str, *, expected_version: int, cloud_consent: bool
    ) -> Payload:
        project_id = str(ProjectId.parse(project_id))
        analysis = self._store.get(project_id, analysis_id)
        model = ModelSnapshot(**analysis["model_snapshot"])
        if model.kind == "cloud" and cloud_consent is not True:
            raise LibraryConsentRequired
        if type(expected_version) is not int or analysis["version"] != expected_version:
            raise LibraryConflict
        if analysis["in_flight"]:
            raise LibraryConflict
        tagged, messages = self._messages(analysis)
        attempt = len(analysis["attempts"]) + 1

        def claim(payload: Payload) -> Payload:
            if payload["in_flight"]:
                raise LibraryConflict
            return {
                **payload,
                "last_error": None,
                "in_flight": {"attempt": attempt, "started_at": _now()},
            }

        self._store.mutate(project_id, analysis_id, expected_version, claim)
        try:
            with usage_attribution(
                "reference_analysis",
                analysis_id,
                project_id=project_id,
                input_upper=input_tokens_upper(messages),
            ):
                generated = self._provider(model.id, messages, MECHANISM_OUTPUT_LIMIT, model)
        except BudgetRefused:
            self._store.mutate(
                project_id,
                analysis_id,
                None,
                lambda p: {**p, "in_flight": None, "last_error": "BudgetRefused"},
            )
            raise
        except Exception as error:  # noqa: BLE001 - recorded once as a failed attempt.
            code = (
                type(error).__name__ if isinstance(error, DomainError) else "AIProviderUnavailable"
            )
            return self.view(self._fail(project_id, analysis_id, attempt, code, None))
        try:
            result = parse_mechanism(generated.text, tagged, analysis["mode"])
        except DomainError as error:
            return self.view(
                self._fail(
                    project_id, analysis_id, attempt, type(error).__name__, generated.text[:20_000]
                )
            )
        return self.view(self._succeed(project_id, analysis_id, attempt, tagged, result, analysis))

    def _fail(
        self, project_id: str, analysis_id: str, attempt: int, error: str, raw: str | None
    ) -> Payload:
        def change(payload: Payload) -> Payload:
            entry = {
                "attempt": attempt,
                "status": "failed",
                "error": error,
                "raw_reply": raw,
                "created_at": _now(),
            }
            return {
                **payload,
                "attempts": [*payload["attempts"], entry],
                "in_flight": None,
                "last_error": error,
            }

        return self._store.mutate(project_id, analysis_id, None, change)

    def _succeed(
        self,
        project_id: str,
        analysis_id: str,
        attempt: int,
        tagged: list[Tagged],
        result: MechanismResult,
        analysis: Payload,
    ) -> Payload:
        by_tag = {item.tag: item for item in tagged}
        materials = {scope["key"]: scope for scope in analysis["scopes"]}

        def where(ref: str) -> Payload:
            tag, key = ref.split(":", 1)
            item = by_tag[tag]
            scope = materials[item.scope]
            located = locate(item.segment, item.segment_id, scope["material_number"], key)
            return {**located, "ref": ref, "scope": item.scope, "work_id": scope["work_id"]}

        links: list[Payload] = []
        for chain in result.chains:
            for ordinal, link in enumerate(chain.links, 1):
                evidence = [where(ref) for ref in link.evidence]
                links.append(
                    {
                        "chain_key": chain.key,
                        "ordinal": ordinal,
                        "stage": link.stage,
                        "scope_key": chain.scope,
                        "chapter_index": min(e["chapter_index"] for e in evidence),
                        "evidence": evidence,
                    }
                )
        conclusions = [
            {
                "ordinal": ordinal,
                "chain_key": conclusion.chain,
                "scopes": list(conclusion.scopes),
                **{name: getattr(conclusion, name) for name in CONCLUSION_FIELDS},
                "evidence": [where(ref) for ref in conclusion.evidence],
                "counter_evidence": [where(ref) for ref in conclusion.counter_evidence],
            }
            for ordinal, conclusion in enumerate(result.conclusions, 1)
        ]

        def change(payload: Payload) -> Payload:
            entry = {
                "attempt": attempt,
                "status": "done",
                "error": None,
                "raw_reply": None,
                "created_at": _now(),
                "chains": [
                    {"key": c.key, "scope": c.scope, "label": c.label} for c in result.chains
                ],
                "tags": {item.tag: item.segment_id for item in tagged},
            }
            return {
                **payload,
                "attempts": [*payload["attempts"], entry],
                "current_attempt": attempt,
                "in_flight": None,
                "last_error": None,
            }

        return self._store.mutate(
            project_id,
            analysis_id,
            None,
            change,
            attempt=attempt,
            links=links,
            conclusions=conclusions,
        )

    def recover_interrupted(self) -> None:
        """A request left in flight by a restart is recorded as failed, never resent."""
        for project_id, analysis_id in self._store.interrupted():
            try:
                analysis = self._store.get(project_id, analysis_id)
            except DomainError:
                continue
            flight = analysis["in_flight"]
            if flight:
                self._fail(project_id, analysis_id, flight["attempt"], "Interrupted", None)

    # ================================================================ view
    def view(self, analysis: Payload) -> Payload:
        view = {
            **self._summary(analysis),
            "scopes": analysis["scopes"],
            "model_snapshot": analysis["model_snapshot"],
            "in_flight": analysis["in_flight"],
            "attempts": analysis["attempts"],
            "selection": analysis["selection"],
            "epistemic_notice": EPISTEMIC_NOTICE,
            "field_labels": FIELD_LABELS,
            "stages": list(STAGES),
            "result": None,
        }
        attempt = analysis["current_attempt"]
        if attempt is None:
            view["gaps"] = self._gaps(analysis, [], [], [])
            view["page_turn"] = self._page_turn(analysis, [], [])
            return view
        entry = next(a for a in analysis["attempts"] if a["attempt"] == attempt)
        links = list(self._store.links(analysis["id"], attempt))
        stored = list(self._store.conclusions(analysis["id"], attempt))
        chains = []
        for meta in entry["chains"]:
            own = [link for link in links if link["chain_key"] == meta["key"]]
            chapters = sorted({e["chapter_index"] for link in own for e in link["evidence"]})
            stages = [link["stage"] for link in own]
            chains.append(
                {
                    **meta,
                    "links": own,
                    "chapters": chapters,
                    "cross_chapter": len(chapters) > 1,
                    "starts_at": own[0]["stage"] if own else None,
                    "pays_off_at": next(
                        (link["chapter_index"] for link in own if link["stage"] == "兑现"), None
                    ),
                    "stages_present": list(dict.fromkeys(stages)),
                    "missing_stages": [stage for stage in STAGES if stage not in stages],
                }
            )
        conclusions = [
            {
                # P3-03 drafts a transferable method from a conclusion by this id.
                "id": item["id"],
                "ordinal": item["ordinal"],
                "chain": item["chain_key"],
                "scopes": item["scopes"],
                "parts": {
                    name: {
                        "label": FIELD_LABELS[name],
                        "kind": FIELD_KINDS[name],
                        "text": item[name],
                    }
                    for name in CONCLUSION_FIELDS
                },
                "evidence": item["evidence"],
                "counter_evidence": item["counter_evidence"],
            }
            for item in stored
        ]
        view["result"] = {
            "attempt": attempt,
            "chains": chains,
            "conclusions": conclusions,
            "comparisons": self._comparisons(analysis, conclusions),
        }
        view["gaps"] = self._gaps(analysis, chains, conclusions, links)
        view["page_turn"] = self._page_turn(analysis, links, conclusions)
        return view

    def _comparisons(self, analysis: Payload, conclusions: list[Payload]) -> list[Payload]:
        if analysis["mode"] == "chain":
            return []
        scopes = {scope["key"]: scope for scope in analysis["scopes"]}
        result = []
        for item in conclusions:
            sides = sorted({e["scope"] for e in item["evidence"]})
            if len(sides) < 2:
                continue
            result.append(
                {
                    "conclusion": item["ordinal"],
                    "sides": [
                        {
                            "scope": key,
                            "work_title": scopes[key]["work_title"],
                            "outcome": scopes[key]["outcome"],
                            "outcome_label": {
                                "worked": "作者标注\uff1a成功段落",
                                "failed": "作者标注\uff1a失效段落",
                            }.get(scopes[key]["outcome"] or ""),
                            "evidence": [e for e in item["evidence"] if e["scope"] == key],
                        }
                        for key in sides
                    ],
                }
            )
        return result

    def _page_turn(
        self, analysis: Payload, links: list[Payload], conclusions: list[Payload]
    ) -> Payload | None:
        focus = analysis["focus_chapter"]
        if focus is None:
            return None
        evidence = [e for link in links for e in link["evidence"] if e["scope"] == "A"] + [
            e for item in conclusions for e in item["evidence"] if e["scope"] == "A"
        ]
        unique: dict[tuple[str, str], Payload] = {}
        for item in evidence:
            unique.setdefault((item["segment_id"], item["key"]), item)
        located = sorted(unique.values(), key=lambda e: (e["chapter_index"], e["start"]))
        prior = [e for e in located if e["chapter_index"] < focus]
        here = [e for e in located if e["chapter_index"] == focus]
        after = [e for e in located if e["chapter_index"] > focus]
        missing = []
        if not prior:
            missing.append("缺少前章证据")
        if not here:
            missing.append("缺少本章证据")
        if not after:
            missing.append("缺少后章证据")
        return {
            "focus_chapter": focus,
            "prior": prior,
            "focus": here,
            "next": after,
            "answerable": not missing,
            "missing": missing,
        }

    def _gaps(
        self,
        analysis: Payload,
        chains: list[Payload],
        conclusions: list[Payload],
        links: list[Payload],
    ) -> Payload:
        selection = analysis["selection"]
        cited = {(e["scope"], e["chapter_index"]) for link in links for e in link["evidence"]} | {
            (e["scope"], e["chapter_index"]) for c in conclusions for e in c["evidence"]
        }
        chapters_without: list[Payload] = []
        if analysis["current_attempt"] is not None:
            seen: set[tuple[str, int]] = set()
            for item in selection:
                pair = (item["scope"], item["chapter_index"])
                if pair in seen or pair in cited:
                    continue
                seen.add(pair)
                chapters_without.append({"scope": item["scope"], "chapter_index": pair[1]})
        neighbours: list[Payload] = []
        focus = analysis["focus_chapter"]
        if focus is not None:
            chapters = {
                i["chapter_index"] for i in selection if i["scope"] == "A" and i["included"]
            }
            for chapter, label in ((focus - 1, "前一章"), (focus + 1, "后一章")):
                if chapter >= 1 and chapter not in chapters:
                    neighbours.append(
                        {
                            "chapter_index": chapter,
                            "message": f"{label}\uff08第{chapter}章\uff09未在分析材料中",
                        }
                    )
        return {
            "missing_stages": [
                {"chain": c["key"], "label": c["label"], "stages": c["missing_stages"]}
                for c in chains
                if c["missing_stages"]
            ],
            "unanalyzed_segments": [
                {
                    "scope": i["scope"],
                    "segment_id": i["segment_id"],
                    "chapter_index": i["chapter_index"],
                    "label": i["label"],
                    "reason": i["reason"]
                    if not i["included"]
                    else ("尚未成功分析" if analysis["current_attempt"] is None else None),
                }
                for i in selection
                if not i["included"] or analysis["current_attempt"] is None
            ],
            "chapters_without_evidence": chapters_without,
            "missing_neighbour_chapters": neighbours,
            "counterexamples_without_evidence": [
                c["ordinal"] for c in conclusions if not c["counter_evidence"]
            ],
            "failed_attempts": [
                {"attempt": a["attempt"], "error": a["error"]}
                for a in analysis["attempts"]
                if a["status"] == "failed"
            ],
        }
