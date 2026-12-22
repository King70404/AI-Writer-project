"""P2-05 material for chapter-end and volume-end reviews (章卷评审), read only.

Reuses what the author already saved: the volume's chapter outline (novel structure),
the book plan (P1-06: main and sub lines, stages, plot threads, dormant items) and the
adopted layered summaries (P1-07). Summaries whose coverage no longer matches the text are
labelled "需重新核对"; missing plans or summaries are stated as missing, never invented.
Nothing here calls a model.
"""

from collections.abc import Callable
from typing import Any

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.application.queries import (
    GetChapterQuery,
    ListProjectChaptersQuery,
    ListVolumesQuery,
)

MAX_SOURCE = 6_000
TRUNCATED = "\n…(资料过长，已截断)"
STATUS = {
    "planned": "计划",
    "in_progress": "进行中",
    "reached": "已达成",
    "deferred": "推迟",
    "abandoned": "放弃",
    "planted": "已埋",
    "advancing": "推进中",
    "paid_off": "已兑现",
}
LINES = {"main": "主线", "sub": "支线", "unspecified": "线索"}
TURNS = {
    "delayed": "延迟",
    "transformed": "变形",
    "partial_payoff": "部分兑现",
    "paid_off": "回收",
    "abandoned": "放弃",
}


def _clip(text: str) -> str:
    return text if len(text) <= MAX_SOURCE else text[:MAX_SOURCE] + TRUNCATED


def arc_reader(structure: Any, control: Any) -> Callable[[str, str], list[dict[str, Any]]]:
    """(chapter id, "chapter" | "volume") -> labelled sources for an arc review."""

    def read(chapter_id: str, scope: str) -> list[dict[str, Any]]:
        chapter = structure.get_chapter(GetChapterQuery(chapter_id))
        project_id = chapter.project_id
        volumes = list(structure.list_volumes(ListVolumesQuery(project_id)))
        volume = next((item for item in volumes if item.volume_id == chapter.volume_id), None)
        chapters = [
            item
            for item in structure.list_project_chapters(ListProjectChaptersQuery(project_id))
            if item.volume_id == chapter.volume_id
        ]
        position = next(
            (index for index, item in enumerate(chapters) if item.chapter_id == chapter_id), 0
        )
        # A chapter review sees the volume up to this chapter; a volume review all of it.
        shown = chapters if scope == "volume" else chapters[: position + 1]
        sources: list[dict[str, Any]] = []
        lines = [
            f"本卷: {volume.title if volume else '未知'}",
            f"卷纲: {(volume.summary if volume else '') or '(作者未填写)'}",
            f"本卷共 {len(chapters)} 章; 当前为第 {position + 1} 章"
            + ("(卷末)" if position + 1 == len(chapters) else ""),
        ]
        for index, item in enumerate(shown, start=1):
            mark = " ← 本章" if item.chapter_id == chapter_id else ""
            lines.append(f"第{index}章 {item.title}{mark}: {item.summary or '(无章纲)'}")
        sources.append(
            {
                "source": "volume_outline",
                "text": _clip("\n".join(lines)),
                "references": [[item.chapter_id, item.current_revision_id] for item in shown],
            }
        )
        plan = getattr(control, "book_plan_service", None)
        if plan is not None:
            try:
                board = plan.board(project_id)
            except DomainError:
                board = None
            if board is not None:
                text: list[str] = []
                references: list[list[str]] = []
                for line in board.lines:
                    if line.status != "active" or (
                        line.scope == "volume" and line.volume_id != chapter.volume_id
                    ):
                        continue
                    stages = "; ".join(
                        f"{stage.stage.title}({STATUS.get(stage.stage.status, stage.stage.status)})"
                        + (" 需复核" if stage.needs_review else "")
                        for stage in line.stages
                    )
                    text.append(
                        f"[{'全书' if line.scope == 'book' else '本卷'}{LINES.get(line.line, line.line)}] {line.title}"
                        f": 冲突 {line.conflict or '(未写)'}; 结局 {line.outcome or line.ending}"
                        f"; 阶段 {stages or '(无)'}"
                    )
                    references.append([line.goal_id, str(line.goal_version)])
                for thread in board.threads:
                    text.append(
                        f"[伏笔] {thread.title}({STATUS.get(thread.status, thread.status)})"
                        + "".join(
                            f"; {TURNS.get(turn.kind, turn.kind)}: {turn.reason}"
                            for turn in thread.dispositions
                        )
                    )
                    references.append([thread.thread_id, str(thread.version)])
                for item in board.dormant:
                    text.append(f"[久未出现] {item.title}: {item.reason}")
                if text:
                    sources.append(
                        {
                            "source": "book_plan",
                            "text": _clip("\n".join(text)),
                            "references": references,
                        }
                    )
        closure = getattr(control, "closure_service", None)
        if closure is not None:
            try:
                views = closure.summary_views(project_id)
            except DomainError:
                views = []
            ids = {item.chapter_id for item in shown}
            text = []
            references = []
            for view in views:
                summary = view.summary
                if summary.status != "active":
                    continue
                wanted = (
                    summary.level == "book"
                    or (summary.level == "volume" and summary.volume_id == chapter.volume_id)
                    or (summary.level == "chapter" and summary.chapter_id in ids)
                )
                if not wanted:
                    continue
                label = {"book": "全书", "volume": "本卷", "chapter": "章"}[summary.level]
                stale = "(需重新核对)" if view.stale else ""
                partial = "(只覆盖部分正文)" if summary.partial else ""
                text.append(f"[{label}摘要{stale}{partial}] {summary.title}: {summary.text}")
                references.append([summary.id, str(summary.version)])
            if text:
                sources.append(
                    {
                        "source": "layered_summaries",
                        "text": _clip("\n".join(text)),
                        "references": references,
                    }
                )
        return sources

    return read
