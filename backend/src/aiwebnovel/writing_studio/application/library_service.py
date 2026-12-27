"""P3-01 whole-book reference study: chunked import, question-scoped segment analysis,
resumable runs, change-aware re-analysis, chapter/volume/book summaries with evidence.

Every model request goes through the shared metered provider under the
``reference_analysis`` operation (budget pre-check and ledger included) with the study
id as the task id, so the author's per-task budget caps the whole study. Summaries are
derived locally from stored findings; they are never a second authority and never claim
the whole book unless every segment of the current material was analysed.
"""

from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot, WorkflowProvider
from aiwebnovel.ai_writing.errors import ReferenceMaterialBlocked
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.usage.attribution import current_usage_attribution, usage_attribution
from aiwebnovel.usage.budget import BudgetRefused, input_tokens_upper, spend_view
from aiwebnovel.usage.budget_service import UsageBudgetService
from aiwebnovel.writing_studio.application.library import (
    MAX_CHUNK_CHARS,
    MAX_CHUNKS,
    MAX_MATERIAL_CHARS,
    SEGMENT_OUTPUT_LIMIT,
    LibraryConflict,
    LibraryConsentRequired,
    LibraryInputInvalid,
    LibraryNotFound,
    LibraryRightsRequired,
    Segment,
    coverage_label,
    digest,
    locate,
    normalized,
    parse_finding,
    parse_material,
    segment_messages,
    select_segments,
    suggest_terms,
    validate_terms,
)

Payload = dict[str, Any]
GUARD_MIN_CHARS = 10


class LibraryStore(Protocol):
    generation: int

    def create_work(self, project_id: str, payload: Payload) -> Payload: ...
    def get_work(self, project_id: str, work_id: str) -> Payload: ...
    def list_works(self, project_id: str) -> tuple[Payload, ...]: ...
    def mutate_work(
        self,
        project_id: str,
        work_id: str,
        expected_version: int,
        change: Callable[[Payload], Payload],
    ) -> Payload: ...
    def put_chunk(
        self,
        project_id: str,
        work_id: str,
        material: int,
        ordinal: int,
        sha256: str,
        text: str,
        accept: Callable[[Payload], None],
    ) -> bool: ...
    def received_chunks(self, work_id: str, material: int) -> tuple[int, ...]: ...
    def material_text(self, work_id: str, material: int) -> str: ...
    def finalize(
        self,
        project_id: str,
        work_id: str,
        expected_version: int,
        material: int,
        segments: tuple[Segment, ...],
        change: Callable[[Payload], Payload],
    ) -> Payload: ...
    def segments(self, work_id: str, material: int) -> tuple[tuple[str, Segment], ...]: ...
    def create_study(self, project_id: str, work_id: str, payload: Payload) -> Payload: ...
    def get_study(self, project_id: str, study_id: str) -> Payload: ...
    def list_studies(self, project_id: str, work_id: str) -> tuple[Payload, ...]: ...
    def mutate_study(
        self,
        project_id: str,
        study_id: str,
        expected_version: int | None,
        change: Callable[[Payload], Payload],
        finding: Payload | None = None,
    ) -> Payload: ...
    def findings(self, study_id: str) -> tuple[Payload, ...]: ...
    def interrupted_studies(self) -> tuple[tuple[str, str], ...]: ...
    def fingerprint_sources(self) -> tuple[tuple[str, ...], tuple[str, ...]]: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _text(value: object, low: int, high: int) -> str:
    if type(value) is not str or not low <= len(value.strip()) <= high:
        raise LibraryInputInvalid
    return value.strip()


def _version(value: object) -> int:
    if type(value) is not int or value < 1:
        raise LibraryInputInvalid
    return value


def _label(segment: Segment) -> str:
    part = f"(第{segment.part}部分)" if segment.part > 1 else ""
    return (
        f"第{segment.volume_index}卷 第{segment.chapter_index}章"
        f"「{segment.chapter_title}」 场景{segment.scene_index}{part}"
    )


class ReferenceLibraryService:
    def __init__(
        self,
        store: LibraryStore,
        provider: WorkflowProvider,
        model_reader: Callable[[str | None], ModelSnapshot],
        budgets: UsageBudgetService,
    ) -> None:
        self._store = store
        self._provider = provider
        self._models = model_reader
        self._budgets = budgets
        self._guard_cache: tuple[int, dict[str, set[str]], tuple[str, ...]] | None = None

    # ================================================================== works
    def create_work(
        self,
        project_id: str,
        *,
        title: str,
        rights_declared: bool,
        rights_basis: str,
        protected_terms: Iterable[str] = (),
    ) -> Payload:
        project_id = str(ProjectId.parse(project_id))
        if rights_declared is not True:
            raise LibraryRightsRequired
        payload = {
            "title": _text(title, 1, 120),
            "rights": {
                "declared": True,
                "basis": _text(rights_basis, 2, 200),
                "declared_at": _now(),
            },
            "protected_terms": list(validate_terms(list(protected_terms))),
            "suggested_terms": [],
            "current_material": None,
            "materials": [],
        }
        return self._work_view(self._store.create_work(project_id, payload))

    def list_works(self, project_id: str) -> list[Payload]:
        return [
            self._work_view(work)
            for work in self._store.list_works(str(ProjectId.parse(project_id)))
        ]

    def get_work(self, project_id: str, work_id: str) -> Payload:
        work = self._store.get_work(str(ProjectId.parse(project_id)), work_id)
        return self._work_view(work, outline=True)

    def _work_view(self, work: Payload, *, outline: bool = False) -> Payload:
        view = dict(work)
        uploading = next((m for m in work["materials"] if m["status"] == "uploading"), None)
        view["upload"] = (
            None
            if uploading is None
            else {
                "material_number": uploading["number"],
                "chunk_count": uploading["chunk_count"],
                "received": list(self._store.received_chunks(work["id"], uploading["number"])),
            }
        )
        view["outline"] = None
        if outline and work["current_material"] is not None:
            chapters: dict[int, Payload] = {}
            for segment_id, segment in self._store.segments(work["id"], work["current_material"]):
                entry = chapters.setdefault(
                    segment.chapter_index,
                    {
                        "volume_index": segment.volume_index,
                        "volume_title": segment.volume_title,
                        "chapter_index": segment.chapter_index,
                        "chapter_title": segment.chapter_title,
                        "segments": [],
                        "characters": 0,
                    },
                )
                entry["segments"].append(
                    {"id": segment_id, "scene_index": segment.scene_index, "part": segment.part}
                )
                entry["characters"] += segment.end - segment.start
            view["outline"] = list(chapters.values())
        return view

    def set_terms(
        self, project_id: str, work_id: str, *, expected_version: int, terms: list[str]
    ) -> Payload:
        values = list(validate_terms(terms))

        def change(payload: Payload) -> Payload:
            return {**payload, "protected_terms": values}

        return self._work_view(
            self._store.mutate_work(
                str(ProjectId.parse(project_id)), work_id, _version(expected_version), change
            )
        )

    # ================================================================== material
    def start_material(
        self,
        project_id: str,
        work_id: str,
        *,
        expected_version: int,
        chunk_count: int,
        sha256: str,
        characters: int,
    ) -> Payload:
        if type(chunk_count) is not int or not 1 <= chunk_count <= MAX_CHUNKS:
            raise LibraryInputInvalid
        if type(characters) is not int or not 1 <= characters <= MAX_MATERIAL_CHARS:
            raise LibraryInputInvalid
        if type(sha256) is not str or len(sha256) != 64 or set(sha256) - set("0123456789abcdef"):
            raise LibraryInputInvalid

        def change(payload: Payload) -> Payload:
            if not payload["rights"]["declared"]:
                raise LibraryRightsRequired
            if any(m["status"] == "uploading" for m in payload["materials"]):
                raise LibraryConflict
            materials = [
                *payload["materials"],
                {
                    "number": len(payload["materials"]) + 1,
                    "status": "uploading",
                    "chunk_count": chunk_count,
                    "sha256": sha256,
                    "characters": characters,
                    "created_at": _now(),
                    "finalized_at": None,
                    "counts": None,
                    "changes": None,
                },
            ]
            return {**payload, "materials": materials}

        return self._work_view(
            self._store.mutate_work(
                str(ProjectId.parse(project_id)), work_id, _version(expected_version), change
            )
        )

    def put_chunk(
        self, project_id: str, work_id: str, material: int, ordinal: int, *, text: str
    ) -> Payload:
        if type(text) is not str or not 1 <= len(text) <= MAX_CHUNK_CHARS:
            raise LibraryInputInvalid
        project_id = str(ProjectId.parse(project_id))

        def accept(payload: Payload) -> None:
            entry = next((m for m in payload["materials"] if m["number"] == material), None)
            if entry is None:
                raise LibraryNotFound
            if entry["status"] != "uploading":
                raise LibraryConflict
            if type(ordinal) is not int or not 1 <= ordinal <= entry["chunk_count"]:
                raise LibraryInputInvalid

        stored = self._store.put_chunk(
            project_id, work_id, material, ordinal, digest(text), text, accept
        )
        received = self._store.received_chunks(work_id, material)
        return {"stored": stored, "received": list(received)}

    def finalize_material(
        self, project_id: str, work_id: str, material: int, *, expected_version: int
    ) -> Payload:
        project_id = str(ProjectId.parse(project_id))
        work = self._store.get_work(project_id, work_id)
        entry = next((m for m in work["materials"] if m["number"] == material), None)
        if entry is None:
            raise LibraryNotFound
        if entry["status"] != "uploading" or work["version"] != expected_version:
            raise LibraryConflict
        received = self._store.received_chunks(work_id, material)
        if received != tuple(range(1, entry["chunk_count"] + 1)):
            raise LibraryConflict
        text = self._store.material_text(work_id, material)
        if digest(text) != entry["sha256"] or len(text) != entry["characters"]:
            raise LibraryInputInvalid
        structure = parse_material(text)
        previous = work["current_material"]
        before = (
            {segment.content_hash for _, segment in self._store.segments(work_id, previous)}
            if previous is not None
            else set()
        )
        after = {segment.content_hash for segment in structure.segments}
        counts = {
            "volumes": structure.volumes,
            "chapters": structure.chapters,
            "scenes": structure.scenes,
            "segments": len(structure.segments),
            "paragraphs": structure.paragraphs,
            "sentences": structure.sentences,
            "characters": structure.characters,
        }
        changes = (
            None
            if previous is None
            else {
                "from_material": previous,
                "unchanged": len(after & before),
                "new_or_changed": len(after - before),
                "removed": len(before - after),
            }
        )
        suggestions = [t for t in suggest_terms(text) if t not in work["protected_terms"]]

        def change(payload: Payload) -> Payload:
            materials = [
                {
                    **m,
                    "status": "ready",
                    "finalized_at": _now(),
                    "counts": counts,
                    "changes": changes,
                }
                if m["number"] == material
                else m
                for m in payload["materials"]
            ]
            return {
                **payload,
                "materials": materials,
                "current_material": material,
                "suggested_terms": suggestions,
            }

        return self._work_view(
            self._store.finalize(
                project_id, work_id, expected_version, material, structure.segments, change
            ),
            outline=True,
        )

    def get_segment(self, project_id: str, work_id: str, segment_id: str) -> Payload:
        work = self._store.get_work(str(ProjectId.parse(project_id)), work_id)
        for material in work["materials"]:
            if material["status"] != "ready":
                continue
            for identifier, segment in self._store.segments(work_id, material["number"]):
                if identifier == segment_id:
                    return {
                        "id": identifier,
                        "work_id": work_id,
                        "material_number": material["number"],
                        "current": material["number"] == work["current_material"],
                        "label": _label(segment),
                        "content_hash": segment.content_hash,
                        "sentences": [
                            locate(segment, identifier, material["number"], key)
                            for key, _ in segment.keyed_sentences()
                        ],
                    }
        raise LibraryNotFound

    # ================================================================== studies
    def create_study(
        self,
        project_id: str,
        work_id: str,
        *,
        question: str,
        profile_id: str,
        chapter_from: int | None = None,
        chapter_to: int | None = None,
        keywords: list[str] | None = None,
    ) -> Payload:
        project_id = str(ProjectId.parse(project_id))
        question = _text(question, 2, 300)
        words = tuple(dict.fromkeys(_text(word, 1, 30) for word in (keywords or [])))
        if len(words) > 8:
            raise LibraryInputInvalid
        for bound in (chapter_from, chapter_to):
            if bound is not None and (type(bound) is not int or bound < 1):
                raise LibraryInputInvalid
        if chapter_from is not None and chapter_to is not None and chapter_from > chapter_to:
            raise LibraryInputInvalid
        work = self._store.get_work(project_id, work_id)
        if work["current_material"] is None:
            raise LibraryConflict
        material = work["current_material"]
        chosen = self._select(work_id, material, chapter_from, chapter_to, words)
        model = self._models(profile_id)
        payload = {
            "question": question,
            "keywords": list(words),
            "chapter_from": chapter_from,
            "chapter_to": chapter_to,
            "material_number": material,
            "model_snapshot": asdict(model),
            "selection": chosen,
            "states": {item["content_hash"]: _pending() for item in chosen},
            "in_flight": None,
            "paused": False,
            "last_error": None,
            "rebases": [],
        }
        return self.study_view(self._store.create_study(project_id, work_id, payload))

    def _select(
        self,
        work_id: str,
        material: int,
        chapter_from: int | None,
        chapter_to: int | None,
        words: tuple[str, ...],
    ) -> list[Payload]:
        segments = self._store.segments(work_id, material)
        ids = {segment.ordinal: identifier for identifier, segment in segments}
        chosen = select_segments(
            tuple(segment for _, segment in segments),
            chapter_from=chapter_from,
            chapter_to=chapter_to,
            keywords=words,
        )
        if not chosen:
            raise LibraryInputInvalid
        return [
            {
                "segment_id": ids[segment.ordinal],
                "ordinal": segment.ordinal,
                "content_hash": segment.content_hash,
                "reason": reason,
            }
            for segment, reason in chosen
        ]

    def list_studies(self, project_id: str, work_id: str) -> list[Payload]:
        return [
            self.study_view(study)
            for study in self._store.list_studies(str(ProjectId.parse(project_id)), work_id)
        ]

    def get_study(self, project_id: str, study_id: str) -> Payload:
        return self.study_view(self._store.get_study(str(ProjectId.parse(project_id)), study_id))

    def _next(self, study: Payload, retry_failed: bool) -> Payload | None:
        wanted = {"pending", "failed"} if retry_failed else {"pending"}
        for item in study["selection"]:
            if study["states"][item["content_hash"]]["status"] in wanted:
                return dict(item)
        return None

    def _segment(self, study: Payload, item: Payload) -> Segment:
        for identifier, segment in self._store.segments(study["work_id"], study["material_number"]):
            if identifier == item["segment_id"]:
                return segment
        raise LibraryNotFound  # pragma: no cover - selection ids come from the same material

    def estimate(self, project_id: str, study_id: str, *, retry_failed: bool = False) -> Payload:
        study = self._store.get_study(str(ProjectId.parse(project_id)), study_id)
        model = ModelSnapshot(**study["model_snapshot"])
        wanted = {"pending", "failed"} if retry_failed else {"pending"}
        remaining = [
            item
            for item in study["selection"]
            if study["states"][item["content_hash"]]["status"] in wanted
        ]
        seen: set[str] = set()
        uppers = []
        for item in remaining:
            if item["content_hash"] in seen:
                continue
            seen.add(item["content_hash"])
            uppers.append(
                input_tokens_upper(segment_messages(study["question"], self._segment(study, item)))
            )
        following = self._next(study, retry_failed)
        estimate = (
            None
            if following is None
            else self._budgets.estimate(
                project_id=study["project_id"],
                chapter_id=None,
                task_id=study["id"],
                profile_id=model.id,
                messages=segment_messages(study["question"], self._segment(study, following)),
            )
        )
        return {
            "next": None if estimate is None else estimate.model_dump(mode="json"),
            "remaining_requests": len(uppers),
            "remaining_input_tokens_upper": sum(uppers),
            "output_tokens_upper_each": model.max_output_tokens,
        }

    def run(
        self,
        project_id: str,
        study_id: str,
        *,
        expected_version: int,
        cloud_consent: bool,
        max_segments: int,
        retry_failed: bool = False,
    ) -> Payload:
        project_id = str(ProjectId.parse(project_id))
        if type(max_segments) is not int or not 1 <= max_segments <= 50:
            raise LibraryInputInvalid
        study = self._store.get_study(project_id, study_id)
        model = ModelSnapshot(**study["model_snapshot"])
        if model.kind == "cloud" and cloud_consent is not True:
            raise LibraryConsentRequired
        if study["version"] != _version(expected_version) or study["in_flight"]:
            raise LibraryConflict
        expected: int | None = expected_version
        for _ in range(max_segments):
            if expected is None:
                study = self._store.get_study(project_id, study_id)
                if study["paused"] or study["in_flight"]:
                    break
            item = self._next(study, retry_failed)
            if item is None:
                break
            content_hash = item["content_hash"]
            attempt = study["states"][content_hash]["attempts"] + 1
            segment = self._segment(study, item)
            messages = segment_messages(study["question"], segment)

            def claim(payload: Payload, h: str = content_hash, n: int = attempt) -> Payload:
                if payload["in_flight"]:
                    raise LibraryConflict
                return {
                    **payload,
                    "paused": False,
                    "last_error": None,
                    "in_flight": {"content_hash": h, "attempt": n, "started_at": _now()},
                }

            study = self._store.mutate_study(project_id, study_id, expected, claim)
            expected = None
            try:
                with usage_attribution(
                    "reference_analysis",
                    study_id,
                    project_id=project_id,
                    input_upper=input_tokens_upper(messages),
                ):
                    generated = self._provider(model.id, messages, SEGMENT_OUTPUT_LIMIT, model)
            except BudgetRefused:
                self._store.mutate_study(project_id, study_id, None, _release)
                raise
            except Exception as error:  # noqa: BLE001 - recorded once as a failed attempt.
                code = (
                    type(error).__name__
                    if isinstance(error, DomainError)
                    else "AIProviderUnavailable"
                )
                study = self._record(project_id, study_id, content_hash, attempt, None, code, None)
                break
            try:
                finding = parse_finding(generated.text, segment)
            except DomainError as error:
                study = self._record(
                    project_id,
                    study_id,
                    content_hash,
                    attempt,
                    None,
                    type(error).__name__,
                    generated.text[:20_000],
                )
                break
            study = self._record(
                project_id,
                study_id,
                content_hash,
                attempt,
                {
                    "relevance": finding.relevance,
                    "observations": [asdict(o) for o in finding.observations],
                },
                None,
                None,
            )
        return self.study_view(self._store.get_study(project_id, study_id))

    def _record(
        self,
        project_id: str,
        study_id: str,
        content_hash: str,
        attempt: int,
        result: Payload | None,
        error: str | None,
        raw: str | None,
    ) -> Payload:
        finding_id = str(uuid4())

        def change(payload: Payload) -> Payload:
            states = dict(payload["states"])
            states[content_hash] = {
                "status": "done" if result is not None else "failed",
                "finding_id": finding_id,
                "attempts": attempt,
            }
            return {**payload, "states": states, "in_flight": None, "last_error": error}

        return self._store.mutate_study(
            project_id,
            study_id,
            None,
            change,
            finding={
                "id": finding_id,
                "content_hash": content_hash,
                "attempt": attempt,
                "status": "done" if result is not None else "failed",
                "payload": {"result": result, "error": error, "raw_reply": raw},
            },
        )

    def pause(self, project_id: str, study_id: str, *, expected_version: int) -> Payload:
        def change(payload: Payload) -> Payload:
            return {**payload, "paused": True}

        return self.study_view(
            self._store.mutate_study(
                str(ProjectId.parse(project_id)), study_id, _version(expected_version), change
            )
        )

    def rebase(self, project_id: str, study_id: str, *, expected_version: int) -> Payload:
        """Move a study to the current material: identical segments keep their analysis."""
        project_id = str(ProjectId.parse(project_id))
        study = self._store.get_study(project_id, study_id)
        work = self._store.get_work(project_id, study["work_id"])
        target = work["current_material"]
        if study["in_flight"] or target == study["material_number"]:
            raise LibraryConflict
        chosen = self._select(
            study["work_id"],
            target,
            study["chapter_from"],
            study["chapter_to"],
            tuple(study["keywords"]),
        )

        def change(payload: Payload) -> Payload:
            if payload["in_flight"]:
                raise LibraryConflict
            old = payload["states"]
            states: Payload = {}
            reused = 0
            for item in chosen:
                previous = old.get(item["content_hash"])
                if previous and previous["status"] in ("done", "reused"):
                    states[item["content_hash"]] = {**previous, "status": "reused"}
                    reused += 1
                elif previous and previous["status"] == "failed":
                    states[item["content_hash"]] = dict(previous)
                else:
                    states[item["content_hash"]] = _pending()
            kept = {item["content_hash"] for item in chosen}
            return {
                **payload,
                "material_number": target,
                "selection": chosen,
                "states": states,
                "rebases": [
                    *payload["rebases"],
                    {
                        "from_material": payload["material_number"],
                        "to_material": target,
                        "reused": reused,
                        "to_analyze": len(chosen) - reused,
                        "dropped": len(set(old) - kept),
                        "at": _now(),
                    },
                ],
            }

        return self.study_view(
            self._store.mutate_study(project_id, study_id, _version(expected_version), change)
        )

    def recover_interrupted(self) -> None:
        """A request left in flight by a restart is recorded as failed, never resent."""
        for project_id, study_id in self._store.interrupted_studies():
            try:
                study = self._store.get_study(project_id, study_id)
            except DomainError:
                continue
            flight = study["in_flight"]
            if flight:
                self._record(
                    project_id,
                    study_id,
                    flight["content_hash"],
                    flight["attempt"],
                    None,
                    "Interrupted",
                    None,
                )

    # ================================================================== views
    def study_view(self, study: Payload) -> Payload:
        segments = self._store.segments(study["work_id"], study["material_number"])
        by_id = {identifier: segment for identifier, segment in segments}
        states = study["states"]
        findings = {item["id"]: item for item in self._store.findings(study["id"])}
        analyzed_status = ("done", "reused")
        selection = study["selection"]
        analyzed_items = [
            i for i in selection if states[i["content_hash"]]["status"] in analyzed_status
        ]
        analyzed_ids = {i["segment_id"] for i in analyzed_items}
        book_chars = sum(s.end - s.start for _, s in segments)
        analyzed_chars = sum(by_id[i].end - by_id[i].start for i in analyzed_ids)
        chapter_totals: dict[int, int] = {}
        for _, segment in segments:
            chapter_totals[segment.chapter_index] = chapter_totals.get(segment.chapter_index, 0) + 1
        flight = study["in_flight"]
        counts = {"pending": 0, "done": 0, "reused": 0, "failed": 0}
        for item in selection:
            counts[states[item["content_hash"]]["status"]] += 1
        missed = [
            {
                "segment_id": item["segment_id"],
                "label": _label(by_id[item["segment_id"]]),
                "status": states[item["content_hash"]]["status"],
                "error": (
                    findings.get(states[item["content_hash"]]["finding_id"] or "", {}).get("error")
                ),
            }
            for item in selection
            if states[item["content_hash"]]["status"] in ("pending", "failed")
        ]
        chapters: dict[int, Payload] = {}
        for item in selection:
            segment = by_id[item["segment_id"]]
            chapter = chapters.setdefault(
                segment.chapter_index,
                {
                    "volume_index": segment.volume_index,
                    "volume_title": segment.volume_title,
                    "chapter_index": segment.chapter_index,
                    "chapter_title": segment.chapter_title,
                    "segments_total": chapter_totals[segment.chapter_index],
                    "segments_analyzed": 0,
                    "observations": [],
                },
            )
            state = states[item["content_hash"]]
            if state["status"] not in analyzed_status:
                continue
            chapter["segments_analyzed"] += 1
            result = findings[state["finding_id"]]["result"]
            for index, observation in enumerate(result["observations"]):
                chapter["observations"].append(
                    {
                        "ref": f"{state['finding_id']}#{index}",
                        "aspect": observation["aspect"],
                        "claim": observation["claim"],
                        "kind": observation["kind"],
                        "reused": state["status"] == "reused",
                        "evidence": [
                            locate(segment, item["segment_id"], study["material_number"], key)
                            for key in observation["evidence"]
                        ],
                    }
                )
        chapter_list = []
        for chapter in chapters.values():
            chapter["coverage"] = coverage_label(
                chapter["segments_analyzed"], chapter["segments_total"]
            ).replace("全书", "本章")
            chapter_list.append(chapter)
        volumes: dict[int, Payload] = {}
        for chapter in chapter_list:
            volume = volumes.setdefault(
                chapter["volume_index"],
                {
                    "volume_index": chapter["volume_index"],
                    "volume_title": chapter["volume_title"],
                    "chapters_touched": 0,
                    "aspects": {},
                },
            )
            if chapter["segments_analyzed"]:
                volume["chapters_touched"] += 1
            for observation in chapter["observations"]:
                aspect = volume["aspects"].setdefault(
                    observation["aspect"], {"count": 0, "items": []}
                )
                aspect["count"] += 1
                aspect["items"].append(_brief(chapter, observation))
        book_aspects: dict[str, Payload] = {}
        for chapter in chapter_list:
            for observation in chapter["observations"]:
                aspect = book_aspects.setdefault(
                    observation["aspect"], {"count": 0, "chapters": [], "items": []}
                )
                aspect["count"] += 1
                if chapter["chapter_index"] not in aspect["chapters"]:
                    aspect["chapters"].append(chapter["chapter_index"])
                if len(aspect["items"]) < 5:
                    aspect["items"].append(_brief(chapter, observation))
        whole = bool(segments) and len(analyzed_ids) >= len(segments)
        currency = self._currency(study)
        spend, unsettled = self._budgets.task_spend(study["project_id"], [study["id"]], currency)
        if flight:
            status = "running"
        elif counts["pending"] == 0 and counts["failed"] == 0:
            status = "complete"
        elif study["paused"]:
            status = "paused"
        elif counts["pending"] == 0:
            status = "partial"
        else:
            status = "ready"
        model = study["model_snapshot"]
        return {
            "id": study["id"],
            "work_id": study["work_id"],
            "project_id": study["project_id"],
            "version": study["version"],
            "created_at": study["created_at"],
            "updated_at": study["updated_at"],
            "question": study["question"],
            "keywords": study["keywords"],
            "chapter_from": study["chapter_from"],
            "chapter_to": study["chapter_to"],
            "material_number": study["material_number"],
            "model": {
                "id": model["id"],
                "name": model["name"],
                "kind": model["kind"],
                "model": model["model"],
            },
            "status": status,
            "paused": study["paused"],
            "last_error": study["last_error"],
            "rebases": study["rebases"],
            "progress": {
                "selected": len(selection),
                "analyzed": counts["done"] + counts["reused"],
                "reused": counts["reused"],
                "failed": counts["failed"],
                "pending": counts["pending"],
                "in_flight": None if not flight else flight["content_hash"],
            },
            "coverage": {
                "book_segments": len(segments),
                "selected_segments": len(selection),
                "analyzed_segments": len(analyzed_ids),
                "book_characters": book_chars,
                "analyzed_characters": analyzed_chars,
                "book_chapters": len(chapter_totals),
                "chapters_touched": sum(1 for c in chapter_list if c["segments_analyzed"]),
                "not_selected_segments": len(segments) - len(selection),
                "whole_book": whole,
                "label": coverage_label(len(analyzed_ids), len(segments)),
            },
            "missed": missed,
            "cost": {
                **spend_view(spend, currency).model_dump(mode="json"),
                "unsettled_attempts": unsettled,
            },
            "summary": {
                "book": {
                    "label": coverage_label(len(analyzed_ids), len(segments)),
                    "whole_book": whole,
                    "aspects": book_aspects,
                },
                "volumes": list(volumes.values()),
                "chapters": chapter_list,
            },
        }

    def _currency(self, study: Payload) -> str | None:
        try:
            view = self._budgets.budget_view(study["project_id"])
            if view.currency:
                return view.currency
            state = self._budgets.price_state(study["model_snapshot"]["id"])
            return None if state.current is None else state.current.currency
        except DomainError:
            return None

    # ================================================================== boundary
    def guard(self, messages: tuple[GenerationMessage, ...]) -> None:
        """Refuse an original-writing request that carries reference sentences or names.

        Reference study requests themselves are exempt. Runs after the caller's final
        serialization and before budget, ledger or network, so a refusal sends nothing.
        """
        attribution = current_usage_attribution()
        if attribution is not None and attribution.operation == "reference_analysis":
            return
        generation = self._store.generation
        if self._guard_cache is None or self._guard_cache[0] != generation:
            sentences, terms = self._store.fingerprint_sources()
            index: dict[str, set[str]] = {}
            for sentence in sentences:
                value = normalized(sentence)
                if len(value) >= GUARD_MIN_CHARS:
                    index.setdefault(value[:GUARD_MIN_CHARS], set()).add(value)
            self._guard_cache = (generation, index, tuple(sorted(set(terms))))
        _, fingerprints, terms = self._guard_cache
        if not fingerprints and not terms:
            return
        for message in messages:
            content = message.content
            if any(term in content for term in terms):
                raise ReferenceMaterialBlocked
            flat = normalized(content)
            for position in range(len(flat) - GUARD_MIN_CHARS + 1):
                candidates = fingerprints.get(flat[position : position + GUARD_MIN_CHARS])
                if candidates and any(flat.startswith(c, position) for c in candidates):
                    raise ReferenceMaterialBlocked


def _pending() -> Payload:
    return {"status": "pending", "finding_id": None, "attempts": 0}


def _release(payload: Payload) -> Payload:
    return {**payload, "in_flight": None, "last_error": "BudgetRefused"}


def _brief(chapter: Payload, observation: Payload) -> Payload:
    return {
        "ref": observation["ref"],
        "chapter_index": chapter["chapter_index"],
        "claim": observation["claim"],
        "kind": observation["kind"],
        "evidence": [
            {
                k: e[k]
                for k in ("key", "segment_id", "chapter_index", "paragraph_index", "sentence_index")
            }
            for e in observation["evidence"]
        ],
    }
