"""P2-01 read-only adapters over sources that have no application service of their own.

External handoffs (D2) keep their frozen context and imported candidates in their own
tables, and stepwise runs keep the source versions they cited in their stored manifest.
These readers only read; the owning modules keep their data and their own adoption checks.
They are composed by the AI workflow composition root.
"""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class ExternalCandidate:
    id: str
    text: str
    adopted: bool


@dataclass(frozen=True, slots=True)
class HandoffSnapshot:
    id: str
    chapter_id: str
    base_revision: str
    base_version: int
    context: dict[str, Any]
    needs_recheck: bool
    candidates: tuple[ExternalCandidate, ...]


def handoff_reader(sessions: Callable[[], Session]) -> Callable[[str], list[HandoffSnapshot]]:
    def read(chapter_id: str) -> list[HandoffSnapshot]:
        from aiwebnovel.handoff.persistence import ExternalCandidateRecord, HandoffRecord
        from aiwebnovel.handoff.web import needs_recheck

        with sessions() as session:
            result: list[HandoffSnapshot] = []
            for record in session.scalars(
                select(HandoffRecord)
                .where(HandoffRecord.chapter_id == chapter_id)
                .order_by(HandoffRecord.id.desc())
                .limit(100)
            ).all():
                candidates = tuple(
                    ExternalCandidate(item.id, item.text, bool(item.adoption_key))
                    for item in session.scalars(
                        select(ExternalCandidateRecord)
                        .where(ExternalCandidateRecord.handoff_id == record.id)
                        .order_by(ExternalCandidateRecord.id)
                    ).all()
                )
                try:
                    context = json.loads(record.context)
                except ValueError:
                    context = {}
                result.append(
                    HandoffSnapshot(
                        record.id,
                        record.chapter_id,
                        record.base_revision,
                        record.base_version,
                        context if isinstance(context, dict) else {},
                        needs_recheck(session, record),
                        candidates,
                    )
                )
            return result

    return read


def dependency_checker(
    sessions: Callable[[], Session],
) -> Callable[[str, Iterable[tuple[str, str, str]]], bool]:
    """P0-03: whether every cited source version is still current for the chapter."""

    def check(chapter_id: str, refs: Iterable[tuple[str, str, str]]) -> bool:
        from aiwebnovel.db.source_versions import sources_current
        from aiwebnovel.novel_structure.identifiers import ChapterId

        with sessions() as session:
            return sources_current(session, ChapterId.parse(chapter_id), list(refs))

    return check
