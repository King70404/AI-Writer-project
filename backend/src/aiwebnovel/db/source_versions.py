"""Check the actual sources under the writer's transaction."""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from aiwebnovel.novel_structure.identifiers import ChapterId
from aiwebnovel.novel_structure.persistence.models import (
    ChapterHeadRecord,
    ChapterRecord,
    VolumeRecord,
)
from aiwebnovel.story_memory.persistence import StoryMemoryRevisionRecord


def sources_current(
    session: Session, target: ChapterId, refs: Iterable[tuple[str, str, str] | list[str]]
) -> bool:
    dependencies = list(refs)
    if not dependencies:
        return True

    def location(key: ChapterId) -> tuple[str, int, int, str] | None:
        row = session.execute(
            select(
                ChapterRecord.project_id,
                VolumeRecord.current_position,
                ChapterRecord.current_position,
                ChapterHeadRecord.revision_id,
            )
            .join_from(ChapterRecord, VolumeRecord, VolumeRecord.id == ChapterRecord.volume_id)
            .join_from(
                ChapterRecord, ChapterHeadRecord, ChapterHeadRecord.chapter_id == ChapterRecord.id
            )
            .where(ChapterRecord.id == key)
        ).one_or_none()
        return None if row is None else (str(row[0]), row[1], row[2], str(row[3]))

    here = location(target)
    if not here:
        return False
    for kind, key, revision in dependencies:
        if kind == "story_memory":
            model = StoryMemoryRevisionRecord
            latest = session.scalar(
                select(model).where(model.entity_id == key).order_by(model.version.desc()).limit(1)
            )
            if (
                latest is None
                or latest.id != revision
                or latest.payload.get("status") != "confirmed"
            ):
                return False
            origin = location(latest.chapter_id)
            revision = latest.payload["source_revision"]
        elif kind == "previous_chapter":
            origin = location(ChapterId.parse(key))
        elif kind == "scene_goal":
            # P1-03: only the selected scene's own content version matters; edits to
            # other scenes or chapter-level fields leave this request current.
            if scene_goal_version(session, str(target), key) != revision:
                return False
            continue
        else:
            continue
        if not origin or origin[0] != here[0] or origin[1:3] >= here[1:3] or origin[3] != revision:
            return False
    return True


def scene_goal_version(session: Session, chapter_id: str, scene_id: str) -> str | None:
    """Content version of a scene in the chapter's current plan, ``None`` if absent."""
    from aiwebnovel.chapter_planning.models import raw_scene_version
    from aiwebnovel.chapter_planning.persistence import ChapterPlanningRepository

    current = ChapterPlanningRepository.current_record(session, chapter_id)
    return None if current is None else raw_scene_version(current.payload.get("scenes"), scene_id)


def trial_sources_current(
    session: Session, chapter_id: str, manuscript_revision: str, plan_revision: str
) -> bool:
    """Check both frozen inputs before claiming either half of a comparison."""
    from aiwebnovel.chapter_planning.persistence import ChapterPlanningRepository
    from aiwebnovel.novel_structure.persistence.workflow_transaction import load_workflow_chapter

    chapter = load_workflow_chapter(session, chapter_id)
    plan = ChapterPlanningRepository.current_revision_id(session, chapter_id)
    return str(chapter.head.revision_id) == manuscript_revision and plan == plan_revision
