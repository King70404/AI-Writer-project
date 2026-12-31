"""P1-04 "开新章与跨卷选材" over real HTTP/SQLite with the fake transport only.

Cases from LONGFORM_CREATION_ACCEPTANCE:

* G: an early chapter says the jade pendant (玉玦) carries the Jiang family crest; 24 newer
  weather facts follow; the new chapter is empty and only its title and plan ask about the
  pendant. The writer gets the clue and its source without writing the answer first.
  Aliases, a same-named other object, pins, exclusions and a missing semantic service.
* E: the younger brother believes their father died of illness while the truth differs.
  The belief reaches stepwise generation, chapter drafts and reviews, used by viewpoint;
  reviewers see the marked truth; the secret never leaks through summaries or settings.
* K: "窗台上那张纸终于被风吹开" ends a chapter (same volume and across volumes); the next,
  empty chapter sees the previous ending and the unfinished action; as a flashback it keeps
  narrative continuity apart from what the character has lived through.
"""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.backend.test_ai_workflow import workflow
from tests.backend.test_chapter_planning import document
from tests.backend.test_story_control import (
    add_chapter,
    add_volume,
    api,
    character,
    project_path,
    revision,
    set_content,
    state,
    volume_of,
)

from aiwebnovel.ai_writing.application.models import GeneratedText
from aiwebnovel.story_control import selection as selection_module
from aiwebnovel.story_control.retrieval_match import match_entities, match_facts
from aiwebnovel.story_control.retrieval_models import StoryEntity
from aiwebnovel.story_memory.models import SemanticRanking

__all__ = ["workflow"]


# ---------------------------------------------------------------------------- helpers


def event(w, **changes):
    body = {"expected_version": 0, "title": "事件", **changes}
    return api(w, "post", project_path(w) + "/story-events", body, 201)


def proposition(w, **changes):
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-knowledge/propositions", headers=w.headers, json=changes
    )
    assert response.status_code == 201, response.text
    return response.json()


def stance(w, **changes):
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-knowledge/stances", headers=w.headers, json=changes
    )
    assert response.status_code == 201, response.text
    return response.json()


def fact(w, chapter, title, text, quote):
    base = f"/api/v1/chapters/{chapter}/memory/facts"
    data = {
        "expected_version": 0,
        "source_revision": revision(w, chapter),
        "title": title,
        "text": text,
        "quote": quote,
        "status": "pending",
    }
    created = w.client.post(base, headers=w.headers, json=data)
    assert created.status_code == 201, created.text
    current = created.json()
    data.update(expected_version=current["version"], status="confirmed")
    confirmed = w.client.put(f"{base}/{current['id']}", headers=w.headers, json=data)
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def entity(w, expect=201, **changes):
    response = w.client.post(
        f"/api/v1{project_path(w)}/story-entities", headers=w.headers, json=changes
    )
    assert response.status_code == expect, response.text
    return response


def policy(w, chapter, **changes):
    current = api(w, "get", f"/chapters/{chapter}/recall-policy")
    body = {
        "expected_version": current["version"],
        "pinned_fact_ids": current["pinned_fact_ids"],
        "excluded_fact_ids": current["excluded_fact_ids"],
        **changes,
    }
    return api(w, "put", f"/chapters/{chapter}/recall-policy", body)


def plan(w, chapter, **changes):
    response = w.client.put(
        f"/api/v1/chapters/{chapter}/planning", headers=w.headers, json=document(**changes)
    )
    assert response.status_code == 200, response.text
    return response.json()


def prepare_run(w, chapter, expect=201, **values):
    response = w.client.post(
        f"/api/v1/chapters/{chapter}/ai/runs",
        headers=w.headers,
        json={"profile_id": "default-local", **values},
    )
    assert response.status_code == expect, response.text
    return response.json()


def prepare_draft(w, chapter, expect=201, **values):
    response = w.client.post(
        f"/api/v1/chapters/{chapter}/ai/drafts",
        headers=w.headers,
        json={"profile_id": "default-local", **values},
    )
    assert response.status_code == expect, response.text
    return response.json()


def preview(w, chapter, expect=200, **values):
    return api(w, "post", f"/chapters/{chapter}/material-selection/preview", values, expect)


def source(run, name):
    return next(
        (item for item in run["context"]["manifest"]["sources"] if item["source"] == name), None
    )


def items(selection, **match):
    return [
        item
        for item in selection["items"]
        if all(item.get(key) == value for key, value in match.items())
    ]


def recalled(run):
    memory = source(run, "story_memory")
    return set() if memory is None else {ref[0] for ref in memory["references"]}


# ---------------------------------------------------------------------------- pure matching


def _entity(entity_id, name, aliases=(), facts=(), character_id=None, archived=False):
    return StoryEntity(
        id=entity_id,
        revision_id=f"r-{entity_id}",
        project_id="p",
        version=1,
        created_at="t",
        updated_at="t",
        name=name,
        aliases=list(aliases),
        entity_type="character" if character_id else "object",
        character_id=character_id,
        fact_ids=list(facts),
        archived=archived,
        withdraw_reason="旧" if archived else "",
    )


def test_aliases_same_named_things_and_ambiguity_without_any_semantic_service():
    jade = _entity("a", "玉玦", ["江家玉玦", "那块玉"], ["f1"])
    fake = _entity("b", "玉玦", ["集市赝品"], ["f2"])
    brother = _entity("c", "阿弟", ["小弟"], character_id="ch1")
    gone = _entity("d", "铜镜", archived=True)
    short = _entity("e", "玉", ["x"])
    facts = [
        ("f1", "背面刻有江家家徽"),
        ("f2", "集市上的玉玦是赝品"),
        ("f3", "那块玉被人偷走"),
        ("f4", "无关的天气"),
        ("f5", "铜镜碎了"),
    ]
    # The query names the Jiang pendant: the market fake is a different thing (同名异物).
    told = match_entities(
        "查清江家玉玦与弟弟的事", [jade, fake, brother, gone, short], {"ch1": "弟弟"}
    )
    assert [item.entity.id for item in told.matched] == ["a", "c"]
    assert told.matched[1].hits == ("弟弟",)  # a character term also matches its name
    assert [entity.id for entity, _ in told.displaced] == ["b"]
    assert any("同名" in note for note in told.notes)
    found = match_facts(facts, told, [jade, fake, brother, gone])
    assert found["f1"].score == 2  # linked even though it never spells the name
    assert "f2" not in found  # linked to the other pendant
    assert "f4" not in found and "f5" not in found  # withdrawn terms never match
    # An alias alone is enough.
    alias = match_entities("那块玉", [jade, fake])
    assert [item.entity.id for item in alias.matched] == ["a"]
    assert match_facts(facts, alias, [jade, fake])["f3"].terms == ("那块玉",)
    # Nothing tells the two pendants apart: both stay, flagged ambiguous, none guessed.
    vague = match_entities("玉玦之谜", [jade, fake])
    assert {item.entity.id for item in vague.matched} == {"a", "b"}
    assert all(item.ambiguous for item in vague.matched)
    # Once a term is matched every alias counts in facts ("那块玉" for the pendant).
    assert set(match_facts(facts, vague, [jade, fake])) == {"f1", "f2", "f3"}
    # One-character terms never match ordinary prose.
    assert match_entities("玉石", [short]).matched == ()


# ---------------------------------------------------------------------------- G


@pytest.fixture
def jade(workflow):
    w = workflow
    volume = volume_of(w)
    c1 = w.chapter
    set_content(
        w, c1, "她翻过玉玦，背面刻着江家家徽。集市上也有人叫卖玉玦，那是赝品。那块玉原是江家祖传。"
    )
    clue = fact(w, c1, "玉玦背面", "玉玦背面刻有江家家徽", "背面刻着江家家徽")
    origin = fact(w, c1, "传家之物", "那块玉原是江家祖传", "那块玉原是江家祖传")
    fake = fact(w, c1, "集市赝品", "集市上叫卖的玉玦是赝品", "那是赝品")
    weather_text = "".join(f"第{i}日渡口下雨。" for i in range(1, 25))
    c2 = add_chapter(w, volume, "连日阴雨", 2, weather_text)
    weather = [
        fact(w, c2, f"第{i}日天气", f"第{i}日渡口下雨", f"第{i}日渡口下雨") for i in range(1, 25)
    ]
    c3 = add_chapter(w, volume, "玉玦之谜", 3)
    return SimpleNamespace(
        w=w, c1=c1, c2=c2, c3=c3, clue=clue, origin=origin, fake=fake, weather=weather
    )


def test_g_empty_chapter_finds_the_early_clue_through_title_plan_and_alias(jade):
    j, w = jade, jade.w
    # Before P1-04 the 24 newer weather facts filled the recall and the clue was lost.
    run = prepare_run(w, j.c3)
    assert w.calls == []
    assert j.clue["id"] in recalled(run)  # the title alone names the pendant
    assert j.origin["id"] not in recalled(run)  # only an alias would reach this one
    entity(w, name="玉玦", aliases=["那块玉", "江家玉玦"], entity_type="object")
    plan(w, j.c3, chapter_goal="查清玉玦的来历", memory_focuses=["玉玦"])
    run = prepare_run(w, j.c3)
    assert {j.clue["id"], j.origin["id"]} <= recalled(run)
    memory = source(run, "story_memory")
    assert (
        "江家家徽" in memory["text"]
        and "由本次请求的名物、别名或规划提及而优先" in memory["reason"]
    )
    selection = run["context"]["manifest"]["selection"]
    [clue] = items(selection, key=f"fact:{j.clue['id']}")
    assert clue["decision"] == "included" and "玉玦" in clue["matched_terms"]
    assert clue["references"] == [[j.clue["id"], j.clue["revision_id"]]]
    [origin] = items(selection, key=f"fact:{j.origin['id']}")
    assert origin["matched_terms"] == ["那块玉"]
    assert items(selection, kind="entity", decision="included")[0]["title"] == "词条《玉玦》"
    assert selection["retrieval_mode"] == "deterministic"
    assert "不依赖语义服务" in selection["retrieval_note"]
    # An older weather fact is the one left out, and the manifest says why.
    omitted = items(selection, kind="fact", decision="omitted")
    assert omitted and all("预算" in item["reason"] for item in omitted)
    # Drafts and reviews read the same selection.
    draft = prepare_draft(w, j.c3)
    assert "江家家徽" in draft["request_context"]
    assert any(item["key"] == f"fact:{j.clue['id']}" for item in draft["selection"]["items"])


def test_g_same_named_object_pin_exclude_and_semantic_fallback(jade):
    j, w = jade, jade.w
    entity(w, name="玉玦", aliases=["江家玉玦"], fact_ids=[j.clue["id"]])
    fake = entity(w, name="玉玦", aliases=["集市赝品"], fact_ids=[j.fake["id"]]).json()
    plan(w, j.c3, chapter_goal="查清江家玉玦的来历")
    run = prepare_run(w, j.c3)
    assert j.clue["id"] in recalled(run) and j.fake["id"] not in recalled(run)
    selection = run["context"]["manifest"]["selection"]
    [other] = items(selection, key=f"entity:{fake['id']}")
    assert other["decision"] == "omitted" and "同名异物" in other["reason"]
    assert any("同名" in note for note in selection["notes"])
    # Pin a weather fact and exclude the clue: the author's choice wins, and is shown.
    policy(w, j.c3, pinned_fact_ids=[j.weather[0]["id"]], excluded_fact_ids=[j.clue["id"]])
    run = prepare_run(w, j.c3)
    assert j.clue["id"] not in recalled(run) and j.weather[0]["id"] in recalled(run)
    selection = run["context"]["manifest"]["selection"]
    [pinned] = items(selection, key=f"fact:{j.weather[0]['id']}")
    assert pinned["pinned"] and pinned["reason"] == "作者固定"
    [excluded] = items(selection, key=f"fact:{j.clue['id']}")
    assert excluded["decision"] == "omitted" and excluded["reason"] == "作者排除"
    policy(w, j.c3, pinned_fact_ids=[], excluded_fact_ids=[])
    # The author asked for semantic recall but the index is unusable: terms still match.
    memory = w.app.state.story_memory_service
    memory.semantic_ranker = lambda chapter, facts: SemanticRanking(
        True, False, "语义索引不可用", {}
    )
    run = prepare_run(w, j.c3)
    selection = run["context"]["manifest"]["selection"]
    assert selection["retrieval_mode"] == "fallback"
    assert "语义索引不可用" in selection["retrieval_note"]
    assert j.clue["id"] in recalled(run)


def test_g_same_named_other_thing_is_not_background_filler_when_budget_has_room(jade):
    # P4-02 (#scale v*-same_name_resolved): with room in the recall budget the market fake
    # came back as an ordinary earlier fact although the request points at the Jiang pendant.
    j, w = jade, jade.w
    entity(w, name="玉玦", aliases=["江家玉玦"], fact_ids=[j.clue["id"]])
    entity(w, name="玉玦", aliases=["集市赝品"], fact_ids=[j.fake["id"]])
    plan(w, j.c3, chapter_goal="查清江家玉玦的来历")
    policy(w, j.c3, excluded_fact_ids=[item["id"] for item in j.weather])
    run = prepare_run(w, j.c3)
    assert j.clue["id"] in recalled(run) and j.origin["id"] in recalled(run)
    assert j.fake["id"] not in recalled(run)
    assert "赝品" not in source(run, "story_memory")["text"]
    [fake] = items(run["context"]["manifest"]["selection"], key=f"fact:{j.fake['id']}")
    assert fake["decision"] == "omitted" and "同名异物" in fake["reason"]
    # The recall preview and a prepared review explain the same omission.
    shown = api(w, "post", f"/chapters/{j.c3}/recall-preview", {})
    assert {"id": j.fake["id"], "reason": "same_name_other"}.items() <= next(
        item for item in shown["omitted"] if item["id"] == j.fake["id"]
    ).items()
    # An author pin still wins over the same-name judgement.
    policy(w, j.c3, pinned_fact_ids=[j.fake["id"]])
    assert j.fake["id"] in recalled(prepare_run(w, j.c3))


# ---------------------------------------------------------------------------- E


@pytest.fixture
def brothers(workflow):
    w = workflow
    volume = volume_of(w)
    c1 = w.chapter
    set_content(w, c1, "哥哥说父亲病故了。弟弟哭了一夜。")
    c2 = add_chapter(w, volume, "守灵", 2, "灵堂里只点着一盏灯。")
    c3 = add_chapter(w, volume, "旧信", 3, "弟弟在灵堂前跪着，想起哥哥那晚的话。")
    brother = character(w, name="哥哥")
    younger = character(w, name="弟弟")
    lie = event(w, title="哥哥说父亲病故", chapter_id=c1, character_ids=[brother, younger])
    vigil = event(
        w,
        title="弟弟守灵",
        chapter_id=c3,
        character_ids=[younger],
        viewpoint_character_id=younger,
        after_event_ids=[lie["id"]],
    )
    died = proposition(w, text="父亲病故", truth="false")
    poisoned = proposition(w, text="父亲被哥哥毒杀", truth="true", contradicts_ids=[died["id"]])
    belief = stance(
        w,
        proposition_id=died["id"],
        holder="character",
        character_id=younger,
        attitude="believes",
        channel="told",
        source_character_id=brother,
        start_event_id=lie["id"],
    )
    stance(
        w,
        proposition_id=poisoned["id"],
        holder="character",
        character_id=brother,
        attitude="aware",
        start_event_id=lie["id"],
    )
    return SimpleNamespace(
        w=w,
        c1=c1,
        c2=c2,
        c3=c3,
        brother=brother,
        younger=younger,
        lie=lie["id"],
        vigil=vigil["id"],
        died=died,
        poisoned=poisoned,
        belief=belief,
    )


def test_e_belief_reaches_runs_drafts_and_reviews_by_viewpoint(brothers):
    b, w = brothers, brothers.w
    run = prepare_run(w, b.c3)
    knowledge = source(run, "character_knowledge")
    assert "弟弟相信:父亲病故" in knowledge["text"] and "不等于客观事实" in knowledge["text"]
    assert "视角人物" in knowledge["text"]
    # The undisclosed truth and the brother's secret never reach the writer.
    assert "毒杀" not in run["context"]["text"]
    selection = run["context"]["manifest"]["selection"]
    assert selection["at_event_id"] == b.vigil and selection["viewpoint_name"] == "弟弟"
    [belief] = items(selection, key=f"stance:{b.belief['id']}")
    assert belief["required"] and belief["visibility"] == "character"
    assert [b.belief["id"], b.belief["revision_id"]] in belief["references"]
    assert any(line.startswith("权限") for line in selection["checked"])
    draft = prepare_draft(w, b.c3)
    assert "弟弟相信:父亲病故" in draft["request_context"]
    assert "毒杀" not in draft["request_context"]
    # The reviewer sees the belief with the marked truth and the undisclosed truth itself.
    response = w.client.post(
        f"/api/v1/chapters/{b.c3}/memory/reviews",
        headers=w.headers,
        json={"source_revision": revision(w, b.c3), "profile_id": "default-local"},
    )
    assert response.status_code == 201, response.text
    review = response.json()
    material = review["material"]["text"]
    assert "父亲病故" in material and "【客观真相:不实" in material and "误信" in material
    assert "哥哥已获知(尚未表态):父亲被哥哥毒杀" in material
    assert "【客观真相:属实;不涉对错;读者尚未获知，正文不得泄露】" in material
    assert review["material"]["selection"]["purpose"] == "reviewer"
    service = w.app.state.story_memory_service
    calls = []

    def provider(profile, messages, maximum, snapshot):
        calls.append(messages)
        return GeneratedText('{"summary":"无问题","facts":[],"findings":[]}', "workflow-test")

    service._provider = provider
    sent = w.client.post(
        f"/api/v1/chapters/{b.c3}/memory/reviews/{review['id']}/send",
        headers=w.headers,
        json={"expected_version": review["version"]},
    )
    assert sent.status_code == 200, sent.text
    [messages] = calls
    assert "story_material" in messages[1].content and "毒杀" in messages[1].content
    assert "误信、谎言与意外泄露" in messages[0].content


def test_e_secret_never_leaks_through_settings_or_summaries(brothers):
    b, w = brothers, brothers.w
    w.client.post(
        f"/api/v1/projects/{w.project}/story-bible",
        headers=w.headers,
        json={"title": "家族", "content": "设定:父亲被哥哥毒杀，哥哥伪称病故。"},
    )
    refused = prepare_run(w, b.c3, expect=409)["error"]
    assert refused["code"] == "AI_SELECTION_SECRET_LEAK"
    assert refused["details"]["sources"] == ["story_bible"]
    assert refused["details"]["proposition_ids"] == [b.poisoned["id"]]
    assert "毒杀" not in str(refused)  # the refusal itself names no secret text
    assert prepare_draft(w, b.c3, expect=409)["error"]["code"] == "AI_SELECTION_SECRET_LEAK"
    # The author excludes the whole setting for this chapter: the request goes through.
    saved = policy(w, b.c3, excluded_items=["source:story_bible"])
    assert saved["excluded_items"] == ["source:story_bible"]
    run = prepare_run(w, b.c3)
    assert "毒杀" not in run["context"]["text"]
    assert source(run, "story_bible")["omitted_reason"] == "作者排除"
    selection = run["context"]["manifest"]["selection"]
    assert items(selection, key="source:story_bible")[0]["reason"] == "作者排除"
    # Saving fact pins with an older client keeps the material choices.
    kept = api(
        w,
        "put",
        f"/chapters/{b.c3}/recall-policy",
        {
            "expected_version": saved["version"],
            "pinned_fact_ids": [],
            "excluded_fact_ids": [],
        },
    )
    assert kept["excluded_items"] == ["source:story_bible"]
    # A chapter summary is another bypass.
    current = w.client.get(f"/api/v1/chapters/{b.c2}")
    changed = w.client.put(
        f"/api/v1/chapters/{b.c2}",
        headers={**w.headers, "If-Match": current.headers["etag"]},
        json={
            "title": "守灵",
            "summary": "真相:父亲被哥哥毒杀。",
            "position": current.json()["position"],
        },
    )
    assert changed.status_code == 200, changed.text
    refused = prepare_run(w, b.c3, expect=409)["error"]
    assert refused["details"]["sources"] == ["previous_chapter"]
    # Once the reader has been shown it, it is reader knowledge, not a secret.
    stance(
        w,
        proposition_id=b.poisoned["id"],
        holder="reader",
        attitude="believes",
        start_chapter_id=b.c2,
    )
    run = prepare_run(w, b.c3)
    knowledge = source(run, "character_knowledge")
    assert "[读者已知·弟弟不知] 父亲被哥哥毒杀" in knowledge["text"]
    assert "不得作为弟弟的行动理由" in knowledge["text"]


def test_budget_conflict_refuses_with_split_suggestion(brothers, monkeypatch):
    b, w = brothers, brothers.w
    monkeypatch.setattr(selection_module, "SELECTION_CHARACTER_LIMIT", 20)
    refused = prepare_run(w, b.c3, expect=409)["error"]
    assert refused["code"] == "AI_SELECTION_BUDGET_CONFLICT"
    assert "拆" in refused["details"]["suggestion"] and refused["suggested_action"]
    assert any("父亲病故" in item for item in refused["details"]["items"])
    shown = preview(w, b.c3)
    assert shown["blocked"] and "拆" in shown["problem"]
    assert w.calls == []


def test_pins_exclusions_policy_versions_and_pre_send_check(brothers):
    b, w = brothers, brothers.w
    side = event(w, title="哥哥夜里出门", chapter_id=b.c2, character_ids=[b.brother])
    future = event(w, title="开棺", chapter_id=b.c3, after_event_ids=[b.vigil])
    assert (
        api(
            w,
            "put",
            f"/chapters/{b.c3}/recall-policy",
            {
                "expected_version": 0,
                "pinned_fact_ids": [],
                "excluded_fact_ids": [],
                "pinned_items": ["event:missing"],
            },
            422,
        )["error"]["code"]
        == "STORY_CONTROL_INVALID"
    )
    saved = policy(w, b.c3, pinned_items=[f"event:{side['id']}"])
    run = prepare_run(w, b.c3)
    selection = run["context"]["manifest"]["selection"]
    [pinned] = items(selection, key=f"event:{side['id']}")
    assert pinned["pinned"] and pinned["decision"] == "included"
    assert selection["policy_version"] == saved["version"]
    assert "哥哥夜里出门" in source(run, "story_causes")["text"]
    # A pin from after the story time point is refused, never sent as the past.
    policy(w, b.c3, pinned_items=[f"event:{future['id']}"])
    refused = prepare_run(w, b.c3, expect=409)["error"]
    assert refused["code"] == "AI_SELECTION_BLOCKED" and "之后" in refused["details"]["reason"]
    # Excluding a required belief is the author's explicit choice and is recorded.
    policy(w, b.c3, pinned_items=[], excluded_items=[f"stance:{b.belief['id']}"])
    run = prepare_run(w, b.c3)
    assert "父亲病故" not in (source(run, "character_knowledge") or {"text": ""})["text"]
    [excluded] = items(run["context"]["manifest"]["selection"], key=f"stance:{b.belief['id']}")
    assert excluded["decision"] == "omitted" and excluded["required"]
    policy(w, b.c3, excluded_items=[])
    # A selected record changed after preparation: the send is refused before any call.
    run = prepare_run(w, b.c3)
    response = w.client.put(
        f"/api/v1{project_path(w)}/story-knowledge/stances/{b.belief['id']}",
        headers={**w.headers, "If-Match": '"1"'},
        json={
            "proposition_id": b.died["id"],
            "holder": "character",
            "character_id": b.younger,
            "attitude": "doubts",
            "start_event_id": b.lie,
        },
    )
    assert response.status_code == 200, response.text
    sent = w.client.post(
        f"/api/v1/chapters/{b.c3}/ai/runs/{run['run_id']}/generate", headers=w.headers, json={}
    )
    assert sent.status_code == 409 and sent.json()["error"]["code"] == "AI_SELECTION_CHANGED"
    assert w.calls == []
    fresh = prepare_run(w, b.c3)
    generated = w.client.post(
        f"/api/v1/chapters/{b.c3}/ai/runs/{fresh['run_id']}/generate", headers=w.headers, json={}
    )
    assert generated.status_code == 200, generated.text
    assert "弟弟怀疑:父亲病故" in w.calls[0][1][1].content


# ---------------------------------------------------------------------------- K


PAPER = "窗台上那张纸终于被风吹开。"


@pytest.fixture
def paper(workflow):
    w = workflow
    v1 = volume_of(w)
    c1 = w.chapter
    set_content(w, c1, "林舟守在窗边，等了一夜。" + PAPER)
    lin = character(w, name="林舟")
    opened = event(w, title="纸被风吹开", chapter_id=c1, character_ids=[lin])
    thread = api(
        w,
        "post",
        project_path(w) + "/plot-threads",
        {
            "expected_version": 0,
            "title": "纸上的字",
            "content": "纸上写着一个地址",
            "status": "planted",
            "character_ids": [lin],
            "anchors": [
                {
                    "role": "setup",
                    "chapter_id": c1,
                    "chapter_revision_id": revision(w, c1),
                    "quote": "窗台上那张纸终于被风吹开",
                }
            ],
        },
        201,
    )
    v2 = add_volume(w, "第二卷", 2)
    first = add_chapter(w, v2, "新卷第一章", 1)
    return SimpleNamespace(
        w=w, v1=v1, v2=v2, c1=c1, first=first, lin=lin, opened=opened["id"], thread=thread
    )


def test_k_next_volume_empty_chapter_sees_previous_ending_and_open_action(paper):
    p, w = paper, paper.w
    run = prepare_run(w, p.first)
    previous = source(run, "previous_chapter")
    assert PAPER in previous["text"] and "跨卷" in previous["text"]
    assert previous["references"] == [[p.c1, revision(w, p.c1)]]
    assert "跨卷衔接" in previous["reason"] and "不代表故事时间先后" in previous["reason"]
    assert "[未兑现伏笔] 纸上的字" in source(run, "open_actions")["text"]
    # Chapter drafts read the same previous ending across volumes.
    assert PAPER in prepare_draft(w, p.first)["request_context"]
    # The same in one volume: the next empty chapter continues without the cross-volume label.
    same = add_chapter(w, p.v1, "同卷下一章", 2)
    run = prepare_run(w, same)
    previous = source(run, "previous_chapter")
    assert PAPER in previous["text"] and "跨卷" not in previous["reason"]
    assert "[未兑现伏笔] 纸上的字" in source(run, "open_actions")["text"]
    # The new volume's first chapter now follows an empty chapter: it continues from the
    # nearest written ending and says so.
    run = prepare_run(w, p.first)
    previous = source(run, "previous_chapter")
    assert PAPER in previous["text"] and "尚无正文" in previous["reason"]


def test_k_flashback_keeps_narrative_ending_apart_from_lived_time(paper):
    p, w = paper, paper.w
    early = event(
        w,
        title="林舟幼年离家",
        chapter_id=p.first,
        character_ids=[p.lin],
        viewpoint_character_id=p.lin,
        before_event_ids=[p.opened],
    )
    state(
        w,
        character_id=p.lin,
        attribute="injury",
        label="手伤",
        value="左手被纸边割伤",
        start_event_id=p.opened,
    )
    address = proposition(w, text="纸上写着城南的地址", truth="true")
    stance(
        w,
        proposition_id=address["id"],
        holder="character",
        character_id=p.lin,
        attitude="aware",
        channel="read",
        start_event_id=p.opened,
    )
    run = prepare_run(w, p.first)
    selection = run["context"]["manifest"]["selection"]
    assert selection["at_event_id"] == early["id"]
    previous = source(run, "previous_chapter")
    assert PAPER in previous["text"] and "倒叙" in previous["reason"]
    text = run["context"]["text"]
    assert "割伤" not in text  # the wound comes later in story time
    assert "城南的地址" not in text  # so does reading the address
    assert source(run, "story_causes") is None  # the paper event is not a cause
    assert any("之后" in note for note in selection["notes"])
    # An explicit time point after the paper event sees both.
    later = event(
        w,
        title="林舟拾起纸",
        chapter_id=p.first,
        character_ids=[p.lin],
        viewpoint_character_id=p.lin,
        after_event_ids=[p.opened],
    )
    run = prepare_run(w, p.first, story_event_id=later["id"])
    text = run["context"]["text"]
    assert "左手被纸边割伤" in text and "纸上写着城南的地址" in text
    assert "纸被风吹开" in source(run, "story_causes")["text"]


# ---------------------------------------------------------------------------- terms API


def test_retrieval_terms_are_versioned_append_only_and_validated(jade):
    j, w = jade, jade.w
    path = f"/api/v1{project_path(w)}/story-entities"
    created = entity(w, name="玉玦", aliases=["那块玉"], fact_ids=[j.clue["id"]])
    assert created.headers["etag"] == '"1"'
    item = created.json()
    body = {"name": "玉玦", "aliases": ["那块玉", "江家玉玦"], "fact_ids": [j.clue["id"]]}
    missing = w.client.put(f"{path}/{item['id']}", headers=w.headers, json=body)
    assert missing.status_code == 428
    stale = w.client.put(
        f"{path}/{item['id']}", headers={**w.headers, "If-Match": '"9"'}, json=body
    )
    assert stale.status_code == 412
    assert stale.json()["error"]["code"] == "STORY_ENTITY_VERSION_CONFLICT"
    updated = w.client.put(
        f"{path}/{item['id']}", headers={**w.headers, "If-Match": '"1"'}, json=body
    )
    assert updated.status_code == 200 and updated.headers["etag"] == '"2"'
    history = api(w, "get", f"{project_path(w)}/story-entities/{item['id']}/revisions")
    assert [rev["version"] for rev in history["revisions"]] == [1, 2]
    entity(w, name="玉玦", aliases=["集市赝品"])
    listed = api(w, "get", f"{project_path(w)}/story-entities")
    assert [view["shared_terms"] for view in listed["entities"]] == [["玉玦"], ["玉玦"]]
    for bad in (
        {"name": "玉玦", "aliases": ["玉玦"]},  # repeats its own name
        {"name": "弟弟", "entity_type": "character"},  # a character term names a character
        {"name": "x" * 61},
        {"name": "玉玦", "fact_ids": ["missing"]},  # only confirmed facts can be linked
        {"name": "玉玦", "archived": True, "withdraw_reason": "新建不能撤销"},
    ):
        assert entity(w, 422, **bad).status_code == 422
    withdraw = w.client.put(
        f"{path}/{item['id']}",
        headers={**w.headers, "If-Match": '"2"'},
        json={**body, "archived": True},
    )
    assert withdraw.status_code == 422  # a withdrawal needs a reason
    with closing(sqlite3.connect(w.db)) as connection:
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("UPDATE story_entity_revisions SET version = 9")
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("DELETE FROM story_entity_revisions")
    shown = preview(w, j.c3)
    assert shown["blocked"] is False and shown["character_limit"] == 8000
    assert any(row["key"] == f"fact:{j.clue['id']}" for row in shown["items"])


def test_preview_reports_invalid_pinned_fact_as_blocked_instead_of_error(jade):
    j, w = jade, jade.w
    policy(w, j.c3, pinned_fact_ids=[j.weather[0]["id"]])
    assert preview(w, j.c3)["blocked"] is False
    # The pinned fact is later rejected: preparing would refuse, the preview says so.
    base = f"/api/v1/chapters/{j.c2}/memory/facts/{j.weather[0]['id']}"
    data = {
        "expected_version": j.weather[0]["version"],
        "source_revision": j.weather[0]["source_revision"],
        "title": j.weather[0]["title"],
        "text": j.weather[0]["text"],
        "quote": j.weather[0]["quote"],
        "status": "rejected",
    }
    rejected = w.client.put(base, headers=w.headers, json=data)
    assert rejected.status_code == 200, rejected.text
    shown = preview(w, j.c3)
    assert shown["blocked"] is True and "固定的事实" in shown["problem"]
    assert shown["items"] == [] and shown["used_characters"] == 0
    refused = prepare_run(w, j.c3, expect=409)["error"]
    assert refused["code"] == "AI_RECALL_PINS_INVALID"
    assert w.calls == []


# ---------------------------------------------------------------------------- P4-02 fixes


@pytest.fixture
def crowded(workflow):
    """A chapter whose many open goals and threads would fill the selection budget."""
    w = workflow
    volume = volume_of(w)
    c1 = w.chapter
    set_content(w, c1, "林舟在渡口等船。")
    c2 = add_chapter(w, volume, "前情", 2, "渡口起了大火。")
    c3 = add_chapter(w, volume, "当场", 3, "")
    lin = character(w, name="林舟")
    other = character(w, name="沈河")
    fire = event(w, title="渡口失火", chapter_id=c2, character_ids=[lin])
    point = event(
        w,
        title="林舟冲进火场",
        chapter_id=c3,
        character_ids=[lin],
        viewpoint_character_id=lin,
        after_event_ids=[fire["id"]],
    )
    wound = state(
        w,
        character_id=lin,
        attribute="injury",
        label="左臂受伤",
        value="左臂被落下的横梁砸伤",
        start_event_id=point["id"],
    )
    goals = [
        api(
            w,
            "post",
            project_path(w) + "/arc-plans",
            {
                "expected_version": 0,
                "scope": "book",
                "title": f"远期目标{index}:" + "筹划许久的长线安排" * 3,
                "links": [{"chapter_id": c1, "status": "planned", "note": "尚未推进" * 4}],
            },
            201,
        )
        for index in range(24)
    ]
    threads = [
        api(
            w,
            "post",
            project_path(w) + "/plot-threads",
            {
                "expected_version": 0,
                "title": f"伏笔{index}",
                "content": "一条与沈河有关的长线伏笔" * 3,
                "status": "planted",
                "character_ids": [lin, other],
                "anchors": [
                    {
                        "role": "setup",
                        "chapter_id": c1,
                        "chapter_revision_id": revision(w, c1),
                        "quote": "林舟在渡口等船",
                    }
                ],
            },
            201,
        )
        for index in range(24)
    ]
    return SimpleNamespace(
        w=w,
        c1=c1,
        c2=c2,
        c3=c3,
        lin=lin,
        other=other,
        fire=fire["id"],
        point=point["id"],
        wound=wound,
        goals=goals,
        threads=threads,
    )


def test_p4_same_scene_state_and_direct_causes_outrank_open_goals_and_threads(crowded, monkeypatch):
    """P4-02 regression: hundreds of open goals/threads must not crowd out this scene."""
    c, w = crowded, crowded.w
    monkeypatch.setattr(selection_module, "SELECTION_CHARACTER_LIMIT", 1_500)
    # A cause the author adds afterwards ("补前因") points at the scene's time point.
    added = event(
        w,
        title="补记前因:码头失火",
        chapter_id=c.c2,
        character_ids=[c.lin],
        before_event_ids=[c.point],
    )
    run = prepare_run(w, c.c3, story_event_id=c.point)
    text = run["context"]["text"]
    selection = run["context"]["manifest"]["selection"]
    included = {item["key"]: item for item in items(selection, decision="included")}
    omitted = {item["key"]: item for item in items(selection, decision="omitted")}
    assert "左臂被落下的横梁砸伤" in text
    assert f"state:{c.wound['id']}" in included
    assert "补记前因:码头失火" in text and f"event:{added['id']}" in included
    assert "渡口失火" in text and f"event:{c.fire}" in included
    assert "直接相关" in included[f"state:{c.wound['id']}"]["reason"]
    # Goals and threads are cut by relevance with a stated reason, never silently.
    cut = [key for key in omitted if key.startswith(("goal:", "thread:"))]
    assert cut
    capped = [omitted[key]["reason"] for key in cut if "只取" in omitted[key]["reason"]]
    assert capped and all("相关" in reason for reason in capped)
    assert sum(key.startswith("goal:") for key in included) <= selection_module.MAX_OPEN_GOALS
    assert sum(key.startswith("thread:") for key in included) <= selection_module.MAX_OPEN_THREADS
    assert w.calls == []


def test_p4_open_goals_rank_by_relevance_to_chapter_and_characters(crowded, monkeypatch):
    c, w = crowded, crowded.w
    monkeypatch.setattr(selection_module, "MAX_OPEN_GOALS", 2)
    near = api(
        w,
        "post",
        project_path(w) + "/arc-plans",
        {
            "expected_version": 0,
            "scope": "book",
            "title": "林舟救出船家",
            "links": [{"chapter_id": c.c2, "status": "planned", "note": "火场里"}],
        },
        201,
    )
    run = prepare_run(w, c.c3, story_event_id=c.point)
    selection = run["context"]["manifest"]["selection"]
    included = {item["key"] for item in items(selection, decision="included")}
    assert f"goal:{near['id']}" in included  # names the viewpoint, planned just before
    goals = [key for key in included if key.startswith("goal:")]
    assert len(goals) == 2
    reasons = {
        item["reason"]
        for item in items(selection, decision="omitted")
        if item["key"].startswith("goal:")
    }
    assert any("只取与本章最相关的 2 项" in reason for reason in reasons)


def test_p4_over_budget_fact_pins_refuse_with_a_split_plan(jade):
    j, w = jade, jade.w
    big = [
        fact(w, j.c2, f"长设定{index}", "必须原样保留的长设定" * 90, "渡口下雨")
        for index in range(14)
    ]
    policy(w, j.c3, pinned_fact_ids=[item["id"] for item in big])
    refused = prepare_run(w, j.c3, expect=409)["error"]
    assert refused["code"] == "AI_RECALL_PINS_INVALID"  # the old code stays
    plan = refused["details"]["split_plan"]
    assert plan["character_limit"] == 10_000 and plan["item_limit"] == 24
    assert plan["pinned_characters"] > plan["character_limit"]
    assert plan["over_characters"] == plan["pinned_characters"] - plan["character_limit"]
    over = {row["id"] for row in plan["over_budget"]}
    assert over and over <= {item["id"] for item in big}
    batches = plan["batches"]
    assert len(batches) >= 2
    assert sorted(fid for batch in batches for fid in batch["fact_ids"]) == sorted(
        item["id"] for item in big
    )
    assert all(batch["characters"] <= plan["character_limit"] for batch in batches)
    assert plan["unpin_suggestion"] and set(plan["unpin_suggestion"]) <= over
    suggestion = refused["details"]["suggestion"]
    assert "拆" in suggestion and refused["suggested_action"] == suggestion
    shown = preview(w, j.c3)
    assert shown["blocked"] is True and "拆" in shown["problem"]
    assert shown["split_plan"]["batches"] == batches
    assert w.calls == []
