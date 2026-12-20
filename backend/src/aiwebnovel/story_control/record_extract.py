"""Pure mapping from one authoritative record revision to its derived index entry."""

from typing import Any

from aiwebnovel.story_control.models import Event, Goal, State, Thread
from aiwebnovel.story_control.record_index_models import Entry, RecordKind, SourceRef
from aiwebnovel.story_memory.models import Fact

INDEXED_CONTROL_KINDS = frozenset({"goal", "thread", "event", "state"})


def parse_record(kind: str, payload: dict[str, Any]) -> Fact | Goal | Thread | Event | State:
    if kind == "fact":
        return Fact.model_validate(payload)
    if kind == "goal":
        return Goal.model_validate(payload)
    if kind == "thread":
        return Thread.model_validate(payload)
    if kind == "event":
        return Event.model_validate(payload)
    if kind == "state":
        return State.model_validate(payload)
    raise ValueError("Not an indexed record kind.")


def entry_of(record: Fact | Goal | Thread | Event | State, seq: int) -> Entry:
    """Summary columns and every reference a record makes; deterministic and I/O free."""
    refs: list[SourceRef] = []

    def ref(target_type: str, target_id: str | None, role: str, rev: str | None = None) -> None:
        if target_id:
            refs.append(SourceRef(target_type, target_id, rev, role))  # type: ignore[arg-type]

    common: dict[str, Any] = {
        "entity_id": record.id,
        "version": record.version,
        "revision_id": record.revision_id,
        "seq": seq,
        "updated_at": record.updated_at,
    }
    kind: RecordKind
    if isinstance(record, Fact):
        kind = "fact"
        ref("chapter", record.chapter_id, "fact_source", record.source_revision)
        extra: dict[str, Any] = {
            "chapter_id": record.chapter_id,
            "status": record.status,
            "archived": record.status == "rejected",
            "title": record.title,
        }
    elif isinstance(record, Goal):
        kind = "goal"
        ref("volume", record.volume_id, "goal_volume")
        for parent in record.parent_goal_ids:
            ref("goal", parent, "parent_goal")
        for link in record.links:
            ref("chapter", link.chapter_id, "goal_link", link.chapter_revision_id)
        # Integration C: P1-06 stages cite planned-scene chapters and the goals/events they
        # depend on (thread, state and stage keys have no source target type).
        for stage in record.stages:
            for scene in stage.required_scenes:
                ref("chapter", scene.chapter_id, "stage_scene")
            for key in stage.depends_on:
                node, _, node_id = key.partition(":")
                if node in ("goal", "event"):
                    ref(node, node_id, "stage_depends")
        extra = {
            "volume_id": record.volume_id,
            "status": record.status,
            "archived": record.status == "archived",
            "title": record.title,
        }
    elif isinstance(record, Thread):
        kind = "thread"
        ref("chapter", record.planned_setup_chapter_id, "planned_setup")
        ref("chapter", record.planned_payoff_chapter_id, "planned_payoff")
        ref("volume", record.planned_payoff_volume_id, "planned_payoff")
        for character in record.character_ids:
            ref("character", character, "thread_character")
        for anchor in record.anchors:
            ref("chapter", anchor.chapter_id, anchor.role, anchor.chapter_revision_id)
        extra = {
            "status": record.status,
            "archived": record.status == "abandoned",
            "title": record.title,
        }
    elif isinstance(record, Event):
        kind = "event"
        ref("chapter", record.chapter_id, "narrated")
        ref("character", record.viewpoint_character_id, "viewpoint")
        for character in record.character_ids:
            ref("character", character, "event_character")
        for other in record.after_event_ids:
            ref("event", other, "after")
        for other in record.before_event_ids:
            ref("event", other, "before")
        for other in record.simultaneous_event_ids:
            ref("event", other, "simultaneous")
        extra = {
            "chapter_id": record.chapter_id,
            "status": "archived" if record.archived else "active",
            "archived": record.archived,
            "title": record.title,
            "scene_key": record.scene_key,
            "scene_step": record.scene_step,
            "branch_id": record.branch_id,
        }
    else:
        kind = "state"
        ref("character", record.character_id, "state_character")
        ref("event", record.start_event_id, "start")
        ref("event", record.end_event_id, "end")
        # Integration C: P1-02 counterpart character and quoted evidence chapters.
        ref("character", record.target_character_id, "state_target")
        for evidence in record.evidence:
            ref("chapter", evidence.chapter_id, "state_evidence", evidence.chapter_revision_id)
        for fact_id in record.fact_ids:
            ref("fact", fact_id, "state_fact")
        extra = {
            "status": "archived" if record.archived else "active",
            "archived": record.archived,
            "title": record.label,
            "character_id": record.character_id,
            "start_event_id": record.start_event_id,
            "end_event_id": record.end_event_id,
        }
    # Repeated references (one chapter cited twice by a goal link) collapse to one row.
    unique = tuple(dict.fromkeys(refs))
    return Entry(kind=kind, **common, **extra, sources=unique)
