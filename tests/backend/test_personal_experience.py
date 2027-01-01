"""P3-06 scoped personal experience over real migrated SQLite and HTTP (fake transport).

Covers the five scopes and their limits, local exceptions over broad preferences,
conflicts left to the author, the audit of which request used which version, disabling,
rollback, export and deletion (keeping minimal version information), cross-book carry
without original text, homogeneity hints, and the migration. No model is called by the
feature; generation in these tests is served by the workflow fixture's fake provider.
"""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from tests.backend.test_ai_workflow import create_run, generate, workflow
from tests.backend.test_author_edit_learning import EXPLAIN_AFTER, EXPLAIN_BEFORE, record
from tests.backend.test_novel_structure_migration import _run_alembic
from tests.backend.test_transferable_methods import OPERATION, _fields

from aiwebnovel.writing_studio.application.experiences import (
    BLOCK_HEADER,
    Live,
    RequestScope,
    apply,
    source_overlaps,
)
from aiwebnovel.writing_studio.application.homogeneity import ChapterText, observe

__all__ = ["workflow"]

DESCRIPTION = "用人物动作与可见细节呈现情绪和动机，少用直接解释心理原因的分句。"


# ---------------------------------------------------------------------- local rules


def live(id_, scope, value="", stance="prefer", topic="pattern:shorter_sentences", **extra):
    content = {
        "label": extra.pop("label", id_),
        "topic": topic,
        "stance": stance,
        "description": f"{id_} 的描述",
        "scope_kind": scope,
        "scope_value": value,
        "exceptions": extra.pop("exceptions", []),
        "source": {"kind": "author_edit", "id": "x"},
    }
    return Live(
        id_, extra.pop("owner", "p1"), extra.pop("status", "active"), 1, f"v-{id_}", content
    )


def scope(**changes):
    values = {
        "project_id": "p1",
        "chapter_id": "c1",
        "genres": (),
        "characters": frozenset({"老周"}),
        "resolutions": {},
    }
    return RequestScope(**{**values, **changes})


def ids(decisions):
    return sorted(d.item.id for d in decisions)


def test_five_scopes_apply_only_within_their_bounds():
    items = [
        live("once-here", "once", "c1", topic="t1"),
        live("once-there", "once", "c2", topic="t2"),
        live("char-in", "character", "老周", topic="t3"),
        live("char-out", "character", "阿哑", topic="t4"),
        live("book", "book", topic="t5"),
        live("other-book", "book", topic="t6", owner="p2"),
        live("genre", "genre", "悬疑", topic="t7", owner="p2"),
        live("cross", "cross_book", topic="t8", owner="p2"),
        live("off", "book", topic="t9", status="disabled"),
        live("spent", "once", "c1", topic="t10", status="spent"),
    ]
    applied = apply(items, scope())
    assert ids(applied.included) == ["book", "char-in", "cross", "once-here"]
    reasons = {d.item.id: d.excluded for d in applied.excluded}
    assert reasons["once-there"] == "一次范围指定的是其他章节"
    assert reasons["char-out"] == "本章未出现角色「阿哑」"
    assert "other-book" not in reasons and "off" not in reasons  # silent outside own book
    with_genre = apply(items, scope(genres=("悬疑",)))
    assert "genre" in ids(with_genre.included)
    char = next(d for d in applied.included if d.item.id == "char-in")
    assert char.applies_to == "老周"
    assert applied.block.startswith(BLOCK_HEADER)
    assert "只在写角色「老周」的对白与视角段落时遵守" in applied.block
    # Narrower scopes are listed first; facts and this request stay above all of them.
    assert applied.block.index("once-here") < applied.block.index("cross")
    assert "以事实与本次要求为准" in applied.block


def test_local_exceptions_beat_broad_preferences_and_conflicts_wait_for_the_author():
    book = live(
        "短句",
        "book",
        exceptions=[
            {"kind": "chapter", "value": "c9", "note": "回忆章"},
            {"kind": "character", "value": "阿哑", "note": ""},
        ],
    )
    # Chapter exception: dropped only for that chapter; the book style is unchanged elsewhere.
    assert apply([book], scope(chapter_id="c9")).included == []
    assert apply([book], scope(chapter_id="c9")).excluded[0].excluded.startswith("作者例外")
    assert ids(apply([book], scope()).included) == ["短句"]
    noted = apply([book], scope(characters=frozenset({"阿哑"}))).included[0]
    assert noted.notes == ["不适用于角色「阿哑」(作者例外)"]
    # The debater keeps his own voice: a character-level opposite habit wins for him only.
    debater = live("老周长句", "character", "老周", stance="avoid")
    applied = apply([book, debater], scope())
    assert ids(applied.included) == ["短句", "老周长句"]
    broad = next(d for d in applied.included if d.item.id == "短句")
    assert broad.notes == ["不适用于角色「老周」(角色级「老周长句」优先)"]
    assert applied.conflicts == []
    # A narrower whole-chapter habit (once) overrides the book one for that request.
    once = live("本次长句", "once", "c1", stance="avoid")
    applied = apply([book, once], scope())
    assert ids(applied.included) == ["本次长句"]
    # ...but never a character's own habit: "once" then skips that character instead.
    applied = apply([once, live("老周短句", "character", "老周")], scope())
    assert ids(applied.included) == ["本次长句", "老周短句"]
    chapter_wide = next(d for d in applied.included if d.item.id == "本次长句")
    assert chapter_wide.notes == ["不适用于角色「老周」(角色级「老周短句」优先)"]
    # Same level, opposite stance: neither is used until the author chooses.
    other = live("长句", "book", stance="avoid")
    applied = apply([book, other], scope())
    assert applied.included == [] and applied.block == ""
    [conflict] = applied.conflicts
    assert {item["id"] for item in conflict["items"]} == {"短句", "长句"}
    assert "不会自动裁决" in conflict["message"]
    resolved = apply([book, other], scope(resolutions={conflict["key"]: "长句"}))
    assert ids(resolved.included) == ["长句"] and resolved.conflicts == []
    # A decision is tied to the versions it was made for.
    newer = Live("长句", "p1", "active", 2, "v2", other.content)
    assert apply([book, newer], scope(resolutions={conflict["key"]: "长句"})).conflicts


def test_source_overlap_detects_manuscript_runs_without_echoing_them():
    manuscript = "他没有说话，把船票折了两折，塞进妹妹手里。"
    assert source_overlaps("动作代替解释，比如把船票折了两折塞进手里", [manuscript]) == ["source:0"]
    assert source_overlaps("用动作代替心理解释。", [manuscript]) == []


def chapter(n, text):
    return ChapterText(f"c{n}", f"第{n}章", n, text)


def test_homogeneity_hints_cover_phrases_endings_and_voices():
    chapters = [
        chapter(
            n,
            f"第{n}天清晨，他的心猛地一沉。"
            f"老周说:“你听我说，这件事没有那么简单?”"
            f"阿哑说:“你听我说，这件事没有那么简单?”"
            f"老周道:“你听我说，这件事其实很简单?”"
            f"阿哑道:“你听我说，这件事其实很简单?”"
            "就在这时，门外传来了脚步声……",
        )
        for n in range(1, 4)
    ]
    result = observe(chapters, ["老周", "阿哑"])
    hints = result["hints"]
    assert any(
        "心猛地一沉" in h["phrase"] or h["phrase"] in "他的心猛地一沉"
        for h in hints["repeated_phrases"]
    )
    assert hints["chapter_endings"][0]["count"] == 3
    assert hints["chapter_endings"][0]["phrase"].startswith("转折悬念句")
    [blend] = hints["voice_blends"]
    assert set(blend["characters"]) == {"老周", "阿哑"}
    assert result["rewrites"] is False
    distinct = [
        chapter(
            n,
            "老周说:“依我看，诸位不妨先把账目摊开，从头到尾、一笔一笔地算清楚，再谈对错。”"
            "阿哑说:“嗯。”老周说:“倘若有人不服，尽可当面驳我，我自有十条道理等着。”"
            "阿哑说:“走。”老周说:“话说回来，凡事总得讲个来龙去脉，诸位以为如何呢?”"
            "阿哑说:“不。”他关上门。",
        )
        for n in range(1, 4)
    ]
    assert observe(distinct, ["老周", "阿哑"])["hints"]["voice_blends"] == []


# ---------------------------------------------------------------------- HTTP helpers


def api(w, method, path, expect=200, project=None, **payload):
    url = f"/api/v1/projects/{project or w.project}/writing{path}"
    kwargs = {} if method == "get" else {"headers": w.headers, "json": payload}
    response = getattr(w.client, method)(url, **kwargs)
    assert response.status_code == expect, response.text
    return response.json()


def rows(w, sql):
    with closing(sqlite3.connect(w.db)) as connection:
        return connection.execute(sql).fetchall()


def set_content(w, chapter_id, text):
    url = f"/api/v1/chapters/{chapter_id}/content"
    current = w.client.get(url)
    saved = w.client.put(
        url, headers={**w.headers, "If-Match": current.headers["ETag"]}, json={"content": text}
    )
    assert saved.status_code == 200, saved.text


def character(w, name, project=None):
    response = w.client.post(
        f"/api/v1/projects/{project or w.project}/characters",
        headers=w.headers,
        json={"name": name, "role": "", "profile": ""},
    )
    assert response.status_code == 201, response.text


def new_chapter(w, project, position=1):
    volume = w.client.post(
        f"/api/v1/projects/{project}/volumes",
        headers=w.headers,
        json={"title": "卷", "summary": "", "position": 1},
    )
    if volume.status_code != 201:
        listed = w.client.get(f"/api/v1/projects/{project}/volumes").json()
        volume_id = (listed["items"] if isinstance(listed, dict) else listed)[0]["volume_id"]
    else:
        volume_id = volume.json()["volume_id"]
    created = w.client.post(
        f"/api/v1/projects/{project}/volumes/{volume_id}/chapters",
        headers=w.headers,
        json={"title": f"章{position}", "summary": "", "position": position},
    )
    assert created.status_code == 201, created.text
    return created.json()["chapter_id"]


def new_book(w, title="另一本书"):
    project = w.client.post("/api/v1/projects", headers=w.headers, json={"title": title})
    assert project.status_code == 201
    project_id = project.json()["project_id"]
    return project_id, new_chapter(w, project_id)


def run_for(w, chapter_id):
    other = SimpleNamespace(**{**vars(w), "base": f"/api/v1/chapters/{chapter_id}"})
    return create_run(other, max_steps=2, max_output_characters=600)


def manifest_source(run):
    manifest = run["context"]["manifest"]
    if "personal_experience" not in manifest["included_sources"]:
        return None
    return next(s for s in manifest["sources"] if s["source"] == "personal_experience")


def confirmed_preference(w):
    """A P3-05 book-level candidate preference, confirmed by the author."""
    for scene in ("s1", "s2", "s3"):
        record(w, scene, EXPLAIN_BEFORE, EXPLAIN_AFTER)
    [found] = api(w, "get", "/author-edit-suggestions")["suggestions"]
    assert found["scope_kind"] == "book"
    return api(
        w,
        "post",
        "/author-edit-suggestions/decisions",
        201,
        pattern=found["pattern"],
        scope_kind="book",
        scope_value="",
        evidence_fingerprint=found["fingerprint"],
        decision="confirm",
        idempotency_key="confirm-p306",
    )


def experience(w, decision, expect=201, project=None, **changes):
    return api(
        w,
        "post",
        "/personal-experiences",
        expect,
        project=project,
        source_kind="author_edit",
        source_id=decision["id"],
        confirmed=True,
        **changes,
    )


# ---------------------------------------------------------------------- HTTP


def test_effect_audit_disable_rollback_export_and_delete(workflow):
    w = workflow
    decision = confirmed_preference(w)
    # Not in effect until the author puts it into a scope (explicit confirmation).
    assert manifest_source(create_run(w, max_steps=2, max_output_characters=600)) is None
    api(
        w,
        "post",
        "/personal-experiences",
        422,
        source_kind="author_edit",
        source_id=decision["id"],
    )
    item = experience(w, decision)
    assert item["status"] == "active" and item["current"]["scope_kind"] == "book"
    assert item["current"]["description"] == DESCRIPTION and item["current_number"] == 1

    prepared = create_run(w, max_steps=2, max_output_characters=600)
    source = manifest_source(prepared)
    assert source["references"] == [[item["id"], source["references"][0][1]]]
    assert "第1版" in source["reason"] and "本书" in source["reason"]
    generate(w, prepared)
    sent = "".join(message.content for message in w.calls[-1][1])
    assert DESCRIPTION in sent and "以事实与本次要求为准" in sent
    assert "把船票折了两折" not in sent and "妹妹" not in sent  # no edit evidence text
    uses = api(w, "get", "/personal-experience-uses")
    assert uses["total"] == 1 and uses["items"][0]["version_number"] == 1
    assert uses["items"][0]["chapter_id"] == w.chapter
    vote = "/personal-experience-uses/" + uses["items"][0]["id"] + "/feedback"
    saved = api(
        w, "put", vote, expected_version=uses["profile_version"], outcome="harmful", reason="voice"
    )
    assert saved["items"][0]["feedback"] == {"outcome": "harmful", "reason": "voice"}
    api(w, "put", vote, 409, expected_version=uses["profile_version"], outcome="clear")
    cleared = api(w, "put", vote, expected_version=saved["profile_version"], outcome="clear")
    assert cleared["items"][0]["feedback"] is None

    # Disable: new requests no longer carry the old habit; history keeps its use.
    off = api(w, "post", f"/personal-experiences/{item['id']}/disable", expected_version=1)
    assert off["status"] == "disabled"
    assert manifest_source(create_run(w, max_steps=2, max_output_characters=600)) is None
    assert api(w, "get", "/personal-experience-uses")["total"] == 1
    api(w, "post", f"/personal-experiences/{item['id']}/disable", 409, expected_version=2)
    on = api(w, "post", f"/personal-experiences/{item['id']}/enable", expected_version=2)

    # A new version, then a rollback to version 1 (as version 3); history keeps all.
    v2 = api(
        w,
        "post",
        f"/personal-experiences/{item['id']}/versions",
        expected_version=on["version"],
        description="少写心理解释，多写动作。",
    )
    assert v2["current_number"] == 2
    api(
        w,
        "post",
        f"/personal-experiences/{item['id']}/versions",
        409,
        expected_version=on["version"],
        description="过期版本号",
    )
    create_run(w, max_steps=2, max_output_characters=600)  # uses version 2
    back = api(
        w,
        "post",
        f"/personal-experiences/{item['id']}/rollback",
        expected_version=v2["version"],
        to_number=1,
    )
    assert back["current_number"] == 3 and back["current"]["description"] == DESCRIPTION
    assert [v["number"] for v in back["versions"]] == [1, 2, 3]
    assert back["history"][-1]["action"] == "rollback"
    used = api(w, "get", "/personal-experience-uses")["items"]
    assert [u["version_number"] for u in used][:1] == [2]
    create_run(w, max_steps=2, max_output_characters=600)
    assert api(w, "get", "/personal-experience-uses")["items"][0]["version_number"] == 3

    # Export: abstract content and versions only, never evidence text.
    exported = api(w, "get", "/personal-experiences/export")
    assert exported["contains_manuscript_text"] is False
    flat = str(exported)
    assert DESCRIPTION in flat and "船票" not in flat and "妹妹" not in flat

    # Delete: content cleared, minimal version information and uses kept.
    current = api(w, "get", f"/personal-experiences/{item['id']}")
    api(
        w,
        "post",
        f"/personal-experiences/{item['id']}/delete",
        422,
        expected_version=current["version"],
    )
    gone = api(
        w,
        "post",
        f"/personal-experiences/{item['id']}/delete",
        expected_version=current["version"],
        confirmed=True,
    )
    assert gone["status"] == "deleted" and gone["current"] is None
    assert [(v["number"], v["redacted"]) for v in gone["versions"]] == [
        (1, True),
        (2, True),
        (3, True),
    ]
    assert all(len(v["content_sha256"]) == 64 for v in gone["versions"])
    assert manifest_source(create_run(w, max_steps=2, max_output_characters=600)) is None
    history = api(w, "get", "/personal-experience-uses")
    assert history["total"] == 3
    assert history["items"][0]["label"].startswith("(已删除")
    assert rows(
        w, "SELECT COUNT(*) FROM personal_experience_versions WHERE content IS NOT NULL"
    ) == [(0,)]
    assert DESCRIPTION not in str(rows(w, "SELECT * FROM personal_experiences"))
    assert DESCRIPTION not in str(rows(w, "SELECT * FROM personal_experience_uses"))
    assert api(w, "get", "/personal-experiences/export")["items"] == []
    api(
        w,
        "post",
        f"/personal-experiences/{item['id']}/enable",
        409,
        expected_version=gone["version"],
    )
    # Rows are retained and evidence is immutable at the database level too.
    with closing(sqlite3.connect(w.db)) as connection:
        for sql in (
            "DELETE FROM personal_experiences",
            "DELETE FROM personal_experience_versions",
            "DELETE FROM personal_experience_uses",
            "UPDATE personal_experience_uses SET version_number = 9",
            "UPDATE personal_experience_versions SET content = '{}'",
            "UPDATE personal_experience_versions SET number = 7",
            "UPDATE personal_experiences SET status = 'active', version = version + 1",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql)


def test_once_character_genre_and_cross_book_scopes(workflow):
    w = workflow
    decision = confirmed_preference(w)
    character(w, "老周")
    character(w, "阿哑")
    set_content(w, w.chapter, "老周推门进来。雨下个不停。")
    once = experience(
        w, decision, scope_kind="once", scope_value=w.chapter, description="本次只写短句。"
    )
    quiet = experience(
        w,
        decision,
        scope_kind="character",
        scope_value="阿哑",
        description="阿哑少说话，多做动作。",
    )
    loud = experience(
        w,
        decision,
        scope_kind="character",
        scope_value="老周",
        stance="avoid",
        description="老周说话可以绕、可以长。",
    )
    preview = api(w, "get", f"/personal-experiences/applicable?chapter_id={w.chapter}")
    assert {i["id"] for i in preview["included"]} == {once["id"], loud["id"]}
    assert preview["characters"] == ["老周"]
    [excluded] = preview["excluded"]
    assert excluded["id"] == quiet["id"] and excluded["excluded"] == "本章未出现角色「阿哑」"
    assert api(w, "get", "/personal-experience-uses")["total"] == 0  # preview records nothing

    first = manifest_source(create_run(w, max_steps=2, max_output_characters=600))
    assert {ref[0] for ref in first["references"]} == {once["id"], loud["id"]}
    # "Once" is spent after the first request; the character habit stays.
    assert api(w, "get", f"/personal-experiences/{once['id']}")["status"] == "spent"
    second = manifest_source(create_run(w, max_steps=2, max_output_characters=600))
    assert {ref[0] for ref in second["references"]} == {loud["id"]}

    # Another book: book and character scopes do not cross; genre and cross-book do.
    book = experience(w, decision, description="全书偏好短句。")
    other, other_chapter = new_book(w)
    assert manifest_source(run_for(w, other_chapter)) is None
    genre = experience(
        w, decision, scope_kind="genre", scope_value="悬疑", description="悬疑题材多留白。"
    )
    assert manifest_source(run_for(w, other_chapter)) is None
    profile = api(
        w, "put", "/experience-profile", project=other, expected_version=0, genres=["悬疑"]
    )
    assert profile["genres"] == ["悬疑"]
    carried = manifest_source(run_for(w, other_chapter))
    assert [ref[0] for ref in carried["references"]] == [genre["id"]]
    cross = experience(w, decision, scope_kind="cross_book", description="跨书:动作代替解释。")
    listed = api(w, "get", "/personal-experiences", project=other)["items"]
    assert {i["id"] for i in listed} == {genre["id"], cross["id"]}
    assert all(i["carried_in"] and "source" not in i and "history" not in i for i in listed)
    assert book["id"] not in {i["id"] for i in listed}
    # Cross-book carries only abstract text: no edit evidence, no sentence of the book.
    refused = experience(
        w, decision, 422, scope_kind="cross_book", description="像这样:把船票折了两折，塞进手里。"
    )
    assert refused["error"]["code"] == "PERSONAL_EXPERIENCE_CARRIES_TEXT"
    set_content(w, w.chapter, "老周推门进来，雨水顺着斗笠一路淌到门槛。")
    refused = experience(
        w,
        decision,
        422,
        scope_kind="genre",
        scope_value="悬疑",
        description="雨水顺着斗笠一路淌到门槛那样写",
    )
    assert refused["error"]["details"]["reasons"] == ["描述含本书正文原句"]
    # The same description is allowed inside this book only.
    experience(w, decision, scope_kind="book", description="雨水顺着斗笠一路淌到门槛那样写")
    # Deleting is done from the book that owns the experience.
    api(
        w,
        "post",
        f"/personal-experiences/{cross['id']}/delete",
        409,
        project=other,
        expected_version=cross["version"],
        confirmed=True,
    )
    # Methods the author confirmed can take effect too; candidates cannot.
    method = api(w, "post", "/transferable-methods", 201, **_fields())
    api(
        w,
        "post",
        "/personal-experiences",
        422,
        source_kind="method",
        source_id=method["id"],
        confirmed=True,
    )
    method = api(
        w,
        "post",
        f"/transferable-methods/{method['id']}/confirm",
        expected_version=method["version"],
        confirmed=True,
    )
    from_method = api(
        w,
        "post",
        "/personal-experiences",
        201,
        source_kind="method",
        source_id=method["id"],
        confirmed=True,
    )
    assert from_method["current"]["description"] == OPERATION
    assert from_method["current"]["label"] == "误信中的承诺"
    assert from_method["current"]["scope_kind"] == "book"


def test_exceptions_keep_book_style_and_conflicts_need_author_choice(workflow):
    w = workflow
    decision = confirmed_preference(w)
    character(w, "老周")
    set_content(w, w.chapter, "老周说个不停。")
    second = new_chapter(w, w.project, position=2)
    book = experience(w, decision)
    # A chapter exception: only that chapter drops it; the rest of the book is unchanged.
    excepted = api(
        w,
        "post",
        f"/personal-experiences/{book['id']}/versions",
        expected_version=book["version"],
        exceptions=[{"kind": "chapter", "value": w.chapter, "note": "回忆章"}],
    )
    here = api(w, "get", f"/personal-experiences/applicable?chapter_id={w.chapter}")
    assert (
        here["included"] == [] and here["excluded"][0]["excluded"] == "作者例外:本章不适用(回忆章)"
    )
    assert manifest_source(create_run(w, max_steps=2, max_output_characters=600)) is None
    there = api(w, "get", f"/personal-experiences/applicable?chapter_id={second}")
    assert [i["id"] for i in there["included"]] == [book["id"]]
    # Replace it with a character exception: still applies, not to the debater.
    excepted = api(
        w,
        "post",
        f"/personal-experiences/{book['id']}/versions",
        expected_version=excepted["version"],
        exceptions=[{"kind": "character", "value": "老周", "note": "善辩"}],
    )
    source = manifest_source(create_run(w, max_steps=2, max_output_characters=600))
    assert source is not None
    prepared = create_run(w, max_steps=2, max_output_characters=600)
    generate(w, prepared)
    sent = "".join(message.content for message in w.calls[-1][1])
    assert "不适用于角色「老周」(作者例外(善辩))" in sent
    assert "不覆盖角色级习惯与角色自身的说话方式" in sent

    # An opposite habit at the same level: neither is used; the author must choose.
    opposite = experience(w, decision, stance="avoid", description="保留解释性的长句。")
    preview = api(w, "get", f"/personal-experiences/applicable?chapter_id={w.chapter}")
    [conflict] = preview["conflicts"]
    assert preview["included"] == [] and "需作者取舍" in preview["excluded"][0]["excluded"]
    assert manifest_source(create_run(w, max_steps=2, max_output_characters=600)) is None
    api(
        w,
        "post",
        "/personal-experience-conflicts/resolve",
        422,
        expected_version=0,
        chapter_id=w.chapter,
        conflict_key=conflict["key"],
        keep_id="not-in-conflict",
    )
    resolved = api(
        w,
        "post",
        "/personal-experience-conflicts/resolve",
        expected_version=0,
        chapter_id=w.chapter,
        conflict_key=conflict["key"],
        keep_id=opposite["id"],
    )
    assert resolved["resolutions"] == {conflict["key"]: opposite["id"]}
    source = manifest_source(create_run(w, max_steps=2, max_output_characters=600))
    assert [ref[0] for ref in source["references"]] == [opposite["id"]]
    api(
        w,
        "post",
        "/personal-experience-conflicts/resolve",
        409,
        expected_version=1,
        chapter_id=w.chapter,
        conflict_key=conflict["key"],
        keep_id=book["id"],
    )


def test_homogeneity_endpoint_only_hints(workflow):
    w = workflow
    character(w, "老周")
    character(w, "阿哑")
    chapters = [w.chapter, new_chapter(w, w.project, 2), new_chapter(w, w.project, 3)]
    text = (
        "他的心猛地一沉。老周说:“你听我说，这件事没有那么简单?”"
        "阿哑说:“你听我说，这件事没有那么简单?”老周道:“你听我说，这事其实很简单?”"
        "阿哑道:“你听我说，这事其实很简单?”就在这时，门外传来了脚步声……"
    )
    for chapter_id in chapters:
        set_content(w, chapter_id, text)
    result = api(w, "get", "/homogeneity")
    assert result["chapters"] == 3 and result["rewrites"] is False
    assert result["hints"]["repeated_phrases"]
    assert result["hints"]["chapter_endings"][0]["count"] == 3
    assert result["hints"]["voice_blends"][0]["kind"] == "voice_blend"
    assert w.client.get(f"/api/v1/chapters/{w.chapter}/content").json()["content"] == text
    assert w.calls == []


def test_migration_adds_tables_and_triggers_and_refuses_lossy_downgrade(tmp_path):
    path = tmp_path / "experience.sqlite3"

    def objects(kind):
        with closing(sqlite3.connect(path)) as connection:
            return {
                name
                for (name,) in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type=?", (kind,)
                )
            }

    assert _run_alembic(path, "upgrade", "0048_add_author_edit_learning").returncode == 0
    tables, triggers = objects("table"), objects("trigger")
    upgraded = _run_alembic(path, "upgrade", "0049_add_personal_experience_scopes")
    assert upgraded.returncode == 0, upgraded.stderr
    assert objects("table") - tables == {
        "personal_experiences",
        "personal_experience_versions",
        "personal_experience_uses",
        "personal_experience_profiles",
    }
    assert len(objects("trigger") - triggers) == 9
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO personal_experiences VALUES "
            "('e', 'p', 'author_edit', 's', 'book', 'active', 1, 1, '', '', '{}')"
        )
        connection.execute(
            "INSERT INTO personal_experience_versions VALUES ('v', 'e', 1, '', 'h', '{}')"
        )
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE personal_experiences SET source_id = 'x', version = 2")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE personal_experiences SET current_number = 0, version = 2")
        connection.execute("UPDATE personal_experience_versions SET content = NULL")
        connection.execute("UPDATE personal_experiences SET status = 'deleted', version = 2")
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE personal_experiences SET status = 'active', version = 3")
    refused = _run_alembic(path, "downgrade", "0048_add_author_edit_learning")
    assert refused.returncode != 0 and "must be retained" in refused.stderr
    path = tmp_path / "empty.sqlite3"
    assert _run_alembic(path, "upgrade", "0049_add_personal_experience_scopes").returncode == 0
    down = _run_alembic(path, "downgrade", "0048_add_author_edit_learning")
    assert down.returncode == 0, down.stderr
    assert objects("table") == tables and objects("trigger") == triggers
