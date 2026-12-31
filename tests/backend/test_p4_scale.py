"""P4-02 regressions found by the million-character engineering acceptance.

* One material selection used to read the whole book (layout, control records, facts,
  knowledge) again for every involved character: about 33 seconds per preparation on the
  synthetic million-character book. A selection now reads each snapshot once
  (``domain.read_scope``); the answers stay the same.
* A state change that begins at the scene's own time point was ranked like every older
  standing state of the viewpoint and, in a long book, crowded out of the budget. It now
  ranks above them.
* The scale harness itself: seeded ids, symbolic truth and checkpoint expectations come
  from the generator, never from product answers.
"""

import importlib.util
import sys
from pathlib import Path

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_material_selection import event, prepare_run, preview
from tests.backend.test_story_control import add_chapter, character, set_content, state, volume_of

from aiwebnovel.domain import read_scope as read_scope_module
from aiwebnovel.domain.read_scope import memo, read_scope
from aiwebnovel.story_control import selection as selection_module

__all__ = ["workflow"]

REPOSITORY = Path(__file__).resolve().parents[2]


def _script(name: str):
    path = REPOSITORY / "scripts" / f"{name}.py"
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(f"p4_02_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------- read scope


def test_memo_reads_every_time_outside_a_scope_and_once_inside():
    reads = []

    def read():
        reads.append(1)
        return len(reads)

    assert memo("k", read) == 1 and memo("k", read) == 2
    with read_scope():
        assert memo("k", read) == 3 and memo("k", read) == 3
        assert memo("other", read) == 4
        with read_scope():  # nested scopes share the outer snapshots
            assert memo("k", read) == 3
    assert read_scope_module._SCOPE.get() is None
    assert memo("k", read) == 5


def test_scope_is_reset_after_an_error():
    with pytest.raises(RuntimeError), read_scope():
        memo("k", lambda: 1)
        raise RuntimeError
    assert read_scope_module._SCOPE.get() is None


@pytest.fixture
def crowded(workflow):
    """A viewpoint with many older standing states and one fresh change at the point."""
    w = workflow
    first = w.chapter
    set_content(w, first, "林舟来到码头。")
    chapter = add_chapter(w, volume_of(w), "受伤", 2, "林舟在码头等船。")
    lin = character(w, name="林舟")
    early = event(w, title="林舟来到码头", chapter_id=first, character_ids=[lin])
    point = event(
        w,
        title="林舟受伤",
        chapter_id=chapter,
        character_ids=[lin],
        viewpoint_character_id=lin,
        after_event_ids=[early["id"]],
    )
    older = [
        state(
            w,
            character_id=lin,
            attribute="other",
            label=f"旧处境{number}",
            value="一段较长的旧处境说明" * 8,
            start_event_id=early["id"],
        )
        for number in range(12)
    ]
    fresh = state(
        w,
        character_id=lin,
        attribute="injury",
        label="左臂受伤",
        value="刚被落下的缆绳划伤" + "一段较长的旧处境说明" * 8,
        start_event_id=point["id"],
    )
    return w, chapter, point, older, fresh


def test_selection_reads_each_whole_book_snapshot_once(crowded, monkeypatch):
    w, chapter, point, _older, _fresh = crowded
    control = w.app.state.story_control_service
    counted = {"items": 0, "layout": 0}
    items, layout = control._repository.list, control._read_layout

    def list_items(*args, **kwargs):
        counted["items"] += 1
        return items(*args, **kwargs)

    def read_layout(*args, **kwargs):
        counted["layout"] += 1
        return layout(*args, **kwargs)

    monkeypatch.setattr(control._repository, "list", list_items)
    monkeypatch.setattr(control, "_read_layout", read_layout)
    shown = preview(w, chapter, story_event_id=point["id"])
    assert not shown["blocked"]
    # One read per distinct snapshot (all kinds, events, states, ...), not one per person.
    assert counted["layout"] == 1
    distinct_reads = counted["items"]
    counted.update(items=0, layout=0)
    again = preview(w, chapter, story_event_id=point["id"])
    assert again["items"] == shown["items"]
    assert counted["items"] == distinct_reads and counted["layout"] == 1
    assert read_scope_module._SCOPE.get() is None


def test_fresh_state_change_outranks_older_states_under_budget(crowded, monkeypatch):
    w, chapter, point, older, fresh = crowded
    monkeypatch.setattr(selection_module, "SELECTION_CHARACTER_LIMIT", 600)
    shown = preview(w, chapter, story_event_id=point["id"])
    items = {item["key"]: item for item in shown["items"]}
    changed = items[f"state:{fresh['id']}"]
    assert changed["decision"] == "included"
    assert changed["reason"].startswith("本场刚发生的处境变化")
    assert "本场直接相关" in changed["reason"]  # P4-02 fix: placed before goals/threads
    dropped = [items[f"state:{item['id']}"]["decision"] for item in older]
    assert "omitted" in dropped  # the budget really was too small for all of them
    run = prepare_run(w, chapter, story_event_id=point["id"])
    assert "左臂受伤" in run["context"]["text"]


# ---------------------------------------------------------------------------- harness


def test_seeded_ids_and_symbols_are_reproducible():
    generator = _script("large_book_generate")
    first, second = generator.Ids(7), generator.Ids(7)
    assert [first.revision() for _ in range(5)] == [second.revision() for _ in range(5)]
    assert generator.Ids(8).revision() != generator.Ids(7).revision()
    layout = {
        "project_id": "prj_a",
        "chapters": ["chp_1", "chp_2"],
        "revisions": ["rev_1", "rev_2"],
        "volumes": ["vol_1"],
        "characters": ["chr_1"],
        "other": {"project_id": "prj_b", "chapter": "chp_9", "revision": "rev_9", "characters": []},
    }
    mapping = generator.id_symbols(layout)
    value = {"chapter_from": "chp_2", "list": ["chr_1", "untouched"]}
    assert generator.symbolic(value, mapping) == {
        "chapter_from": "ch:1",
        "list": ["char:0", "untouched"],
    }
    assert generator.digest({"b": 1, "a": 2}) == generator.digest({"a": 2, "b": 1})


def test_chapter_text_digest_matches_the_registered_p4_c1m_fingerprint():
    generator = _script("large_book_generate")
    import json

    registered = json.loads(
        (REPOSITORY / "sample_data" / "p4" / "corpora" / "C1M.json").read_text(encoding="utf-8")
    )
    assert generator.chapter_text_digest() == registered["expected_fingerprint"]


def test_scenario_truth_comes_from_the_generator_records_only():
    generator = _script("large_book_generate")
    layout = {
        "chapters": [f"chp_{index}" for index in range(400)],
        "revisions": [f"rev_{index}" for index in range(400)],
        "characters": [f"chr_{index}" for index in range(generator.CHARACTERS)],
        "project_id": "prj",
    }
    facts: list = []
    events: list = []
    states: list = []
    threads: list = []
    for chapter in range(400):
        events.append(
            {
                "id": f"event-{chapter}",
                "chapter": chapter,
                "kind": "loose" if chapter % 40 == 16 else "chain",
                "after": [] if chapter == 0 or chapter % 40 == 16 else [f"event-{chapter - 1}"],
                "before": [],
                "simultaneous": [],
                "characters": ["chr_0", "chr_1"],
            }
        )
    for item in events:  # keep the chain unbroken around the loose events
        if item["chapter"] % 40 == 17:
            item["after"] = [f"event-{item['chapter'] - 2}"]
    generator.seed_scenario_records(
        layout,
        generator.Ids(1),
        generator.GENERATED_AT,
        facts,
        events,
        states,
        threads,
        lambda *args, **kwargs: None,
        lambda payload: None,
    )
    scenarios = generator.scenario_truth(layout, {"events": events}, {"chapter:empty": "chp_e"})
    per_volume = scenarios["per_volume"]
    assert min(per_volume.values()) >= 10
    types = {item["type"] for item in scenarios["checkpoints"]}
    for wanted in (
        "volume_switch",
        "alias",
        "synonym",
        "far_payoff",
        "false_belief",
        "restricted_view",
        "same_name_ambiguous",
        "same_name_resolved",
        "flashback",
        "near_distractor",
        "same_scene_state_on",
        "same_scene_state_off",
        "unknown_time",
        "empty_chapter",
        "context_fit",
        "context_overflow_fact_pins",
        "context_overflow_selection",
    ):
        assert wanted in types
    belief = next(item for item in scenarios["checkpoints"] if item["id"] == "v3-flashback")
    assert "stance:belief-3" in belief["expect"]["exclude"]


def test_scale_check_refuses_a_root_without_scenario_truth(tmp_path):
    check = _script("large_book_scale_check")
    assert check.main(["--work-root", str(tmp_path)]) == 2
    assert check.main(["--work-root", "relative/path"]) == 2


def test_scale_check_summary_counts_delivery_leaks_and_recall():
    check = _script("large_book_scale_check")
    summary = check.summarise(
        [
            {
                "type": "alias",
                "problems": [],
                "required_total": 2,
                "required_delivered": 2,
                "restricted_total": 1,
                "restricted_leaked": 0,
                "relevant": [{"key": "fact:a", "included": True}],
                "used_characters": 100,
            },
            {
                "type": "synonym",
                "problems": ["x"],
                "required_total": 0,
                "required_delivered": 0,
                "relevant": [{"key": "fact:b", "included": False}],
                "used_characters": 300,
            },
        ]
    )
    assert summary["required_evidence_delivery"] == 1.0
    assert summary["restricted_leaks"] == 0 and summary["restricted_checked"] == 1
    assert summary["nonrequired_recall"] == 0.5
    assert summary["passed"] == 1 and summary["by_type"]["synonym"]["fail"] == 1
    assert summary["selected_characters_max"] == 300
