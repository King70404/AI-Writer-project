"""P1-07 read-only view of the frozen requests that cite story sources (no model, no write).

Impact review needs to find every prepared request that froze an exact source version:
stepwise runs (逐段任务), chapter drafts (整章候选稿), consistency reviews (评审) and
external handoffs (外部交接). This adapter reads their stored JSON once per call and
reduces each to "which ids at which versions it cites"; the owning modules keep their
data and their own pre-send checks. It is composed by the AI workflow composition root.
"""

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class FrozenRequest:
    """One prepared request and the source versions it froze."""

    kind: str  # "run" | "draft" | "review" | "handoff"
    id: str
    chapter_id: str
    status: str
    created_at: str
    # raw id -> cited version (chapter revision, fact revision, record revision ...)
    cites: Mapping[str, str]
    # P1-04 selection keys included in the request (``stance:…``, ``event:…``)
    selected: tuple[str, ...] = ()
    via: Mapping[str, str] = field(default_factory=dict)


def _selection(
    selection: Mapping[str, Any] | None, cites: dict[str, str], via: dict[str, str]
) -> list[str]:
    keys: list[str] = []
    for item in (selection or {}).get("items") or ():
        if item.get("decision") != "included":
            continue
        key = str(item.get("key") or "")
        if key:
            keys.append(key)
        for ref in item.get("references") or ():
            if len(ref) == 2:
                cites.setdefault(str(ref[0]), str(ref[1]))
                via.setdefault(str(ref[0]), "选材清单")
    return keys


def _sources(
    sources: Iterable[Mapping[str, Any]], cites: dict[str, str], via: dict[str, str]
) -> None:
    for source in sources:
        if source.get("omitted_reason"):
            continue
        for ref in source.get("references") or ():
            if len(ref) == 2:
                cites.setdefault(str(ref[0]), str(ref[1]))
                via.setdefault(str(ref[0]), "上下文来源")


def read_frozen_requests(
    session: Session, project_id: str, chapter_ids: Iterable[str]
) -> list[FrozenRequest]:
    from aiwebnovel.ai_writing.persistence.chapter_drafts import ChapterDraftRecord
    from aiwebnovel.ai_writing.persistence.models import (
        AIWorkflowCandidateRecord,
        AIWorkflowRunRecord,
    )
    from aiwebnovel.handoff.persistence import HandoffRecord
    from aiwebnovel.project.identifiers import ProjectId
    from aiwebnovel.story_memory.persistence import StoryMemoryRevisionRecord

    project = ProjectId.parse(project_id)
    chapters = set(chapter_ids)
    result: list[FrozenRequest] = []
    pending = set(
        session.scalars(
            select(AIWorkflowCandidateRecord.run_id).where(
                AIWorkflowCandidateRecord.status == "pending"
            )
        ).all()
    )
    for run in session.scalars(
        select(AIWorkflowRunRecord).where(AIWorkflowRunRecord.project_id == project)
    ):
        # Finished runs with nothing left to adopt are history, not candidates.
        if run.status == "completed" and run.id not in pending:
            continue
        payload = run.payload
        cites: dict[str, str] = {}
        via: dict[str, str] = {}
        manifest = (payload.get("context") or {}).get("manifest") or {}
        _sources(manifest.get("sources") or (), cites, via)
        selected = _selection(manifest.get("selection"), cites, via)
        own = str(run.chapter_id)
        if payload.get("current_revision_id"):
            cites[own] = str(payload["current_revision_id"])
            via[own] = "本章正文"
        result.append(
            FrozenRequest(
                "run",
                run.id,
                own,
                run.status,
                run.created_at.isoformat(),
                cites,
                tuple(selected),
                via,
            )
        )
    for draft in session.scalars(
        select(ChapterDraftRecord).where(ChapterDraftRecord.project_id == project)
    ):
        payload = draft.payload
        context = payload.get("context") or {}
        cites, via = {}, {}
        for dependency in context.get("dependencies") or ():
            if len(dependency) == 3:
                cites.setdefault(str(dependency[1]), str(dependency[2]))
                via.setdefault(str(dependency[1]), "上下文来源")
        selected = _selection(context.get("selection"), cites, via)
        own = str(draft.chapter_id)
        if payload.get("current_revision_id"):
            cites[own] = str(payload["current_revision_id"])
            via[own] = "本章正文"
        result.append(
            FrozenRequest(
                "draft",
                draft.id,
                own,
                str(payload.get("status", "")),
                draft.created_at,
                cites,
                tuple(selected),
                via,
            )
        )
    memory = StoryMemoryRevisionRecord
    latest: dict[str, StoryMemoryRevisionRecord] = {}
    fact_entity: dict[str, str] = {}
    for record in session.scalars(
        select(memory).where(memory.project_id == project).order_by(memory.version)
    ):
        latest[record.entity_id] = record
        if record.payload.get("kind") == "fact":
            fact_entity[record.id] = record.entity_id
    for record in latest.values():
        payload = record.payload
        if payload.get("kind") != "review":
            continue
        cites, via = {}, {}
        own = str(payload.get("chapter_id") or record.chapter_id)
        cites[own] = str(payload.get("source_revision", ""))
        via[own] = "本章正文"
        for fact in payload.get("facts") or ():
            cites.setdefault(str(fact.get("id")), str(fact.get("revision_id")))
            via.setdefault(str(fact.get("id")), "评审召回的事实")
        material = payload.get("material") or {}
        selected = _selection(material.get("selection"), cites, via)
        result.append(
            FrozenRequest(
                "review",
                str(payload.get("id") or record.entity_id),
                own,
                str(payload.get("status", "")),
                str(payload.get("updated_at", "")),
                cites,
                tuple(selected),
                via,
            )
        )
    for handoff in session.scalars(
        select(HandoffRecord).where(HandoffRecord.chapter_id.in_(chapters))
    ):
        try:
            context = json.loads(handoff.context)
        except ValueError:
            continue
        cites, via = {handoff.chapter_id: handoff.base_revision}, {handoff.chapter_id: "本章正文"}
        for source in context.get("sources") or ():
            if source.get("kind") == "fact":
                revision = str(source.get("revision_id"))
                entity = fact_entity.get(revision)
                if entity is not None:
                    cites.setdefault(entity, revision)
                    via.setdefault(entity, "交接包事实")
        result.append(
            FrozenRequest("handoff", handoff.id, handoff.chapter_id, "frozen", "", cites, (), via)
        )
    return result


def frozen_request_reader(
    sessions: Callable[[], Session],
) -> Callable[[str, Iterable[str]], list[FrozenRequest]]:
    def read(project_id: str, chapter_ids: Iterable[str]) -> list[FrozenRequest]:
        with sessions() as session:
            return read_frozen_requests(session, project_id, chapter_ids)

    return read


def scene_reader(sessions: Callable[[], Session]) -> Callable[[str], list[tuple[str, str, str]]]:
    """Scenes of a chapter's current plan as (scene id, title, content version)."""

    def read(chapter_id: str) -> list[tuple[str, str, str]]:
        from aiwebnovel.chapter_planning.models import raw_scene_version
        from aiwebnovel.chapter_planning.persistence import ChapterPlanningRepository

        with sessions() as session:
            current = ChapterPlanningRepository.current_record(session, chapter_id)
            if current is None:
                return []
            scenes = current.payload.get("scenes") or []
            result = []
            for scene in scenes:
                scene_id = str(scene.get("id", ""))
                version = raw_scene_version(scenes, scene_id)
                if scene_id and version is not None:
                    result.append((scene_id, str(scene.get("title", "")), version))
            return result

    return read
