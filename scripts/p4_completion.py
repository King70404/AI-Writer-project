"""P4-04 from continuous chapters to completion: observation points and a read-only report.

This tool only provides the *instrument and record format*. It reads one book's existing
data (chapter revisions, facts, events, plot threads, goals with P1-06 lines/stages/ending
options, P1-06 agendas, P1-07 impact reviews, the usage ledger with prices) from a copy of
the database **read-only**, computes what can be computed, and leaves everything that
needs human judgment as author-filled items. No model is called, nothing is written to
the database, and reader feedback stays "未授权、未收集" unless the author's record carries
an explicit authorization (off by default).

Sub-commands:

``points``         print or check the versioned observation points
                   (``sample_data/p4/completion/observation-points.json``).
``template``       write an empty author record for one book (promise ids pre-filled,
                   reader feedback disabled).
``validate-record``  check an author record file.
``report``         the observation report (JSON + Markdown) with the opening promise ↔
                   ending ↔ intentional-gap ledger and the four fixed conclusions
                   (软件能力 / 作品是否完成 / 作者是否获益 / 读者是否愿意继续).
``self-test``      build a small synthetic book in a new folder through the real application
                   and report on it; every output is marked "合成数据自检，不代表作品质量".

Exit codes: 0 ok, 1 refused or invalid, 2 invalid arguments.
"""

# Chinese labels use full-width punctuation by design.
# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

TOOL_VERSION = "p4-completion/1"
POINTS_FORMAT = "p4-completion-points/1"
RECORD_FORMAT = "p4-completion-author/1"
REPORT_FORMAT = "p4-completion-report/1"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = REPOSITORY_ROOT / "sample_data" / "p4"
POINTS_PATH = SAMPLE_ROOT / "completion" / "observation-points.json"

SYNTHETIC_BANNER = "合成数据自检，不代表作品质量"
UNMEASURED = "未测"
READER_DEFAULT = "未授权、未收集"
ROUGH = "工具粗算"
SOFTWARE_SCOPE = (
    "本报告只读核对这本书的数据可读性与证据完整性；规模、稳定性、备份恢复、索引重建与"
    " Windows 本地界面耗时以 P4-02 工程验收为准，本报告不作结论"
)

MODES = ("auto", "author", "mixed")
METRICS = (
    "chapter_continuity",
    "opening_promises",
    "completion_ledger",
    "foreshadowing",
    "volume_conflicts",
    "early_chapter_fixes",
    "repetition",
    "supporting_return",
    "viewpoints",
    "cross_volume_promises",
    "repeated_conflicts",
    "mainline_drift",
    "sublines",
    "author_fixes",
    "rework_cost",
)
REACH_KEYS = (
    "chapters_with_content",
    "non_whitespace_characters",
    "volumes_with_content",
    "author_declared_complete",
)
VERDICTS = ("yes", "no", "partial", "unknown")
VERDICT_LABELS = {"yes": "是", "no": "否", "partial": "部分", "unknown": "无法判断"}
PROMISE_DECISIONS = ("intentional_open", "confirmed_paid_off", "not_resolved")
STATUS_LABELS = {
    "paid_off": "兑现",
    "partial": "部分兑现",
    "intentional_open": "有意留白（作者确认）",
    "abandoned_pending": "放弃（有理由，待作者确认是否有意留白）",
    "delayed": "延迟",
    "open": "未兑现",
    "ending_undecided": "结局未定",
}
DANGLING = frozenset({"open", "delayed", "ending_undecided", "abandoned_pending"})
CONTINUE_ANSWERS = ("yes", "no", "unsure")
LOCAL_FIX_RATIO = 0.3
NGRAM = 8
_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)
_SENTENCE = re.compile(r"[^。！？!?…\n]+[。！？!?…]*")
_EVIDENCE_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


class CompletionError(ValueError):
    """A record, path or argument breaks a rule; the action is refused."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _ensure_backend_importable() -> None:
    try:
        import aiwebnovel  # noqa: F401
    except ModuleNotFoundError:
        sys.path.insert(0, os.fspath(REPOSITORY_ROOT / "backend" / "src"))


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise CompletionError(f"文件不存在：{path.as_posix()}") from error
    except json.JSONDecodeError as error:
        raise CompletionError(f"不是合法 JSON：{path.as_posix()}（{error.msg}）") from error


def write_json(path: Path, value: Any) -> None:
    if path.exists():
        raise CompletionError(f"文件已存在，不覆盖：{path.as_posix()}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def non_whitespace(text: str) -> int:
    return sum(not character.isspace() for character in text)


def _ts(value: Any) -> datetime | None:
    """Stored timestamps (naive UTC strings or aware ISO) as naive UTC; None if unknown."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment


def _aware(value: Any, label: str) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as error:
        raise CompletionError(f"{label} 必须是带时区的 ISO 时间") from error
    if moment.tzinfo is None:
        raise CompletionError(f"{label} 必须带时区")
    return moment


def _ratio(part: int, whole: int) -> float | None:
    return None if whole == 0 else round(part / whole, 4)


def _short(text: str, limit: int = 40) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# Observation points
# ---------------------------------------------------------------------------


def load_points(path: Path = POINTS_PATH) -> dict[str, Any]:
    document = load_json(path)
    errors = validate_points(document)
    if errors:
        raise CompletionError("观察点定义无效：" + "；".join(errors))
    return dict(document)


def validate_points(document: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(document, dict) or document.get("format") != POINTS_FORMAT:
        return [f"format 须为 {POINTS_FORMAT}"]
    points = document.get("points")
    if not isinstance(points, list) or not points:
        return ["points 须为非空列表"]
    seen_points: set[str] = set()
    seen_evidence: set[str] = set()
    for point in points:
        pid = point.get("id") if isinstance(point, dict) else None
        if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9_]+", pid):
            errors.append(f"观察点 id 无效：{pid!r}")
            continue
        if pid in seen_points:
            errors.append(f"观察点重复：{pid}")
        seen_points.add(pid)
        if not str(point.get("label", "")).strip():
            errors.append(f"{pid} 缺 label")
        reach = point.get("reach")
        if not isinstance(reach, dict) or not reach:
            errors.append(f"{pid} 缺 reach")
        else:
            for key, value in reach.items():
                if key not in REACH_KEYS:
                    errors.append(f"{pid} reach 未知条件：{key}")
                elif key == "author_declared_complete" and value is not True:
                    errors.append(f"{pid} author_declared_complete 只能为 true")
                elif key != "author_declared_complete" and (
                    not isinstance(value, int) or isinstance(value, bool) or value < 1
                ):
                    errors.append(f"{pid} reach.{key} 须为正整数")
        evidence = point.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append(f"{pid} 缺 evidence")
            continue
        for item in evidence:
            eid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(eid, str) or not _EVIDENCE_ID.fullmatch(eid):
                errors.append(f"{pid} 证据 id 无效：{eid!r}")
                continue
            if not eid.startswith(pid + "."):
                errors.append(f"{eid} 须以 {pid}. 开头")
            if eid in seen_evidence:
                errors.append(f"证据重复：{eid}")
            seen_evidence.add(eid)
            mode = item.get("mode")
            if mode not in MODES:
                errors.append(f"{eid} mode 须为 {'/'.join(MODES)}")
                continue
            if not str(item.get("label", "")).strip():
                errors.append(f"{eid} 缺 label")
            if mode in ("auto", "mixed") and item.get("metric") not in METRICS:
                errors.append(f"{eid} 的 metric 不是工具能计算的项：{item.get('metric')!r}")
            if mode == "author" and "metric" in item:
                errors.append(f"{eid} 为作者填写项，不应带 metric")
            if mode in ("author", "mixed") and not str(item.get("question", "")).strip():
                errors.append(f"{eid} 须写给作者的问题（question）")
    return errors


def evidence_ids(points: dict[str, Any], modes: Iterable[str] = MODES) -> list[str]:
    wanted = set(modes)
    return [
        item["id"]
        for point in points["points"]
        for item in point["evidence"]
        if item["mode"] in wanted
    ]


# ---------------------------------------------------------------------------
# Reading one book (read-only)
# ---------------------------------------------------------------------------


@dataclass
class Revision:
    number: int
    created_at: datetime | None
    content: str


@dataclass
class Chapter:
    id: str
    index: int  # 0-based reading order over all chapters
    volume_id: str
    volume_index: int
    volume_title: str
    title: str
    content: str
    chars: int
    revisions: list[Revision]
    first_content_at: datetime | None


@dataclass
class Book:
    database: Path
    project_id: str
    title: str
    tables: set[str]
    chapters: list[Chapter]
    volumes: list[dict[str, Any]]
    characters: dict[str, str]
    character_extra_revisions: list[datetime | None]
    controls: dict[str, list[dict[str, Any]]]
    control_history: list[dict[str, Any]]
    facts: list[dict[str, Any]]
    fact_versions: dict[str, int]
    agendas: dict[str, list[dict[str, Any]]]
    impact_reviews: list[dict[str, Any]]
    usage: list[dict[str, Any]]
    parse_errors: dict[str, int] = field(default_factory=dict)

    @property
    def content_chapters(self) -> list[Chapter]:
        return [chapter for chapter in self.chapters if chapter.chars > 0]

    def chapter(self, chapter_id: str | None) -> Chapter | None:
        if chapter_id is None:
            return None
        return self._by_id.get(chapter_id)

    def __post_init__(self) -> None:
        self._by_id = {chapter.id: chapter for chapter in self.chapters}


def formal_roots() -> list[Path]:
    roots: list[Path] = []
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        roots.append(Path(os.path.normpath(local)) / "AIWebNovel")
    try:
        _ensure_backend_importable()
        from aiwebnovel.core.config import Settings

        roots.append(Path(Settings().data_root))
    except Exception:  # noqa: BLE001 - settings unavailable: keep the env-based check
        pass
    return [root.resolve() for root in roots]


def resolve_database(data_root: Path | None, database: Path | None) -> Path:
    if (data_root is None) == (database is None):
        raise CompletionError("须且只能给出 --data-root 或 --database 之一")
    path = (
        database if database is not None else Path(data_root or ".") / "data" / "aiwebnovel.sqlite3"
    )
    path = path.resolve()
    for root in formal_roots():
        if path == root or path.is_relative_to(root):
            raise CompletionError(
                "不读取正式数据目录；请先用作者备份恢复出独立副本，再对副本运行（只读）"
            )
    if not path.is_file():
        raise CompletionError(f"数据库不存在：{path.as_posix()}")
    return path


def open_readonly(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


def list_projects(connection: sqlite3.Connection) -> list[tuple[str, str]]:
    rows = connection.execute(
        "SELECT p.id, r.title FROM projects p JOIN project_heads h ON h.project_id = p.id "
        "JOIN project_revisions r ON r.id = h.revision_id ORDER BY p.created_at"
    ).fetchall()
    return [(str(a), str(b)) for a, b in rows]


def _latest(rows: Iterable[tuple[Any, ...]]) -> dict[Any, tuple[Any, ...]]:
    """Keep the highest version per key; rows are (key, version, ...)."""
    latest: dict[Any, tuple[Any, ...]] = {}
    for row in rows:
        key, version = row[0], int(row[1])
        if key not in latest or version > int(latest[key][1]):
            latest[key] = row
    return latest


def load_book(database: Path, project_id: str | None) -> Book:
    _ensure_backend_importable()
    from pydantic import TypeAdapter, ValidationError

    from aiwebnovel.story_control.models import ControlItem

    adapter = TypeAdapter[Any](ControlItem)
    with closing(open_readonly(database)) as connection:
        tables = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        projects = list_projects(connection)
        if project_id is None:
            if len(projects) != 1:
                listing = "；".join(f"{pid}（{title}）" for pid, title in projects) or "无"
                raise CompletionError(
                    f"库中有 {len(projects)} 本书，请用 --project-id 指定：{listing}"
                )
            project_id, title = projects[0]
        else:
            matches = [title for pid, title in projects if pid == project_id]
            if not matches:
                raise CompletionError(f"库中没有这本书：{project_id}")
            title = matches[0]

        volume_rows = connection.execute(
            "SELECT v.id, v.current_position, r.title FROM volumes v "
            "JOIN volume_heads h ON h.volume_id = v.id JOIN volume_revisions r ON r.id = h.revision_id "
            "WHERE v.project_id = ? ORDER BY v.current_position, v.created_at",
            (project_id,),
        ).fetchall()
        volumes: list[dict[str, Any]] = [
            {"id": str(vid), "index": index, "title": str(vtitle)}
            for index, (vid, _position, vtitle) in enumerate(volume_rows)
        ]
        volume_index = {volume["id"]: volume for volume in volumes}
        chapter_rows = connection.execute(
            "SELECT c.id, c.volume_id, c.current_position, r.title, r.content FROM chapters c "
            "JOIN chapter_heads h ON h.chapter_id = c.id JOIN chapter_revisions r ON r.id = h.revision_id "
            "WHERE c.project_id = ?",
            (project_id,),
        ).fetchall()
        revisions: dict[str, list[Revision]] = defaultdict(list)
        for chapter_id, number, created, content in connection.execute(
            "SELECT r.chapter_id, r.revision_number, r.created_at, r.content FROM chapter_revisions r "
            "JOIN chapters c ON c.id = r.chapter_id WHERE c.project_id = ? "
            "ORDER BY r.chapter_id, r.revision_number",
            (project_id,),
        ):
            revisions[str(chapter_id)].append(Revision(int(number), _ts(created), str(content)))
        ordered = sorted(
            (row for row in chapter_rows if str(row[1]) in volume_index),
            key=lambda row: (volume_index[str(row[1])]["index"], int(row[2])),
        )
        chapters: list[Chapter] = []
        for index, (cid, vid, _position, ctitle, content) in enumerate(ordered):
            chapter_history = revisions.get(str(cid), [])
            first = next((rev.created_at for rev in chapter_history if rev.content.strip()), None)
            volume = volume_index[str(vid)]
            chapters.append(
                Chapter(
                    id=str(cid),
                    index=index,
                    volume_id=str(vid),
                    volume_index=int(volume["index"]),
                    volume_title=str(volume["title"]),
                    title=str(ctitle),
                    content=str(content),
                    chars=non_whitespace(str(content)),
                    revisions=chapter_history,
                    first_content_at=first,
                )
            )

        characters: dict[str, str] = {}
        extra_character_revisions: list[datetime | None] = []
        if {"characters", "character_heads", "character_revisions"} <= tables:
            for cid, name in connection.execute(
                "SELECT c.id, r.name FROM characters c JOIN character_heads h ON h.character_id = c.id "
                "JOIN character_revisions r ON r.id = h.revision_id WHERE c.project_id = ?",
                (project_id,),
            ):
                characters[str(cid)] = str(name)
            extra_character_revisions = [
                _ts(created)
                for (created,) in connection.execute(
                    "SELECT r.created_at FROM character_revisions r JOIN characters c "
                    "ON c.id = r.character_id WHERE c.project_id = ? AND r.revision_number > 1",
                    (project_id,),
                )
            ]

        parse_errors: Counter[str] = Counter()
        controls: dict[str, list[dict[str, Any]]] = defaultdict(list)
        history: list[dict[str, Any]] = []
        control_rows = connection.execute(
            "SELECT entity_id, version, kind, payload, created_at FROM story_control_revisions "
            "WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        for _entity, version, kind, payload, created in control_rows:
            document = json.loads(payload) if isinstance(payload, str) else payload
            history.append(
                {
                    "kind": str(kind),
                    "version": int(version),
                    "created_at": _ts(created),
                    "retracted": bool(isinstance(document, dict) and document.get("retracted")),
                }
            )
        latest = _latest(((r[2], r[0]), r[1], r[3]) for r in control_rows)
        for (kind, _entity), (_key, _version, payload) in latest.items():
            document = json.loads(payload) if isinstance(payload, str) else payload
            if not isinstance(document, dict) or document.get("retracted"):
                continue
            try:
                item = adapter.validate_python(document)
                controls[str(kind)].append(adapter.dump_python(item, mode="json"))
            except ValidationError:
                parse_errors[str(kind)] += 1

        fact_rows = connection.execute(
            "SELECT entity_id, version, payload FROM story_memory_revisions WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        fact_versions: Counter[str] = Counter(str(row[0]) for row in fact_rows)
        facts = []
        for _entity, _version, payload in _latest(fact_rows).values():
            document = json.loads(payload) if isinstance(payload, str) else payload
            if isinstance(document, dict):
                facts.append(document)
            else:
                parse_errors["fact"] += 1

        agendas: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if "story_agenda_revisions" in tables:
            for agenda_id, version, payload, created in connection.execute(
                "SELECT agenda_id, version, payload, created_at FROM story_agenda_revisions "
                "WHERE project_id = ? ORDER BY agenda_id, version",
                (project_id,),
            ):
                document = json.loads(payload) if isinstance(payload, str) else payload
                agendas[str(agenda_id)].append(
                    {
                        "version": int(version),
                        "created_at": _ts(created),
                        **dict(document),
                    }
                )
        impact_reviews: list[dict[str, Any]] = []
        if "story_impact_reviews" in tables:
            for payload, created in connection.execute(
                "SELECT payload, created_at FROM story_impact_reviews WHERE project_id = ?",
                (project_id,),
            ):
                document = json.loads(payload) if isinstance(payload, str) else payload
                impact_reviews.append({"created_at": _ts(created), **dict(document)})

        usage: list[dict[str, Any]] = []
        if "model_usage_attempts" in tables:
            priced = {"model_budget_reservations", "model_price_revisions"} <= tables
            columns = (
                "a.operation, a.chapter_id, a.status, a.started_at, a.input_characters, "
                "a.output_characters, a.reported_input_tokens, a.reported_output_tokens, "
                "a.reported_total_tokens, a.cached_input_tokens, a.cache_write_tokens, "
                "a.cache_details_status"
            )
            if priced:
                query = (
                    f"SELECT {columns}, r.reserved_micros, r.currency, p.input_micros_per_million, "
                    "p.output_micros_per_million, p.cached_input_micros_per_million, "
                    "p.cache_write_micros_per_million FROM model_usage_attempts a "
                    "LEFT JOIN model_budget_reservations r ON r.attempt_id = a.id "
                    "LEFT JOIN model_price_revisions p ON p.id = r.price_revision_id "
                    "WHERE a.project_id = ?"
                )
            else:
                query = (
                    f"SELECT {columns}, NULL, NULL, NULL, NULL, NULL, NULL "
                    "FROM model_usage_attempts a WHERE a.project_id = ?"
                )
            names = [
                "operation",
                "chapter_id",
                "status",
                "started_at",
                "input_characters",
                "output_characters",
                "reported_input_tokens",
                "reported_output_tokens",
                "reported_total_tokens",
                "cached_input_tokens",
                "cache_write_tokens",
                "cache_details_status",
                "reserved_micros",
                "currency",
                "input_rate",
                "output_rate",
                "cached_rate",
                "write_rate",
            ]
            for row in connection.execute(query, (project_id,)):
                record = dict(zip(names, row, strict=True))
                record["started_at"] = _ts(record["started_at"])
                usage.append(record)

    return Book(
        database=database,
        project_id=str(project_id),
        title=title,
        tables=tables,
        chapters=chapters,
        volumes=volumes,
        characters=characters,
        character_extra_revisions=extra_character_revisions,
        controls=dict(controls),
        control_history=history,
        facts=facts,
        fact_versions=dict(fact_versions),
        agendas=dict(agendas),
        impact_reviews=impact_reviews,
        usage=usage,
        parse_errors=dict(parse_errors),
    )


# ---------------------------------------------------------------------------
# Metrics (each returns a JSON-able dict; nothing here judges quality)
# ---------------------------------------------------------------------------


def _ordinal(chapter: Chapter | None) -> int | None:
    return None if chapter is None else chapter.index + 1


def _anchor_chapters(book: Book, thread: dict[str, Any], role: str) -> list[Chapter]:
    found = [book.chapter(a["chapter_id"]) for a in thread.get("anchors", []) if a["role"] == role]
    for disposition in thread.get("dispositions", []):
        evidence = disposition.get("evidence")
        if evidence and evidence.get("role") == role:
            found.append(book.chapter(evidence["chapter_id"]))
    return sorted((c for c in found if c is not None), key=lambda c: c.index)


def chapter_continuity(book: Book) -> dict[str, Any]:
    content = book.content_chapters
    last = content[-1].index if content else -1
    gaps = [c for c in book.chapters if c.chars == 0 and c.index < last]
    return {
        "chapters": len(book.chapters),
        "chapters_with_content": len(content),
        "empty_before_last_written": [
            {"chapter": _ordinal(c), "title": c.title, "volume": c.volume_title} for c in gaps
        ],
        "note": "工具只列出最后一个有正文章节之前的空章（断档）；每章是否承接需作者判断",
    }


def default_opening(book: Book) -> int:
    count = len(book.content_chapters)
    return max(1, min(10, math.ceil(count * 0.1))) if count else 0


def foreshadowing(book: Book, long_range: int) -> dict[str, Any]:
    threads = book.controls.get("thread", [])
    status = Counter(thread.get("status", "planned") for thread in threads)
    planted = [t for t in threads if _anchor_chapters(book, t, "setup")]
    paid = [t for t in planted if t.get("status") == "paid_off"]
    distances = []
    long_payoffs = []
    cross_volume = 0
    for thread in paid:
        setup = _anchor_chapters(book, thread, "setup")[0]
        payoffs = _anchor_chapters(book, thread, "payoff")
        if not payoffs:
            continue
        payoff = payoffs[-1]
        distance = payoff.index - setup.index
        distances.append(distance)
        if payoff.volume_index > setup.volume_index:
            cross_volume += 1
        if distance >= long_range:
            long_payoffs.append(
                {
                    "thread": thread["id"],
                    "title": thread["title"],
                    "setup": _ordinal(setup),
                    "payoff": _ordinal(payoff),
                    "distance": distance,
                }
            )
    content = book.content_chapters
    last = content[-1].index if content else -1
    dormant = []
    for thread in threads:
        if thread.get("status") not in ("planted", "advancing"):
            continue
        anchors = [
            c
            for role in ("setup", "advance", "partial_payoff")
            for c in _anchor_chapters(book, thread, role)
        ]
        if anchors and last - max(c.index for c in anchors) >= long_range:
            dormant.append(thread["id"])
    dispositions = Counter(d["kind"] for thread in threads for d in thread.get("dispositions", []))
    long_payoffs.sort(key=lambda row: -row["distance"])
    return {
        "threads": len(threads),
        "by_status": dict(sorted(status.items())),
        "with_setup_evidence": len(planted),
        "paid_off_with_setup": len(paid),
        "payoff_rate": _ratio(len(paid), len(planted)),
        "payoff_rate_definition": "已兑现 ÷ 有埋设证据的伏笔（含已放弃）",
        "abandoned_with_reason": sum(
            1 for t in threads if t.get("status") == "abandoned" and str(t.get("note", "")).strip()
        ),
        "long_range_threshold_chapters": long_range,
        "long_range_payoffs": len(long_payoffs),
        "long_range_examples": long_payoffs[:20],
        "cross_volume_payoffs": cross_volume,
        "median_payoff_distance": sorted(distances)[len(distances) // 2] if distances else None,
        "open_dormant": len(dormant),
        "open_dormant_examples": dormant[:20],
        "dispositions": dict(sorted(dispositions.items())),
    }


def evidence_integrity(book: Book) -> dict[str, Any]:
    total = found = missing_chapter = stale_revision = 0
    current = {c.id: c for c in book.chapters}
    heads = {c.id: (c.revisions[-1] if c.revisions else None) for c in book.chapters}

    def check(chapter_id: str, quote: str | None) -> None:
        nonlocal total, found, missing_chapter
        if not quote:
            return
        total += 1
        chapter = current.get(chapter_id)
        if chapter is None:
            missing_chapter += 1
        elif quote.strip() in chapter.content:
            found += 1

    for thread in book.controls.get("thread", []):
        for anchor in thread.get("anchors", []):
            check(anchor["chapter_id"], anchor.get("quote"))
    for goal in book.controls.get("goal", []):
        for link in goal.get("links", []):
            check(link["chapter_id"], link.get("quote"))
    for fact in book.facts:
        if fact.get("status") == "confirmed":
            check(str(fact.get("chapter_id")), fact.get("quote"))
            if heads.get(str(fact.get("chapter_id"))) is not None and fact.get("stale"):
                stale_revision += 1
    return {
        "quotes_checked": total,
        "quote_found_in_current_text": found,
        "quote_missing": total - found - missing_chapter,
        "chapter_missing": missing_chapter,
        "found_rate": _ratio(found, total),
        "facts_marked_stale": stale_revision,
        "parse_errors": book.parse_errors,
        "missing_tables": sorted(
            {
                "story_agenda_revisions",
                "story_impact_reviews",
                "model_budget_reservations",
            }
            - book.tables
        ),
    }


def _goal_row(book: Book, goal: dict[str, Any]) -> dict[str, Any]:
    stages = goal.get("stages", [])
    reached = sum(1 for s in stages if s.get("status") == "reached")
    closed = sum(1 for s in stages if s.get("status") in ("reached", "abandoned"))
    chapters = [
        book.chapter(link["chapter_id"])
        for link in goal.get("links", [])
        if link.get("status") == "reflected"
    ]
    chapters += [
        book.chapter(scene.get("chapter_id"))
        for stage in stages
        if stage.get("status") == "reached"
        for scene in stage.get("required_scenes", [])
    ]
    ending_chapter = max((c.index for c in chapters if c is not None), default=None)
    outcome = str(goal.get("outcome", "")).strip()
    if not outcome:
        status = "ending_undecided"
    elif stages and closed < len(stages):
        status = "partial"
    else:
        status = "paid_off"
    return {
        "id": f"goal:{goal['id']}",
        "source": "全书目标" if goal.get("scope") == "book" else "分卷目标",
        "title": goal["title"],
        "line": {"main": "主线", "sub": "支线"}.get(goal.get("line", "unspecified"), "线别未标注"),
        "opening_chapter": None,
        "ending": (
            f"结局已定：{_short(outcome)}；阶段 {reached}/{len(stages)} 已达成"
            if outcome
            else f"结局未定（备选结局 {len(goal.get('ending_options', []))} 个）"
        ),
        "ending_chapter": None if ending_chapter is None else ending_chapter + 1,
        "auto_status": status,
        "reason": "",
    }


def _thread_row(book: Book, thread: dict[str, Any]) -> dict[str, Any]:
    setup = _anchor_chapters(book, thread, "setup")
    planned = book.chapter(thread.get("planned_setup_chapter_id"))
    opening = setup[0] if setup else planned
    status = thread.get("status", "planned")
    dispositions = thread.get("dispositions", [])
    reason = ""
    ending_chapter = None
    if status == "paid_off":
        auto = "paid_off"
        payoffs = _anchor_chapters(book, thread, "payoff")
        ending_chapter = _ordinal(payoffs[-1]) if payoffs else None
        ending = f"已回收（第 {ending_chapter} 章）" if ending_chapter else "已回收（无章节证据）"
    elif status == "abandoned":
        auto = "abandoned_pending"
        reason = str(thread.get("note", "")).strip() or next(
            (d["reason"] for d in reversed(dispositions) if d["kind"] == "abandoned"),
            "",
        )
        ending = "已放弃"
    elif _anchor_chapters(book, thread, "partial_payoff"):
        auto = "partial"
        ending_chapter = _ordinal(_anchor_chapters(book, thread, "partial_payoff")[-1])
        ending = f"部分兑现（第 {ending_chapter} 章）"
    elif dispositions and dispositions[-1]["kind"] == "delayed":
        auto = "delayed"
        target = book.chapter(thread.get("planned_payoff_chapter_id"))
        ending = f"延迟至第 {_ordinal(target)} 章" if target else "延迟（计划兑现卷或未定）"
        reason = dispositions[-1]["reason"]
    else:
        auto = "open"
        ending = "未兑现"
    return {
        "id": f"thread:{thread['id']}",
        "source": "伏笔",
        "title": thread["title"],
        "line": {"high": "高优先级", "low": "低优先级"}.get(
            thread.get("priority", "normal"), "普通"
        ),
        "opening_chapter": _ordinal(opening),
        "ending": ending,
        "ending_chapter": ending_chapter,
        "auto_status": auto,
        "reason": reason,
    }


def opening_promises(book: Book, opening: int) -> list[dict[str, Any]]:
    """Active book goals plus threads set up (or planned) in the first ``opening`` chapters."""
    opening_ids = {c.id for c in book.content_chapters[:opening]}
    rows = [
        _goal_row(book, goal)
        for goal in book.controls.get("goal", [])
        if goal.get("scope") == "book" and goal.get("status", "active") == "active"
    ]
    for thread in book.controls.get("thread", []):
        setup = _anchor_chapters(book, thread, "setup")
        first = setup[0].id if setup else thread.get("planned_setup_chapter_id")
        if first in opening_ids:
            rows.append(_thread_row(book, thread))
    rank = {"主线": 0, "支线": 1, "线别未标注": 2}
    rows.sort(
        key=lambda row: (
            row["source"] != "全书目标",
            rank.get(row["line"], 3),
            row["opening_chapter"] or 0,
            row["title"],
        )
    )
    return rows


def completion_ledger(book: Book, record: dict[str, Any] | None, opening: int) -> dict[str, Any]:
    rows = opening_promises(book, opening)
    decisions = (record or {}).get("promises", {})
    warnings: list[str] = []
    known = {row["id"] for row in rows}
    for promise_id in decisions:
        if promise_id not in known:
            warnings.append(f"作者记录里的承诺不在本书开篇承诺中：{promise_id}")
    for extra in (record or {}).get("extra_promises", []):
        resolution = extra["resolution"]
        rows.append(
            {
                "id": extra["id"],
                "source": "作者补充",
                "title": extra["title"],
                "line": "",
                "opening_chapter": extra.get("chapter"),
                "ending": extra.get("reason", "") or STATUS_LABELS[resolution],
                "ending_chapter": extra.get("resolution_chapter"),
                "auto_status": resolution,
                "reason": extra.get("reason", ""),
                "author_entered": True,
            }
        )
    declared = (record or {}).get("declared_complete")
    for row in rows:
        decision = decisions.get(row["id"], {})
        kind = decision.get("decision")
        status = row["auto_status"]
        if kind == "intentional_open":
            status = "intentional_open"
            row["reason"] = decision.get("reason", "")
        elif kind == "not_resolved":
            status = "open"
        elif kind == "confirmed_paid_off" and status not in ("paid_off", "partial"):
            warnings.append(f"{row['id']} 作者确认兑现，但数据里没有兑现证据（保留工具判断）")
        row["author_decision"] = kind
        row["status"] = status
        row["status_label"] = STATUS_LABELS[status]
        row["needs_author"] = status in ("abandoned_pending",) or (
            status in ("paid_off", "partial") and kind != "confirmed_paid_off"
        )
        row["dangling_at_completion"] = bool(declared) and status in DANGLING
    counts = Counter(row["status"] for row in rows)
    return {
        "opening_chapters": opening,
        "definition": (
            f"开篇承诺 = 有效的全书目标 + 埋设（或计划埋设）在前 {opening} 个有正文章节的伏笔"
            " + 作者补充；结局与留白由数据推出，有意留白只能由作者确认"
        ),
        "rows": rows,
        "counts": {key: counts.get(key, 0) for key in STATUS_LABELS},
        "dangling": sum(counts.get(key, 0) for key in DANGLING),
        "declared_complete": declared,
        "warnings": warnings,
    }


def volume_conflicts(book: Book) -> dict[str, Any]:
    rows = []
    for goal in book.controls.get("goal", []):
        if goal.get("scope") != "volume" or goal.get("status", "active") != "active":
            continue
        row = _goal_row(book, goal)
        volume = next((v for v in book.volumes if v["id"] == goal.get("volume_id")), None)
        row["volume"] = None if volume is None else volume["title"]
        row["has_conflict"] = bool(str(goal.get("conflict", "")).strip())
        rows.append(row)
    complete = [r for r in rows if r["has_conflict"] and r["auto_status"] == "paid_off"]
    return {
        "volume_goals": len(rows),
        "with_conflict_and_decided_outcome": len(complete),
        "examples": complete[:10],
        "note": "“完整”只指矛盾已登记且结局已定、阶段均已结束；矛盾是否成立需作者判断",
    }


def _change_span(before: str, after: str) -> tuple[int, float]:
    limit = min(len(before), len(after))
    prefix = 0
    while prefix < limit and before[prefix] == after[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and before[-1 - suffix] == after[-1 - suffix]:
        suffix += 1
    longest = max(len(before), len(after))
    span = longest - prefix - suffix
    return span, (span / longest if longest else 0.0)


def early_chapter_fixes(book: Book) -> dict[str, Any]:
    # earliest first-content time among chapters after each position
    later_first: list[datetime | None] = [None] * len(book.chapters)
    running: datetime | None = None
    for chapter in reversed(book.chapters):
        later_first[chapter.index] = running
        if chapter.first_content_at is not None and (
            running is None or chapter.first_content_at < running
        ):
            running = chapter.first_content_at
    rows = []
    for chapter in book.chapters:
        moved_on = later_first[chapter.index]
        previous: str | None = None
        for revision in chapter.revisions:
            if (
                previous is not None
                and previous.strip()
                and revision.content != previous
                and moved_on is not None
                and revision.created_at is not None
                and revision.created_at > moved_on
            ):
                span, ratio = _change_span(previous, revision.content)
                rows.append(
                    {
                        "chapter": _ordinal(chapter),
                        "revision": revision.number,
                        "changed_characters": span,
                        "changed_ratio": round(ratio, 4),
                        "local": ratio <= LOCAL_FIX_RATIO,
                    }
                )
            previous = revision.content
    decisions = Counter(str(r.get("decision")) for r in book.impact_reviews)
    return {
        "early_chapter_revisions": len(rows),
        "local": sum(1 for r in rows if r["local"]),
        "local_threshold_ratio": LOCAL_FIX_RATIO,
        "examples": rows[:20],
        "impact_reviews": {
            "available": "story_impact_reviews" in book.tables,
            "keep": decisions.get("keep", 0),
            "setup": decisions.get("setup", 0),
            "rewrite": decisions.get("rewrite", 0),
        },
        "note": (
            "改早章 = 后面章节已开始写之后，再保存的早章新版本；局部 = 改动跨度（首尾相同部分之外）"
            f" ≤ {int(LOCAL_FIX_RATIO * 100)}%；后文是否被迫大改需作者判断"
        ),
    }


def repetition(book: Book) -> dict[str, Any]:
    content = book.content_chapters
    minimum = max(3, math.ceil(len(content) * 0.05))
    if len(content) < 3:
        return {"status": "章节不足 3 章，未计算", "method": ROUGH}
    seen: Counter[str] = Counter()
    per_chapter: list[set[str]] = []
    openings: Counter[str] = Counter()
    sentences = 0
    for chapter in content:
        compact = _PUNCT.sub("", chapter.content)
        grams = {compact[i : i + NGRAM] for i in range(max(0, len(compact) - NGRAM + 1))}
        per_chapter.append(grams)
        seen.update(grams)
        for sentence in _SENTENCE.findall(chapter.content):
            sentence = _PUNCT.sub("", sentence)
            if len(sentence) >= 6:
                sentences += 1
                openings[sentence[:4]] += 1
    repeated = {gram: n for gram, n in seen.items() if n >= minimum}
    touched = sum(1 for grams in per_chapter if grams & repeated.keys())
    top = sorted(repeated.items(), key=lambda item: (-item[1], item[0]))[:20]
    frequent_openings = [
        {"opening": text, "count": n, "share": round(n / sentences, 4)}
        for text, n in openings.most_common(20)
        if n >= 5 and n / sentences >= 0.02
    ]
    return {
        "method": ROUGH,
        "definition": (
            f"去标点空白后的 {NGRAM} 字片段出现在 ≥ {minimum} 个章节（≥3 章且 ≥5% 章节）；"
            "句首 4 字占全书句子 ≥2% 且 ≥5 次。只是字面统计，不判断是否刻意复沓"
        ),
        "min_chapters": minimum,
        "repeated_fragments": len(repeated),
        "chapters_touched": touched,
        "chapters_touched_ratio": _ratio(touched, len(content)),
        "top_fragments": [{"fragment": g, "chapters": n} for g, n in top],
        "frequent_openings": frequent_openings,
    }


def _appearances(book: Book) -> dict[str, set[int]]:
    seen: dict[str, set[int]] = defaultdict(set)
    for event in book.controls.get("event", []):
        chapter = book.chapter(event.get("chapter_id"))
        if chapter is None:
            continue
        for cid in [
            *event.get("character_ids", []),
            event.get("viewpoint_character_id"),
        ]:
            if cid:
                seen[cid].add(chapter.index)
    names = {cid: name for cid, name in book.characters.items() if len(name) >= 2}
    for chapter in book.content_chapters:
        for cid, name in names.items():
            if name in chapter.content:
                seen[cid].add(chapter.index)
    return seen


def supporting_return(book: Book, absence: int) -> dict[str, Any]:
    returns: list[dict[str, Any]] = []
    for cid, indexes in _appearances(book).items():
        ordered = sorted(indexes)
        for left, back in pairwise(ordered):
            if back - left > absence:
                returns.append(
                    {
                        "character": book.characters.get(cid, cid),
                        "absent_after": left + 1,
                        "returns_at": back + 1,
                        "gap": back - left - 1,
                    }
                )
    agenda_returns = []
    for agenda_id, versions in book.agendas.items():
        departed = False
        for version in versions:
            if version.get("status") == "departed":
                departed = True
            elif departed and version.get("status") == "active":
                agenda_returns.append(
                    {
                        "agenda": agenda_id,
                        "character": book.characters.get(
                            version.get("character_id", ""), version.get("character_id")
                        ),
                        "version": version["version"],
                    }
                )
                departed = False
    returns.sort(key=lambda row: -row["gap"])
    return {
        "absence_threshold_chapters": absence,
        "returns": len(returns),
        "examples": returns[:30],
        "agenda_departed_then_active": agenda_returns[:30],
        "agendas_available": "story_agenda_revisions" in book.tables,
        "method": f"{ROUGH}：事件登记的人物与视角 + 人物名字面出现（不识别别名）",
    }


def viewpoints(book: Book) -> dict[str, Any]:
    per_chapter: dict[int, Counter[str]] = defaultdict(Counter)
    for event in book.controls.get("event", []):
        chapter = book.chapter(event.get("chapter_id"))
        viewpoint = event.get("viewpoint_character_id")
        if chapter is not None and viewpoint:
            per_chapter[chapter.index][viewpoint] += 1
    dominant: list[tuple[int, str]] = []
    multi = 0
    for index in sorted(per_chapter):
        counter = per_chapter[index]
        if len(counter) > 1:
            multi += 1
        dominant.append((index, counter.most_common(1)[0][0]))
    switches = sum(1 for (_, a), (_, b) in pairwise(dominant) if a != b)
    first_seen: dict[str, int] = {}
    for index, viewpoint in dominant:
        first_seen.setdefault(viewpoint, index + 1)
    return {
        "chapters_with_viewpoint": len(dominant),
        "chapters_unknown": len(book.content_chapters) - len(dominant),
        "distinct_viewpoints": len(first_seen),
        "switches_between_chapters": switches,
        "chapters_with_several_viewpoints": multi,
        "first_chapter_per_viewpoint": [
            {"character": book.characters.get(cid, cid), "chapter": chapter}
            for cid, chapter in sorted(first_seen.items(), key=lambda item: item[1])
        ][:30],
        "method": "按事件登记的视角人物取每章主视角；没有事件视角的章节记为未知",
    }


def cross_volume_promises(book: Book) -> dict[str, Any]:
    content = book.content_chapters
    last_volume = content[-1].volume_index if content else -1
    paid_across = []
    open_across = []
    for thread in book.controls.get("thread", []):
        setup = _anchor_chapters(book, thread, "setup")
        if not setup:
            continue
        payoffs = _anchor_chapters(book, thread, "payoff")
        if (
            thread.get("status") == "paid_off"
            and payoffs
            and payoffs[-1].volume_index > setup[0].volume_index
        ):
            paid_across.append(thread["id"])
        elif (
            thread.get("status") in ("planted", "advancing") and setup[0].volume_index < last_volume
        ):
            open_across.append(thread["id"])
    return {
        "volumes": len(book.volumes),
        "volumes_with_content": len({c.volume_id for c in content}),
        "threads_paid_off_across_volumes": len(paid_across),
        "threads_open_from_earlier_volumes": len(open_across),
        "open_examples": open_across[:20],
        "book_goals": sum(1 for g in book.controls.get("goal", []) if g.get("scope") == "book"),
    }


def _bigrams(text: str) -> set[str]:
    compact = _PUNCT.sub("", text)
    return {compact[i : i + 2] for i in range(max(0, len(compact) - 1))}


def repeated_conflicts(book: Book, threshold: float = 0.6) -> dict[str, Any]:
    goals = [
        g
        for g in book.controls.get("goal", [])
        if g.get("status", "active") == "active" and str(g.get("conflict", "")).strip()
    ]
    if len(goals) > 600:
        return {
            "status": f"登记矛盾的目标 {len(goals)} 个，超过 600，未做两两比对",
            "method": ROUGH,
        }
    grams = [(g, _bigrams(str(g["conflict"]) + str(g.get("obstacle", "")))) for g in goals]
    pairs = []
    for i, (a, ga) in enumerate(grams):
        for b, gb in grams[i + 1 :]:
            if (
                a.get("volume_id") == b.get("volume_id")
                and a.get("scope") == b.get("scope") == "volume"
            ):
                continue
            union = ga | gb
            score = len(ga & gb) / len(union) if union else 0.0
            if score >= threshold:
                pairs.append({"a": a["title"], "b": b["title"], "similarity": round(score, 3)})
    pairs.sort(key=lambda row: -row["similarity"])
    return {
        "goals_with_conflict": len(goals),
        "similar_pairs": len(pairs),
        "examples": pairs[:20],
        "method": f"{ROUGH}：矛盾+阻碍文字的二字组 Jaccard ≥ {threshold}；是否重复冲突需作者判断",
    }


def mainline_drift(book: Book, window: int) -> dict[str, Any]:
    mains = [
        g
        for g in book.controls.get("goal", [])
        if g.get("scope") == "book"
        and g.get("line") == "main"
        and g.get("status", "active") == "active"
    ]
    if not mains:
        return {"status": "未标注主线（全书目标线别未标注），无法判断", "main_goals": 0}
    linked: set[str] = set()
    for goal in mains:
        linked.update(link["chapter_id"] for link in goal.get("links", []))
        for stage in goal.get("stages", []):
            linked.update(
                s["chapter_id"] for s in stage.get("required_scenes", []) if s.get("chapter_id")
            )
    content = book.content_chapters
    recent = content[-window:]
    per_volume = []
    for volume in book.volumes:
        chapters = [c for c in content if c.volume_id == volume["id"]]
        if chapters:
            hit = sum(1 for c in chapters if c.id in linked)
            per_volume.append({"volume": volume["title"], "chapters": len(chapters), "linked": hit})
    recent_hits = sum(1 for c in recent if c.id in linked)
    return {
        "main_goals": len(mains),
        "recent_window": len(recent),
        "recent_linked": recent_hits,
        "recent_linked_ratio": _ratio(recent_hits, len(recent)),
        "per_volume": per_volume,
        "note": "只统计与主线目标有登记关联（关联章节、阶段所需场景）的章节；未关联不等于漂移",
    }


def sublines(book: Book) -> dict[str, Any]:
    rows = [
        _goal_row(book, g)
        for g in book.controls.get("goal", [])
        if g.get("scope") == "book"
        and g.get("line") == "sub"
        and g.get("status", "active") == "active"
    ]
    counts = Counter(row["auto_status"] for row in rows)
    return {
        "sublines": len(rows),
        "by_status": {STATUS_LABELS[k]: v for k, v in sorted(counts.items())},
        "rows": rows[:50],
    }


class _Progress:
    """Writing progress at a moment = chapters whose first content existed by then."""

    def __init__(self, book: Book) -> None:
        self.firsts = sorted(c.first_content_at for c in book.chapters if c.first_content_at)

    def at(self, moment: datetime | None) -> int | None:
        if moment is None:
            return None
        low, high = 0, len(self.firsts)
        while low < high:
            middle = (low + high) // 2
            if self.firsts[middle] <= moment:
                low = middle + 1
            else:
                high = middle
        return low


def _bucket_label(progress: int | None, size: int) -> str:
    if progress is None:
        return "时间未知"
    start = (max(progress, 1) - 1) // size * size + 1
    return f"{start}-{start + size - 1}"


def author_fixes(book: Book, bucket: int) -> dict[str, Any]:
    progress = _Progress(book)
    curve: dict[str, Counter[str]] = defaultdict(Counter)
    edits: Counter[str] = Counter()
    retractions = 0
    for row in book.control_history:
        if row["retracted"]:
            retractions += 1
            curve[_bucket_label(progress.at(row["created_at"]), bucket)]["retraction"] += 1
        elif row["version"] >= 2:
            edits[row["kind"]] += 1
            curve[_bucket_label(progress.at(row["created_at"]), bucket)][f"{row['kind']}_edit"] += 1
    for moment in book.character_extra_revisions:
        curve[_bucket_label(progress.at(moment), bucket)]["character_edit"] += 1
    rejected = sum(1 for f in book.facts if f.get("status") == "rejected")
    fact_rewrites = sum(n - 1 for n in book.fact_versions.values() if n > 1)
    dispositions = sum(len(t.get("dispositions", [])) for t in book.controls.get("thread", []))
    agenda_edits = sum(max(0, len(v) - 1) for v in book.agendas.values())
    total = (
        sum(edits.values())
        + retractions
        + len(book.character_extra_revisions)
        + rejected
        + fact_rewrites
        + dispositions
        + len(book.impact_reviews)
        + agenda_edits
    )
    written = len(book.content_chapters)
    return {
        "method": (
            f"{ROUGH}：只数保存记录（故事记录与人物设定的再次保存、撤回、事实驳回与事实后续版本"
            "〔含确认〕、伏笔去向、影响复核、配角行动修订），无法区分作者手改与采用候选后的保存"
        ),
        "story_record_edits": dict(sorted(edits.items())),
        "story_record_retractions": retractions,
        "character_setting_edits": len(book.character_extra_revisions),
        "facts_rejected": rejected,
        "fact_revisions_after_first": fact_rewrites,
        "thread_dispositions": dispositions,
        "impact_reviews": len(book.impact_reviews),
        "agenda_edits": agenda_edits,
        "total": total,
        "per_10_written_chapters": None if not written else round(total / written * 10, 2),
        "curve_by_progress": {
            k: dict(v) for k, v in sorted(curve.items(), key=lambda kv: _sort_bucket(kv[0]))
        },
        "bucket_chapters": bucket,
    }


def _sort_bucket(label: str) -> tuple[int, int]:
    if "-" not in label:
        return (1, 0)
    return (0, int(label.split("-")[0]))


def rework_cost(book: Book, bucket: int) -> dict[str, Any]:
    _ensure_backend_importable()
    from aiwebnovel.usage.budget import (
        AttemptCost,
        cache_cost_is_upper,
        format_amount,
        settled_cost,
    )

    by_chapter: dict[str, dict[str, Any]] = {}
    for chapter in book.chapters:
        label = _bucket_label(chapter.index + 1, bucket)
        row = by_chapter.setdefault(
            label,
            {
                "chapters": 0,
                "revisions_after_first_content": 0,
                "attempts": 0,
                "input_characters": 0,
                "output_characters": 0,
                "cost": defaultdict(lambda: [0, 0]),
                "unpriced_attempts": 0,
            },
        )
        row["chapters"] += 1
        nonempty = [rev for rev in chapter.revisions if rev.content.strip()]
        row["revisions_after_first_content"] += max(0, len(nonempty) - 1)
    progress = _Progress(book)
    by_progress: dict[str, Counter[str]] = defaultdict(Counter)
    by_operation: Counter[str] = Counter()
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    unpriced = unassigned = 0
    for attempt in book.usage:
        by_operation[str(attempt["operation"])] += 1
        cost_settled = cost_upper = None
        if attempt["reserved_micros"] is not None and attempt["currency"] is not None:
            cost_row = AttemptCost(
                attempt["status"],
                attempt["reported_input_tokens"],
                attempt["reported_output_tokens"],
                attempt["reported_total_tokens"],
                attempt["reserved_micros"],
                attempt["currency"],
                attempt["input_rate"],
                attempt["output_rate"],
                attempt["cached_input_tokens"],
                attempt["cache_write_tokens"],
                attempt["cached_rate"],
                attempt["write_rate"],
                attempt["cache_details_status"] or "not_reported",
            )
            actual = settled_cost(cost_row)
            if actual is None:
                cost_settled, cost_upper = 0, int(attempt["reserved_micros"])
            elif cache_cost_is_upper(cost_row):
                cost_settled, cost_upper = 0, actual
            else:
                cost_settled, cost_upper = actual, actual
            totals[attempt["currency"]][0] += cost_settled
            totals[attempt["currency"]][1] += cost_upper
        else:
            unpriced += 1
        stage = _bucket_label(progress.at(attempt["started_at"]), bucket)
        by_progress[stage]["attempts"] += 1
        # Blind method trials stay in the totals only (no per-chapter attribution).
        attempt_chapter = (
            None if attempt["operation"] == "method_trial" else book.chapter(attempt["chapter_id"])
        )
        if attempt_chapter is None:
            unassigned += 1
            continue
        target = by_chapter[_bucket_label(attempt_chapter.index + 1, bucket)]
        target["attempts"] += 1
        target["input_characters"] += int(attempt["input_characters"] or 0)
        target["output_characters"] += int(attempt["output_characters"] or 0)
        if cost_settled is None:
            target["unpriced_attempts"] += 1
        else:
            target["cost"][attempt["currency"]][0] += cost_settled
            target["cost"][attempt["currency"]][1] += cost_upper or 0

    def money(pairs: dict[str, list[int]]) -> dict[str, dict[str, str]]:
        return {
            currency: {
                "known_actual": format_amount(values[0]),
                "upper": format_amount(values[1]),
            }
            for currency, values in sorted(pairs.items())
        }

    curve = []
    for label in sorted(by_chapter, key=_sort_bucket):
        row = by_chapter[label]
        curve.append(
            {
                "range": label,
                "chapter_count": row["chapters"],
                **{k: v for k, v in row.items() if k not in ("cost", "chapters")},
                "cost": money(row["cost"]),
            }
        )
    return {
        "attempts": len(book.usage),
        "by_operation": dict(sorted(by_operation.items())),
        "total_cost": money(totals),
        "unpriced_attempts": unpriced,
        "attempts_without_chapter": unassigned,
        "curve_by_chapter_position": curve,
        "attempts_by_writing_progress": {
            k: dict(v) for k, v in sorted(by_progress.items(), key=lambda kv: _sort_bucket(kv[0]))
        },
        "bucket_chapters": bucket,
        "note": (
            "费用按产品用量账本的价格与预留计算（复用 aiwebnovel.usage.budget）；已知实际 = 供应方报告"
            "可结算部分，上限含预留；无价格的请求单列，不估算；方法试验盲评请求只计入总数"
        ),
    }


# ---------------------------------------------------------------------------
# Author record (author-filled items; reader feedback off by default)
# ---------------------------------------------------------------------------


def empty_record(points: dict[str, Any], project_id: str, promise_ids: list[str]) -> dict[str, Any]:
    return {
        "format": RECORD_FORMAT,
        "project_id": project_id,
        "author": None,
        "updated_at": None,
        "declared_complete": None,
        "declared_complete_note": "",
        "evidence": {
            eid: {"verdict": None, "note": "", "chapters": []}
            for eid in evidence_ids(points, ("author", "mixed"))
        },
        "promises": {pid: {"decision": None, "reason": ""} for pid in promise_ids},
        "extra_promises": [],
        "author_effort": {"hours": None, "note": ""},
        "author_benefit": {
            "less_rework": None,
            "satisfied_with_text": None,
            "note": "",
        },
        "reader_feedback": {
            "enabled": False,
            "authorization": None,
            "subjective_answers": [],
            "reading_logs": [],
        },
    }


def _expect_keys(value: Any, keys: set[str], label: str, errors: list[str]) -> bool:
    if not isinstance(value, dict):
        errors.append(f"{label} 须为对象")
        return False
    extra = set(value) - keys
    if extra:
        errors.append(f"{label} 有未知字段：{', '.join(sorted(extra))}")
    return True


def _reader_errors(feedback: Any, errors: list[str]) -> None:
    keys = {"enabled", "authorization", "subjective_answers", "reading_logs"}
    if not _expect_keys(feedback, keys, "reader_feedback", errors):
        return
    enabled = feedback.get("enabled")
    answers = feedback.get("subjective_answers", [])
    logs = feedback.get("reading_logs", [])
    if not isinstance(answers, list) or not isinstance(logs, list):
        errors.append("subjective_answers 与 reading_logs 须为列表")
        return
    if enabled is not True:
        if enabled is not False:
            errors.append("reader_feedback.enabled 须为 true 或 false（默认 false）")
        if feedback.get("authorization") is not None or answers or logs:
            errors.append("读者反馈未启用：不得有授权或任何读者记录（默认未授权、未收集）")
        return
    auth = feedback.get("authorization")
    auth_keys = {
        "authorized_by",
        "authorized_at",
        "scope",
        "channels",
        "retention",
        "invite_others",
        "no_identities",
    }
    if not _expect_keys(auth, auth_keys, "authorization", errors):
        errors.append("启用读者反馈须有作者授权")
        return
    for key in ("authorized_by", "scope", "retention"):
        if not str(auth.get(key, "")).strip():
            errors.append(f"authorization.{key} 必填")
    channels = auth.get("channels")
    if not isinstance(channels, list) or not channels or not all(str(c).strip() for c in channels):
        errors.append("authorization.channels 须列出收集渠道")
    if auth.get("invite_others") is not True:
        errors.append("邀请他人阅读须单独授权（invite_others: true）")
    if auth.get("no_identities") is not True:
        errors.append("只记录匿名读者代号（no_identities: true）")
    try:
        authorized_at = _aware(auth.get("authorized_at"), "authorization.authorized_at")
    except CompletionError as error:
        errors.append(str(error))
        return
    for label, items, required in (
        ("subjective_answers", answers, {"reader", "chapter", "would_continue", "at"}),
        ("reading_logs", logs, {"reader", "from_chapter", "to_chapter", "at"}),
    ):
        for index, item in enumerate(items):
            where = f"{label}[{index}]"
            if not _expect_keys(item, required | {"note"}, where, errors):
                continue
            missing = required - set(item)
            if missing:
                errors.append(f"{where} 缺字段：{', '.join(sorted(missing))}")
                continue
            reader = str(item["reader"])
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", reader):
                errors.append(f"{where}.reader 只能是匿名代号（字母数字）")
            try:
                if _aware(item["at"], f"{where}.at") < authorized_at:
                    errors.append(f"{where} 早于作者授权时间")
            except CompletionError as error:
                errors.append(str(error))
            if label == "subjective_answers" and item["would_continue"] not in CONTINUE_ANSWERS:
                errors.append(f"{where}.would_continue 须为 {'/'.join(CONTINUE_ANSWERS)}")
            numbers = [item.get(k) for k in ("chapter", "from_chapter", "to_chapter") if k in item]
            if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in numbers):
                errors.append(f"{where} 章节号须为正整数")
            elif label == "reading_logs" and item["to_chapter"] < item["from_chapter"]:
                errors.append(f"{where} 结束章早于开始章")


def validate_record(record: Any, points: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    keys = {
        "format",
        "project_id",
        "author",
        "updated_at",
        "declared_complete",
        "declared_complete_note",
        "evidence",
        "promises",
        "extra_promises",
        "author_effort",
        "author_benefit",
        "reader_feedback",
    }
    if not _expect_keys(record, keys, "作者记录", errors):
        return errors
    if record.get("format") != RECORD_FORMAT:
        errors.append(f"format 须为 {RECORD_FORMAT}")
    if not str(record.get("project_id", "")).strip():
        errors.append("project_id 必填")
    if record.get("updated_at") is not None:
        try:
            _aware(record["updated_at"], "updated_at")
        except CompletionError as error:
            errors.append(str(error))
    if record.get("declared_complete") not in (None, True, False):
        errors.append("declared_complete 须为 null/true/false")
    allowed = set(evidence_ids(points, ("author", "mixed")))
    evidence = record.get("evidence", {})
    if isinstance(evidence, dict):
        for eid, item in evidence.items():
            if eid not in allowed:
                errors.append(f"evidence 里有未定义或工具自动项：{eid}")
                continue
            if not _expect_keys(item, {"verdict", "note", "chapters"}, f"evidence.{eid}", errors):
                continue
            if item.get("verdict") not in (None, *VERDICTS):
                errors.append(f"evidence.{eid}.verdict 须为 null 或 {'/'.join(VERDICTS)}")
            chapters = item.get("chapters", [])
            if not isinstance(chapters, list) or not all(
                isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in chapters
            ):
                errors.append(f"evidence.{eid}.chapters 须为正整数章节号列表")
            if eid.endswith(".reader_feedback") and item.get("verdict") not in (
                None,
                "unknown",
            ):
                feedback = record.get("reader_feedback", {})
                if not (isinstance(feedback, dict) and feedback.get("enabled") is True):
                    errors.append("未授权读者反馈时，reader_feedback 证据只能留空或“无法判断”")
    else:
        errors.append("evidence 须为对象")
    promises = record.get("promises", {})
    if isinstance(promises, dict):
        for pid, item in promises.items():
            if not _expect_keys(item, {"decision", "reason"}, f"promises.{pid}", errors):
                continue
            if item.get("decision") not in (None, *PROMISE_DECISIONS):
                errors.append(f"promises.{pid}.decision 须为 null 或 {'/'.join(PROMISE_DECISIONS)}")
            if (
                item.get("decision") == "intentional_open"
                and not str(item.get("reason", "")).strip()
            ):
                errors.append(f"promises.{pid} 标为有意留白须写理由")
    else:
        errors.append("promises 须为对象")
    extras = record.get("extra_promises", [])
    if isinstance(extras, list):
        seen: set[str] = set()
        for index, item in enumerate(extras):
            where = f"extra_promises[{index}]"
            keys_extra = {
                "id",
                "title",
                "chapter",
                "resolution",
                "resolution_chapter",
                "reason",
            }
            if not _expect_keys(item, keys_extra, where, errors):
                continue
            pid = str(item.get("id", ""))
            if not re.fullmatch(r"author:[A-Za-z0-9_-]{1,40}", pid) or pid in seen:
                errors.append(f"{where}.id 须为唯一的 author:<代号>")
            seen.add(pid)
            if not str(item.get("title", "")).strip():
                errors.append(f"{where}.title 必填")
            if item.get("resolution") not in (
                "paid_off",
                "partial",
                "intentional_open",
                "open",
            ):
                errors.append(f"{where}.resolution 须为 paid_off/partial/intentional_open/open")
            if (
                item.get("resolution") == "intentional_open"
                and not str(item.get("reason", "")).strip()
            ):
                errors.append(f"{where} 有意留白须写理由")
    else:
        errors.append("extra_promises 须为列表")
    effort = record.get("author_effort", {})
    if _expect_keys(effort, {"hours", "note"}, "author_effort", errors):
        hours = effort.get("hours")
        if hours is not None and (
            isinstance(hours, bool) or not isinstance(hours, int | float) or hours < 0
        ):
            errors.append("author_effort.hours 须为非负数或 null")
    benefit = record.get("author_benefit", {})
    if _expect_keys(
        benefit,
        {"less_rework", "satisfied_with_text", "note"},
        "author_benefit",
        errors,
    ):
        for key in ("less_rework", "satisfied_with_text"):
            if benefit.get(key) not in (None, True, False):
                errors.append(f"author_benefit.{key} 须为 null/true/false")
    _reader_errors(record.get("reader_feedback", {"enabled": False}), errors)
    return errors


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _reach(point: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    unmet = []
    for key, threshold in point["reach"].items():
        value = facts.get(key)
        if key == "author_declared_complete":
            if value is not True:
                unmet.append("作者未声明完结")
        elif (value or 0) < threshold:
            unmet.append(f"{key} {value} < {threshold}")
    return {"reached": not unmet, "unmet": unmet}


def conclusions(
    book: Book,
    record: dict[str, Any] | None,
    ledger: dict[str, Any],
    integrity: dict[str, Any],
    synthetic: bool,
) -> dict[str, dict[str, Any]]:
    record = record or {}
    software = {
        "status": "部分（只读数据核对）",
        "text": (
            f"{SOFTWARE_SCOPE}。本书证据原文在当前正文中找到 {integrity['quote_found_in_current_text']}/"
            f"{integrity['quotes_checked']}，记录解析失败 {sum(integrity['parse_errors'].values())} 条"
        ),
    }
    declared = record.get("declared_complete")
    if synthetic:
        work = {"status": UNMEASURED, "text": f"{UNMEASURED}（{SYNTHETIC_BANNER}）"}
    elif declared is True:
        counts = ledger["counts"]
        text = (
            "作者声明已完结；开篇承诺 {n} 条：兑现 {a}、部分兑现 {b}、有意留白 {c}、放弃待确认 {d}、"
            "延迟 {e}、未兑现 {f}、结局未定 {g}"
        ).format(
            n=len(ledger["rows"]),
            a=counts["paid_off"],
            b=counts["partial"],
            c=counts["intentional_open"],
            d=counts["abandoned_pending"],
            e=counts["delayed"],
            f=counts["open"],
            g=counts["ending_undecided"],
        )
        status = "作者声明完结" if ledger["dangling"] == 0 else "作者声明完结，仍有悬空承诺"
        work = {"status": status, "text": text}
    elif declared is False:
        work = {
            "status": "未完结（作者声明）",
            "text": "作者声明尚未完结；承诺对照表仅供中途核对",
        }
    else:
        work = {"status": UNMEASURED, "text": f"{UNMEASURED}（作者未声明是否完结）"}
    benefit = record.get("author_benefit") or {}
    effort = record.get("author_effort") or {}
    if synthetic:
        gained = {"status": UNMEASURED, "text": f"{UNMEASURED}（{SYNTHETIC_BANNER}）"}
    elif benefit.get("less_rework") is None or benefit.get("satisfied_with_text") is None:
        gained = {
            "status": UNMEASURED,
            "text": f"{UNMEASURED}（作者未填写返工与满意度自评）；返工与费用曲线只作参考",
        }
    else:
        yes = {True: "是", False: "否"}
        gained = {
            "status": "作者自评",
            "text": (
                f"作者自评：返工更少={yes[benefit['less_rework']]}，对文本满意={yes[benefit['satisfied_with_text']]}"
                + (f"，投入约 {effort['hours']} 小时" if effort.get("hours") is not None else "")
                + "（作者自评，不是对照实验，不能据此宣称效率提升）"
            ),
        }
    feedback = record.get("reader_feedback") or {}
    if feedback.get("enabled") is True:
        answers = feedback.get("subjective_answers", [])
        logs = feedback.get("reading_logs", [])
        if not answers and not logs:
            readers = {"status": "已授权、未收集", "text": "已授权但尚无读者记录"}
        else:
            choice = Counter(a["would_continue"] for a in answers)
            spans = [log["to_chapter"] - log["from_chapter"] + 1 for log in logs]
            readers = {
                "status": "已授权、已收集（小样本）",
                "text": (
                    f"主观回答（愿意翻下一章）{len(answers)} 条：愿意 {choice.get('yes', 0)}、不愿意 "
                    f"{choice.get('no', 0)}、不确定 {choice.get('unsure', 0)}；实际连续阅读记录 {len(logs)} 条，"
                    f"读者 {len({log['reader'] for log in logs})} 人，连续章数中位数 "
                    f"{sorted(spans)[len(spans) // 2] if spans else '—'}。两者分开报告，不推断商业收益"
                ),
            }
    else:
        readers = {
            "status": READER_DEFAULT,
            "text": f"{READER_DEFAULT}（真实读者反馈须作者另行授权后才能启用）",
        }
    return {
        "software": {"label": "软件能力", **software},
        "work_completed": {"label": "作品是否完成", **work},
        "author_benefit": {"label": "作者是否获益", **gained},
        "readers_continue": {"label": "读者是否愿意继续", **readers},
    }


def build_report(
    book: Book,
    points: dict[str, Any],
    record: dict[str, Any] | None,
    *,
    opening: int | None = None,
    long_range: int = 20,
    absence: int = 10,
    window: int = 10,
    bucket: int = 10,
    synthetic: bool = False,
) -> dict[str, Any]:
    if record is not None:
        errors = validate_record(record, points)
        if errors:
            raise CompletionError("作者记录无效：" + "；".join(errors))
        if record["project_id"] != book.project_id:
            raise CompletionError("作者记录属于另一本书")
    opening = default_opening(book) if opening is None else opening
    integrity = evidence_integrity(book)
    ledger = completion_ledger(book, record, opening)
    metrics: dict[str, Any] = {
        "chapter_continuity": chapter_continuity(book),
        "opening_promises": {
            "opening_chapters": opening,
            "promises": len(ledger["rows"]),
            "by_source": dict(Counter(r["source"] for r in ledger["rows"])),
        },
        "completion_ledger": ledger,
        "foreshadowing": foreshadowing(book, long_range),
        "volume_conflicts": volume_conflicts(book),
        "early_chapter_fixes": early_chapter_fixes(book),
        "repetition": repetition(book),
        "supporting_return": supporting_return(book, absence),
        "viewpoints": viewpoints(book),
        "cross_volume_promises": cross_volume_promises(book),
        "repeated_conflicts": repeated_conflicts(book),
        "mainline_drift": mainline_drift(book, window),
        "sublines": sublines(book),
        "author_fixes": author_fixes(book, bucket),
        "rework_cost": rework_cost(book, bucket),
    }
    content = book.content_chapters
    facts = {
        "chapters_with_content": len(content),
        "non_whitespace_characters": sum(c.chars for c in content),
        "volumes_with_content": len({c.volume_id for c in content}),
        "author_declared_complete": (record or {}).get("declared_complete") is True,
    }
    entries = (record or {}).get("evidence", {})
    observation = []
    for point in points["points"]:
        items = []
        for item in point["evidence"]:
            row: dict[str, Any] = {
                "id": item["id"],
                "label": item["label"],
                "mode": item["mode"],
            }
            if item["mode"] in ("auto", "mixed"):
                row["metric"] = item["metric"]
            if item["mode"] in ("author", "mixed"):
                entry = entries.get(item["id"]) or {}
                verdict = entry.get("verdict")
                row["question"] = item["question"]
                row["author_verdict"] = verdict
                row["author_verdict_label"] = (
                    VERDICT_LABELS[verdict]
                    if verdict
                    else ("未测（合成数据）" if synthetic else "待作者填写")
                )
                row["author_note"] = entry.get("note", "")
            items.append(row)
        observation.append(
            {
                "id": point["id"],
                "label": point["label"],
                **_reach(point, facts),
                "evidence": items,
            }
        )
    report = {
        "format": REPORT_FORMAT,
        "tool": TOOL_VERSION,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "synthetic": synthetic,
        "banner": SYNTHETIC_BANNER if synthetic else "",
        "read_only": True,
        "models_called": 0,
        "book": {
            "project_id": book.project_id,
            "title": book.title,
            "database_sha256_prefix": _file_digest(book.database)[:16],
            **facts,
            "volumes": len(book.volumes),
        },
        "parameters": {
            "opening_chapters": opening,
            "long_range_chapters": long_range,
            "absence_chapters": absence,
            "drift_window_chapters": window,
            "bucket_chapters": bucket,
        },
        "points_format": points["format"],
        "author_record": None
        if record is None
        else {"author": record.get("author"), "updated_at": record.get("updated_at")},
        "observation_points": observation,
        "software_integrity": integrity,
        "metrics": metrics,
        "conclusions": conclusions(book, record, ledger, integrity, synthetic),
    }
    return report


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _cell(value: Any) -> str:
    if value is None or value == "":
        return "—"
    return str(value).replace("|", "｜").replace("\n", " ")


def markdown(report: dict[str, Any], max_rows: int = 200) -> str:
    lines: list[str] = []
    book = report["book"]
    lines.append(f"# P4-04 观察报告 · {book['title']}")
    lines.append("")
    if report["synthetic"]:
        lines.append(f"> **{SYNTHETIC_BANNER}。** 本报告只用来检查工具本身。")
        lines.append("")
    lines.append(
        f"只读生成，未调用模型。有正文章节 {book['chapters_with_content']}，非空白字数 "
        f"{book['non_whitespace_characters']}，有正文的卷 {book['volumes_with_content']}/{book['volumes']}。"
    )
    lines.append("")
    lines.append("## 四项结论")
    lines.append("")
    lines.append("| 结论 | 状态 | 说明 |")
    lines.append("| --- | --- | --- |")
    for item in report["conclusions"].values():
        lines.append(f"| {item['label']} | {_cell(item['status'])} | {_cell(item['text'])} |")
    lines.append("")
    ledger = report["metrics"]["completion_ledger"]
    lines.append("## 开篇承诺 ↔ 结局 ↔ 有意留白")
    lines.append("")
    lines.append(ledger["definition"] + "。")
    lines.append("")
    counts = "、".join(f"{STATUS_LABELS[k]} {v}" for k, v in ledger["counts"].items() if v)
    if ledger["declared_complete"]:
        tail = f"作者已声明完结，悬空 {ledger['dangling']} 条（须处理或由作者标为有意留白）"
    else:
        tail = f"尚未兑现或待定 {ledger['dangling']} 条（作者声明完结后计为悬空）"
    lines.append(f"共 {len(ledger['rows'])} 条：{counts or '无'}；{tail}。")
    lines.append("")
    lines.append(
        "| 承诺 | 来源 | 线别/优先级 | 开篇章 | 结局 | 结局章 | 状态 | 理由 | 需作者确认 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in ledger["rows"][:max_rows]:
        flag = "是" if row["needs_author"] else ""
        if row["dangling_at_completion"]:
            flag = (flag + " 完结时悬空").strip()
        lines.append(
            "| "
            + " | ".join(
                _cell(v)
                for v in (
                    row["title"],
                    row["source"],
                    row["line"],
                    row["opening_chapter"],
                    row["ending"],
                    row["ending_chapter"],
                    row["status_label"],
                    _short(row["reason"], 60) if row["reason"] else "",
                    flag,
                )
            )
            + " |"
        )
    if len(ledger["rows"]) > max_rows:
        lines.append(f"\n（只列前 {max_rows} 条，完整列表见 report.json）")
    for warning in ledger["warnings"]:
        lines.append(f"- 注意：{warning}")
    lines.append("")
    lines.append("## 观察点")
    lines.append("")
    for point in report["observation_points"]:
        state = "已到达" if point["reached"] else "未到达（" + "；".join(point["unmet"]) + "）"
        lines.append(f"### {point['label']} · {state}")
        lines.append("")
        lines.append("| 证据 | 方式 | 工具数据 | 作者判断 |")
        lines.append("| --- | --- | --- | --- |")
        for item in point["evidence"]:
            mode = {
                "auto": "自动",
                "author": "作者填写",
                "mixed": "工具线索 + 作者判断",
            }[item["mode"]]
            metric = f"见 metrics.{item['metric']}" if "metric" in item else "—"
            verdict = item.get("author_verdict_label", "—")
            lines.append(f"| {item['label']} | {mode} | {metric} | {_cell(verdict)} |")
        lines.append("")
    metrics = report["metrics"]
    lines.append("## 自动计算摘要")
    lines.append("")
    fs = metrics["foreshadowing"]
    lines.append(
        f"- 伏笔：共 {fs['threads']}，有埋设证据 {fs['with_setup_evidence']}，兑现率 {_cell(fs['payoff_rate'])}"
        f"（{fs['payoff_rate_definition']}），远期兑现（≥{fs['long_range_threshold_chapters']} 章）"
        f" {fs['long_range_payoffs']}，跨卷兑现 {fs['cross_volume_payoffs']}，长期未推进的未完伏笔 {fs['open_dormant']}"
    )
    rep = metrics["repetition"]
    if "repeated_fragments" in rep:
        lines.append(
            f"- 长期重复（{ROUGH}）：跨章重复片段 {rep['repeated_fragments']}，涉及章节比例 "
            f"{_cell(rep['chapters_touched_ratio'])}，高频句首 {len(rep['frequent_openings'])} 个"
        )
    else:
        lines.append(f"- 长期重复：{rep['status']}")
    fixes = metrics["early_chapter_fixes"]
    lines.append(
        f"- 改早章：{fixes['early_chapter_revisions']} 次，其中局部 {fixes['local']}；影响复核决定 "
        f"保留 {fixes['impact_reviews']['keep']}、补铺垫 {fixes['impact_reviews']['setup']}、局部改写 {fixes['impact_reviews']['rewrite']}"
    )
    af = metrics["author_fixes"]
    lines.append(
        f"- 作者手工补设定/纠错（{ROUGH}）：共 {af['total']}，每十章 {_cell(af['per_10_written_chapters'])}"
    )
    sr = metrics["supporting_return"]
    lines.append(
        f"- 人物离场后回归（缺席 >{sr['absence_threshold_chapters']} 章）：{sr['returns']} 次"
    )
    vp = metrics["viewpoints"]
    lines.append(
        f"- 视角：{vp['distinct_viewpoints']} 个视角人物，章间切换 {vp['switches_between_chapters']} 次，"
        f"视角未知章节 {vp['chapters_unknown']}"
    )
    md = metrics["mainline_drift"]
    lines.append(
        "- 主线："
        + (
            md["status"]
            if "status" in md
            else f"近 {md['recent_window']} 章中与主线有登记关联 {md['recent_linked']} 章（未关联不等于漂移）"
        )
    )
    rc = metrics["repeated_conflicts"]
    lines.append(
        "- 相似矛盾："
        + (rc["status"] if "status" in rc else f"{rc['similar_pairs']} 对（需作者判断）")
    )
    cost = metrics["rework_cost"]
    total = "；".join(
        f"{c} 已知实际 {v['known_actual']}，上限 {v['upper']}"
        for c, v in cost["total_cost"].items()
    )
    lines.append(
        f"- 用量：{cost['attempts']} 次请求；费用 {total or '无已定价请求'}；无价格 {cost['unpriced_attempts']} 次"
    )
    lines.append("")
    lines.append("### 返工与费用曲线（按章节位置）")
    lines.append("")
    lines.append(
        "| 章节 | 章数 | 首次成稿后再保存 | 请求 | 输入字 | 输出字 | 费用（已知实际/上限） | 无价格 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in cost["curve_by_chapter_position"]:
        money = (
            "；".join(f"{c} {v['known_actual']}/{v['upper']}" for c, v in row["cost"].items())
            or "—"
        )
        lines.append(
            f"| {row['range']} | {row['chapter_count']} | "
            f"{row['revisions_after_first_content']} | {row['attempts']} | {row['input_characters']} | "
            f"{row['output_characters']} | {money} | {row['unpriced_attempts']} |"
        )
    lines.append("")
    integrity = report["software_integrity"]
    lines.append("## 软件能力（只读核对）")
    lines.append("")
    lines.append(f"- {SOFTWARE_SCOPE}。")
    lines.append(
        f"- 证据原文核对：{integrity['quote_found_in_current_text']}/{integrity['quotes_checked']} 在当前正文中找到；"
        f"原文已不在 {integrity['quote_missing']}；章节缺失 {integrity['chapter_missing']}；"
        f"记录解析失败 {_cell(integrity['parse_errors'] or 0)}；缺少的表 {_cell('、'.join(integrity['missing_tables']))}"
    )
    lines.append("")
    lines.append("## 读者反馈")
    lines.append("")
    lines.append(f"- {report['conclusions']['readers_continue']['text']}")
    lines.append("")
    return "\n".join(lines) + "\n"


def _prepare_out_dir(out_dir: Path, database: Path | None = None) -> Path:
    out_dir = out_dir.resolve()
    if out_dir.is_relative_to(SAMPLE_ROOT.resolve()):
        raise CompletionError("报告不得写入样本目录 sample_data/p4")
    if database is not None and out_dir.is_relative_to(database.parent.resolve()):
        raise CompletionError("报告不得写入被读取的数据目录")
    if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
        raise CompletionError("报告目录须为新的或空的文件夹，已有文件不覆盖")
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def write_report(report: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    json_path, md_path = out_dir / "report.json", out_dir / "report.md"
    write_json(json_path, report)
    md_path.write_text(markdown(report), encoding="utf-8")
    return json_path, md_path


# ---------------------------------------------------------------------------
# Synthetic self-test book
# ---------------------------------------------------------------------------

_SYN_CHARACTERS = ("沈照", "顾青", "陆迟", "许棠", "韩晚")
_SYN_FILLER = (
    "潮水退去时，街巷里只剩下湿冷的石板和远处断续的钟声。",
    "风从海面吹来，带着盐和铁锈的味道，檐下的灯笼轻轻摇晃。",
)


def _syn_text(index: int) -> str:
    who = _SYN_CHARACTERS[index % 3]
    lines = [
        f"第{index + 1}章里，{who}在雾港的第{index + 1}个夜晚做出决定，记下第{index + 1}笔账。"
    ]
    if index == 0:
        lines.append("沈照在灯塔下捡到一枚刻着旧码的铜钥匙，没有告诉任何人。")
        lines.append("顾青说，三年前沉船的真相总有一天要说清楚。")
    if index in (1, 9):
        lines.append(
            "许棠离开雾港前，把一封信压在茶楼的柜台下。"
            if index == 1
            else "许棠回到雾港，信封上多了一道火漆。"
        )
    if index == 8:
        lines.append("铜钥匙打开了海神祠的暗格，里面是沉船当夜的航海日志。")
    lines.extend(_SYN_FILLER[(index + k) % 2] for k in range(6))
    return "\n".join(lines)


def build_synthetic_book(work_root: Path) -> tuple[Path, str]:
    """A 3-volume, 12-chapter synthetic book through the real application (fake data only)."""
    _ensure_backend_importable()
    import importlib.util
    import uuid

    from pydantic import TypeAdapter

    from aiwebnovel.story_control.models import ControlItem

    spec = importlib.util.spec_from_file_location(
        "longform_eval_for_p4_04", REPOSITORY_ROOT / "scripts" / "longform_eval.py"
    )
    assert spec is not None and spec.loader is not None
    longform = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = longform
    spec.loader.exec_module(longform)
    root = longform.validate_work_root(os.fspath(work_root))
    data_root = root / "root"
    data_root.mkdir(parents=True)
    with longform.isolated_environment(data_root):
        database = longform.migrate(data_root)
        with longform.application(data_root, "http://127.0.0.1:9/v1") as client:
            session = client.get(
                "/api/v1/security/session", headers={"Origin": longform.ORIGIN}
            ).json()
            headers = {
                "Origin": longform.ORIGIN,
                "X-CSRF-Token": str(session["csrf_token"]),
            }

            def write(
                method: str,
                path: str,
                body: dict[str, Any],
                expected: int = 200,
                extra: dict[str, str] | None = None,
            ) -> Any:
                response = client.request(
                    method, path, json=body, headers={**headers, **(extra or {})}
                )
                if response.status_code != expected:
                    raise CompletionError(
                        f"合成书构建失败：{method} {path} -> {response.status_code}"
                    )
                return response

            project = write("POST", "/api/v1/projects", {"title": "P4-04 合成自检书"}, 201).json()[
                "project_id"
            ]
            characters = [
                write(
                    "POST",
                    f"/api/v1/projects/{project}/characters",
                    {"name": name, "role": "合成人物", "profile": "合成"},
                    201,
                ).json()["character_id"]
                for name in _SYN_CHARACTERS
            ]
            chapters: list[str] = []
            revisions: list[str] = []
            etags: list[str] = []
            volumes: list[str] = []
            for volume_index in range(3):
                volume = write(
                    "POST",
                    f"/api/v1/projects/{project}/volumes",
                    {
                        "title": f"第{volume_index + 1}卷",
                        "summary": "",
                        "position": volume_index + 1,
                    },
                    201,
                ).json()["volume_id"]
                volumes.append(volume)
                for position in range(4):
                    index = volume_index * 4 + position
                    created = write(
                        "POST",
                        f"/api/v1/projects/{project}/volumes/{volume}/chapters",
                        {
                            "title": f"第{index + 1}章",
                            "summary": "",
                            "position": position + 1,
                        },
                        201,
                    )
                    chapter = created.json()["chapter_id"]
                    text = _syn_text(index) if index < 11 else ""  # chapter 12 left empty
                    saved = write(
                        "PUT",
                        f"/api/v1/chapters/{chapter}/content",
                        {"content": text},
                        extra={"If-Match": created.headers["etag"]},
                    )
                    chapters.append(chapter)
                    revisions.append(saved.json()["current_revision_id"])
                    etags.append(saved.headers["etag"])
            # Revise chapter 2 after later chapters exist: a small local fix.
            fixed = _syn_text(1).replace("一封信", "一封未署名的信")
            saved = write(
                "PUT",
                f"/api/v1/chapters/{chapters[1]}/content",
                {"content": fixed},
                extra={"If-Match": etags[1]},
            )
            revisions[1] = saved.json()["current_revision_id"]

    now = datetime.now(UTC).isoformat()
    adapter = TypeAdapter[Any](ControlItem)
    rows: list[tuple[Any, ...]] = []

    def control(kind: str, entity: str, version: int, **document: Any) -> None:
        payload = {
            "kind": kind,
            "id": entity,
            "revision_id": str(uuid.uuid4()),
            "project_id": project,
            "version": version,
            "created_at": now,
            "updated_at": now,
            **document,
        }
        dumped = adapter.dump_python(adapter.validate_python(payload), mode="json")
        rows.append(
            (
                dumped["revision_id"],
                entity,
                kind,
                version,
                project,
                json.dumps(dumped, ensure_ascii=False),
                now,
            )
        )

    def anchor(role: str, index: int, quote: str) -> dict[str, Any]:
        return {
            "role": role,
            "chapter_id": chapters[index],
            "chapter_revision_id": revisions[index],
            "quote": quote,
        }

    control(
        "thread",
        "t-key",
        1,
        title="铜钥匙",
        status="paid_off",
        priority="high",
        character_ids=[characters[0]],
        anchors=[
            anchor("setup", 0, "沈照在灯塔下捡到一枚刻着旧码的铜钥匙"),
            anchor("payoff", 8, "铜钥匙打开了海神祠的暗格"),
        ],
    )
    control(
        "thread",
        "t-wreck",
        1,
        title="沉船真相",
        status="planted",
        character_ids=[characters[1]],
        anchors=[anchor("setup", 0, "三年前沉船的真相总有一天要说清楚")],
    )
    control(
        "thread",
        "t-letter",
        1,
        title="茶楼的信",
        status="abandoned",
        note="作者决定不交代信的内容，留给读者想象",
        character_ids=[characters[3]],
        anchors=[anchor("setup", 1, "把一封未署名的信压在茶楼的柜台下")],
    )
    control(
        "goal",
        "g-main",
        1,
        scope="book",
        title="查清沉船",
        line="main",
        conflict="沈照要查清沉船，雾港旧势力阻挠",
        outcome="沈照公开航海日志",
        links=[
            {"chapter_id": chapters[8], "status": "reflected"},
            {"chapter_id": chapters[10], "status": "planned"},
        ],
        stages=[
            {
                "id": "s1",
                "title": "找到钥匙",
                "status": "reached",
                "required_scenes": [{"title": "灯塔", "chapter_id": chapters[0]}],
            },
            {"id": "s2", "title": "公开日志", "status": "planned"},
        ],
    )
    control(
        "goal",
        "g-sub",
        1,
        scope="book",
        title="许棠的去留",
        line="sub",
        conflict="许棠想离开雾港",
    )
    for volume_index, volume in enumerate(volumes):
        control(
            "goal",
            f"g-v{volume_index}",
            1,
            scope="volume",
            volume_id=volume,
            title=f"卷{volume_index + 1}矛盾",
            conflict="雾港旧势力阻挠沈照查账",
            outcome="暂时脱身" if volume_index == 0 else "",
        )
    for index in range(11):
        control(
            "event",
            f"e-{index}",
            1,
            title=f"事件{index}",
            chapter_id=chapters[index],
            character_ids=[characters[index % 3]],
            viewpoint_character_id=characters[0 if index < 6 else 1],
        )
    control(
        "event",
        "e-0",
        2,
        title="事件0",
        description="作者补记",
        chapter_id=chapters[0],
        character_ids=[characters[0]],
        viewpoint_character_id=characters[0],
    )
    with closing(sqlite3.connect(database)) as connection:
        connection.executemany(
            "INSERT INTO story_control_revisions (id, entity_id, kind, version, project_id, payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        price = str(uuid.uuid4())
        connection.execute(
            "INSERT INTO model_price_revisions (id, profile_id, version, currency, input_micros_per_million, output_micros_per_million, created_at) VALUES (?, ?, 1, 'CNY', 2000000, 8000000, ?)",
            (price, "synthetic-profile", now),
        )
        for index in range(11):
            attempt = str(uuid.uuid4())
            connection.execute(
                "INSERT INTO model_usage_attempts (id, project_id, chapter_id, operation, task_id, profile_id, model_kind, model_name, input_characters, output_characters, status, usage_source, reported_input_tokens, reported_output_tokens, started_at, finished_at, cache_details_status) VALUES (?, ?, ?, 'chapter_draft', ?, 'synthetic-profile', 'local', 'synthetic', 1200, 2400, 'completed', 'provider_reported', 1000, 1500, ?, ?, 'not_reported')",
                (attempt, project, chapters[index], str(uuid.uuid4()), now, now),
            )
            if index % 4 != 3:  # some attempts unpriced
                connection.execute(
                    "INSERT INTO model_budget_reservations (attempt_id, project_id, task_id, price_revision_id, currency, input_tokens_upper, output_tokens_upper, reserved_micros, created_at) VALUES (?, ?, ?, ?, 'CNY', 2000, 3000, 30000, ?)",
                    (attempt, project, str(uuid.uuid4()), price, now),
                )
        connection.commit()
    return database, project


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _load_record(path: Path | None, points: dict[str, Any]) -> dict[str, Any] | None:
    if path is None:
        return None
    record = load_json(path)
    errors = validate_record(record, points)
    if errors:
        raise CompletionError("作者记录无效：" + "；".join(errors))
    return dict(record)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P4-04 从连续章节到完结：观察点与只读报告")
    sub = parser.add_subparsers(dest="command", required=True)
    points_cmd = sub.add_parser("points", help="列出或检查观察点定义")
    points_cmd.add_argument("--check", action="store_true")

    def source(cmd: argparse.ArgumentParser) -> None:
        cmd.add_argument("--data-root", type=Path)
        cmd.add_argument("--database", type=Path)
        cmd.add_argument("--project-id")

    template = sub.add_parser("template", help="为一本书写空白作者记录")
    source(template)
    template.add_argument("--opening-chapters", type=int)
    template.add_argument("--out", type=Path, required=True)
    check = sub.add_parser("validate-record", help="检查作者记录")
    check.add_argument("record", type=Path)
    report_cmd = sub.add_parser("report", help="只读生成观察报告")
    source(report_cmd)
    report_cmd.add_argument("--author-record", type=Path)
    report_cmd.add_argument("--opening-chapters", type=int)
    report_cmd.add_argument("--long-range", type=int, default=20)
    report_cmd.add_argument("--absence", type=int, default=10)
    report_cmd.add_argument("--drift-window", type=int, default=10)
    report_cmd.add_argument("--bucket", type=int, default=10)
    report_cmd.add_argument("--synthetic", action="store_true", help="标记为合成数据自检")
    report_cmd.add_argument("--out-dir", type=Path, required=True)
    self_test = sub.add_parser("self-test", help="用小型合成书自检工具")
    self_test.add_argument("--work-root", type=Path, required=True)
    arguments = parser.parse_args(argv)
    for name in ("opening_chapters", "long_range", "absence", "drift_window", "bucket"):
        value = getattr(arguments, name, None)
        if value is not None and value < 1:
            parser.error(f"--{name.replace('_', '-')} 须为正整数")
    try:
        points = load_points()
        if arguments.command == "points":
            if not arguments.check:
                print(json.dumps(points, ensure_ascii=False, indent=2))
            else:
                print(
                    f"观察点有效：{len(points['points'])} 个，证据 {len(evidence_ids(points))} 项"
                )
            return 0
        if arguments.command == "validate-record":
            errors = validate_record(load_json(arguments.record), points)
            for error in errors:
                print(f"无效：{error}", file=sys.stderr)
            if not errors:
                print("作者记录有效")
            return 1 if errors else 0
        if arguments.command == "template":
            database = resolve_database(arguments.data_root, arguments.database)
            book = load_book(database, arguments.project_id)
            opening = arguments.opening_chapters or default_opening(book)
            promises = [row["id"] for row in opening_promises(book, opening)]
            out = arguments.out.resolve()
            if out.is_relative_to(SAMPLE_ROOT.resolve()) or out.is_relative_to(database.parent):
                raise CompletionError("作者记录不得写入样本目录或数据目录")
            write_json(out, empty_record(points, book.project_id, promises))
            print(f"已写空白作者记录（读者反馈默认关闭）：{out.as_posix()}")
            return 0
        if arguments.command == "report":
            database = resolve_database(arguments.data_root, arguments.database)
            record = _load_record(arguments.author_record, points)
            book = load_book(database, arguments.project_id)
            out_dir = _prepare_out_dir(arguments.out_dir, database)
            report = build_report(
                book,
                points,
                record,
                opening=arguments.opening_chapters,
                long_range=arguments.long_range,
                absence=arguments.absence,
                window=arguments.drift_window,
                bucket=arguments.bucket,
                synthetic=arguments.synthetic,
            )
            json_path, md_path = write_report(report, out_dir)
            print(f"报告：{json_path.as_posix()}、{md_path.as_posix()}")
            return 0
        if arguments.command == "self-test":
            database, project = build_synthetic_book(arguments.work_root)
            book = load_book(database, project)
            # Small-book thresholds so the synthetic book exercises every metric.
            report = build_report(
                book,
                points,
                None,
                long_range=5,
                absence=5,
                window=5,
                bucket=5,
                synthetic=True,
            )
            out_dir = _prepare_out_dir(arguments.work_root.resolve() / "report")
            json_path, md_path = write_report(report, out_dir)
            print(f"{SYNTHETIC_BANNER}：{json_path.as_posix()}、{md_path.as_posix()}")
            return 0
    except CompletionError as error:
        print(f"拒绝：{error}", file=sys.stderr)
        return 1
    except Exception as error:
        if type(error).__name__ == "IsolationError":
            print(f"拒绝：{error}", file=sys.stderr)
            return 1
        raise
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
