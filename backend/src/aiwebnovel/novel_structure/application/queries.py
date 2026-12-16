"""Immutable primitive inputs for novel-structure current-state queries."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GetOutlineQuery:
    outline_id: str


@dataclass(frozen=True, slots=True)
class GetOutlineForProjectQuery:
    project_id: str


@dataclass(frozen=True, slots=True)
class GetVolumeQuery:
    volume_id: str


@dataclass(frozen=True, slots=True)
class ListVolumesQuery:
    project_id: str


@dataclass(frozen=True, slots=True)
class GetChapterQuery:
    chapter_id: str


@dataclass(frozen=True, slots=True)
class GetChapterContentQuery:
    chapter_id: str


@dataclass(frozen=True, slots=True)
class ListChaptersQuery:
    volume_id: str


@dataclass(frozen=True, slots=True)
class ListProjectChaptersQuery:
    """Every chapter of a Project in book order, without reading manuscripts (P1-08)."""

    project_id: str


@dataclass(frozen=True, slots=True)
class ListChapterPlacesQuery:
    """Every chapter's place (volume, position, current revision) in book order (P1-08)."""

    project_id: str


__all__ = [
    "GetChapterContentQuery",
    "GetChapterQuery",
    "GetOutlineForProjectQuery",
    "GetOutlineQuery",
    "GetVolumeQuery",
    "ListChapterPlacesQuery",
    "ListChaptersQuery",
    "ListProjectChaptersQuery",
    "ListVolumesQuery",
]
