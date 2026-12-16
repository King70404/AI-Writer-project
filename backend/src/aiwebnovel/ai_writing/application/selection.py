"""P1-04 contracts shared by the context builder, story memory reviews and story control.

The selection service (story control) answers one ``SelectionRequest`` with labelled
context sources and a manifest; the writing context builder places them, enforces required
material against the budget and checks the final serialized text before anything is saved.
Nothing here calls a model.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Literal

from aiwebnovel.ai_writing.application.models import (
    ContextSource,
    SceneTarget,
    SelectionManifest,
)

# "character": one character's action simulation (P1-05) sees only what that character
# can reach: their own beliefs, situation, profile and the events they took part in.
Purpose = Literal["writer", "reviewer", "character"]
# Secrets shorter than this match too much ordinary prose to be checked verbatim.
MIN_SECRET_LENGTH = 4


@dataclass(frozen=True, slots=True)
class SelectionRequest:
    chapter_id: str
    purpose: Purpose
    scene_target: SceneTarget | None = None
    story_event_id: str | None = None
    branch_id: str | None = None
    # Required for the "character" purpose: whose reachable material to select.
    character_id: str | None = None


@dataclass(frozen=True, slots=True)
class SelectionResult:
    # Placed right after the scene goal, before plans and broad background.
    lead_sources: tuple[ContextSource, ...]
    # Confirmed earlier facts ranked with the request focus (replaces the plain recall).
    memory_source: ContextSource | None
    manifest: SelectionManifest
    # Lead source names whose text must arrive whole (pinned or required material).
    required_sources: frozenset[str] = frozenset()
    # Broad sources the author excluded for this chapter (``story_bible``, ``outline`` …).
    excluded_sources: frozenset[str] = frozenset()
    # (proposition id, text) the writer must not receive through any source (reviewer: none).
    withheld: tuple[tuple[str, str], ...] = ()
    # Sources allowed to name a withheld text because they state it as a prohibition.
    leak_exempt_sources: frozenset[str] = field(default_factory=lambda: frozenset({"scene_goal"}))
    # (item key, text) of every included lead item, so a request can cite single items.
    item_texts: tuple[tuple[str, str], ...] = ()


SelectionReader = Callable[[SelectionRequest], SelectionResult]
SelectionVerifier = Callable[[str, SelectionManifest | None], None]


def normalize(text: str) -> str:
    """Compare secrets without being fooled by width, case or whitespace differences."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", "", folded)


def leaked(
    withheld: Iterable[tuple[str, str]], sources: Iterable[ContextSource], exempt: frozenset[str]
) -> list[tuple[str, str]]:
    """(source name, proposition id) pairs where a withheld secret appears in a sent source."""
    secrets = [
        (key, normalize(text))
        for key, text in withheld
        if len(normalize(text)) >= MIN_SECRET_LENGTH
    ]
    found: list[tuple[str, str]] = []
    for source in sources:
        if source.source in exempt or source.omitted_reason is not None or not source.text:
            continue
        body = normalize(source.text)
        for secret, needle in secrets:
            if needle in body and (source.source, secret) not in found:
                found.append((source.source, secret))
    return found


@dataclass(frozen=True, slots=True)
class PlannedSceneBrief:
    scene_id: str
    title: str
    character_ids: tuple[str, ...]
    open_questions: str


@dataclass(frozen=True, slots=True)
class PlanBrief:
    """What selection reads from a saved chapter plan (never another scene's goal or reveals)."""

    revision_id: str
    text: str
    scenes: tuple[PlannedSceneBrief, ...]


PlanReader = Callable[[str], PlanBrief | None]
