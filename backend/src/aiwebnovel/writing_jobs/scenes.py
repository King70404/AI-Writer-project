"""Author-recorded scene progress for writing plan chapters; never calls a model.

Every mark names the chapter plan revision it was made against. When the author saves
a new plan, earlier marks are shown against their own revision and flagged for
re-checking instead of being remapped onto the new scene list.
"""

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from aiwebnovel.chapter_planning.persistence import ChapterPlanRevisionRecord
    from aiwebnovel.writing_jobs.persistence import WritingJobRecord, WritingJobSceneMarkRecord

SETTLED = ("done", "skipped")


def current_plan(session: Session, chapter_id: str) -> "ChapterPlanRevisionRecord | None":
    from aiwebnovel.chapter_planning.persistence import ChapterPlanRevisionRecord
    from aiwebnovel.novel_structure.identifiers import ChapterId

    return session.scalar(
        select(ChapterPlanRevisionRecord)
        .where(ChapterPlanRevisionRecord.chapter_id == ChapterId.parse(chapter_id))
        .order_by(ChapterPlanRevisionRecord.version.desc())
        .limit(1)
    )


def step_adopted(session: Session, job_id: str, step_index: int) -> bool:
    from sqlalchemy import func, inspect

    from aiwebnovel.ai_writing.persistence.chapter_drafts import ChapterDraftRecord
    from aiwebnovel.ai_writing.persistence.models import AIWorkflowCandidateRecord
    from aiwebnovel.writing_jobs.persistence import WritingJobRunRecord

    # A bound chapter draft counts once the author adopted any of its segments.
    if inspect(session.get_bind()).has_table("chapter_drafts") and (
        session.scalar(
            select(ChapterDraftRecord.id)
            .join(WritingJobRunRecord, WritingJobRunRecord.run_id == ChapterDraftRecord.id)
            .where(
                WritingJobRunRecord.job_id == job_id,
                WritingJobRunRecord.step_index == step_index,
                func.json_array_length(ChapterDraftRecord.payload, "$.receipts") > 0,
            )
            .limit(1)
        )
        is not None
    ):
        return True
    return (
        session.scalar(
            select(AIWorkflowCandidateRecord.id)
            .join(
                WritingJobRunRecord,
                WritingJobRunRecord.run_id == AIWorkflowCandidateRecord.run_id,
            )
            .where(
                WritingJobRunRecord.job_id == job_id,
                WritingJobRunRecord.step_index == step_index,
                AIWorkflowCandidateRecord.status == "adopted",
            )
            .limit(1)
        )
        is not None
    )


def scene_evidence(
    session: Session, chapter_id: str, scene_id: str, version: str
) -> list[tuple[str, str]]:
    """Author adoptions in this chapter from runs/drafts prepared for this scene version.

    Returns ``(kind, id)`` pairs, oldest first. Adoptions from requests without a scene goal,
    for another scene, or for an older version of this scene are never counted, so adopting
    one passage can never imply that other scenes were written.
    """
    from sqlalchemy import func, inspect

    from aiwebnovel.ai_writing.persistence.chapter_drafts import ChapterDraftRecord
    from aiwebnovel.ai_writing.persistence.models import (
        AIWorkflowCandidateRecord,
        AIWorkflowRunRecord,
    )
    from aiwebnovel.novel_structure.identifiers import ChapterId

    chapter = ChapterId.parse(chapter_id)
    found: list[tuple[str, str]] = []
    target = AIWorkflowRunRecord.payload["scene_target"]
    runs = session.scalars(
        select(AIWorkflowRunRecord.id)
        .where(
            AIWorkflowRunRecord.chapter_id == chapter,
            target["scene_id"].as_string() == scene_id,
            target["scene_version"].as_string() == version,
            select(AIWorkflowCandidateRecord.id)
            .where(
                AIWorkflowCandidateRecord.run_id == AIWorkflowRunRecord.id,
                AIWorkflowCandidateRecord.status == "adopted",
            )
            .exists(),
        )
        .order_by(AIWorkflowRunRecord.created_at, AIWorkflowRunRecord.id)
    ).all()
    found.extend(("run", run_id) for run_id in runs)
    if inspect(session.get_bind()).has_table("chapter_drafts"):
        draft_target = ChapterDraftRecord.payload["scene_target"]
        drafts = session.scalars(
            select(ChapterDraftRecord.id)
            .where(
                ChapterDraftRecord.chapter_id == chapter,
                draft_target["scene_id"].as_string() == scene_id,
                draft_target["scene_version"].as_string() == version,
                func.json_array_length(ChapterDraftRecord.payload, "$.receipts") > 0,
            )
            .order_by(ChapterDraftRecord.created_at, ChapterDraftRecord.id)
        ).all()
        found.extend(("draft", draft_id) for draft_id in drafts)
    return found


def step_progress(session: Session, job: "WritingJobRecord", step_index: int) -> dict[str, object]:
    from aiwebnovel.chapter_planning.persistence import ChapterPlanRevisionRecord
    from aiwebnovel.writing_jobs.persistence import WritingJobSceneMarkRecord

    chapter_id = job.chapter_ids[step_index]
    marks = session.scalars(
        select(WritingJobSceneMarkRecord)
        .where(
            WritingJobSceneMarkRecord.job_id == job.id,
            WritingJobSceneMarkRecord.step_index == step_index,
        )
        .order_by(WritingJobSceneMarkRecord.sequence)
    ).all()
    current = current_plan(session, chapter_id)
    basis_id = marks[-1].plan_revision_id if marks else (current.id if current else None)
    basis = (
        current
        if current is not None and current.id == basis_id
        else (session.get(ChapterPlanRevisionRecord, basis_id) if basis_id else None)
    )
    if basis is not None and str(basis.chapter_id) != chapter_id:
        basis = None
    from aiwebnovel.chapter_planning.models import raw_scene_version

    raw_scenes = basis.payload.get("scenes", []) if basis is not None else []
    scenes = [
        (str(scene.get("id", "")), str(scene.get("title", "")))
        for scene in raw_scenes
        if isinstance(scene, dict)
    ]
    goals = {
        str(scene.get("id", "")): scene.get("goal") is not None
        for scene in raw_scenes
        if isinstance(scene, dict)
    }
    versions = {scene_id: raw_scene_version(raw_scenes, scene_id) for scene_id, _ in scenes}
    status = {scene_id: "pending" for scene_id, _ in scenes}
    done_marks: dict[str, WritingJobSceneMarkRecord] = {}
    target: str | None = None
    for mark in marks:
        if mark.plan_revision_id != basis_id:
            continue
        if mark.action == "recheck":
            status = {scene_id: "pending" for scene_id, _ in scenes}
            done_marks = {}
            target = None
        elif mark.scene_id in status:
            if mark.action == "target":
                target = mark.scene_id
            else:
                status[mark.scene_id] = mark.action
                if mark.action == "done":
                    done_marks[mark.scene_id] = mark
                else:
                    done_marks.pop(mark.scene_id, None)
    if target is not None and status.get(target) in SETTLED:
        target = None
    pending = [scene_id for scene_id, _ in scenes if status[scene_id] == "pending"]
    return {
        "step_index": step_index,
        "chapter_id": chapter_id,
        "plan_revision_id": basis.id if basis is not None else None,
        "plan_version": basis.version if basis is not None else None,
        "current_plan_revision_id": current.id if current is not None else None,
        "current_plan_version": current.version if current is not None else None,
        "needs_recheck": bool(marks) and (current is None or current.id != basis_id),
        "has_adopted": step_adopted(session, job.id, step_index),
        "scenes": [
            _scene_row(session, chapter_id, scene_id, title, status[scene_id], done_marks, versions)
            | {"has_goal": goals.get(scene_id, False)}
            for scene_id, title in scenes
        ],
        "target_scene_id": target,
        "next_scene_id": target or (pending[0] if pending else None),
        "done_count": sum(value == "done" for value in status.values()),
        "skipped_count": sum(value == "skipped" for value in status.values()),
        "total": len(scenes),
    }


def _scene_row(
    session: Session,
    chapter_id: str,
    scene_id: str,
    title: str,
    status: str,
    done_marks: dict[str, "WritingJobSceneMarkRecord"],
    versions: dict[str, str | None],
) -> dict[str, object]:
    """One scene with the basis of its status, kept apart from author choices."""
    version = versions.get(scene_id)
    evidence = scene_evidence(session, chapter_id, scene_id, version) if version else []
    mark = done_marks.get(scene_id)
    # Marks recorded before P1-03 carry no basis: show it as unknown, never guess.
    basis = None if mark is None else (mark.basis or "unknown")
    return {
        "scene_id": scene_id,
        "title": title,
        "status": status,
        "scene_version": version,
        "done_basis": basis,
        "done_evidence": (
            None
            if mark is None or mark.evidence_kind is None
            else {"kind": mark.evidence_kind, "id": mark.evidence_id}
        ),
        "done_scene_version": None if mark is None else mark.scene_version,
        "evidence": [{"kind": kind, "id": identifier} for kind, identifier in evidence],
    }
