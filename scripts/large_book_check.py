"""P1-08 capacity and typical-path check on the synthetic million-character book.

Run ``scripts/large_book_generate.py --work-root <root>`` first, then
``python scripts/large_book_check.py --work-root <root>``. Everything runs in the same
isolated root through the real FastAPI application in-process, with a loopback fake model
that counts requests (no paid API). It measures paged point-in-time queries before and
after building the derived index, compares answers with ``truth.json`` (computed by the
generator, not by the product), revises records past the removed whole-book totals, saves
chapters (checking that no model request and no index work happens), restarts, damages and
rebuilds the index, and backs up and restores to a new copy. Results go to
``<root>/large-book-report.json`` and ``.md``. Timings are reference values for the machine
that ran it; they are not the target-device measurements P4-02 requires.
"""

# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import json
import os
import platform
import sqlite3
import sys
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

sys.path.insert(0, os.fspath(Path(__file__).resolve().parent))
from large_book_generate import fact_sentence, load_longform

READS = 30
WRITES = 10


class CheckError(RuntimeError):
    pass


class Check:
    def __init__(self, longform: Any, work_root: Path) -> None:
        self.longform = longform
        self.work_root = work_root
        self.data_root = work_root / "root"
        data = json.loads((work_root / "truth.json").read_text(encoding="utf-8"))
        self.layout, self.truth = data["layout"], data["truth"]
        self.project = self.layout["project_id"]
        self.client: Any = None
        self.headers: dict[str, str] = {}
        self.timings: dict[str, list[float]] = {}
        self.results: dict[str, Any] = {"checks": {}, "notes": []}
        self.server: Any = None

    # ------------------------------------------------------------------ http
    def call(self, method: str, path: str, expected: int = 200, timing: str | None = None, **kw):
        started = time.perf_counter()
        response = self.client.request(method, path, **kw)
        elapsed = (time.perf_counter() - started) * 1000
        if timing:
            self.timings.setdefault(timing, []).append(elapsed)
        if response.status_code != expected:
            raise CheckError(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
        return response

    def write(self, method: str, path: str, body: Any, expected: int = 200, **kw: Any):
        headers = {**self.headers, **kw.pop("headers", {})}
        return self.call(method, path, expected, json=body, headers=headers, **kw)

    def session(self) -> None:
        origin = self.longform.ORIGIN
        response = self.call("GET", "/api/v1/security/session", headers={"Origin": origin})
        self.headers = {"Origin": origin, "X-CSRF-Token": str(response.json()["csrf_token"])}

    def records(self, timing: str | None = None, **params: Any) -> dict[str, Any]:
        return self.call(
            "GET", f"/api/v1/projects/{self.project}/story-records", timing=timing, params=params
        ).json()

    def sources(self, timing: str | None = None, **params: Any) -> dict[str, Any]:
        path = f"/api/v1/projects/{self.project}/story-records/sources"
        return self.call("GET", path, timing=timing, params=params).json()

    def index(self) -> dict[str, Any]:
        return self.call("GET", f"/api/v1/projects/{self.project}/story-index").json()

    def act(self, action: str, timing: str | None = None, **body: Any) -> dict[str, Any]:
        version = self.index()["version"]
        path = f"/api/v1/projects/{self.project}/story-index/{action}"
        started = time.perf_counter()
        result = self.write("POST", path, {"expected_version": version, **body}).json()
        if timing:
            self.timings.setdefault(timing, []).append((time.perf_counter() - started) * 1000)
        return result

    def check(self, name: str, ok: bool, detail: Any = None) -> None:
        self.results["checks"][name] = {"pass": bool(ok), "detail": detail}
        print(f"[large-book] {name}: {'PASS' if ok else 'FAIL'} {detail}", file=sys.stderr)

    # ------------------------------------------------------------------ phases
    def typical_reads(self, label: str) -> dict[str, Any]:
        chapters = self.layout["chapters"]
        volume = self.truth["volumes"][4]
        story = self.truth["story_time"][4]
        deep = self.records(kind="fact", limit=200)
        for _ in range(15):
            deep = self.records(kind="fact", limit=200, cursor=deep["next_cursor"])
        deep_cursor = deep["next_cursor"]
        paths: dict[str, Callable[[], Any]] = {
            "fact_first_page": lambda: self.records(f"{label}:fact_first_page", kind="fact"),
            "fact_deep_page": lambda: self.records(
                f"{label}:fact_deep_page", kind="fact", cursor=deep_cursor
            ),
            "event_volume_range": lambda: self.records(
                f"{label}:event_volume_range",
                kind="event",
                chapter_from=volume["chapter_from"],
                chapter_to=volume["chapter_to"],
            ),
            "state_at_chapter": lambda: self.records(
                f"{label}:state_at_chapter", kind="state", at_chapter_id=volume["at_chapter"]
            ),
            "state_at_event": lambda: self.records(
                f"{label}:state_at_event", kind="state", at_event_id=story["at_event_id"]
            ),
            "thread_at_chapter": lambda: self.records(
                f"{label}:thread_at_chapter", kind="thread", at_chapter_id=volume["at_chapter"]
            ),
            "sources_of_chapter": lambda: self.sources(
                f"{label}:sources_of_chapter", target_type="chapter", target_id=chapters[200]
            ),
        }
        answers = {}
        for name, read in paths.items():
            for _ in range(READS):
                answers[name] = read()
        return answers

    def truth_checks(self, label: str) -> bool:
        problems: list[str] = []
        counts = self.truth["counts"]
        for kind in ("fact", "event", "state", "thread", "goal"):
            total = self.records(kind=kind, limit=1)["total"]
            if total != counts[kind]:
                problems.append(f"{kind} total {total} != {counts[kind]}")
        for status in ("confirmed", "pending", "rejected"):
            total = self.records(kind="fact", status=status, limit=1)["total"]
            if total != counts[f"fact_{status}"]:
                problems.append(f"fact {status} {total} != {counts[f'fact_{status}']}")
        for number, volume in enumerate(self.truth["volumes"]):
            ranged = {"chapter_from": volume["chapter_from"], "chapter_to": volume["chapter_to"]}
            for kind, key in (
                ("fact", "facts_in_range"),
                ("event", "events_in_range"),
                ("state", "states_in_range"),
            ):
                total = self.records(kind=kind, limit=1, **ranged)["total"]
                if total != volume[key]:
                    problems.append(f"volume {number} {kind} range {total} != {volume[key]}")
            point = {"at_chapter_id": volume["at_chapter"], "limit": 1}
            total = self.records(kind="thread", **point)["total"]
            if total != volume["threads_open_at"]:
                problems.append(
                    f"volume {number} threads open {total} != {volume['threads_open_at']}"
                )
            total = self.records(kind="fact", **point)["total"]
            if total != volume["facts_at"]:
                problems.append(f"volume {number} facts at {total} != {volume['facts_at']}")
        for checkpoint in self.truth["story_time"]:
            page = self.records(kind="state", at_event_id=checkpoint["at_event_id"], limit=1)
            if (page["total"], page["unknown_total"]) != (
                checkpoint["states_active"],
                checkpoint["unknown"],
            ):
                problems.append(
                    f"story time {checkpoint['at_event_id']}: {page['total']}/"
                    f"{page['unknown_total']} != {checkpoint['states_active']}/{checkpoint['unknown']}"
                )
        other = self.layout["other"]["project_id"]
        leaked = self.call(
            "GET", f"/api/v1/projects/{other}/story-records", params={"kind": "fact"}
        ).json()["total"]
        if leaked != 3:
            problems.append(f"second book facts {leaked} != 3")
        self.check(f"{label}:truth", not problems, problems[:20])
        return not problems

    def full_list_endpoints(self) -> None:
        last = self.layout["chapters"][-1]
        for _ in range(5):
            self.call("GET", f"/api/v1/projects/{self.project}/timeline", timing="old:timeline")
            self.call("GET", f"/api/v1/projects/{self.project}/arc-plans", timing="old:arc_plans")
            self.call(
                "GET",
                f"/api/v1/projects/{self.project}/facts/search",
                timing="old:facts_search",
                params={"limit": 50},
            )
            self.call("GET", f"/api/v1/chapters/{last}/memory", timing="old:memory_workspace")

    def build_index(self, label: str) -> dict[str, Any]:
        started = time.perf_counter()
        self.act("start")
        steps = 0
        while self.index()["status"] == "building":
            self.act("step", timing=f"{label}:index_step", batch_size=2000)
            steps += 1
        state = self.act("verify", timing=f"{label}:index_verify")
        return {
            "steps": steps,
            "seconds": round(time.perf_counter() - started, 2),
            "status": state["status"],
            "entries": state["entries"],
            "sources": state["sources"],
            "mismatches": state["mismatches"],
        }

    def writes(self) -> None:
        chapter_index = len(self.layout["chapters"]) // 2
        chapter = self.layout["chapters"][chapter_index]
        quote = fact_sentence(chapter_index, 3)
        calls_before = len(self.server.calls)
        for number in range(WRITES):
            revision = self.call("GET", f"/api/v1/chapters/{chapter}/content").json()[
                "current_revision_id"
            ]
            body = {
                "expected_version": 0,
                "source_revision": revision,
                "title": f"检查新增{number}",
                "text": "容量检查新增事实",
                "quote": quote,
                "status": "pending",
            }
            created = self.write(
                "POST",
                f"/api/v1/chapters/{chapter}/memory/facts",
                body,
                201,
                timing="write:fact_create",
            ).json()
            body.update(expected_version=1, status="confirmed", title=f"检查修订{number}")
            self.write(
                "PUT",
                f"/api/v1/chapters/{chapter}/memory/facts/{created['id']}",
                body,
                timing="write:fact_revise",
            )
            event = self.write(
                "POST",
                f"/api/v1/projects/{self.project}/story-events",
                {"expected_version": 0, "title": f"检查事件{number}", "chapter_id": chapter},
                201,
                timing="write:event_create",
            ).json()
            self.write(
                "PUT",
                f"/api/v1/projects/{self.project}/story-events/{event['id']}",
                {"expected_version": 1, "title": f"检查事件{number}改", "chapter_id": chapter},
                timing="write:event_revise",
            )
        page = self.records(kind="fact", status="confirmed", limit=1)
        self.check(
            "writes_past_old_totals",
            page["total"] == self.truth["counts"]["fact_confirmed"] + WRITES
            and self.records(kind="event", limit=1)["total"]
            == self.truth["counts"]["event"] + WRITES,
            {"confirmed_facts": page["total"], "index_source": page["index"]},
        )
        self.check("ready_index_follows_writes", page["index"]["source"] == "index", page["index"])
        # Saving chapters: no model request, no index work, no other chapter touched.
        before = self.index()
        other_revisions = self._revisions()
        target = self.layout["chapters"][chapter_index + 1]
        for number in range(READS):
            current = self.call("GET", f"/api/v1/chapters/{target}/content")
            text = current.json()["content"] + f"\n\n补写第{number}段。"
            self.write(
                "PUT",
                f"/api/v1/chapters/{target}/content",
                {"content": text},
                headers={"If-Match": current.headers["etag"]},
                timing="write:chapter_save",
            )
        after = self.index()
        changed = {
            key for key, value in self._revisions().items() if other_revisions.get(key) != value
        }
        self.check(
            "chapter_save_no_model_no_reindex",
            after == before and changed <= {target} and len(self.server.calls) == calls_before,
            {
                "model_calls": len(self.server.calls) - calls_before,
                "index_unchanged": after == before,
                "chapters_changed": len(changed),
            },
        )
        stale = self.sources(target_type="chapter", target_id=target)
        self.check(
            "outdated_citations_visible_after_save",
            stale["total"] > 0 and all(item["current"] in (False, None) for item in stale["items"]),
            {"citations": stale["total"]},
        )
        self.check("verify_after_writes", self.act("verify")["status"] == "ready")

    def _revisions(self) -> dict[str, str]:
        database = self.data_root / "data" / "aiwebnovel.sqlite3"
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            return dict(c.execute("SELECT chapter_id, revision_id FROM chapter_heads"))

    def damage(self) -> None:
        """Corrupt one index row and drop one source row while the application is closed.

        Done offline on purpose: a second writer connection closing next to the running
        application can delete the shared WAL file on this sandbox's filesystem.
        """
        database = self.data_root / "data" / "aiwebnovel.sqlite3"
        with closing(sqlite3.connect(database)) as connection:
            connection.execute(
                "UPDATE story_record_index SET title = 'damaged' WHERE rowid = "
                "(SELECT min(rowid) FROM story_record_index)"
            )
            connection.execute(
                "DELETE FROM story_record_sources WHERE id = (SELECT max(id) FROM story_record_sources)"
            )
            connection.commit()

    def detect_and_rebuild(self) -> dict[str, Any]:
        failed = self.act("verify")
        fallback = self.records(kind="fact", limit=1)["index"]
        started = time.perf_counter()
        self.act("reset")
        while self.index()["status"] == "building":
            self.act("step", batch_size=2000)
        repaired = self.act("verify")
        return {
            "detected": failed["status"] == "failed" and failed["mismatches"] >= 2,
            "mismatches": failed["mismatches"],
            "fallback": fallback,
            "rebuild_seconds": round(time.perf_counter() - started, 2),
            "repaired": repaired["status"],
        }

    def backup_restore(self) -> dict[str, Any]:
        started = time.perf_counter()
        created = self.write("POST", "/api/v1/backups", {}, 201).json()
        create_s = time.perf_counter() - started
        backup = created["backup_id"]
        started = time.perf_counter()
        verified = self.write("POST", f"/api/v1/backups/{backup}/verify", {}).json()
        verify_s = time.perf_counter() - started
        started = time.perf_counter()
        self.write(
            "POST",
            f"/api/v1/backups/{backup}/restore",
            {"target_name": "restored-copy", "confirm_new_copy": True},
        )
        restore_s = time.perf_counter() - started
        source_page = self.records(
            kind="state", at_event_id=self.truth["story_time"][2]["at_event_id"]
        )
        return {
            "status": verified["status"],
            "zip_bytes": created["file_bytes"],
            "create_s": round(create_s, 2),
            "verify_s": round(verify_s, 2),
            "restore_s": round(restore_s, 2),
            "source_page": source_page,
        }

    # ------------------------------------------------------------------ run
    def run(self) -> dict[str, Any]:
        longform = self.longform
        data = self.results
        total_started = time.perf_counter()
        with longform.isolated_environment(self.data_root), longform.FakeModelServer() as server:
            self.server = server
            started = time.perf_counter()
            with longform.application(self.data_root, server.base_url) as client:
                self.client = client
                self.session()
                first = self.index()
                data["cold_start_ms"] = round((time.perf_counter() - started) * 1000, 1)
                data["index_before"] = first["status"]
                raw = self.typical_reads("raw")
                self.truth_checks("raw")
                self.full_list_endpoints()
                data["index_build"] = self.build_index("build")
                self.check("index_ready", data["index_build"]["status"] == "ready")
                indexed = self.typical_reads("index")
                self.truth_checks("index")
                same = all(
                    {**raw[name], "index": None} == {**indexed[name], "index": None} for name in raw
                )
                self.check("index_answers_equal_raw", same)
                self.writes()
                before_restart = self.records(kind="event", limit=200)
            started = time.perf_counter()
            with longform.application(self.data_root, server.base_url) as client:
                self.client = client
                self.session()
                state = self.index()
                data["restart_cold_start_ms"] = round((time.perf_counter() - started) * 1000, 1)
                after_restart = self.records(kind="event", limit=200)
                self.check(
                    "restart_keeps_ready_index",
                    state["status"] == "ready"
                    and after_restart == before_restart
                    and after_restart["index"]["source"] == "index",
                    state["status"],
                )
            self.damage()
            with longform.application(self.data_root, server.base_url) as client:
                self.client = client
                self.session()
                data["recovery"] = self.detect_and_rebuild()
                self.check(
                    "damaged_index_detected_and_rebuilt",
                    data["recovery"]["detected"] and data["recovery"]["repaired"] == "ready",
                )
                self.check(
                    "failed_index_reads_fall_back_to_revisions",
                    data["recovery"]["fallback"] == {"source": "raw", "status": "failed"},
                    data["recovery"]["fallback"],
                )
                data["backup"] = self.backup_restore()
            restored = self.work_root / "restored-copy"
            with longform.application(restored, server.base_url) as client:
                self.client = client
                self.session()
                page = self.records(
                    kind="state", at_event_id=self.truth["story_time"][2]["at_event_id"]
                )
                source_page = data["backup"].pop("source_page")
                self.check(
                    "restored_copy_answers_equal",
                    data["backup"]["status"] == "valid"
                    and {**page, "index": None} == {**source_page, "index": None},
                    page["index"],
                )
            data["model_calls_total"] = len(server.calls)
        self.check("no_model_requests", data["model_calls_total"] == 0, data["model_calls_total"])
        database = self.data_root / "data" / "aiwebnovel.sqlite3"
        data["database_bytes"] = database.stat().st_size
        data["peak_rss_bytes"] = longform.peak_rss_bytes()
        data["total_seconds"] = round(time.perf_counter() - total_started, 1)
        data["timings"] = {name: longform.summary(values) for name, values in self.timings.items()}
        data["environment"] = {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "note": "Linux sandbox, not the target Windows device; reference only",
        }
        data["generate"] = json.loads(
            (self.work_root / "generate-report.json").read_text(encoding="utf-8")
        )
        return data


def markdown(data: dict[str, Any]) -> str:
    lines = ["# P1-08 大书容量检查（参考值）", "", f"环境：{data['environment']}", ""]
    lines += ["| 检查 | 结果 |", "| --- | --- |"]
    for name, item in data["checks"].items():
        lines.append(f"| {name} | {'PASS' if item['pass'] else 'FAIL'} |")
    for key in (
        "error",
        "cold_start_ms",
        "index_before",
        "index_build",
        "restart_cold_start_ms",
        "recovery",
        "backup",
        "model_calls_total",
        "database_bytes",
        "peak_rss_bytes",
        "total_seconds",
    ):
        if key in data:
            lines.append(f"- {key}: {data[key]}")
    lines += ["", "| 路径 | 次数 | p50 ms | p95 ms | max ms |", "| --- | --- | --- | --- | --- |"]
    for name, item in sorted(data["timings"].items()):
        lines.append(
            f"| {name} | {item['count']} | {item['p50_ms']} | {item['p95_ms']} | {item['max_ms']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-root", required=True)
    arguments = parser.parse_args(argv)
    longform = load_longform()
    work_root = Path(arguments.work_root)
    if not work_root.is_absolute() or not (work_root / "truth.json").is_file():
        print(
            "[large-book] run large_book_generate.py into this --work-root first", file=sys.stderr
        )
        return 2
    if work_root.resolve().is_relative_to(longform.REPOSITORY_ROOT):
        print("[large-book] --work-root must not be inside the repository", file=sys.stderr)
        return 2
    check = Check(longform, work_root)
    try:
        data = check.run()
    except Exception as error:  # noqa: BLE001 - keep the partial report for diagnosis.
        data = check.results
        data["error"] = f"{type(error).__name__}: {error}"[:500]
        data.setdefault("environment", {"note": "run aborted"})
        data["timings"] = {name: longform.summary(values) for name, values in check.timings.items()}
        data["checks"]["run_completed"] = {"pass": False, "detail": data["error"]}
    (work_root / "large-book-report.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (work_root / "large-book-report.md").write_text(markdown(data), encoding="utf-8")
    print(markdown(data))
    return 0 if all(item["pass"] for item in data["checks"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
