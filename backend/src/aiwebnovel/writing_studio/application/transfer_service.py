"""P3-03: turn P3-02 findings into author-confirmed, versioned, transferable methods.

No model is called here. A candidate drafted from a P3-02 conclusion is pre-filled only
from that conclusion (its hypothesis as purpose, its evidence and counterexample as the
examples) and stays unusable until the author completes every field and confirms it.
Using methods records an application per layer (plot planning, drafting, review) with
each method's match reason; the request block holds only abstract fields and passes the
P3-01 reference boundary before it is stored.
"""

from collections.abc import Callable
from typing import Any, Protocol

from aiwebnovel.ai_writing.application.models import GenerationMessage, MethodSource
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.writing_studio.application.transfer import (
    LAYER_LABELS,
    MAX_CHOSEN,
    MethodConflict,
    MethodInputInvalid,
    MethodNotApplicable,
    MethodNotFound,
    abstract_text,
    as_writing_rule,
    clean_fields,
    clean_situation,
    match,
    missing_fields,
    request_block,
    require_complete,
)

Payload = dict[str, Any]
Guard = Callable[[tuple[GenerationMessage, ...]], None]
ChapterProject = Callable[[str], str]
EVIDENCE_KEYS = (
    "ref",
    "work_id",
    "segment_id",
    "chapter_index",
    "chapter_title",
    "paragraph_index",
    "sentence_index",
    "start",
    "end",
    "text",
)
CONCLUSION_PARTS = (
    "text_observation",
    "interpretive_hypothesis",
    "alternative_explanation",
    "counterexample",
    "expected_reader_response",
)


class TransferStore(Protocol):
    def create(self, project_id: str, draft: Payload) -> Payload: ...
    def get(self, project_id: str, method_id: str) -> Payload: ...
    def list_all(self, project_id: str) -> tuple[Payload, ...]: ...
    def change(
        self,
        project_id: str,
        method_id: str,
        expected_version: int,
        *,
        status: str | None = None,
        draft: Payload | None = None,
        new_version: Payload | None = None,
    ) -> Payload: ...
    def version(self, project_id: str, version_id: str) -> tuple[Payload, str]: ...
    def conclusion(self, project_id: str, conclusion_id: str) -> Payload: ...
    def add_application(self, project_id: str, payload: Payload) -> Payload: ...
    def applications(
        self, project_id: str, layer: str | None = None, chapter_id: str | None = None
    ) -> tuple[Payload, ...]: ...


def _evidence(items: list[Payload]) -> list[Payload]:
    return [{key: item.get(key) for key in EVIDENCE_KEYS} for item in items]


def _snapshot(conclusion: Payload) -> Payload:
    return {
        "kind": "mechanism",
        "conclusion_id": conclusion["conclusion_id"],
        "analysis_id": conclusion["analysis_id"],
        "question": conclusion["question"],
        **{part: conclusion[part] for part in CONCLUSION_PARTS},
        "evidence": _evidence(conclusion["evidence"]),
        "counter_evidence": _evidence(conclusion["counter_evidence"]),
    }


class TransferableMethodService:
    def __init__(
        self,
        store: TransferStore,
        guard: Guard | None = None,
        chapter_project: ChapterProject | None = None,
    ) -> None:
        self._store = store
        self.guard = guard
        self._chapter_project = chapter_project

    # ------------------------------------------------------------------ views

    def _resolve(self, project_id: str, sources: list[Payload]) -> list[Payload]:
        resolved: list[Payload] = []
        for source in sources:
            if source["kind"] != "mechanism":
                resolved.append(dict(source))
                continue
            try:
                resolved.append(
                    _snapshot(self._store.conclusion(project_id, source["conclusion_id"]))
                )
            except MethodNotFound:
                resolved.append({**source, "missing": True})
        return resolved

    def _view(self, project_id: str, method: Payload) -> Payload:
        versions = method["versions"]
        current = next(
            (item for item in versions if item["number"] == method["current_number"]), None
        )
        draft = method["draft"]
        return {
            **{key: method[key] for key in ("id", "status", "version", "current_number")},
            "created_at": method["created_at"],
            "updated_at": method["updated_at"],
            "usable": method["status"] == "active" and current is not None,
            "draft": {**draft, "sources": self._resolve(project_id, draft["sources"])},
            "missing": missing_fields(draft),
            "current": current,
            "versions": versions,
            "rule_preview": None
            if current is None
            else {
                "name": (rule := as_writing_rule(current["fields"])).name,
                "instruction": rule.instruction,
                "applies_to": rule.applies_to,
                "excludes": rule.excludes,
            },
        }

    def list_all(self, project_id: str) -> list[Payload]:
        return [self._view(project_id, item) for item in self._store.list_all(project_id)]

    def get(self, project_id: str, method_id: str) -> Payload:
        return self._view(project_id, self._store.get(project_id, method_id))

    # ------------------------------------------------------------------ candidates

    def _check_sources(self, project_id: str, fields: Payload) -> None:
        for source in fields["sources"]:
            if source["kind"] == "mechanism":
                self._store.conclusion(project_id, source["conclusion_id"])

    def create(self, project_id: str, raw: Payload) -> Payload:
        fields = clean_fields(raw)
        self._check_sources(project_id, fields)
        return self._view(project_id, self._store.create(project_id, fields))

    def draft_from_conclusion(self, project_id: str, conclusion_id: str) -> Payload:
        """Pre-fill a candidate from one P3-02 conclusion; the author completes the rest."""
        conclusion = self._store.conclusion(project_id, conclusion_id)
        evidence = conclusion["evidence"]
        counter = conclusion["counter_evidence"]
        fields = clean_fields(
            {
                "purpose": conclusion["interpretive_hypothesis"][:300],
                "positive_example": "".join(item["text"] for item in evidence)[:600],
                "negative_example": (
                    "".join(item["text"] for item in counter)
                    if counter
                    else conclusion["counterexample"]
                )[:600],
                "sources": [{"kind": "mechanism", "conclusion_id": conclusion_id}],
            }
        )
        return self._view(project_id, self._store.create(project_id, fields))

    def edit(self, project_id: str, method_id: str, expected_version: int, raw: Payload) -> Payload:
        """Edit the draft only; confirmed versions are immutable."""
        fields = clean_fields(raw)
        self._check_sources(project_id, fields)
        return self._view(
            project_id, self._store.change(project_id, method_id, expected_version, draft=fields)
        )

    def confirm(
        self, project_id: str, method_id: str, expected_version: int, confirmed: bool
    ) -> Payload:
        if confirmed is not True:
            raise MethodInputInvalid
        method = self._store.get(project_id, method_id)
        if method["version"] != expected_version:
            raise MethodConflict
        fields = clean_fields(method["draft"])
        require_complete(fields)
        sources = []
        for source in fields["sources"]:
            if source["kind"] == "mechanism":
                sources.append(
                    _snapshot(self._store.conclusion(project_id, source["conclusion_id"]))
                )
            else:
                sources.append(source)
        # The parts that may later enter a request must not carry reference sentences or
        # protected names (P3-01 boundary); examples and sources may, and stay local.
        self._guard(abstract_text(fields))
        version = {**fields, "sources": sources}
        return self._view(
            project_id,
            self._store.change(
                project_id, method_id, expected_version, status="active", new_version=version
            ),
        )

    def set_enabled(
        self, project_id: str, method_id: str, expected_version: int, enabled: bool
    ) -> Payload:
        method = self._store.get(project_id, method_id)
        if method["current_number"] == 0:
            # A candidate never confirmed cannot be enabled or disabled.
            raise MethodInputInvalid
        return self._view(
            project_id,
            self._store.change(
                project_id,
                method_id,
                expected_version,
                status="active" if enabled else "disabled",
            ),
        )

    def _guard(self, text: str) -> None:
        if self.guard is not None and text:
            self.guard((GenerationMessage("user", text),))

    # ------------------------------------------------------------------ matching and use

    def _chapter(self, project_id: str, layer: str, chapter_id: str | None) -> None:
        if layer == "planning":
            if chapter_id is not None:
                raise MethodInputInvalid
            return
        if chapter_id is None or self._chapter_project is None:
            raise MethodInputInvalid
        try:
            owner = self._chapter_project(chapter_id)
        except DomainError:
            raise MethodNotFound from None
        if owner != project_id:
            raise MethodNotFound

    def preview(
        self,
        project_id: str,
        *,
        layer: str,
        features: list[str],
        note: str = "",
    ) -> Payload:
        situation = clean_situation(layer, features, note)
        matched: list[Payload] = []
        unmatched: list[Payload] = []
        excluded: list[Payload] = []
        for method in self._store.list_all(project_id):
            current = next(
                (v for v in method["versions"] if v["number"] == method["current_number"]), None
            )
            name = (current or {"fields": method["draft"]})["fields"].get("name") or "(未命名)"
            if current is None or method["status"] != "active":
                excluded.append(
                    {
                        "method_id": method["id"],
                        "name": name,
                        "status": method["status"],
                        "reason": "候选尚未经作者确认，不能使用"
                        if current is None
                        else "已停用，不参与匹配",
                    }
                )
                continue
            fits, reason = match(current["fields"], situation)
            entry = {
                "method_id": method["id"],
                "version_id": current["id"],
                "number": current["number"],
                "name": name,
                "reason": reason,
            }
            (matched if fits else unmatched).append(entry)
        return {
            "layer": situation.layer,
            "layer_label": LAYER_LABELS[situation.layer],
            "features": list(situation.features),
            "matched": matched,
            "unmatched": unmatched,
            "excluded": excluded,
            "none_allowed": True,
        }

    def apply(
        self,
        project_id: str,
        *,
        layer: str,
        chapter_id: str | None,
        features: list[str],
        note: str,
        method_ids: list[str],
    ) -> Payload:
        if len(method_ids) > MAX_CHOSEN or len(set(method_ids)) != len(method_ids):
            raise MethodInputInvalid
        self._chapter(project_id, layer, chapter_id)
        preview = self.preview(project_id, layer=layer, features=features, note=note)
        fits = {item["method_id"]: item for item in preview["matched"]}
        refused = [
            next(
                (
                    item
                    for item in preview["unmatched"] + preview["excluded"]
                    if item["method_id"] == method_id
                ),
                {"method_id": method_id, "reason": "方法不存在"},
            )
            for method_id in method_ids
            if method_id not in fits
        ]
        if refused:
            raise MethodNotApplicable(refused)
        chosen = [fits[method_id] for method_id in method_ids]
        pairs = [
            (self._store.version(project_id, item["version_id"])[0]["fields"], item["reason"])
            for item in chosen
        ]
        block = request_block(pairs) if pairs else ""
        self._guard(block)
        situation = {"features": preview["features"], "note": note.strip()}
        stored = self._store.add_application(
            project_id,
            {
                "layer": layer,
                "chapter_id": chapter_id,
                "situation": situation,
                "result": {
                    "chosen": chosen,
                    "matched": preview["matched"],
                    "unmatched": preview["unmatched"],
                    "excluded": preview["excluded"],
                },
                "block": block,
            },
        )
        return self._application_view(project_id, stored)

    def _application_view(self, project_id: str, application: Payload) -> Payload:
        live = self._live(project_id, application)
        return {
            **{k: application[k] for k in ("id", "layer", "chapter_id", "created_at")},
            "layer_label": LAYER_LABELS[application["layer"]],
            "situation": application["situation"],
            **application["result"],
            "in_use": [item for item, _ in live],
            "dropped": [
                {**item, "reason": "方法已停用，新请求不再使用"}
                for item in application["result"]["chosen"]
                if item["method_id"] not in {used["method_id"] for used, _ in live}
            ],
            "request_block": request_block([fields for _, fields in live]) if live else "",
        }

    def _live(
        self, project_id: str, application: Payload
    ) -> list[tuple[Payload, tuple[Payload, str]]]:
        """Chosen versions whose method is still active (a disabled method drops out)."""
        live = []
        for item in application["result"]["chosen"]:
            try:
                version, status = self._store.version(project_id, item["version_id"])
            except MethodNotFound:
                continue
            if status == "active":
                live.append((item, (version["fields"], item["reason"])))
        return live

    def applications(
        self, project_id: str, layer: str | None = None, chapter_id: str | None = None
    ) -> list[Payload]:
        if layer is not None:
            clean_situation(layer, [])
        return [
            self._application_view(project_id, item)
            for item in self._store.applications(project_id, layer, chapter_id)
        ]

    # ------------------------------------------------------------------ request wiring

    def current(self, project_id: str, layer: str, chapter_id: str | None) -> Payload | None:
        """The latest application for this layer and scope, as it applies to a new request.

        ``None`` when the author never chose, or chose none, or every chosen method has
        since been disabled. The block holds only abstract fields.
        """
        found = self._store.applications(project_id, layer, chapter_id)
        if not found:
            return None
        live = self._live(project_id, found[0])
        if not live:
            return None
        # The gateway's P3-01 boundary checks the final request again before sending.
        block = request_block([fields for _, fields in live])
        reasons = "; ".join(
            f"「{item['name']}」第{item['number']}版: {item['reason']}" for item, _ in live
        )
        return {
            "application_id": found[0]["id"],
            "references": [(item["method_id"], item["version_id"]) for item, _ in live],
            "text": block,
            "reason": f"作者为{LAYER_LABELS[layer]}选用的可迁移方法({reasons})",
        }

    def method_source(self, project_id: str, chapter_id: str) -> MethodSource | None:
        """Drafting context: the same ``writing_rules`` source kind as single methods."""
        current = self.current(project_id, "drafting", chapter_id)
        if current is None:
            return None
        return MethodSource(
            "writing_rules",
            tuple(current["references"]),
            current["text"],
            current["reason"],
            None,
            False,
            False,
        )
