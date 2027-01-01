"""P3-04: validate a confirmed transferable method on scenes that did not produce it.

Extends the existing F08 method trials. Covers the one-variable rule, refusal of scenes
that overlap the method's sources, blind order and reveal, the five verdicts with quotes
from the candidates, retained failed / abstained / revealed trials (never deleted), the
same injection as formal drafting, the four evidence levels, a single win not upgrading
anything, and migration up/down. Model calls use the fake transport only."""

import sqlite3
from contextlib import closing

import pytest
from tests.backend.test_ai_workflow import create_run, generate, workflow
from tests.backend.test_candidate_edits_budget import put_budget
from tests.backend.test_chapter_planning import document, save
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_transferable_methods import OPERATION, PROMISE
from tests.backend.test_usage_ledger import transport, usage

from aiwebnovel.ai_writing.application.models import GeneratedText, GenerationMessage
from aiwebnovel.ai_writing.application.workflow_models import WRITING_RULES_PROMPT
from aiwebnovel.ai_writing.errors import AIProviderUnavailable
from aiwebnovel.novel_structure.application.queries import GetChapterContentQuery
from aiwebnovel.writing_studio.application.validation import (
    MIN_SCENES,
    RULES_HEADER,
    TransferVariant,
    TrialFact,
    TrialVariableInvalid,
    check_single_variable,
    level,
    only_method_differs,
    outcome,
    record_verdict,
    source_overlaps,
    trial_messages,
)

__all__ = ["workflow"]

EXAMPLE = "她说明天一定回来，读者却知道桥已经断了。"
FITS = ["读者知情", "角色误信"]
SYMMETRIC = ["读者知情", "角色误信", "信息对称"]


def _fields(**changes):
    return {**PROMISE, "positive_example": EXAMPLE, **changes}


def api(w, method, path, expected=200, **body):
    kwargs = {"headers": w.headers} if method != "get" else {}
    if method != "get":
        kwargs["json"] = body
    response = getattr(w.client, method)(f"/api/v1/projects/{w.project}/writing" + path, **kwargs)
    assert response.status_code == expected, response.text
    return response.json()


def confirmed(w, **changes):
    method = api(w, "post", "/transferable-methods", 201, **_fields(**changes))
    return api(
        w,
        "post",
        f"/transferable-methods/{method['id']}/confirm",
        expected_version=method["version"],
        confirmed=True,
    )


def second_version(w, method, **changes):
    edited = api(
        w,
        "put",
        f"/transferable-methods/{method['id']}/draft",
        expected_version=method["version"],
        fields=_fields(**changes),
    )
    return api(
        w,
        "post",
        f"/transferable-methods/{method['id']}/confirm",
        expected_version=edited["version"],
        confirmed=True,
    )


def baseline(w, **plan):
    saved = save(w, **plan)
    content = w.app.state.novel_structure_query_service.get_chapter_content(
        GetChapterContentQuery(w.chapter)
    )
    return {
        "chapter_id": w.chapter,
        "manuscript_revision_id": content.current_revision_id,
        "plan_revision_id": saved["revision_id"],
        "scene_id": "quay",
        "profile_id": "default-local",
    }


def prepare(w, method, base, expected=201, **changes):
    body = {
        **base,
        "mode": "presence",
        "with_version_id": method["current"]["id"],
        "without_version_id": None,
        "purpose": "transfer",
        "goal": "让承诺同时传达善意与危险",
        "genre": "悬疑",
        "source_genre": "武侠",
        "features": FITS,
        **changes,
    }
    return api(w, "post", f"/transferable-methods/{method['id']}/trials", expected, **body)


def send(w, trial, slot):
    return api(
        w,
        "post",
        f"/method-trials/{trial['id']}/send",
        slot=slot,
        expected_version=trial["version"],
        cloud_consent=False,
    )


def both(w, trial):
    return send(w, send(w, trial, "A"), "B")


def rows(w, sql):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql).fetchall()


# ------------------------------------------------------------------ pure contracts


def test_only_one_variable_and_same_injection_as_formal_requests():
    version = {"id": "v1", "method_id": "m"}
    check_single_variable("m", version, None, "presence")
    check_single_variable("m", version, {"id": "v2", "method_id": "m"}, "versions")
    for other, mode in (
        ({"id": "v2", "method_id": "m"}, "presence"),  # presence takes no second version
        (None, "versions"),
        ({"id": "v1", "method_id": "m"}, "versions"),  # the same version twice
        ({"id": "x", "method_id": "other"}, "versions"),  # a second method
        (None, "both"),
    ):
        with pytest.raises(TrialVariableInvalid):
            check_single_variable("m", version, other, mode)
    with pytest.raises(TrialVariableInvalid):
        check_single_variable("m", {"id": "v1", "method_id": "other"}, None, "presence")

    with_method = trial_messages("场景", "规划", "正文", '{"methods":[]}')
    without = trial_messages("场景", "规划", "正文", "")
    assert with_method[0].content.endswith(WRITING_RULES_PROMPT)
    assert with_method[-1].content.startswith(RULES_HEADER)
    assert with_method[1] == without[1] and len(without) == 2
    assert only_method_differs(with_method, without)
    changed_plan = trial_messages("场景", "另一个规划", "正文", "")
    assert not only_method_differs(with_method, changed_plan)
    assert not only_method_differs(without, without)


def test_source_overlap_covers_evidence_and_examples():
    fields = {
        "sources": [
            {
                "kind": "mechanism",
                "conclusion_id": "c1",
                "evidence": [
                    {"text": "他把刀放在桌上，说今晚谁也别走。", "work_id": "w", "ref": "w:3:2:1"}
                ],
                "counter_evidence": [],
            },
            {"kind": "author", "note": "作者经验"},
        ],
        "positive_example": EXAMPLE,
        "negative_example": "短。",
    }
    assert source_overlaps(fields, ("完全不同的场景，雨夜的渡口。",)) == []
    found = source_overlaps(fields, ("开头。他把刀放在桌上，说今晚谁也别走。结尾",))
    assert found == [
        {
            "kind": "source_evidence",
            "conclusion_id": "c1",
            "work_id": "w",
            "chapter_index": None,
            "ref": "w:3:2:1",
        }
    ]
    assert source_overlaps(fields, ("规划里写着，她说明天一定回来，读者却知道桥已经断了",)) == [
        {"kind": "positive_example"}
    ]


def _variant(**changes):
    values = dict(
        method_id="m",
        mode="presence",
        with_version_id="v1",
        with_number=1,
        without_version_id=None,
        without_number=None,
        purpose="transfer",
        goal="目标",
        genre="悬疑",
        source_genre="武侠",
        features=("读者知情",),
        match_reason="满足前提",
        without_match_reason="",
        block_with="{}",
        block_without="",
        created_at="t",
    )
    return TransferVariant(**{**values, **changes})


def test_five_verdicts_map_to_the_method_only_by_hidden_assignment():
    assert outcome("A", True) == "win" and outcome("A", False) == "loss"
    assert outcome("B", True) == "loss" and outcome("B", False) == "win"
    for choice in ("tie", "both_bad", "cannot_judge"):
        assert outcome(choice, True) == outcome(choice, False) == choice
    quote = [{"slot": "A", "quote": "测试", "start": 0, "end": 2}]
    judged = record_verdict(
        _variant(), a_is_with=False, choice="A", reason="更紧", evidence=quote, at="t"
    )
    assert judged.verdict["outcome"] == "loss" and judged.verdict["evidence"][0]["arm"] == "without"
    from aiwebnovel.writing_studio.application.models import (
        WritingConflict,
        WritingInputInvalid,
    )

    with pytest.raises(WritingConflict):  # a verdict is never rewritten
        record_verdict(judged, a_is_with=False, choice="B", reason="改", evidence=quote, at="t")
    with pytest.raises(WritingInputInvalid):  # a judgment points at the text it rests on
        record_verdict(_variant(), a_is_with=True, choice="tie", reason="x", evidence=[], at="t")
    unsure = record_verdict(
        _variant(), a_is_with=True, choice="cannot_judge", reason="看不出", evidence=[], at="t"
    )
    assert unsure.verdict["outcome"] == "cannot_judge"


def _fact(index, outcome_value, *, purpose="transfer", genre_changed=False, status="judged"):
    return TrialFact(
        id=str(index),
        chapter_id="c",
        scene_key=f"c:s{index}",
        purpose=purpose,
        mode="presence",
        genre="g",
        genre_changed=genre_changed,
        status=status,
        outcome=outcome_value,
        created_at="t",
        with_number=1,
        without_number=None,
    )


def test_report_levels_follow_explicit_rules():
    assert level([])["level"] == "untested"
    tried = level([_fact(1, None, status="failed"), _fact(2, None, status="abstained")])
    assert tried["level"] == "tried" and tried["label"] == "试过"
    assert tried["statuses"]["failed"] == 1 and tried["statuses"]["abstained"] == 1
    # One win is an author preference, never multi-scene support.
    one = level([_fact(1, "win", genre_changed=True)])
    assert one["level"] == "author_preference" and one["label"] == "作者偏好"
    assert any("独立场景 1/3" in gap for gap in one["gaps"])
    assert level([_fact(1, "tie"), _fact(2, "both_bad")])["level"] == "insufficient"
    assert level([_fact(1, "win"), _fact(2, "loss")])["label"] == "证据不足"
    wins = [_fact(i, "win", genre_changed=i == 0) for i in range(MIN_SCENES)]
    held = _fact(9, "tie", purpose="counterexample")
    supported = level([*wins, held])
    assert supported["level"] == "multi_scene_support" and supported["label"] == "多场景支持"
    assert supported["gaps"] == []
    # Each threshold is required: genre change, a counterexample, no counterexample win.
    no_genre = [_fact(i, "win") for i in range(MIN_SCENES)]
    assert level([*no_genre, held])["level"] == "author_preference"
    assert level(wins)["level"] == "author_preference"
    breached = _fact(8, "win", purpose="counterexample")
    result = level([*wins, held, breached])
    assert result["level"] == "author_preference"
    assert any("禁用条件可能需要重新判断" in gap for gap in result["gaps"])
    # The same scene twice counts once.
    repeated = [_fact(0, "win", genre_changed=True)] * MIN_SCENES
    assert level([*repeated, held])["level"] == "author_preference"


# ------------------------------------------------------------------ HTTP flows


def test_trial_freezes_one_variable_refuses_overlap_and_reveals_after_verdict(
    workflow, monkeypatch
):
    w = workflow
    method = confirmed(w)
    base = baseline(w)
    calls = transport(
        monkeypatch, GeneratedText("候选甲，承诺之下暗流", "fake"), GeneratedText("候选乙", "fake")
    )

    # Scenes that overlap the method's own material are refused by the server.
    overlap = baseline(w, expected_version=1, continuity_notes=f"承接上一章。{EXAMPLE}")
    refused = prepare(w, method, overlap, 422)
    assert refused["error"]["code"] == "METHOD_TRIAL_SOURCE_OVERLAP"
    assert refused["error"]["details"]["overlaps"] == [{"kind": "positive_example"}]
    base = baseline(w, expected_version=2)

    # Exactly one variable; a scene that does not fit is not a transfer trial.
    assert (
        prepare(w, method, base, 422, mode="versions")["error"]["code"]
        == "METHOD_TRIAL_MULTIPLE_VARIABLES"
    )
    misfit = prepare(w, method, base, 422, features=["读者知情"])
    assert misfit["error"]["code"] == "METHOD_TRIAL_NOT_APPLICABLE"
    assert "角色误信" in misfit["error"]["details"]["reason"]
    stale = prepare(w, method, {**base, "plan_revision_id": "old"}, 409)
    assert stale["error"]["code"] == "WRITING_CONFLICT"

    trial = prepare(w, method, base)
    assert calls == [] and "a_uses_rule" not in trial
    assert trial["transfer"]["status"] == "pending" and trial["transfer"]["genre_changed"]
    assert trial["rule_version_id"] == method["current"]["id"]
    # Source genre stays one value per method.
    mismatch = prepare(w, method, base, 422, source_genre="言情")
    assert mismatch["error"]["details"]["expected"] == "武侠"

    estimate_a = api(w, "get", f"/method-trials/{trial['id']}/estimate/A")
    assert estimate_a == api(w, "get", f"/method-trials/{trial['id']}/estimate/B")
    trial = both(w, trial)
    assert len(calls) == 2 and "a_uses_rule" not in trial
    assert trial["transfer"]["status"] == "awaiting_verdict"
    assert {row["operation"] for row in usage(w)["items"]} == {"method_trial"}
    left, right = calls[0][1], calls[1][1]
    assert only_method_differs(left, right)
    with_arm = left if len(left) == 3 else right
    assert with_arm[0].content.endswith(WRITING_RULES_PROMPT)
    assert OPERATION in with_arm[-1].content and EXAMPLE not in with_arm[-1].content
    assert calls[0][0] == calls[1][0]  # same model snapshot

    # The old score endpoint does not apply to a method validation trial.
    ratings = dict(focus=3, continuity=3, subtext=3, persistence=3, originality=3, reason="")
    api(
        w,
        "post",
        f"/method-trials/{trial['id']}/rate",
        409,
        expected_version=trial["version"],
        a=ratings,
        b=ratings,
    )
    # Quotes must be the candidates' own words.
    api(
        w,
        "post",
        f"/method-trials/{trial['id']}/verdict",
        422,
        expected_version=trial["version"],
        choice="A",
        reason="更有张力",
        evidence=[{"slot": "A", "quote": "不存在的句子"}],
    )
    quote_slot = "A" if "候选甲" in (trial["a"]["text"] or "") else "B"
    judged = api(
        w,
        "post",
        f"/method-trials/{trial['id']}/verdict",
        expected_version=trial["version"],
        choice=quote_slot,
        reason="承诺之下暗流更贴合目标",
        evidence=[{"slot": quote_slot, "quote": "承诺之下暗流"}],
    )
    verdict = judged["transfer"]["verdict"]
    assert isinstance(judged["a_uses_rule"], bool)
    assert verdict["outcome"] in ("win", "loss") and verdict["goal"] == "让承诺同时传达善意与危险"
    assert verdict["at"] and judged["transfer"]["timing"]["a"]["finished_at"]
    assert judged["cost"]["attempts"] == 2
    # A verdict is final; reveal and abstain are refused afterwards.
    api(
        w,
        "post",
        f"/method-trials/{trial['id']}/verdict",
        409,
        expected_version=judged["version"],
        choice="tie",
        reason="改主意",
        evidence=[{"slot": "A", "quote": judged["a"]["text"][:2]}],
    )
    api(
        w,
        "post",
        f"/method-trials/{trial['id']}/unblind",
        409,
        expected_version=judged["version"],
        confirmed=True,
    )

    # One win never upgrades: method status and version are untouched.
    after = api(w, "get", f"/transferable-methods/{method['id']}")
    assert (after["status"], after["version"], after["current_number"]) == (
        method["status"],
        method["version"],
        method["current_number"],
    )
    report = api(w, "get", f"/transferable-methods/{method['id']}/validation-report")
    assert report["auto_upgrade"] is False
    expected = "author_preference" if verdict["outcome"] == "win" else "insufficient"
    assert report["versions"][0]["level"] == expected
    assert report["trials"][0]["counted"] is True and report["total_cost"]["attempts"] == 2
    # The F08 chapter list keeps showing only rule trials.
    assert api(w, "get", f"/method-trials?chapter_id={w.chapter}") == []
    assert w.client.get(w.base + "/content").json()["content"] == "雨😀雨。"


def test_failed_abstained_and_revealed_trials_are_kept_and_reported(workflow, monkeypatch):
    w = workflow
    method = confirmed(w)
    base = baseline(w)
    transport(
        monkeypatch,
        AIProviderUnavailable(),
        GeneratedText("乙", "fake"),
        GeneratedText("丙", "fake"),
        GeneratedText("丁", "fake"),
    )
    failed = prepare(w, method, base)
    response = w.client.post(
        f"/api/v1/projects/{w.project}/writing/method-trials/{failed['id']}/send",
        headers=w.headers,
        json={"slot": "A", "expected_version": failed["version"], "cloud_consent": False},
    )
    assert response.status_code >= 500 or response.status_code == 503
    failed = api(w, "get", f"/method-trials/{failed['id']}")
    assert failed["transfer"]["status"] == "failed"

    abstained = prepare(w, method, base)
    abstained = api(
        w,
        "post",
        f"/method-trials/{abstained['id']}/abstain",
        expected_version=abstained["version"],
        reason="两版都没写到目标场景",
    )
    assert abstained["transfer"]["status"] == "abstained"
    api(
        w,
        "post",
        f"/method-trials/{abstained['id']}/send",
        409,
        slot="A",
        expected_version=abstained["version"],
        cloud_consent=False,
    )

    revealed = both(w, prepare(w, method, base))
    revealed = api(
        w,
        "post",
        f"/method-trials/{revealed['id']}/unblind",
        expected_version=revealed["version"],
        confirmed=True,
    )
    assert revealed["transfer"]["status"] == "revealed" and revealed["transfer"]["revealed_at"]
    api(
        w,
        "post",
        f"/method-trials/{revealed['id']}/verdict",
        409,
        expected_version=revealed["version"],
        choice="cannot_judge",
        reason="已看过分组",
        evidence=[],
    )

    listed = api(w, "get", f"/transferable-methods/{method['id']}/trials")
    assert [item["transfer"]["status"] for item in listed] == ["failed", "abstained", "revealed"]
    report = api(w, "get", f"/transferable-methods/{method['id']}/validation-report")
    version = report["versions"][0]
    assert version["level"] == "tried" and version["label"] == "试过"
    assert version["statuses"]["failed"] == 1 and version["statuses"]["revealed"] == 1
    assert not any(row["counted"] for row in report["trials"])
    with closing(sqlite3.connect(w.db)) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM method_trials")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE method_trials SET method_id = NULL")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE method_trials SET payload = json_remove(payload, '$.variant.abstained')"
            )
    assert len(rows(w, "SELECT id FROM method_trials")) == 3


def test_counterexample_versions_and_same_injection_as_drafting(workflow, monkeypatch):
    w = workflow
    method = confirmed(w)
    base = baseline(w)
    # A counterexample must trigger a disable condition of the method.
    wrong = prepare(w, method, base, 422, purpose="counterexample")
    assert wrong["error"]["code"] == "METHOD_TRIAL_NOT_APPLICABLE"
    counter = prepare(w, method, base, purpose="counterexample", features=SYMMETRIC)
    assert counter["transfer"]["purpose"] == "counterexample"
    assert "触发禁用条件" in counter["transfer"]["match_reason"]

    # Two versions of the same method: only the method block differs.
    first_version = method["current"]["id"]
    method = second_version(w, method, operation=OPERATION + "只用一句话。")
    versus = prepare(
        w,
        method,
        base,
        mode="versions",
        with_version_id=method["current"]["id"],
        without_version_id=first_version,
    )
    assert (versus["transfer"]["with_number"], versus["transfer"]["without_number"]) == (2, 1)
    calls = transport(monkeypatch, GeneratedText("新版", "fake"), GeneratedText("旧版", "fake"))
    versus = both(w, versus)
    left, right = calls[0][1], calls[1][1]
    assert len(left) == len(right) == 3 and only_method_differs(left, right)
    assert {"只用一句话" in m[-1].content for m in (left, right)} == {True, False}
    # A version of another method cannot be the second arm.
    other = confirmed(w, name="另一条方法")
    refused = prepare(
        w,
        method,
        base,
        422,
        mode="versions",
        with_version_id=method["current"]["id"],
        without_version_id=other["current"]["id"],
    )
    assert refused["error"]["code"] == "METHOD_TRIAL_MULTIPLE_VARIABLES"

    # Same injection path as formal drafting: identical writing_rules text and prompt.
    api(
        w,
        "post",
        "/method-applications",
        201,
        layer="drafting",
        chapter_id=w.chapter,
        features=FITS,
        method_ids=[method["id"]],
    )
    trial = prepare(w, method, base)
    calls = transport(monkeypatch, GeneratedText("甲", "fake"), GeneratedText("乙", "fake"))
    both(w, trial)
    trial_with = next(item[1] for item in calls if len(item[1]) == 3)
    block = trial_with[-1].content.removeprefix(RULES_HEADER)
    run = create_run(w, max_steps=2, max_output_characters=600)
    generate(w, run)
    formal: tuple[GenerationMessage, ...] = w.calls[-1][1]
    formal_text = "".join(message.content for message in formal)
    assert block in formal_text and WRITING_RULES_PROMPT in formal_text
    assert trial_with[0].content.endswith(WRITING_RULES_PROMPT)

    # Disabled methods cannot be validated, exactly as they cannot be used.
    current = api(w, "get", f"/transferable-methods/{method['id']}")
    api(
        w,
        "post",
        f"/transferable-methods/{method['id']}/disable",
        expected_version=current["version"],
    )
    api(
        w,
        "post",
        f"/transferable-methods/{method['id']}/trials",
        409,
        **{
            **base,
            "mode": "presence",
            "with_version_id": method["current"]["id"],
            "without_version_id": None,
            "purpose": "transfer",
            "goal": "目标",
            "genre": "悬疑",
            "source_genre": "武侠",
            "features": FITS,
        },
    )


def test_strict_budget_refuses_send_without_transport(workflow, monkeypatch):
    w = workflow
    method = confirmed(w)
    base = baseline(w)
    put_budget(w, task_limit="1")
    calls = transport(monkeypatch)
    trial = prepare(w, method, base)
    estimate = api(w, "get", f"/method-trials/{trial['id']}/estimate/A")
    assert estimate["decision"] == "refused"
    blocked = api(
        w,
        "post",
        f"/method-trials/{trial['id']}/send",
        409,
        slot="A",
        expected_version=trial["version"],
        cloud_consent=False,
    )
    assert blocked["error"]["code"] == "AI_BUDGET_REFUSED"
    reloaded = api(w, "get", f"/method-trials/{trial['id']}")
    assert reloaded["a"]["status"] == "ready" and reloaded["transfer"]["status"] == "pending"
    assert calls == [] and usage(w)["items"] == []


def test_migration_extends_method_trials_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "validation.sqlite3"

    def objects(sql):
        with closing(sqlite3.connect(path)) as connection:
            return connection.execute(sql).fetchall()

    assert _run_alembic(path, "upgrade", "0046_add_transferable_methods").returncode == 0
    triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'"))
    tables = set(objects("SELECT name FROM sqlite_master WHERE type='table'"))
    upgraded = _run_alembic(path, "upgrade", "0047_add_method_validation_trials")
    assert upgraded.returncode == 0, upgraded.stderr
    assert set(objects("SELECT name FROM sqlite_master WHERE type='table'")) == tables
    new_triggers = set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) - triggers
    assert {name for (name,) in new_triggers} == {
        "trg_method_trials_no_delete",
        "trg_method_trials_fixed_identity",
        "trg_method_trials_verdict_kept",
    }
    columns = {row[1]: row for row in objects("PRAGMA table_info(method_trials)")}
    assert {"method_id", "method_version_id", "alt_method_version_id"} <= set(columns)
    assert columns["rule_version_id"][3] == 0  # nullable now
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        with pytest.raises(sqlite3.IntegrityError):  # exactly one kind of variable
            connection.execute(
                "INSERT INTO method_trials (id, project_id, chapter_id, rule_version_id, "
                "method_id, method_version_id, version, payload) "
                "VALUES ('both', 'p', 'c', 'r', 'm', 'v', 1, '{}')"
            )
        connection.execute(
            "INSERT INTO method_trials (id, project_id, chapter_id, method_id, "
            "method_version_id, version, payload) VALUES ('t', 'p', 'c', 'm', 'v', 1, "
            '\'{"variant": {"verdict": {"choice": "A"}}}\')'
        )
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM method_trials WHERE id = 't'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE method_trials SET method_version_id = 'w' WHERE id = 't'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                'UPDATE method_trials SET payload = \'{"variant": {"verdict": null}}\' '
                "WHERE id = 't'"
            )
        connection.execute("UPDATE method_trials SET version = 2 WHERE id = 't'")
        connection.commit()
    refused = _run_alembic(path, "downgrade", "0046_add_transferable_methods")
    assert refused.returncode != 0 and "must be retained" in refused.stderr

    path = tmp_path / "empty.sqlite3"
    assert _run_alembic(path, "upgrade", "0046_add_transferable_methods").returncode == 0
    before = objects("SELECT sql FROM sqlite_master WHERE name = 'method_trials'")
    assert _run_alembic(path, "upgrade", "0047_add_method_validation_trials").returncode == 0
    down = _run_alembic(path, "downgrade", "0046_add_transferable_methods")
    assert down.returncode == 0, down.stderr
    assert set(objects("SELECT name FROM sqlite_master WHERE type='trigger'")) == triggers
    columns = {row[1]: row for row in objects("PRAGMA table_info(method_trials)")}
    assert "method_id" not in columns and columns["rule_version_id"][3] == 1
    assert before  # the table existed before and after


__all__ += ["document"]


def test_specialist_trials(workflow, monkeypatch):
    w = workflow
    method = confirmed(w, layers=["planning", "review", "drafting"])
    base = baseline(w)
    calls = transport(monkeypatch, *(GeneratedText("独立岗位候选", "fake") for _ in range(4)))
    for layer, keyword in (("planning", "行动方案"), ("review", "审稿人")):
        trial = prepare(w, method, base, layer=layer)
        assert trial["transfer"]["layer"] == layer
        both(w, trial)
        assert only_method_differs(calls[-2][1], calls[-1][1])
        assert all(keyword in call[1][0].content for call in calls[-2:])
    report = api(w, "get", f"/transferable-methods/{method['id']}/validation-report")
    assert {row["layer"]: row["trials"] for row in report["versions"]} == {
        "planning": 1,
        "review": 1,
        "drafting": 0,
    }
