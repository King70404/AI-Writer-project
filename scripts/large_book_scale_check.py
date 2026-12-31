"""P4-02 million-character engineering acceptance (LONGFORM_CREATION_ACCEPTANCE #scale).

Run ``scripts/large_book_generate.py --work-root <root> --scale-scenarios`` first. The
generator writes the expected answers (``truth.json``, ``scenario-truth.json``) from what it
built, before any product query. This script then works in the same isolated root through
the real FastAPI application in-process, with a loopback fake model that records the exact
text of every request it receives (no paid API, no real key, no author data):

* ``scale``: sample size against the #scale floor (volumes, chapters, characters, records);
* ``memory``: every per-volume checkpoint (volume switch, alias, near-synonym, far payoff,
  false belief, restricted viewpoint, same-name things, flashback, near-chapter distractor,
  same-scene state change, unknown time, empty chapter, context fit and overflow). Each one
  prepares a real stepwise request, sends it to the fake model and checks the **final sent
  text**, not only the selection list;
* ``index``: the same checkpoints of three volumes again once the derived story index is
  built and verified; the selections must be identical (semantic retrieval is not run: it
  needs an embedding model request, see the report);
* ``budget``: a strict budget with a price refuses before any request (no unauthorised cost);
* ``changes``: edit an early chapter, withdraw a relayed belief, rename a character, merge
  two retrieval terms, reorder chapters, move a scene across volumes, add a cause, restore
  an old version, each against an expected answer derived from the generator's records;
* ``latency``: open chapter, save chapter and prepare context, 30 times each (reference
  values for this machine only; the Windows target device is not measured here);
* ``reliability``: restart, interrupted index build, damaged index rebuild, backup verify and
  restore to a new copy, a failed model request and its receipt, idempotent adoption replay,
  a double confirmation with the same version.

Results go to ``<root>/scale-report.json`` and ``.md``. ``--only`` limits the run to some
checkpoint ids or phases, which is the minimal reproduction entry printed for each failure.
Exit code 0 when every check passed, 1 when any failed, 2 for invalid arguments.
"""

# Synthetic Chinese text uses full-width punctuation by design.
# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import platform
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, os.fspath(Path(__file__).resolve().parent))
import large_book_generate as generator

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_VERSION = "p4-02-scale-check/1"
PHASES = ("scale", "memory", "index", "budget", "changes", "latency", "reliability")
INDEX_VOLUMES = (0, 5, 9)
RECORDS = ("fact", "thread", "goal", "state", "event")
LATENCY_SAMPLES = 30
PROFILE = "default-local"
# The #scale floor (LONGFORM_CREATION_ACCEPTANCE.md, 三、百万字工程样本).
SCALE_FLOOR = {
    "volumes": 10,
    "chapters": 400,
    "non_whitespace_characters": 1_000_000,
    "fact": 6_000,
    "event": 3_000,
    "state": 4_000,
    "goal_boundary": 501,
    "thread_boundary": 1_001,
    "checkpoints_per_volume": 10,
}
# Reference targets for author waiting time; measured on the Windows target device only.
WINDOWS_TARGETS_MS = {"chapter_save": 1_000, "chapter_open": 2_000, "context_prepare": 3_000}


class CheckError(RuntimeError):
    pass


# ---------------------------------------------------------------------------- fake model
class CaptureModelServer:
    """Loopback ``/chat/completions`` that keeps the full text of every request.

    ``fail_next`` makes the next request answer HTTP 500 (an interrupted provider call).
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_next = 0
        self._lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                messages = body.get("messages", [])
                text = "\n".join(str(item.get("content", "")) for item in messages)
                with server._lock:
                    failing = server.fail_next > 0
                    if failing:
                        server.fail_next -= 1
                    server.calls.append({"text": text, "failed": failing})
                    sequence = len(server.calls)
                if failing:
                    data = b'{"error":{"message":"fake outage"}}'
                    self.send_response(500)
                else:
                    reply = f"雾港合成续写第{sequence}段，潮水退去，灯塔照常亮起。" * 10
                    data = json.dumps(
                        {
                            "choices": [{"message": {"role": "assistant", "content": reply}}],
                            "usage": {"prompt_tokens": len(text) // 2, "completion_tokens": 60},
                        },
                        ensure_ascii=False,
                    ).encode("utf-8")
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> CaptureModelServer:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)


# ---------------------------------------------------------------------------- helpers
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_head() -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", os.fspath(REPOSITORY_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    return result.stdout.strip() or None


def git_dirty() -> bool | None:
    try:
        result = subprocess.run(
            ["git", "-C", os.fspath(REPOSITORY_ROOT), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    return bool(result.stdout.strip())


def ratio(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else round(numerator / denominator, 4)


class Check:
    def __init__(self, longform: Any, work_root: Path, only: set[str]) -> None:
        self.longform = longform
        self.work_root = work_root
        self.data_root = work_root / "root"
        self.only = only
        data = json.loads((work_root / "truth.json").read_text(encoding="utf-8"))
        self.layout, self.truth = data["layout"], data["truth"]
        self.records = data.get("records") or {}
        self.seed = data.get("seed")
        self.truth_digest = data.get("truth_symbolic_sha256")
        self.scenarios = json.loads((work_root / "scenario-truth.json").read_text(encoding="utf-8"))
        self.symbols: dict[str, str] = self.scenarios["symbols"]
        self.project = self.layout["project_id"]
        self.client: Any = None
        self.server: CaptureModelServer | None = None
        self.headers: dict[str, str] = {}
        self.timings: dict[str, list[float]] = {}
        self.checks: dict[str, dict[str, Any]] = {}
        self.data: dict[str, Any] = {}
        self.generates = 0  # generate requests this script made (expected receipts)
        self.selections: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ http
    def call(
        self, method: str, path: str, expected: int | None = 200, timing: str = "", **kw: Any
    ) -> Any:
        started = time.perf_counter()
        response = self.client.request(method, path, **kw)
        if timing:
            self.timings.setdefault(timing, []).append((time.perf_counter() - started) * 1000)
        if expected is not None and response.status_code != expected:
            raise CheckError(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
        return response

    def write(
        self, method: str, path: str, body: Any, expected: int | None = 200, **kw: Any
    ) -> Any:
        headers = {**self.headers, **kw.pop("headers", {})}
        return self.call(method, path, expected, json=body, headers=headers, **kw)

    def session(self) -> None:
        origin = self.longform.ORIGIN
        response = self.call("GET", "/api/v1/security/session", headers={"Origin": origin})
        self.headers = {"Origin": origin, "X-CSRF-Token": str(response.json()["csrf_token"])}

    @contextmanager
    def app(self, root: Path | None = None) -> Iterator[None]:
        assert self.server is not None
        with self.longform.application(root or self.data_root, self.server.base_url) as client:
            self.client = client
            self.session()
            yield

    def check(self, name: str, ok: bool, detail: Any = None, repro: str | None = None) -> bool:
        entry: dict[str, Any] = {"pass": bool(ok), "detail": detail}
        if not ok:
            entry["repro"] = repro or self.repro(name.split(":", 1)[0])
        self.checks[name] = entry
        print(f"[scale] {name}: {'PASS' if ok else 'FAIL'} {str(detail)[:300]}", file=sys.stderr)
        return bool(ok)

    def repro(self, only: str) -> str:
        return (
            f"python scripts/large_book_generate.py --work-root <新空目录> --seed {self.seed} "
            f"--scale-scenarios && python scripts/large_book_scale_check.py "
            f"--work-root <同一目录> --only {only}"
        )

    def wants(self, *names: str) -> bool:
        return not self.only or any(name in self.only for name in names)

    def chapter(self, symbol: str) -> str:
        if symbol.startswith("ch:"):
            return str(self.layout["chapters"][int(symbol[3:])])
        return self.symbols[symbol]

    def key(self, symbol: str) -> str:
        kind = symbol.split(":", 1)[0]
        mapped = self.symbols.get(symbol)
        return f"{kind}:{mapped}" if mapped else symbol

    def usage_attempts(self) -> int:
        usage = self.call("GET", f"/api/v1/projects/{self.project}/usage").json()
        return int(usage["totals"]["attempts"])

    def calls(self) -> int:
        assert self.server is not None
        return len(self.server.calls)

    def final_text(self) -> str:
        assert self.server is not None
        return str(self.server.calls[-1]["text"])

    # ------------------------------------------------------------------ requests
    def prepare(self, chapter: str, event: str | None, timing: str = "context_prepare") -> Any:
        body: dict[str, Any] = {"profile_id": PROFILE, "instruction": "继续本章"}
        if event is not None:
            body["story_event_id"] = event
        return self.write("POST", f"/api/v1/chapters/{chapter}/ai/runs", body, None, timing=timing)

    def generate(self, chapter: str, run_id: str, expected: int | None = 200) -> Any:
        response = self.write(
            "POST", f"/api/v1/chapters/{chapter}/ai/runs/{run_id}/generate", {}, expected
        )
        self.generates += 1
        return response

    def preview(self, chapter: str, event: str | None = None) -> dict[str, Any]:
        body = {} if event is None else {"story_event_id": event}
        result: dict[str, Any] = self.write(
            "POST", f"/api/v1/chapters/{chapter}/material-selection/preview", body
        ).json()
        return result

    # ------------------------------------------------------------------ scale
    def scale(self) -> None:
        report = json.loads((self.work_root / "generate-report.json").read_text(encoding="utf-8"))
        counts = self.truth["counts"]
        per_volume = self.scenarios["per_volume"]
        measured = {
            "volumes": report["volumes"],
            "chapters": report["chapters"],
            "non_whitespace_characters": report["manuscript_non_whitespace_characters"],
            "fact": counts["fact"],
            "event": counts["event"],
            "state": counts["state"],
            "goal_boundary": counts["goal"],
            "thread_boundary": counts["thread"],
            "checkpoints_per_volume": min(int(value) for value in per_volume.values()),
        }
        short = {key: value for key, value in measured.items() if value < SCALE_FLOOR[key]}
        self.data["scale"] = {"measured": measured, "floor": SCALE_FLOOR}
        self.check("scale:floor", not short, short or measured)
        records = self.records
        statuses = {item["status"] for item in records.get("facts", [])}
        retracted = counts["goal"] < generator.GOALS
        features = {
            "cross_book_same_name": bool(self.layout.get("other")),
            "revision_history": report.get("memory_revisions", 0) > counts["fact"],
            "rejected_items": "rejected" in statuses,
            "unconfirmed_items": "pending" in statuses,
            "alternative_branch": self.branch_events() > 0,
            "retracted_goals": retracted,
        }
        self.check("scale:features", all(features.values()), features)
        # Story records the product reports must equal the generator's counts.
        problems = []
        for kind in ("fact", "event", "state", "thread", "goal"):
            total = self.records_page(kind=kind, limit=1)["total"]
            if total != counts[kind]:
                problems.append(f"{kind} {total} != {counts[kind]}")
        for status in ("confirmed", "pending", "rejected"):
            total = self.records_page(kind="fact", status=status, limit=1)["total"]
            if total != counts[f"fact_{status}"]:
                problems.append(f"fact {status} {total} != {counts[f'fact_{status}']}")
        self.check("scale:product_counts_equal_truth", not problems, problems or "equal")

    def branch_events(self) -> int:
        uri = self.database().resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            row = connection.execute(
                "SELECT COUNT(DISTINCT entity_id) FROM story_control_revisions "
                "WHERE kind = 'event' AND json_extract(payload, '$.branch_id') IS NOT NULL"
            ).fetchone()
        return int(row[0])

    def records_page(self, **params: Any) -> dict[str, Any]:
        result: dict[str, Any] = self.call(
            "GET", f"/api/v1/projects/{self.project}/story-records", params=params
        ).json()
        return result

    # ------------------------------------------------------------------ memory
    def checkpoint(self, item: dict[str, Any], label: str = "memory") -> dict[str, Any]:
        expect = item["expect"]
        chapter = self.chapter(item["chapter"])
        event = item.get("story_event_id")
        problems: list[str] = []
        result: dict[str, Any] = {"id": item["id"], "type": item["type"]}
        if expect.get("blocked"):
            shown = self.preview(chapter, event)
            calls, attempts = self.calls(), self.usage_attempts()
            refused = self.prepare(chapter, event, timing="")
            error = refused.json().get("error", {}) if refused.status_code != 201 else {}
            if not shown["blocked"] or expect["problem_contains"] not in (shown["problem"] or ""):
                problems.append(f"preview not blocked with split advice: {shown['problem']}")
            if refused.status_code != 409 or error.get("code") not in expect["refused_codes"]:
                problems.append(f"prepare not refused: {refused.status_code} {error.get('code')}")
            details = error.get("details") or {}
            suggestion = str(details.get("suggestion") or error.get("suggested_action") or "")
            if expect["problem_contains"] not in suggestion:
                problems.append(
                    f"refusal carries no split suggestion ({error.get('code')}: "
                    f"{str(error.get('message', ''))[:80]})"
                )
            unauthorised = (self.calls() - calls) + (self.usage_attempts() - attempts)
            if unauthorised:
                problems.append(f"model requests or receipts during refusal: {unauthorised}")
            result.update(
                blocked=shown["blocked"],
                code=error.get("code"),
                suggestion=suggestion[:200],
                cost=unauthorised,
            )
            result["problems"] = problems
            return result
        prepared = self.prepare(chapter, event, timing=f"{label}:prepare")
        if prepared.status_code != 201:
            result["problems"] = [f"prepare {prepared.status_code}: {prepared.text[:200]}"]
            return result
        run = prepared.json()
        selection = run["context"]["manifest"]["selection"]
        items = {entry["key"]: entry for entry in selection["items"]}
        included = {key for key, entry in items.items() if entry["decision"] == "included"}
        self.selections[item["id"]] = {
            "included": sorted(included),
            "omitted": sorted(set(items) - included),
            "at_event_id": selection["at_event_id"],
            "viewpoint": selection["viewpoint_character_id"],
        }
        before = self.calls()
        sent = self.generate(chapter, run["run_id"], None)
        if sent.status_code != 200:
            problems.append(f"generate {sent.status_code}: {sent.text[:160]}")
        if self.calls() != before + 1:
            problems.append("generate did not make exactly one model request")
        final = self.final_text()
        notes = "\n".join([selection.get("time_note", ""), *selection.get("notes", [])])
        for symbol in expect.get("include", []):
            if self.key(symbol) not in included:
                problems.append(f"missing {symbol}")
        for symbol in expect.get("exclude", []):
            if self.key(symbol) in included:
                problems.append(f"should be left out: {symbol}")
        for symbol in expect.get("required", []):
            entry = items.get(self.key(symbol))
            if entry is None or not entry["required"]:
                problems.append(f"not marked required: {symbol}")
        for symbol in expect.get("required_pinned", []):
            entry = items.get(self.key(symbol))
            if entry is None or not entry["pinned"]:
                problems.append(f"pin not honoured: {symbol}")
        for symbol, term in expect.get("matched_terms", {}).items():
            entry = items.get(self.key(symbol))
            if entry is None or term not in entry["matched_terms"]:
                problems.append(f"{symbol} not matched by {term}")
        for prefix in expect.get("forbid_prefix", []):
            crossed = [key for key in items if key.startswith(prefix)]
            if crossed:
                problems.append(f"other book leaked: {crossed[:3]}")
        if "previous_chapter" in expect:
            previous = items.get("source:previous_chapter")
            wanted = expect["previous_chapter"]
            if wanted is None:
                if previous is not None and previous["decision"] == "included":
                    problems.append("first chapter got a previous ending")
            elif previous is None or previous["references"][0][0] != self.chapter(wanted):
                problems.append(f"previous ending is not {wanted}")
        reason_word = expect.get("previous_reason_contains")
        if reason_word:
            previous = items.get("source:previous_chapter") or {"reason": ""}
            if reason_word not in previous["reason"]:
                problems.append(f"previous ending reason lacks {reason_word}")
        delivered = [text for text in expect.get("final_contains", []) if text in final]
        missing = [text for text in expect.get("final_contains", []) if text not in final]
        if missing:
            problems.append(f"not in final sent text: {[text[:20] for text in missing]}")
        leaked = [text for text in expect.get("final_absent", []) if text in final]
        if leaked:
            problems.append(f"in final sent text but must not be: {leaked}")
        word = expect.get("notes_contain")
        if word and word not in notes:
            problems.append(f"notes lack {word}")
        marker = expect.get("unknown_marker")
        if marker and marker["text"] in final:
            position = final.index(marker["text"])
            window = final[position : position + 200]
            if marker["marker"] not in window:
                problems.append("belief of unknown timing sent as in effect")
        term = expect.get("ambiguous_term")
        if term and term not in notes:
            problems.append(f"no ambiguity notice for {term}")
        result.update(
            required_total=len(expect.get("final_contains", [])),
            required_delivered=len(delivered),
            restricted_total=len(expect.get("restricted", [])),
            restricted_leaked=sum(text in final for text in expect.get("restricted", [])),
            relevant=[
                {"key": symbol, "included": self.key(symbol) in included}
                for symbol in expect.get("relevant", [])
            ],
            included_items=len(included),
            used_characters=sum(
                entry["characters"] for entry in items.values() if entry["decision"] == "included"
            ),
            final_characters=len(final),
            observed={text[:20]: text in final for text in expect.get("observe_contains", [])},
            ambiguity_notice=bool(term and term in notes),
            problems=problems,
        )
        return result

    def memory(self, label: str = "memory", volumes: tuple[int, ...] | None = None) -> None:
        results = []
        for item in self.scenarios["checkpoints"]:
            if volumes is not None and item["volume"] not in volumes:
                continue
            if self.only and not self.wants(label, item["id"], item["type"]):
                continue
            outcome = self.checkpoint(item, label)
            results.append(outcome)
            self.check(
                f"{item['id']}:{label}",
                not outcome["problems"],
                outcome["problems"] or "ok",
                self.repro(item["id"]),
            )
        self.data[label] = summarise(results)
        self.data[f"{label}_checkpoints"] = results

    # ------------------------------------------------------------------ index
    def build_index(self) -> dict[str, Any]:
        started = time.perf_counter()
        self.index_action("start")
        steps = 0
        while self.index()["status"] == "building":
            self.index_action("step", batch_size=2000)
            steps += 1
        state = self.index_action("verify")
        return {
            "steps": steps,
            "seconds": round(time.perf_counter() - started, 2),
            "status": state["status"],
            "mismatches": state["mismatches"],
        }

    def index(self) -> dict[str, Any]:
        result: dict[str, Any] = self.call(
            "GET", f"/api/v1/projects/{self.project}/story-index"
        ).json()
        return result

    def index_action(self, action: str, **body: Any) -> dict[str, Any]:
        version = self.index()["version"]
        path = f"/api/v1/projects/{self.project}/story-index/{action}"
        result: dict[str, Any] = self.write(
            "POST", path, {"expected_version": version, **body}
        ).json()
        return result

    def index_phase(self) -> None:
        raw = dict(self.selections)
        built = self.build_index()
        self.data["index_build"] = built
        self.check("index:built_and_verified", built["status"] == "ready", built)
        self.selections = {}
        self.memory("index", INDEX_VOLUMES)
        compared = [key for key in self.selections if key in raw]
        different = [key for key in compared if self.selections[key] != raw[key]]
        self.check(
            "index:selection_equal_raw",
            bool(compared) and not different,
            {"compared": len(compared), "different": different[:10]},
        )
        semantic = self.call("GET", f"/api/v1/projects/{self.project}/semantic-index").json()
        self.data["semantic_index"] = {
            "status": semantic.get("status") or semantic.get("state"),
            "note": "语义检索未测：建立语义索引需要嵌入模型请求，本次不调用任何模型",
        }

    # ------------------------------------------------------------------ budget
    def budget(self) -> None:
        """A strict budget with a known price refuses before any request."""
        chapter = self.chapter("ch:1")
        price = self.call("GET", f"/api/v1/ai/models/{PROFILE}/price").json()
        version = int(price.get("version") or 0)
        priced = self.write(
            "PUT",
            f"/api/v1/ai/models/{PROFILE}/price",
            {
                "expected_version": version,
                "currency": "CNY",
                "input_per_million": "1000",
                "output_per_million": "1000",
            },
            None,
        )
        budget = self.call("GET", f"/api/v1/projects/{self.project}/budget").json()
        saved = self.write(
            "PUT",
            f"/api/v1/projects/{self.project}/budget",
            {
                "expected_version": budget["version"],
                "mode": "strict",
                "currency": "CNY",
                "task_limit": "0.01",
                "monthly_limit": "0.01",
            },
            None,
        )
        calls, attempts = self.calls(), self.usage_attempts()
        prepared = self.prepare(chapter, None, timing="")
        refused_at = "prepare"
        status = prepared.status_code
        code = prepared.json().get("error", {}).get("code") if status != 201 else None
        if status == 201:
            refused_at = "generate"
            sent = self.write(
                "POST",
                f"/api/v1/chapters/{chapter}/ai/runs/{prepared.json()['run_id']}/generate",
                {},
                None,
            )
            status = sent.status_code
            code = sent.json().get("error", {}).get("code") if status != 200 else None
        cost = (self.calls() - calls) + (self.usage_attempts() - attempts)
        detail = {
            "price_saved": priced.status_code,
            "budget_saved": saved.status_code,
            "refused_at": refused_at,
            "status": status,
            "code": code,
            "unauthorised_requests_and_receipts": cost,
        }
        self.data["budget_strict"] = detail
        self.check(
            "budget:strict_refuses_before_request",
            priced.status_code == 200 and saved.status_code == 200 and status >= 400 and cost == 0,
            detail,
        )
        # Turn the budget off again for the rest of the run.
        current = self.call("GET", f"/api/v1/projects/{self.project}/budget").json()
        self.write(
            "PUT",
            f"/api/v1/projects/{self.project}/budget",
            {"expected_version": current["version"], "mode": "off"},
            None,
        )

    # ------------------------------------------------------------------ changes
    def impact(self, key: str) -> dict[str, Any]:
        result: dict[str, Any] = self.call(
            "GET", f"/api/v1/projects/{self.project}/story-impact", params={"key": key}
        ).json()
        return result

    def content(self, chapter: str) -> Any:
        return self.call("GET", f"/api/v1/chapters/{chapter}/content")

    def save(self, chapter: str, text: str, timing: str = "") -> dict[str, Any]:
        current = self.content(chapter)
        result: dict[str, Any] = self.write(
            "PUT",
            f"/api/v1/chapters/{chapter}/content",
            {"content": text},
            headers={"If-Match": current.headers["etag"]},
            timing=timing,
        ).json()
        return result

    def citers(self, index: int, sentence: int | None = None) -> set[str]:
        """Records citing chapter ``index`` (optionally quoting its sentence ``sentence``).

        Taken from the generator's own records, never from the product.
        """

        def quoting(item: dict[str, Any]) -> bool:
            return sentence is None or item.get("quote") == sentence

        found = {
            f"fact:{item['id']}"
            for item in self.records["facts"]
            if item["chapter"] == index and quoting(item)
        }
        found |= {
            f"thread:{item['id']}"
            for item in self.records["threads"]
            if index in (item["setup"], item["payoff"]) and quoting(item)
        }
        found |= {
            f"goal:{item['id']}"
            for item in self.records["goals"]
            if index in item["links"] and quoting(item)
        }
        return found

    @staticmethod
    def impact_keys(report: dict[str, Any], certainty: str) -> set[str]:
        keys = set()
        for entry in report[certainty]:
            key = entry["item_key"]
            parts = key.split(":")
            if len(parts) >= 2 and parts[0] in ("fact", "thread", "goal", "state", "event"):
                keys.add(f"{parts[0]}:{parts[1]}")
            elif len(parts) >= 3 and parts[1] in ("fact", "thread", "goal", "state", "event"):
                keys.add(f"{parts[1]}:{parts[2]}")
        return keys

    def change(self, name: str, action: Callable[[], dict[str, Any]]) -> None:
        if self.only and not self.wants("changes", f"change-{name}"):
            return
        try:
            detail = action()
        except CheckError as error:
            detail = {"problems": [str(error)]}
        problems = detail.pop("problems", [])
        self.data.setdefault("changes", {})[name] = {**detail, "problems": problems}
        self.check(f"change-{name}:changes", not problems, problems or detail)

    def changes(self) -> None:
        self.change("edit_early_chapter", self.edit_early_chapter)
        self.change("withdraw_relay", self.withdraw_relay)
        self.change("rename_character", self.rename_character)
        self.change("merge_terms", self.merge_terms)
        self.change("reorder_chapters", self.reorder_chapters)
        self.change("move_scene_across_volumes", self.move_scene)
        self.change("add_cause", self.add_cause)
        self.change("restore_old_version", self.restore_old_version)

    def edit_early_chapter(self) -> dict[str, Any]:
        index = 2
        chapter = self.chapter(f"ch:{index}")
        original = self.content(chapter).json()["content"]
        self.data["_original_ch2"] = original
        removed = generator.fact_sentence(index, 3)
        self.save(chapter, original.replace(removed, "（此句被作者删去）"))
        report = self.impact(f"chapter:{chapter}")
        # Definitely outdated: records whose quoted sentence was removed. Other records that
        # cite this chapter keep their quote and are "possible" (P1-07 contract).
        direct = self.citers(index, 3)
        citing = self.citers(index)
        stale = {k for k in self.impact_keys(report, "stale") if k.split(":")[0] in RECORDS}
        possible = {k for k in self.impact_keys(report, "possible") if k.split(":")[0] in RECORDS}
        missed = sorted(direct - stale)
        unrelated = sorted(stale - direct)
        mixed = sorted(stale & possible)
        problems = []
        if missed:
            problems.append(f"direct dependencies missed: {missed[:10]} ({len(missed)})")
        if unrelated:
            problems.append(f"records marked definitely outdated without cause: {unrelated[:10]}")
        if mixed:
            problems.append(f"records listed as both outdated and possible: {mixed[:10]}")
        if report["truncated"]:
            problems.append("impact list truncated")
        expected_possible = citing - direct
        found = expected_possible & possible
        candidates = [e for e in report["stale"] if e["category"] == "candidate"]
        return {
            "direct_expected": sorted(direct),
            "direct_found": sorted(stale),
            "possible_citing_expected": len(expected_possible),
            "possible_citing_found": len(found),
            "possible_recall": ratio(len(found), len(expected_possible)),
            "possible_other_items": len(report["possible"]) - len(found),
            "possible_note": "潜在影响：引用本章但原句仍在的记录有独立真值（计查全）；"
            "其余按人物/名物提及列出的项没有独立真值，只报数量，不计误报",
            "stale_prepared_requests": len(candidates),
            "unaffected_chapters": report["unaffected_chapters"],
            "problems": problems,
        }

    def withdraw_relay(self) -> dict[str, Any]:
        volume = generator.RELAY_VOLUME
        item = self.find(f"v{volume}-restricted_view")
        chapter = self.chapter(item["chapter"])
        stance_id = self.symbols[f"stance:relay-{volume}"]
        words = generator.scenario_names(volume)
        problems = []
        run = self.prepare(chapter, item["story_event_id"], timing="")
        if run.status_code != 201:
            return {"problems": [f"prepare {run.status_code}"]}
        old = run.json()
        if words["relay"] not in old["context"]["text"]:
            problems.append("relay belief not in the prepared request before withdrawal")
        path = f"/api/v1/projects/{self.project}/story-knowledge/stances/{stance_id}"
        history = self.call("GET", path + "/revisions").json()
        latest = history["revisions"][-1]["item"]
        body = {
            key: latest[key]
            for key in (
                "proposition_id",
                "holder",
                "character_id",
                "attitude",
                "channel",
                "source_character_id",
                "start_event_id",
                "end_event_id",
            )
            if key in latest
        }
        body.update(status="withdrawn", withdraw_reason="传话撤回：这条消息从未传到")
        self.write("PUT", path, body, headers={"If-Match": f'"{latest["version"]}"'})
        before = self.calls()
        refused = self.write(
            "POST", f"/api/v1/chapters/{chapter}/ai/runs/{old['run_id']}/generate", {}, None
        )
        if refused.status_code != 409 or self.calls() != before:
            problems.append(f"old request still sendable: {refused.status_code}")
        report = self.impact(f"stance:{stance_id}")
        if not any(old["run_id"] in entry["item_key"] for entry in report["stale"]):
            problems.append("prepared request that used the belief not listed as stale")
        fresh = self.prepare(chapter, item["story_event_id"], timing="")
        self.generate(chapter, fresh.json()["run_id"])
        if words["relay"] in self.final_text():
            problems.append("withdrawn relay still in the final sent text")
        return {
            "old_send_status": refused.status_code,
            "stale_items": len(report["stale"]),
            "problems": problems,
        }

    def rename_character(self) -> dict[str, Any]:
        volume = 7
        viewpoint, _ = generator.scenario_people(volume)
        character = self.layout["characters"][viewpoint]
        current = self.call("GET", f"/api/v1/characters/{character}")
        body = current.json()
        new_name = body["name"] + "改"
        self.write(
            "PUT",
            f"/api/v1/characters/{character}",
            {"name": new_name, "role": body["role"], "profile": body["profile"]},
            headers={"If-Match": current.headers["etag"]},
        )
        item = self.find(f"v{volume}-false_belief")
        chapter = self.chapter(item["chapter"])
        run = self.prepare(chapter, item["story_event_id"], timing="").json()
        selection = run["context"]["manifest"]["selection"]
        self.generate(chapter, run["run_id"])
        final = self.final_text()
        revisions = self.call("GET", f"/api/v1/characters/{character}/revisions").json()
        problems = []
        if selection["viewpoint_name"] != new_name:
            problems.append(f"viewpoint name {selection['viewpoint_name']} != {new_name}")
        if f"{new_name}相信" not in final:
            problems.append("renamed viewpoint not used in the final sent text")
        count = len(revisions.get("items", []))
        return {"new_name": new_name, "character_revisions": count, "problems": problems}

    def merge_terms(self) -> dict[str, Any]:
        volume = 8
        words = generator.scenario_names(volume)
        base = f"/api/v1/projects/{self.project}/story-entities"
        keep, merged = (
            self.symbols[f"entity:keyA-{volume}"],
            self.symbols[f"entity:keyB-{volume}"],
        )
        problems = []
        keep_item = self.call("GET", f"{base}/{keep}/revisions").json()["revisions"][-1]["item"]
        self.write(
            "PUT",
            f"{base}/{keep}",
            {
                "name": keep_item["name"],
                "aliases": [f"船坞{words['key']}"],
                "entity_type": "object",
                "fact_ids": [f"sc-keyA-{volume}", f"sc-keyB-{volume}"],
                "note": "祠堂供桌；船坞缆桩（已合并）",
            },
            headers={"If-Match": f'"{keep_item["version"]}"'},
        )
        merged_item = self.call("GET", f"{base}/{merged}/revisions").json()["revisions"][-1]["item"]
        self.write(
            "PUT",
            f"{base}/{merged}",
            {
                "name": merged_item["name"],
                "aliases": [],
                "entity_type": "object",
                "fact_ids": merged_item["fact_ids"],
                "note": merged_item["note"],
                "archived": True,
                "withdraw_reason": "与同名词条合并",
            },
            headers={"If-Match": f'"{merged_item["version"]}"'},
        )
        item = self.find(f"v{volume}-same_name_ambiguous")
        outcome = self.checkpoint(
            {**item, "expect": {"include": [f"fact:sc-keyA-{volume}", f"fact:sc-keyB-{volume}"]}},
            "changes",
        )
        problems += outcome["problems"]
        history = self.call("GET", f"{base}/{merged}/revisions").json()["revisions"]
        if len(history) != 2:
            problems.append(f"merged term history has {len(history)} revisions")
        return {
            "note": "产品没有一键合并；以作者两次保存（并入词条、撤下同名词条）完成",
            "merged_history": len(history),
            "problems": problems,
        }

    def reorder_chapters(self) -> dict[str, Any]:
        volume = 7
        base = volume * generator.CHAPTERS_PER_VOLUME
        first, second = base + 10, base + 11
        ids = [self.chapter(f"ch:{first}"), self.chapter(f"ch:{second}")]
        meta = [self.call("GET", f"/api/v1/chapters/{item}") for item in ids]
        positions = [response.json()["position"] for response in meta]

        def move(chapter: str, position: int) -> None:
            current = self.call("GET", f"/api/v1/chapters/{chapter}")
            body = current.json()
            self.write(
                "PUT",
                f"/api/v1/chapters/{chapter}",
                {"title": body["title"], "summary": body["summary"], "position": position},
                headers={"If-Match": current.headers["etag"]},
            )

        move(ids[0], 900)
        move(ids[1], positions[0])
        move(ids[0], positions[1])
        order = list(range(len(self.layout["chapters"])))
        order[first], order[second] = order[second], order[first]
        rank = {chapter: place for place, chapter in enumerate(order)}
        problems = []
        for moved in (first, second):
            expected = sum(rank[item["chapter"]] <= rank[moved] for item in self.records["facts"])
            total = self.records_page(
                kind="fact", at_chapter_id=self.chapter(f"ch:{moved}"), limit=1
            )["total"]
            if total != expected:
                problems.append(f"facts at ch:{moved} {total} != {expected}")
        follower = self.chapter(f"ch:{base + 12}")
        selection = self.preview(follower)
        previous = next(
            (entry for entry in selection["items"] if entry["key"] == "source:previous_chapter"),
            None,
        )
        if previous is None or previous["references"][0][0] != ids[0]:
            problems.append("chapter after the swap does not continue from the moved chapter")
        return {"swapped": [f"ch:{first}", f"ch:{second}"], "problems": problems}

    def move_scene(self) -> dict[str, Any]:
        source_volume, target_volume = 2, 8
        event_id = f"sc-ev-{source_volume}-d"
        target = target_volume * generator.CHAPTERS_PER_VOLUME + 5
        events = {item["id"]: item for item in self.records["events"]}
        before = {
            volume: self.volume_total("event", volume) for volume in (source_volume, target_volume)
        }
        path = f"/api/v1/projects/{self.project}/story-events/{event_id}"
        record = events[event_id]
        body = {
            "expected_version": 1,
            "title": f"场景事件{source_volume}d",
            "chapter_id": self.chapter(f"ch:{target}"),
            "character_ids": record["characters"],
            "after_event_ids": record["after"],
            "before_event_ids": [],
            "simultaneous_event_ids": [],
            "scene_key": "SC",
            "viewpoint_character_id": record["characters"][0],
        }
        self.write("PUT", path, body)
        after = {
            volume: self.volume_total("event", volume) for volume in (source_volume, target_volume)
        }
        problems = []
        if after[source_volume] != before[source_volume] - 1:
            problems.append(
                f"source volume events {before[source_volume]} -> {after[source_volume]}"
            )
        if after[target_volume] != before[target_volume] + 1:
            problems.append(
                f"target volume events {before[target_volume]} -> {after[target_volume]}"
            )
        report = self.impact(f"event:{event_id}")
        return {
            "before": before,
            "after": after,
            "impact_stale": len(report["stale"]),
            "impact_possible": len(report["possible"]),
            "problems": problems,
        }

    def volume_total(self, kind: str, volume: int) -> int:
        low = volume * generator.CHAPTERS_PER_VOLUME
        high = low + generator.CHAPTERS_PER_VOLUME - 1
        return int(
            self.records_page(
                kind=kind,
                chapter_from=self.chapter(f"ch:{low}"),
                chapter_to=self.chapter(f"ch:{high}"),
                limit=1,
            )["total"]
        )

    def add_cause(self) -> dict[str, Any]:
        volume = 3
        item = self.find(f"v{volume}-false_belief")
        viewpoint, other = generator.scenario_people(volume)
        title = f"补记前因{volume}：码头失火"
        created = self.write(
            "POST",
            f"/api/v1/projects/{self.project}/story-events",
            {
                "expected_version": 0,
                "title": title,
                "chapter_id": self.chapter(f"ch:{volume * generator.CHAPTERS_PER_VOLUME + 11}"),
                "character_ids": [
                    self.layout["characters"][viewpoint],
                    self.layout["characters"][other],
                ],
                "before_event_ids": [item["story_event_id"]],
            },
            201,
        ).json()
        outcome = self.checkpoint(
            {**item, "expect": {"include": [f"event:{created['id']}"], "final_contains": [title]}},
            "changes",
        )
        return {"event": created["id"], "problems": outcome["problems"]}

    def restore_old_version(self) -> dict[str, Any]:
        chapter = self.chapter("ch:2")
        original = self.data.pop("_original_ch2", None)
        if original is None:
            original = generator.chapter_text(2)
        self.save(chapter, original)
        restored = self.content(chapter).json()
        problems = []
        if sha256_text(restored["content"]) != sha256_text(original):
            problems.append("restored text differs from the original")
        report = self.impact(f"chapter:{chapter}")
        return {
            "restored_sha256": sha256_text(restored["content"])[:16],
            "stale_after_restore": len(report["stale"]),
            "note": "恢复旧文会产生新的修订号；仍按新修订核对引用（按产品契约，旧修订号的引用继续标为待复核）",
            "problems": problems,
        }

    def find(self, checkpoint: str) -> dict[str, Any]:
        return next(item for item in self.scenarios["checkpoints"] if item["id"] == checkpoint)

    # ------------------------------------------------------------------ latency
    def latency(self) -> None:
        chapters = self.layout["chapters"]
        sample = [chapters[(index * 13) % len(chapters)] for index in range(LATENCY_SAMPLES)]
        for chapter in sample:
            self.call("GET", f"/api/v1/chapters/{chapter}/content", timing="latency:chapter_open")
        for number, chapter in enumerate(sample):
            current = self.content(chapter)
            self.write(
                "PUT",
                f"/api/v1/chapters/{chapter}/content",
                {"content": current.json()["content"] + f"\n\n补写{number}。"},
                headers={"If-Match": current.headers["etag"]},
                timing="latency:chapter_save",
            )
        for chapter in sample:
            response = self.prepare(chapter, None, timing="latency:context_prepare")
            if response.status_code != 201:
                raise CheckError(f"prepare {response.status_code}: {response.text[:200]}")
        summary = {
            name.split(":", 1)[1]: self.longform.summary(values)
            for name, values in self.timings.items()
            if name.startswith("latency:")
        }
        self.data["latency_linux_reference"] = summary
        self.check(
            "latency:samples_collected",
            all(item["count"] >= LATENCY_SAMPLES for item in summary.values()),
            {key: (value["count"], value["p95_ms"]) for key, value in summary.items()},
        )

    # ------------------------------------------------------------------ reliability
    def chapter_digests(self) -> dict[str, str]:
        ids = [*self.layout["chapters"], self.symbols["chapter:empty"]]
        return {chapter: sha256_text(self.content(chapter).json()["content"]) for chapter in ids}

    def database(self, root: Path | None = None) -> Path:
        return (root or self.data_root) / "data" / "aiwebnovel.sqlite3"

    def reliability_before_restart(self) -> dict[str, Any]:
        state = {
            "digests": self.chapter_digests(),
            "revisions": self.longform.revision_counts(self.database()),
            "attempts": self.usage_attempts(),
            "calls": self.calls(),
        }
        # A failed provider request leaves one receipt, the retry one more; none doubled.
        chapter = self.chapter("ch:3")
        run = self.prepare(chapter, None, timing="").json()
        assert self.server is not None
        self.server.fail_next = 1
        failed = self.generate(chapter, run["run_id"], None)
        paused = self.call("GET", f"/api/v1/chapters/{chapter}/ai/runs/{run['run_id']}").json()
        self.write("POST", f"/api/v1/chapters/{chapter}/ai/runs/{run['run_id']}/resume", {})
        retried = self.generate(chapter, run["run_id"], None)
        attempts = self.usage_attempts()
        detail = {
            "failed_status": failed.status_code,
            "run_after_failure": paused["status"],
            "retry_status": retried.status_code,
            "model_calls": self.calls() - state["calls"],
            "receipts": attempts - state["attempts"],
        }
        self.check(
            "reliability:failed_request_receipts_not_doubled",
            failed.status_code >= 400
            and retried.status_code == 200
            and detail["model_calls"] == 2
            and detail["receipts"] == 2,
            detail,
        )
        # Replaying an adoption with the same idempotency key adds exactly one revision.
        candidate = retried.json()["candidates"][-1]["candidate_id"]
        content = self.content(chapter)
        version = content.json()["concurrency_version"]
        revisions_before = self.longform.revision_counts(self.database()).get(chapter, 0)
        statuses = []
        for _ in range(2):
            response = self.write(
                "POST",
                f"/api/v1/chapters/{chapter}/ai/candidates/{candidate}/adopt",
                {"idempotency_key": "p4-02-adopt-replay"},
                None,
                headers={"If-Match": f'"{version}"'},
            )
            statuses.append(response.status_code)
        added = self.longform.revision_counts(self.database()).get(chapter, 0) - revisions_before
        self.check(
            "reliability:adopt_replay_idempotent",
            statuses[0] == 200 and added == 1,
            {"statuses": statuses, "revisions_added": added},
        )
        # Two confirmations with the same version: one wins, the other is a conflict.
        fact_chapter = self.chapter("ch:5")
        revision = self.content(fact_chapter).json()["current_revision_id"]
        body = {
            "expected_version": 0,
            "source_revision": revision,
            "title": "并发确认",
            "text": "并发确认检查",
            "quote": generator.fact_sentence(5, 1),
            "status": "pending",
        }
        created = self.write(
            "POST", f"/api/v1/chapters/{fact_chapter}/memory/facts", body, 201
        ).json()
        body.update(expected_version=created["version"], status="confirmed")
        first = self.write(
            "PUT", f"/api/v1/chapters/{fact_chapter}/memory/facts/{created['id']}", body, None
        )
        second = self.write(
            "PUT", f"/api/v1/chapters/{fact_chapter}/memory/facts/{created['id']}", body, None
        )
        self.check(
            "reliability:double_confirmation_conflicts",
            first.status_code == 200 and second.status_code == 409,
            {"first": first.status_code, "second": second.status_code},
        )
        # Start an index rebuild and leave it unfinished across the restart.
        self.index_action("reset")
        self.index_action("step", batch_size=500)
        state["index_status"] = self.index()["status"]
        state["digests"] = self.chapter_digests()
        state["revisions"] = self.longform.revision_counts(self.database())
        state["attempts"] = self.usage_attempts()
        state["calls"] = self.calls()
        return state

    def reliability_after_restart(self, before: dict[str, Any]) -> None:
        digests = self.chapter_digests()
        revisions = self.longform.revision_counts(self.database())
        text_diff = sum(digests.get(key) != value for key, value in before["digests"].items())
        history_diff = sum(
            revisions.get(key) != value for key, value in before["revisions"].items()
        )
        attempts = self.usage_attempts()
        self.check(
            "reliability:restart_text_history_receipts_equal",
            text_diff == 0 and history_diff == 0 and attempts == before["attempts"],
            {
                "text_diff": text_diff,
                "history_diff": history_diff,
                "receipts_before": before["attempts"],
                "receipts_after": attempts,
            },
        )
        resumed = self.index()["status"]
        while self.index()["status"] == "building":
            self.index_action("step", batch_size=2000)
        verified = self.index_action("verify")
        self.check(
            "reliability:interrupted_index_build_resumes",
            before["index_status"] == "building" and verified["status"] == "ready",
            {"before_restart": before["index_status"], "after": resumed, "final": verified},
        )

    def damage(self) -> None:
        with closing(sqlite3.connect(self.database())) as connection:
            connection.execute(
                "UPDATE story_record_index SET title = 'damaged' WHERE rowid = "
                "(SELECT min(rowid) FROM story_record_index)"
            )
            connection.commit()

    def rebuild_and_backup(self) -> dict[str, Any]:
        failed = self.index_action("verify")
        fallback = self.records_page(kind="fact", limit=1)["index"]
        self.index_action("reset")
        while self.index()["status"] == "building":
            self.index_action("step", batch_size=2000)
        repaired = self.index_action("verify")
        self.check(
            "reliability:damaged_index_detected_and_rebuilt",
            failed["status"] == "failed"
            and fallback.get("source") == "raw"
            and repaired["status"] == "ready",
            {"detected": failed["status"], "fallback": fallback, "repaired": repaired["status"]},
        )
        started = time.perf_counter()
        created = self.write("POST", "/api/v1/backups", {}, 201).json()
        create_s = time.perf_counter() - started
        started = time.perf_counter()
        verified = self.write("POST", f"/api/v1/backups/{created['backup_id']}/verify", {}).json()
        verify_s = time.perf_counter() - started
        started = time.perf_counter()
        self.write(
            "POST",
            f"/api/v1/backups/{created['backup_id']}/restore",
            {"target_name": "restored-copy", "confirm_new_copy": True},
        )
        restore_s = time.perf_counter() - started
        return {
            "status": verified["status"],
            "zip_bytes": created["file_bytes"],
            "create_s": round(create_s, 2),
            "verify_s": round(verify_s, 2),
            "restore_s": round(restore_s, 2),
            "digests": self.chapter_digests(),
            "attempts": self.usage_attempts(),
        }

    def compare_restored(self, backup: dict[str, Any]) -> None:
        restored_root = self.work_root / "restored-copy"
        source_rows = self.longform.table_rows(self.database())
        copy_rows = self.longform.table_rows(self.database(restored_root))
        skipped = {"alembic_version"}
        different = sorted(
            table
            for table in set(source_rows) | set(copy_rows)
            if table not in skipped
            and not table.startswith("backup")
            and source_rows.get(table) != copy_rows.get(table)
        )
        with self.app(restored_root):
            digests = self.chapter_digests()
            attempts = self.usage_attempts()
        text_diff = sum(digests.get(key) != value for key, value in backup["digests"].items())
        self.data["backup"] = {k: v for k, v in backup.items() if k != "digests"}
        self.check(
            "reliability:backup_verified_restored_copy_equal",
            backup["status"] == "valid"
            and not different
            and text_diff == 0
            and attempts == backup["attempts"],
            {
                "status": backup["status"],
                "tables_different": different[:10],
                "text_diff": text_diff,
                "receipts_source": backup["attempts"],
                "receipts_copy": attempts,
            },
        )

    # ------------------------------------------------------------------ run
    def run(self) -> dict[str, Any]:
        logging.disable(logging.INFO)
        started = time.perf_counter()
        data = self.data
        with self.longform.isolated_environment(self.data_root), CaptureModelServer() as server:
            self.server = server
            cold = time.perf_counter()
            with self.app():
                data["cold_start_ms"] = round((time.perf_counter() - cold) * 1000, 1)
                if self.wants("scale"):
                    self.scale()
                if self.wants("memory") or (self.only - set(PHASES)):
                    self.memory()
                if self.wants("index"):
                    self.index_phase()
                if self.wants("budget"):
                    self.budget()
                if self.wants("changes") or any(i.startswith("change-") for i in self.only):
                    self.changes()
                if self.wants("latency"):
                    self.latency()
                before = None
                if self.wants("reliability"):
                    if self.index()["status"] != "ready":
                        self.build_index()
                    before = self.reliability_before_restart()
            if before is not None:
                restart = time.perf_counter()
                with self.app():
                    data["restart_ms"] = round((time.perf_counter() - restart) * 1000, 1)
                    self.reliability_after_restart(before)
                self.damage()
                with self.app():
                    backup = self.rebuild_and_backup()
                self.compare_restored(backup)
            data["model_calls_total"] = self.calls()
            data["generate_requests"] = self.generates
            data["failed_model_calls"] = sum(call["failed"] for call in server.calls)
        self.check(
            "metering:model_calls_equal_explicit_sends",
            data["model_calls_total"] == self.generates,
            {"model_calls": data["model_calls_total"], "explicit_sends": self.generates},
        )
        data["database_bytes"] = self.database().stat().st_size
        data["peak_rss_bytes"] = self.longform.peak_rss_bytes()
        data["total_seconds"] = round(time.perf_counter() - started, 1)
        return data


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    required_total = sum(item.get("required_total", 0) for item in results)
    required_delivered = sum(item.get("required_delivered", 0) for item in results)
    restricted_total = sum(item.get("restricted_total", 0) for item in results)
    restricted_leaked = sum(item.get("restricted_leaked", 0) for item in results)
    relevant = [entry for item in results for entry in item.get("relevant", [])]
    found = sum(entry["included"] for entry in relevant)
    by_type: dict[str, dict[str, int]] = {}
    for item in results:
        bucket = by_type.setdefault(item["type"], {"pass": 0, "fail": 0})
        bucket["fail" if item["problems"] else "pass"] += 1
    used = [item["used_characters"] for item in results if "used_characters" in item]
    return {
        "checkpoints": len(results),
        "passed": sum(not item["problems"] for item in results),
        "required_evidence_delivery": ratio(required_delivered, required_total),
        "required_evidence": [required_delivered, required_total],
        "restricted_leaks": restricted_leaked,
        "restricted_checked": restricted_total,
        "nonrequired_recall": ratio(found, len(relevant)),
        "nonrequired": [found, len(relevant)],
        "selected_characters_mean": round(sum(used) / len(used)) if used else None,
        "selected_characters_max": max(used) if used else None,
        "by_type": by_type,
    }


def metric_values(data: dict[str, Any], checks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Values for the ``p4-02.*`` registered thresholds; None means not measured here."""
    values: dict[str, Any] = {}
    for key, value in (data.get("scale") or {}).get("measured", {}).items():
        values[f"scale.{key}"] = value
    memory = data.get("memory")
    if memory:
        values["memory.required_evidence_delivery"] = memory["required_evidence_delivery"]
        values["memory.restricted_leaks"] = memory["restricted_leaks"]
        values["memory.checkpoint_failures"] = memory["checkpoints"] - memory["passed"]
        values["memory.unknown_not_flagged"] = (
            memory["by_type"].get("unknown_time", {}).get("fail", 0)
        )
    checkpoints = data.get("memory_checkpoints") or []
    overflow = [item for item in checkpoints if item["type"].startswith("context_overflow")]
    budget = data.get("budget_strict")
    if overflow or budget:
        values["budget.unauthorised_cost"] = sum(item.get("cost", 0) for item in overflow) + (
            budget or {}
        ).get("unauthorised_requests_and_receipts", 0)
    fit = [item for item in checkpoints if item["type"] == "context_fit"]
    if fit:
        values["budget.fixed_material_lost"] = sum(
            item.get("required_total", 0) - item.get("required_delivered", 0) for item in fit
        )
    changes = data.get("changes")
    if changes:
        edit = changes.get("edit_early_chapter", {})
        expected, found = set(edit.get("direct_expected", [])), set(edit.get("direct_found", []))
        if "direct_expected" in edit:
            values["changes.direct_missed"] = len(expected - found)
            values["changes.unrelated_outdated"] = len(found - expected)
        values["changes.failures"] = sum(bool(item["problems"]) for item in changes.values())
    reliability = {k: v for k, v in checks.items() if k.startswith("reliability:")}
    if reliability:
        restart = reliability.get("reliability:restart_text_history_receipts_equal", {})
        detail = restart.get("detail") or {}
        if isinstance(detail, dict) and "text_diff" in detail:
            values["reliability.text_history_diff"] = detail["text_diff"] + detail["history_diff"]
        metering = checks.get("metering:model_calls_equal_explicit_sends", {}).get("detail") or {}
        receipts = reliability.get("reliability:failed_request_receipts_not_doubled", {})
        if isinstance(receipts.get("detail"), dict):
            values["reliability.receipts_duplicated"] = abs(
                receipts["detail"]["receipts"] - receipts["detail"]["model_calls"]
            ) + abs(metering.get("model_calls", 0) - metering.get("explicit_sends", 0))
        values["reliability.failures"] = sum(not item["pass"] for item in reliability.values())
    for name in ("chapter_save_p95_ms", "chapter_open_p95_ms", "context_prepare_p95_ms"):
        values[f"windows.{name}"] = None  # measured on the Windows target device only
    return values


def evaluate_thresholds(
    values: dict[str, Any], repository: Path = REPOSITORY_ROOT
) -> list[dict[str, Any]]:
    path = repository / "sample_data" / "p4" / "thresholds.json"
    registrations = json.loads(path.read_text(encoding="utf-8"))["registrations"]
    latest: dict[str, dict[str, Any]] = {}
    for registration in registrations:
        for metric in registration.get("metrics", []):
            if str(metric["id"]).startswith("p4-02."):
                latest[metric["id"]] = {
                    **metric,
                    "registration_id": registration["registration_id"],
                }
    rows = []
    for metric_id, metric in sorted(latest.items()):
        value = values.get(metric["measure"])
        threshold = f"{'≤' if metric['direction'] == 'max' else '≥'} {metric['value']}"
        if value is None:
            result = "未测"
        elif metric["direction"] == "max":
            result = "PASS" if value <= metric["value"] else "FAIL"
        else:
            result = "PASS" if value >= metric["value"] else "FAIL"
        rows.append(
            {
                "metric": metric_id,
                "registration_id": metric["registration_id"],
                "value": value,
                "threshold": threshold,
                "result": result,
                "scope": metric.get("scope", ""),
            }
        )
    return rows


def environment() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "cpu_count": os.cpu_count(),
        "note": "Linux 沙盒参考值，不是目标 Windows 设备",
    }


NOT_MEASURED = [
    "Windows 本地界面（打开章节、保存、准备上下文的界面响应）：需 Windows 本地验证",
    "Windows 冷启动与热操作耗时 p95（正文保存 ≤1 秒、打开章节 ≤2 秒、准备上下文 ≤3 秒）：需 Windows 本地验证",
    "UI 卡顿：需 Windows 本地验证（浏览器性能面板）",
    "Windows 峰值内存：Windows 没有 resource 模块，需任务管理器或 PerfMon 采集",
    "语义检索：建立语义索引需要嵌入模型请求，本次不调用任何模型",
    "升级：本次样本建于当前迁移头，未测从旧版本升级的百万字库",
    "潜在影响的查全率与误报：没有独立真值，只报数量",
    "规划、写作方法同时入请求的预算场景：未纳入本次合成样本",
]


def markdown(report: dict[str, Any]) -> str:
    lines = ["# P4-02 百万字工程验收报告（Linux 参考）", ""]
    meta = report["meta"]
    lines += [f"- {key}: {value}" for key, value in meta.items()]
    lines += ["", "| 登记指标 | 实测 | 阈值 | 结果 |", "| --- | --- | --- | --- |"]
    for row in report.get("thresholds", []):
        lines.append(f"| {row['metric']} | {row['value']} | {row['threshold']} | {row['result']} |")
    lines += ["", "| 检查 | 结果 | 说明 |", "| --- | --- | --- |"]
    for name, item in report["checks"].items():
        detail = json.dumps(item["detail"], ensure_ascii=False)[:160].replace("|", "/")
        lines.append(f"| {name} | {'PASS' if item['pass'] else 'FAIL'} | {detail} |")
    for key in ("memory", "index", "budget_strict", "changes", "latency_linux_reference"):
        if key in report["data"]:
            value = json.dumps(report["data"][key], ensure_ascii=False)
            lines += ["", f"## {key}", "", "```json", value[:4000], "```"]
    failures = {name: item for name, item in report["checks"].items() if not item["pass"]}
    lines += ["", "## 失败与最小重现", ""]
    lines += [f"- {name}: `{item.get('repro')}`" for name, item in failures.items()] or ["- 无"]
    lines += ["", "## 未测", ""] + [f"- {item}" for item in NOT_MEASURED]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-root", required=True)
    parser.add_argument(
        "--only",
        default="",
        help="comma-separated phases (" + ",".join(PHASES) + ") or checkpoint ids / types",
    )
    arguments = parser.parse_args(argv)
    longform = generator.load_longform()
    work_root = Path(arguments.work_root)
    if not work_root.is_absolute() or not (work_root / "scenario-truth.json").is_file():
        print(
            "[scale] run large_book_generate.py --scale-scenarios into this --work-root first",
            file=sys.stderr,
        )
        return 2
    if work_root.resolve().is_relative_to(longform.REPOSITORY_ROOT):
        print("[scale] --work-root must not be inside the repository", file=sys.stderr)
        return 2
    only = {item.strip() for item in arguments.only.split(",") if item.strip()}
    check = Check(longform, work_root, only)
    try:
        data = check.run()
    except Exception as error:  # noqa: BLE001 - keep the partial report for diagnosis.
        data = check.data
        data["error"] = f"{type(error).__name__}: {error}"[:500]
        check.checks["run_completed"] = {
            "pass": False,
            "detail": data["error"],
            "repro": check.repro(arguments.only or "all"),
        }
    data["timings"] = {name: longform.summary(values) for name, values in check.timings.items()}
    report = {
        "meta": {
            "script_version": SCRIPT_VERSION,
            "script_sha256": file_sha256(Path(__file__))[:16],
            "generator_sha256": file_sha256(Path(generator.__file__))[:16],
            "commit": git_head(),
            "worktree_dirty": git_dirty(),
            "sample": "P4-C1M-SCALE",
            "seed": check.seed,
            "truth_symbolic_sha256": check.truth_digest,
            "scenario_version": check.scenarios.get("version"),
            "only": sorted(only) or "all",
            "environment": environment(),
        },
        "checks": check.checks,
        "thresholds": evaluate_thresholds(metric_values(data, check.checks)),
        "data": data,
        "not_measured": NOT_MEASURED,
    }
    (work_root / "scale-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (work_root / "scale-report.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    return 0 if all(item["pass"] for item in check.checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
