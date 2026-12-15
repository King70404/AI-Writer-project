"""P1-03 "把本步目标交给主笔": scene goals reach preview, generation, review and progress.

Case I (LONGFORM_CREATION_ACCEPTANCE): switching the step goal between "码头告别" and
"甲板夜谈" in one plan changes the goal fields, the prompt, the evidence a "done" mark needs,
the review basis and the adoption link. Only the fake transport is used.
"""

import sqlite3
from contextlib import closing

import pytest
from tests.backend.test_ai_workflow import TEXT, create_run, generate, workflow
from tests.backend.test_chapter_planning import document

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.ai_writing.application.services import SCENE_GOAL_PROMPT

__all__ = ["workflow"]


def _character(w, name):
    response = w.client.post(
        f"/api/v1/projects/{w.project}/characters",
        headers=w.headers,
        json={"name": name, "role": "主角", "profile": "档案正文不进入目标"},
    )
    assert response.status_code == 201, response.text
    return response.json()["character_id"]


def _scenes(pov, deck_reveal="船票背面的暗号"):
    return [
        {
            "id": "dock",
            "title": "码头告别",
            "setting": "清晨码头",
            "character_ids": [],
            "beats": [{"id": "wave", "action": "挥手告别", "change": "决定登船"}],
            "goal": {
                "pov_character_id": pov,
                "opening_situation": "妹妹拦在跳板前",
                "action_purpose": "让妹妹放手",
                "open_questions": "妹妹是否知道父亲下落",
                "end_condition": "船离岸",
                "forbidden_reveals": ["父亲仍在世"],
            },
        },
        {
            "id": "deck",
            "title": "甲板夜谈",
            "setting": "夜里甲板",
            "character_ids": [],
            "beats": [{"id": "talk", "action": "与船医交谈", "change": "得知航线"}],
            "goal": {
                "pov_character_id": None,
                "opening_situation": "船医独自抽烟",
                "action_purpose": "套出航线",
                "open_questions": "船医为何上船",
                "end_condition": "船医离开甲板",
                "forbidden_reveals": [deck_reveal],
            },
        },
    ]


def _plan(w, version, scenes, expect=200):
    response = w.client.put(
        w.base + "/planning",
        headers=w.headers,
        json=document(expected_version=version, scenes=scenes),
    )
    assert response.status_code == expect, response.text
    return response.json()


def _goal(plan, scene):
    return {"scene_id": scene, "scene_version": plan["scene_versions"][scene]}


def _job(w):
    response = w.client.post(
        f"/api/v1/projects/{w.project}/writing-jobs",
        headers=w.headers,
        json={"title": "场景目标", "chapter_ids": [w.chapter]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _mark(w, job, version, revision, action, scene=None, **extra):
    body = {
        "expected_version": version,
        "step_index": 0,
        "plan_revision_id": revision,
        "action": action,
        **({} if scene is None else {"scene_id": scene}),
        **extra,
    }
    return w.client.post(
        f"/api/v1/writing-jobs/{job['job_id']}/scene-progress", headers=w.headers, json=body
    )


def _messages(call):
    return "\n".join(message.content for message in call[1])


def test_switching_scene_goal_changes_frozen_request_preview_and_send(workflow):
    w = workflow
    pov = _character(w, "林舟")
    plan = _plan(w, 0, _scenes(pov))
    assert set(plan["scene_versions"]) == {"dock", "deck"}
    assert plan["scenes"][0]["goal"]["forbidden_reveals"] == ["父亲仍在世"]

    dock = create_run(w, **_goal(plan, "dock"))
    deck = create_run(w, **_goal(plan, "deck"))
    assert w.calls == []
    assert dock["scene_target"]["title"] == "码头告别"
    assert dock["scene_target"]["pov_character_name"] == "林舟"
    assert dock["scene_target"]["plan_version"] == 1
    assert dock["scene_target"]["scene_version"] == plan["scene_versions"]["dock"]
    assert deck["scene_target"]["action_purpose"] == "套出航线"
    assert deck["scene_target"]["pov_character_id"] is None
    # The frozen context names only the selected scene's goal and forbidden reveals.
    assert "[scene_goal]" in dock["context"]["text"]
    assert (
        "父亲仍在世" in dock["context"]["text"] and "船票背面的暗号" not in dock["context"]["text"]
    )
    assert (
        "船票背面的暗号" in deck["context"]["text"] and "父亲仍在世" not in deck["context"]["text"]
    )
    sources = [item["source"] for item in deck["context"]["manifest"]["sources"]]
    assert "scene_goal" in sources and "chapter_plan" in sources
    # The whole-chapter plan document never carries any scene's goal.
    plan_text = next(
        item["text"]
        for item in deck["context"]["manifest"]["sources"]
        if item["source"] == "chapter_plan"
    )
    assert "父亲仍在世" not in plan_text and "船票背面的暗号" not in plan_text
    # A run without a scene goal keeps the original request shape.
    plain = create_run(w)
    assert plain["scene_target"] is None and "[scene_goal]" not in plain["context"]["text"]

    generate(w, deck)
    assert len(w.calls) == 1
    sent = _messages(w.calls[0])
    assert SCENE_GOAL_PROMPT in sent and "甲板夜谈" in sent and "父亲仍在世" not in sent
    generate(w, plain)
    assert SCENE_GOAL_PROMPT not in _messages(w.calls[1])


def test_scene_goal_version_conflicts_and_targeted_staleness(workflow):
    w = workflow
    plan = _plan(w, 0, _scenes(None))
    stale = w.client.post(
        w.base + "/ai/runs",
        headers=w.headers,
        json={"scene_id": "deck", "scene_version": "0" * 64},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "AI_SCENE_GOAL_CHANGED"
    missing = w.client.post(
        w.base + "/ai/runs",
        headers=w.headers,
        json={"scene_id": "hold", "scene_version": plan["scene_versions"]["deck"]},
    )
    assert missing.status_code == 409
    half = w.client.post(w.base + "/ai/runs", headers=w.headers, json={"scene_id": "deck"})
    assert half.status_code == 422

    deck = create_run(w, **_goal(plan, "deck"))
    dock = create_run(w, **_goal(plan, "dock"))
    # Editing only the deck goal invalidates the deck request, not the dock one.
    changed = _plan(w, 1, _scenes(None, deck_reveal="船医是通缉犯"))
    assert changed["scene_versions"]["dock"] == plan["scene_versions"]["dock"]
    assert changed["scene_versions"]["deck"] != plan["scene_versions"]["deck"]
    refused = w.client.post(
        w.base + f"/ai/runs/{deck['run_id']}/generate", headers=w.headers, json={}
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "AI_CONTEXT_CHANGED"
    assert w.calls == []
    generate(w, dock)
    assert len(w.calls) == 1
    renewed = create_run(w, **_goal(changed, "deck"))
    assert "船医是通缉犯" in renewed["context"]["text"]


def test_chapter_draft_and_review_carry_scene_goal_and_go_stale(workflow):
    w = workflow
    plan = _plan(w, 0, _scenes(None))
    drafts = w.service.chapter_drafts
    drafts._provider = lambda *args: GeneratedText(TEXT, "fake-model")
    response = w.client.post(
        w.base + "/ai/drafts",
        headers=w.headers,
        json={"profile_id": "default-local", **_goal(plan, "dock")},
    )
    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["scene_target"]["title"] == "码头告别"
    assert "父亲仍在世" in draft["request_context"]
    assert SCENE_GOAL_PROMPT in draft["next_request_preview"]
    listed = w.client.get(w.base + "/ai/drafts").json()["items"][0]
    assert listed["scene_target"]["scene_id"] == "dock"

    memory = w.app.state.story_memory_service
    calls = []

    def review_provider(*args):
        calls.append(args)
        return GeneratedText('{"summary":"无","facts":[],"findings":[]}', "memory-test")

    memory._provider = review_provider
    revision = w.client.get(w.base + "/memory").json()["source_revision"]
    prepared = w.client.post(
        w.base + "/memory/reviews",
        headers=w.headers,
        json={"source_revision": revision, "profile_id": "default-local", **_goal(plan, "deck")},
    )
    assert prepared.status_code == 201, prepared.text
    review = prepared.json()
    assert review["scene_target"]["title"] == "甲板夜谈"
    assert (
        "船票背面的暗号"
        in memory.messages(memory.review_for_estimate(w.chapter, review["id"]))[1].content
    )
    plain = w.client.post(
        w.base + "/memory/reviews",
        headers=w.headers,
        json={"source_revision": revision, "profile_id": "default-local"},
    ).json()
    assert plain["scene_target"] is None

    # Change both goals: the draft and the scene review need re-checking, the plain one not.
    scenes = _scenes(None, deck_reveal="船医是通缉犯")
    scenes[0]["goal"]["end_condition"] = "妹妹转身离开"
    _plan(w, 1, scenes)
    draft = w.client.get(w.base + f"/ai/drafts/{draft['id']}").json()
    assert "本步目标场景已修改" in draft["source_warning"] and draft["can_send"] is False
    blocked = w.client.post(
        w.base + f"/ai/drafts/{draft['id']}/send",
        headers=w.headers,
        json={"expected_version": draft["version"], "cloud_consent": False},
    )
    assert blocked.status_code == 409
    reviews = {item["id"]: item for item in w.client.get(w.base + "/memory").json()["reviews"]}
    assert reviews[review["id"]]["stale"] is True
    assert reviews[plain["id"]]["stale"] is False
    sent = w.client.post(
        w.base + f"/memory/reviews/{review['id']}/send",
        headers=w.headers,
        json={"expected_version": review["version"]},
    )
    assert sent.status_code == 409
    assert calls == []


def test_progress_needs_scene_linked_adoption_or_explicit_manual_mark(workflow):
    w = workflow
    plan = _plan(w, 0, _scenes(None))
    revision = plan["revision_id"]
    job = _job(w)
    rows = {row["scene_id"]: row for row in job["scene_progress"][0]["scenes"]}
    assert rows["dock"]["has_goal"] is True and rows["dock"]["evidence"] == []
    assert rows["dock"]["scene_version"] == plan["scene_versions"]["dock"]

    dock = create_run(w, **_goal(plan, "dock"))
    candidate = generate(w, dock)["candidates"][0]
    w.service.adopt(w.chapter, candidate["candidate_id"], 2, "scene-goal-adopt")
    progress = w.client.get(f"/api/v1/writing-jobs/{job['job_id']}").json()["scene_progress"][0]
    rows = {row["scene_id"]: row for row in progress["scenes"]}
    # Adopting a dock passage is evidence for dock only; nothing is marked automatically.
    assert rows["dock"]["evidence"] == [{"kind": "run", "id": dock["run_id"]}]
    assert rows["deck"]["evidence"] == []
    assert progress["done_count"] == 0

    no_evidence = _mark(w, job, 1, revision, "done", "deck")
    assert no_evidence.status_code == 409
    assert no_evidence.json()["error"]["code"] == "WRITING_JOB_SCENE_EVIDENCE_REQUIRED"
    wrong_version = _mark(
        w, job, 1, revision, "done", "dock", basis="adoption", scene_version="1" * 64
    )
    assert wrong_version.status_code == 409
    assert wrong_version.json()["error"]["code"] == "WRITING_JOB_SCENE_VERSION_CHANGED"
    assert _mark(w, job, 1, revision, "skipped", "deck", basis="manual").status_code == 422
    done = _mark(
        w,
        job,
        1,
        revision,
        "done",
        "dock",
        basis="adoption",
        scene_version=plan["scene_versions"]["dock"],
    )
    assert done.status_code == 200, done.text
    manual = _mark(w, job, 2, revision, "done", "deck", basis="manual")
    assert manual.status_code == 200, manual.text
    rows = {row["scene_id"]: row for row in manual.json()["scene_progress"][0]["scenes"]}
    assert rows["dock"]["done_basis"] == "adoption"
    assert rows["dock"]["done_evidence"] == {"kind": "run", "id": dock["run_id"]}
    assert rows["dock"]["done_scene_version"] == plan["scene_versions"]["dock"]
    assert rows["deck"]["done_basis"] == "manual" and rows["deck"]["done_evidence"] is None
    # Reopening clears the basis; a later done needs evidence again.
    reopened = _mark(w, job, 3, revision, "pending", "deck")
    assert reopened.status_code == 200
    rows = {row["scene_id"]: row for row in reopened.json()["scene_progress"][0]["scenes"]}
    assert rows["deck"]["done_basis"] is None and rows["deck"]["status"] == "pending"
    with closing(sqlite3.connect(w.db)) as connection:
        stored = connection.execute(
            "SELECT scene_id, action, basis, evidence_kind FROM writing_job_scene_marks "
            "ORDER BY sequence"
        ).fetchall()
    assert stored == [
        ("dock", "done", "adoption", "run"),
        ("deck", "done", "manual", None),
        ("deck", "pending", None, None),
    ]
    assert len(w.calls) == 1


def test_draft_receipt_is_scene_evidence_and_legacy_marks_show_unknown(workflow):
    w = workflow
    plan = _plan(w, 0, _scenes(None))
    job = _job(w)
    drafts = w.service.chapter_drafts
    drafts._provider = lambda *args: GeneratedText(TEXT, "fake-model")
    draft = w.client.post(
        w.base + "/ai/drafts",
        headers=w.headers,
        json={"profile_id": "default-local", **_goal(plan, "deck")},
    ).json()
    draft = w.client.post(
        w.base + f"/ai/drafts/{draft['id']}/send",
        headers=w.headers,
        json={"expected_version": draft["version"], "cloud_consent": False},
    ).json()
    import hashlib

    adopted = w.client.post(
        w.base + f"/ai/drafts/{draft['id']}/adopt",
        headers=w.headers,
        json={
            "idempotency_key": "scene-draft-adopt",
            "project_id": draft["project_id"],
            "chapter_id": draft["chapter_id"],
            "draft_id": draft["id"],
            "expected_revision_id": draft["current_revision_id"],
            "expected_version": draft["version"],
            "segment_indexes": [0],
            "segment_hashes": [hashlib.sha256(draft["segments"][0]["text"].encode()).hexdigest()],
        },
    )
    assert adopted.status_code == 200, adopted.text
    progress = w.client.get(f"/api/v1/writing-jobs/{job['job_id']}").json()["scene_progress"][0]
    rows = {row["scene_id"]: row for row in progress["scenes"]}
    assert rows["deck"]["evidence"] == [{"kind": "draft", "id": draft["id"]}]
    assert rows["dock"]["evidence"] == []
    done = _mark(w, job, 1, plan["revision_id"], "done", "deck")
    assert done.status_code == 200, done.text

    # A mark written before 0029 has no basis: it is shown as unknown, never guessed.
    with closing(sqlite3.connect(w.db)) as connection:
        connection.execute(
            "INSERT INTO writing_job_scene_marks "
            "(id, job_id, step_index, sequence, plan_revision_id, scene_id, action, created_at) "
            "VALUES ('legacy-mark', ?, 0, 99, ?, 'dock', 'done', '2026-01-01T00:00:00+00:00')",
            (job["job_id"], plan["revision_id"]),
        )
        connection.commit()
    progress = w.client.get(f"/api/v1/writing-jobs/{job['job_id']}").json()["scene_progress"][0]
    rows = {row["scene_id"]: row for row in progress["scenes"]}
    assert rows["dock"]["done_basis"] == "unknown"
    assert rows["deck"]["done_basis"] == "adoption"


def test_old_scene_without_goal_is_unknown_and_pov_must_belong_to_project(workflow):
    w = workflow
    other = w.client.post("/api/v1/projects", headers=w.headers, json={"title": "别的小说"})
    foreign = w.client.post(
        f"/api/v1/projects/{other.json()['project_id']}/characters",
        headers=w.headers,
        json={"name": "别书人物", "role": "", "profile": ""},
    ).json()["character_id"]
    rejected = _plan(w, 0, _scenes(foreign), expect=422)
    assert rejected["error"]["code"] == "PLANNING_REFERENCE_INVALID"
    duplicate = _scenes(None)
    duplicate[0]["goal"]["forbidden_reveals"] = ["同一件事", "同一件事"]
    _plan(w, 0, duplicate, expect=422)

    legacy = document()["scenes"]
    plan = _plan(w, 0, legacy)
    run = create_run(w, **_goal(plan, "quay"))
    target = run["scene_target"]
    assert target["goal_recorded"] is False and target["pov_character_id"] is None
    assert "未记录" in run["context"]["text"]


@pytest.mark.parametrize("field", ["opening_situation", "end_condition"])
def test_scene_goal_field_limits(workflow, field):
    w = workflow
    scenes = _scenes(None)
    scenes[0]["goal"][field] = "长" * 1001
    _plan(w, 0, scenes, expect=422)
