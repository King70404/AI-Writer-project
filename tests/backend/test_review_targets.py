"""P2-01 unified review targets over real migrated SQLite and HTTP; only transports are fake.

No real or paid model is called: stepwise runs and reviews use the fixtures' in-process
providers, chapter drafts use the patched gateway transport.
"""

import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from tests.backend.test_ai_workflow import create_run, generate, workflow
from tests.backend.test_chapter_drafts import change, reply
from tests.backend.test_chapter_drafts import prepare as prepare_draft
from tests.backend.test_chapter_drafts import send as send_draft
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_story_control import revision, set_content
from tests.backend.test_story_memory import provider, workspace
from tests.backend.test_usage_ledger import transport

from aiwebnovel.ai_writing.application.models import GeneratedText

__all__ = ["workflow"]

REPEAT = "他把门推开，又把门关上。"
CANDIDATE = REPEAT * 20


def options(w, chapter=None):
    response = w.client.get(f"/api/v1/chapters/{chapter or w.chapter}/review-targets/options")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def freeze(w, expect=201, **body):
    response = w.client.post(
        w.base + "/review-targets",
        headers=w.headers,
        json={"expected_revision_id": revision(w), **body},
    )
    assert response.status_code == expect, response.text
    return response.json()


def target(w, target_id, expect=200):
    response = w.client.get(w.base + f"/review-targets/{target_id}")
    assert response.status_code == expect, response.text
    return response.json()


def prepare_review(w, target_id, expect=201, **extra):
    response = w.client.post(
        w.base + "/memory/reviews",
        headers=w.headers,
        json={
            "source_revision": revision(w),
            "profile_id": "default-local",
            "target_id": target_id,
            **extra,
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


def send_review(w, review, expect=200):
    response = w.client.post(
        w.base + f"/memory/reviews/{review['id']}/send",
        headers=w.headers,
        json={"expected_version": review["version"]},
    )
    assert response.status_code == expect, response.text
    return response.json()


def content(w):
    return w.client.get(w.base + "/content").json()["content"]


def rows(w, sql):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql).fetchall()


def option(data, kind):
    return next(item for item in data["items"] if item["kind"] == kind)


def test_l_reviews_the_exact_pending_candidate_and_keeps_old_opinions_after_edits(workflow):
    w = workflow
    sent_runs: list[object] = []
    w.service._provider = lambda *args: (
        sent_runs.append(args) or GeneratedText(CANDIDATE, "workflow-test")
    )
    run = generate(w, create_run(w))
    candidate = run["candidates"][0]
    calls = provider(
        w,
        findings=[
            {
                "quote": REPEAT,
                "explanation": "同一句重复 20 次，可能是有意的反复，也可能是生成重复",
                "instruction": "作者确认是否保留刻意反复",
                "fact_ids": [],
            }
        ],
    )
    # Reading options and freezing never call a model and never write manuscript text.
    available = options(w)
    assert {item["kind"] for item in available["items"]} == {"manuscript", "segment_candidate"}
    seen = option(available, "segment_candidate")
    assert seen["item_ids"] == [candidate["candidate_id"]] and seen["problems"] == []
    first = freeze(
        w,
        kind="segment_candidate",
        source_id=run["run_id"],
        expected_fingerprint=seen["fingerprint"],
    )
    assert first["status"] == "current" and first["text"] == CANDIDATE
    assert first["baseline_revision_id"] == revision(w)
    assert first["pieces"] == [
        {
            "key": f"candidate:{candidate['candidate_id']}",
            "label": "第 1 个候选",
            "origin": "model",
            "version": "original",
            "sha256": first["pieces"][0]["sha256"],
            "start": 0,
            "end": len(CANDIDATE),
            "source_offset": None,
            "paragraph_base": 0,
        }
    ]
    assert first["context"]["before"] == "雨😀雨。" and first["context"]["after"] == ""
    assert {source["name"] for source in first["sources"]} >= {"current_chapter"}
    # The same draft frozen again is the same target: every reviewer shares it.
    again = freeze(w, 200, kind="segment_candidate", source_id=run["run_id"])
    assert again["id"] == first["id"]
    review = prepare_review(w, first["id"])
    assert review["content"] == CANDIDATE and review["target"]["id"] == first["id"]
    assert review["source_revision"] == revision(w) and calls == [] and len(sent_runs) == 1
    sent = send_review(w, review)
    assert len(calls) == 1
    system, user = calls[0][1]
    assert "尚未采用的候选稿" in system.content
    data = json.loads(user.content)
    assert data["content"] == CANDIDATE and data["context_before"] == "雨😀雨。"
    assert data["review_target"]["kind"] == "逐段候选"
    locations = sent["locations"][0]
    assert len(locations) == 20 and [item["start"] for item in locations] == [
        index * len(REPEAT) for index in range(20)
    ]
    assert {item["piece_label"] for item in locations} == {"第 1 个候选"}
    assert {item["occurrences"] for item in locations} == {20}
    assert locations[-1]["occurrence"] == 20 and locations[0]["paragraph"] == 1
    # Reviewing wrote nothing: the candidate is still pending and the text unchanged.
    assert content(w) == "雨😀雨。"
    assert rows(w, "SELECT status FROM ai_workflow_candidates") == [("pending",)]
    assert workspace(w)["facts"] == []
    # The author edits the candidate: the old opinion stays, but no longer counts.
    edited = REPEAT * 19 + "他把门推开，没有再关上。"
    response = w.client.post(
        w.base + f"/ai/candidates/{candidate['candidate_id']}/edits",
        headers=w.headers,
        json={"text": edited, "parent_edit_id": None},
    )
    assert response.status_code == 201, response.text
    old = target(w, first["id"])
    assert old["status"] == "changed" and old["text"] == CANDIDATE
    assert old["reasons"] == ["第 1 个候选(作者修改版)的有效文本已修改"]
    kept = next(item for item in workspace(w)["reviews"] if item["id"] == review["id"])
    assert kept["stale"] and kept["result"] == sent["result"]
    assert "有效文本已修改" in kept["target_note"]
    # Reviewing the new draft freezes a new target; the old review is still readable.
    second = freeze(w, kind="segment_candidate", source_id=run["run_id"])
    assert second["id"] != first["id"] and second["text"] == edited
    assert second["pieces"][0]["origin"] == "author_edit"
    newer = prepare_review(w, second["id"])
    assert newer["content"] == edited
    assert prepare_review(w, first["id"], 409)["error"]["code"] == "MEMORY_CONFLICT"
    listed = w.client.get(w.base + "/review-targets").json()["items"]
    assert [(item["id"], item["status"]) for item in listed] == [
        (second["id"], "current"),
        (first["id"], "changed"),
    ]
    # Adopting the candidate makes every earlier target history, not the current draft.
    adopted = w.client.post(
        w.base + f"/ai/candidates/{candidate['candidate_id']}/adopt",
        headers={**w.headers, "If-Match": '"2"'},
        json={"idempotency_key": "p2-01-adopt", "edit_id": second["pieces"][0]["version"]},
    )
    assert adopted.status_code == 200, adopted.text
    after = target(w, second["id"])
    assert after["status"] == "changed" and any("已采用" in item for item in after["reasons"])
    assert len(calls) == 1 and len(sent_runs) == 1


def test_chapter_draft_target_keeps_order_edits_and_versions(workflow, monkeypatch):
    w = workflow
    draft = prepare_draft(w, max_segments=4)
    transport(monkeypatch, reply("甲段"), reply("乙段"))
    draft = send_draft(w, draft, segments=2)
    draft = change(w, draft, 1, "edit", text="乙段作者改写" + "雪" * 214)
    seen = option(options(w), "chapter_draft")
    assert seen["item_ids"] == ["0", "1"] and seen["pieces"] == 2
    frozen = freeze(w, kind="chapter_draft", source_id=draft["id"])
    assert [piece["key"] for piece in frozen["pieces"]] == ["segment:0", "segment:1"]
    assert [piece["origin"] for piece in frozen["pieces"]] == ["model", "author_edit"]
    assert frozen["pieces"][1]["version"] == draft["segment_hashes"][1]
    assert frozen["text"].split("\n\n")[1].startswith("乙段作者改写")
    assert frozen["baseline_revision_id"] == draft["current_revision_id"]
    assert frozen["generated_by"] == ["fake-model"]
    assert {source["name"] for source in frozen["sources"] if source["included"]} >= {
        "current_chapter"
    }
    # The request's item order never overrides the draft's own layout.
    subset = freeze(w, 200, kind="chapter_draft", source_id=draft["id"], item_ids=["1", "0"])
    assert subset["id"] == frozen["id"]
    only = freeze(w, kind="chapter_draft", source_id=draft["id"], item_ids=["1"])
    assert only["text"].startswith("乙段作者改写") and len(only["pieces"]) == 1
    assert freeze(w, 422, kind="chapter_draft", source_id=draft["id"], item_ids=["7"])
    # Moving a segment changes the reviewed order: the old target no longer counts.
    moved = change(w, draft, 1, "move_up")
    assert target(w, frozen["id"])["reasons"] == ["候选段落的组成或顺序已改变"]
    assert target(w, only["id"])["status"] == "current"
    reordered = freeze(w, kind="chapter_draft", source_id=draft["id"])
    assert [piece["key"] for piece in reordered["pieces"]] == ["segment:1", "segment:0"]
    # Adopting one segment advances the baseline; targets over the old baseline stop counting.
    from tests.backend.test_chapter_drafts import adopt

    adopt(w, moved, "p2-01-draft", [1])
    stale = target(w, only["id"])
    assert stale["status"] == "changed"
    assert any("已采用" in item for item in stale["reasons"])
    remaining = option(options(w), "chapter_draft")
    assert remaining["item_ids"] == ["0"] and remaining["problems"] == []
    assert w.calls == []


def test_j_short_selection_rewrite_carries_context_original_and_protection(workflow):
    w = workflow
    saved = "前文一句。\n\n她说，我明天还来。\n\n后文😀。"
    set_content(w, w.chapter, saved)
    start = len("前文一句。\n\n她说，")
    w.service._provider = lambda *_: GeneratedText("我后天还来。", "workflow-test")
    run = generate(
        w,
        create_run(
            w,
            operation="rewrite",
            selected_text="我明天还来。",
            selection_start=start,
            selection_end=start + 6,
            max_steps=1,
            max_output_characters=6,
            protected_text="还来",
            rewrite_mode="directed",
            instruction="把明天改成后天",
        ),
    )
    candidate = run["candidates"][0]
    seen = option(options(w), "selection_rewrite")
    assert seen["item_ids"] == [candidate["candidate_id"]] and seen["preview"] == "我后天还来。"
    frozen = freeze(
        w, kind="selection_rewrite", source_id=run["run_id"], item_ids=[candidate["candidate_id"]]
    )
    assert frozen["text"] == "我后天还来。"
    assert frozen["context"]["before"] == "前文一句。\n\n她说，"
    assert frozen["context"]["after"] == "\n\n后文😀。"
    assert frozen["context"]["original"] == "我明天还来。"
    assert frozen["protected"] == ["还来"] and "选区外正文须逐字不变" in frozen["protection_note"]
    assert frozen["selection"]["start"] == start and frozen["selection"]["mode"] == "directed"
    calls = provider(
        w,
        findings=[
            {"quote": "后天", "explanation": "时间改动", "instruction": "核对", "fact_ids": []}
        ],
    )
    review = prepare_review(w, frozen["id"])
    sent = send_review(w, review)
    data = json.loads(calls[0][1][1].content)
    assert data["content"] == "我后天还来。" and data["original_selection"] == "我明天还来。"
    assert data["context_before"].endswith("她说，") and data["context_after"] == "\n\n后文😀。"
    assert data["review_target"]["protected_excerpts"] == ["还来"]
    location = sent["locations"][0][0]
    assert (location["start"], location["end"], location["chapter_start"]) == (1, 3, None)
    assert content(w) == saved
    # A selection rewrite is one candidate; duplicates and the wrong kind are refused.
    duplicate = [candidate["candidate_id"]] * 2
    assert freeze(w, 422, kind="selection_rewrite", source_id=run["run_id"], item_ids=duplicate)
    assert freeze(w, 422, kind="segment_candidate", source_id=run["run_id"])


def test_manuscript_range_and_external_candidate_targets(workflow):
    w = workflow
    saved = "第一段😀雨。\n\n第二段晴。\n第三段风起，旗动。\n\n第四段收尾。"
    set_content(w, w.chapter, saved)
    start = saved.index("第三段")
    utf16 = len(saved[:start].encode("utf-16-le")) // 2
    end_utf16 = utf16 + len("第三段风起，旗动。")
    frozen = freeze(w, kind="manuscript", start=utf16, end=end_utf16)
    assert frozen["text"] == "第三段风起，旗动。" and frozen["label"] == "已保存正文(选定范围)"
    assert frozen["context"]["before"] == saved[:start]
    assert frozen["pieces"][0]["source_offset"] == start
    calls = provider(
        w,
        facts=[{"title": "旗", "text": "旗动", "quote": "旗动"}],
        findings=[
            {"quote": "旗动", "explanation": "风与旗", "instruction": "核对", "fact_ids": []}
        ],
    )
    review = prepare_review(w, frozen["id"])
    sent = send_review(w, review)
    assert "已保存正文" in json.loads(calls[0][1][1].content)["review_target"]["kind"]
    location = sent["locations"][0][0]
    assert location["paragraph"] == 3
    assert saved[location["chapter_start"] : location["chapter_end"]] == "旗动"
    # Requests that cannot describe a reviewable range are refused before anything is stored.
    split = len("第一段".encode("utf-16-le")) // 2 + 1
    assert freeze(w, 422, kind="manuscript", start=split, end=split + 2)
    assert freeze(w, 422, kind="manuscript", start=3, end=3)
    assert freeze(w, 422, kind="manuscript", item_ids=["x"])
    changed = freeze(w, 409, kind="manuscript", expected_fingerprint="0" * 64)
    assert changed["error"]["code"] == "REVIEW_TARGET_CHANGED"
    wrong = w.client.post(
        w.base + "/review-targets",
        headers=w.headers,
        json={"kind": "manuscript", "expected_revision_id": str(uuid4()).replace("-", "")},
    )
    assert wrong.status_code == 409 and wrong.json()["error"]["details"]["reasons"]
    # External candidate imported through a handoff is reviewable before adoption.
    root = w.base + "/handoffs"
    request = {"instruction": "续写", "include_manuscript": True}
    preview = w.client.post(root + "/preview", headers=w.headers, json=request).json()
    task = w.client.post(
        root, headers=w.headers, json={**request, "context_sha256": preview["context_sha256"]}
    ).json()
    text = "旅人走过古桥。" * 30
    imported = w.client.post(
        root + "/" + task["handoff_id"] + "/candidates",
        headers=w.headers,
        json={
            "format_version": 1,
            "handoff_id": task["handoff_id"],
            "context_sha256": task["context_sha256"],
            "text": text,
        },
    ).json()
    seen = option(options(w), "external_candidate")
    assert seen["item_ids"] == [imported["candidate_id"]] and seen["dependency_note"] is None
    external = freeze(
        w,
        kind="external_candidate",
        source_id=task["handoff_id"],
        item_ids=[imported["candidate_id"]],
    )
    assert external["text"] == text and external["sources"][0]["name"] == "manuscript"
    assert content(w) == saved
    # Editing the saved text: the range review and the external candidate stop counting.
    set_content(w, w.chapter, saved + "补一句。")
    assert target(w, frozen["id"])["status"] == "changed"
    assert next(r for r in workspace(w)["reviews"] if r["id"] == review["id"])["stale"]
    later = target(w, external["id"])
    assert later["status"] == "changed" and later["dependency_note"]
    # Another chapter cannot read this chapter's target.
    content_info = w.client.get(w.base + "/content").json()
    other = w.client.post(
        f"/api/v1/projects/{w.project}/volumes/{content_info['volume_id']}/chapters",
        headers=w.headers,
        json={"title": "别章", "summary": "", "position": 2},
    ).json()["chapter_id"]
    missing = w.client.get(f"/api/v1/chapters/{other}/review-targets/{external['id']}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "REVIEW_TARGET_NOT_FOUND"
    assert options(w, other)["items"] == []
    assert w.calls == [] and len(calls) == 1


def test_targets_are_append_only(workflow):
    w = workflow
    frozen = freeze(w, kind="manuscript")
    assert frozen["truncated"] is False and frozen["label"] == "已保存正文(全文)"
    with closing(sqlite3.connect(w.db)) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE review_targets SET kind='x'")
    with closing(sqlite3.connect(w.db)) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM review_targets")
    assert rows(w, "SELECT COUNT(*) FROM review_targets") == [(1,)]


def test_migration_adds_review_targets_and_refuses_downgrade_with_rows(tmp_path):
    path = tmp_path / "targets.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0036_add_story_record_index").returncode == 0
    upgraded = _run_alembic(path, "upgrade", "0037_add_review_targets")
    assert upgraded.returncode == 0, upgraded.stderr
    triggers = objects(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='review_targets'"
    )
    assert len(triggers) == 2
    down = _run_alembic(path, "downgrade", "0036_add_story_record_index")
    assert down.returncode == 0, down.stderr
    assert objects("SELECT name FROM sqlite_master WHERE name='review_targets'") == []
