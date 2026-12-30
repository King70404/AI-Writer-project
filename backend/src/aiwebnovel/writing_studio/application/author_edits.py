"""P3-05 learning from the author's edits: local, rule-based and suggestion-only.

When the author adopts a chapter-draft segment they edited, the difference between the
model's candidate and the adopted text is recorded with its location (chapter, segment,
offset in the adopted revision), its scene and its character. Nothing here calls a model:
the diff, the detected patterns and the *proposed* category are plain local rules, and a
proposal is never stored as the author's category.

A reusable preference is only *suggested* when the same kind of choice recurs across at
least ``MIN_SCENES`` independent scenes; each suggestion lists its supporting examples,
its counter-evidence (the opposite choice in the same scope) and its exceptions (similar
edits that do not count, with the reason). A choice concentrated on one character is
suggested at character level first, never book-wide. Edits the author marks as a plot
change or a correction never count toward a style preference.
"""

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Literal

Category = Literal["correction", "plot_change", "character_voice", "pacing", "aesthetic"]
AuthorCategory = Literal[
    "correction", "plot_change", "character_voice", "pacing", "aesthetic", "unspecified"
]
CATEGORIES: tuple[str, ...] = (
    "correction",
    "plot_change",
    "character_voice",
    "pacing",
    "aesthetic",
    "unspecified",
)
CATEGORY_LABELS = {
    "correction": "纠错",
    "plot_change": "剧情改变",
    "character_voice": "角色声音",
    "pacing": "节奏",
    "aesthetic": "审美",
    "unspecified": "暂不说明",
}
STYLE_CATEGORIES = frozenset({"character_voice", "pacing", "aesthetic"})
NON_STYLE_CATEGORIES = frozenset({"correction", "plot_change"})

MIN_SCENES = 3  # A preference needs at least this many independent scenes.
CHARACTER_SHARE = 0.75  # One character holding this share of support -> character level.
MAX_HUNKS = 20
MAX_HUNK_CHARS = 200
CONTEXT_CHARS = 12

PATTERNS: dict[str, dict[str, str]] = {
    "action_over_explanation": {
        "label": "用动作替代解释",
        "opposite": "explanation_added",
        "category": "aesthetic",
        "character_category": "character_voice",
    },
    "shorter_sentences": {
        "label": "把长句改短",
        "opposite": "longer_sentences",
        "category": "pacing",
        "character_category": "pacing",
    },
    "fewer_adverbs": {
        "label": "删去“…地”式修饰",
        "opposite": "more_adverbs",
        "category": "aesthetic",
        "character_category": "character_voice",
    },
}
OPPOSITE_LABELS = {
    "explanation_added": "加回解释",
    "longer_sentences": "把短句改长",
    "more_adverbs": "加上“…地”式修饰",
}

EXPLANATION_CUES = (
    "因为",
    "所以",
    "意识到",
    "明白",
    "知道",
    "觉得",
    "感到",
    "心想",
    "心里",
    "显然",
    "原来",
    "其实",
    "这说明",
    "于是",
)
_SENTENCE_END = re.compile("[\u3002\uff01\uff1f!?\u2026]+[\u201d\u300d\u300f]?")
_ADVERB = re.compile(r"(?:([\u4e00-\u9fff])\1|[\u4e00-\u9fff]{2})地(?=[\u4e00-\u9fff])")
_PUNCT = re.compile(
    "[\\s\uff0c\u3002\uff01\uff1f\u3001\uff1b\uff1a\u201c\u201d\u2018\u2019\u300c\u300d\u300e\u300f\uff08\uff09()\u300a\u300b,.!?;:\\-\u2014\u2026\u00b7]+"
)


def _cues(text: str) -> int:
    return sum(text.count(cue) for cue in EXPLANATION_CUES)


def _adverbs(text: str) -> int:
    return len(_ADVERB.findall(text))


def _sentences(text: str) -> list[str]:
    parts = [part.strip() for part in _SENTENCE_END.split(text)]
    return [part for part in parts if _PUNCT.sub("", part)]


def _avg_sentence(text: str) -> float:
    sentences = _sentences(text)
    if not sentences:
        return 0.0
    return sum(len(_PUNCT.sub("", s)) for s in sentences) / len(sentences)


def _clip(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_HUNK_CHARS:
        return text, False
    return text[:MAX_HUNK_CHARS], True


@dataclass(frozen=True)
class Hunk:
    kind: Literal["replace", "delete", "insert"]
    candidate_start: int
    candidate_end: int
    adopted_start: int
    adopted_end: int
    before: str
    after: str
    context_before: str
    context_after: str
    truncated: bool = False

    def payload(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "candidate_start": self.candidate_start,
            "candidate_end": self.candidate_end,
            "adopted_start": self.adopted_start,
            "adopted_end": self.adopted_end,
            "before": self.before,
            "after": self.after,
            "context_before": self.context_before,
            "context_after": self.context_after,
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class EditAnalysis:
    hunks: tuple[Hunk, ...]
    hunk_count: int
    changed_characters: int
    similarity: float
    features: tuple[str, ...]
    plot_like: bool
    proposed_category: str | None
    proposal_reason: str


def diff(candidate: str, adopted: str) -> tuple[list[Hunk], int, int, float]:
    """Character-level hunks from the candidate to the adopted text (located, clipped)."""
    matcher = SequenceMatcher(None, candidate, adopted, autojunk=False)
    hunks: list[Hunk] = []
    total = 0
    changed = 0
    for i1, i2, j1, j2 in _merged(matcher):
        total += 1
        changed += max(i2 - i1, j2 - j1)
        if len(hunks) >= MAX_HUNKS:
            continue
        before, cut_before = _clip(candidate[i1:i2])
        after, cut_after = _clip(adopted[j1:j2])
        kind: Literal["replace", "delete", "insert"] = (
            "replace" if i1 < i2 and j1 < j2 else ("delete" if i1 < i2 else "insert")
        )
        hunks.append(
            Hunk(
                kind=kind,
                candidate_start=i1,
                candidate_end=i2,
                adopted_start=j1,
                adopted_end=j2,
                before=before,
                after=after,
                context_before=adopted[max(0, j1 - CONTEXT_CHARS) : j1],
                context_after=adopted[j2 : j2 + CONTEXT_CHARS],
                truncated=cut_before or cut_after,
            )
        )
    return hunks, total, changed, round(matcher.ratio(), 4)


def _merged(matcher: SequenceMatcher[str]) -> list[tuple[int, int, int, int]]:
    """Non-equal spans, merging changes separated by fewer than 3 equal characters."""
    spans: list[list[int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if spans and i1 - spans[-1][1] < 3:
            spans[-1][1], spans[-1][3] = i2, j2
        else:
            spans.append([i1, i2, j1, j2])
    return [(a, b, c, d) for a, b, c, d in spans]


def _removed_added(candidate: str, adopted: str) -> tuple[str, str]:
    matcher = SequenceMatcher(None, candidate, adopted, autojunk=False)
    removed: list[str] = []
    added: list[str] = []
    for i1, i2, j1, j2 in _merged(matcher):
        # Widen each change to its clause so a cue split by the diff is still seen.
        removed.append(_clause(candidate, i1, i2))
        added.append(_clause(adopted, j1, j2))
    return "\n".join(removed), "\n".join(added)


def _clause(text: str, start: int, end: int) -> str:
    if start == end:
        return ""
    left = start
    while left > 0 and not _PUNCT.match(text[left - 1]):
        left -= 1
    right = end
    while right < len(text) and not _PUNCT.match(text[right]):
        right += 1
    return text[left:right]


def features(candidate: str, adopted: str) -> tuple[str, ...]:
    """Local, explainable style signals of one edit (both directions)."""
    found: list[str] = []
    removed, added = _removed_added(candidate, adopted)
    removed_cues, added_cues = _cues(removed), _cues(added)
    if removed_cues > added_cues and added_cues == 0 and _cues(adopted) < _cues(candidate):
        found.append("action_over_explanation")
    elif added_cues > removed_cues and _cues(adopted) > _cues(candidate):
        found.append("explanation_added")
    before_avg, after_avg = _avg_sentence(candidate), _avg_sentence(adopted)
    if len(_PUNCT.sub("", candidate)) >= 20 and before_avg and after_avg:
        if after_avg <= before_avg * 0.75 and len(_sentences(adopted)) > len(_sentences(candidate)):
            found.append("shorter_sentences")
        elif after_avg >= before_avg * 1.33 and len(_sentences(adopted)) < len(
            _sentences(candidate)
        ):
            found.append("longer_sentences")
    before_adverbs, after_adverbs = _adverbs(candidate), _adverbs(adopted)
    if after_adverbs < before_adverbs:
        found.append("fewer_adverbs")
    elif after_adverbs > before_adverbs:
        found.append("more_adverbs")
    return tuple(found)


def _plot_like(hunks: Sequence[Hunk]) -> bool:
    """A short content replacement with no style cue reads as a change of what happens."""
    for hunk in hunks:
        if hunk.kind != "replace":
            continue
        before = _PUNCT.sub("", hunk.before)
        after = _PUNCT.sub("", hunk.after)
        if not before or not after or len(before) > 16 or len(after) > 16:
            continue
        if _cues(hunk.before) or _cues(hunk.after):
            continue
        if before in after or after in before:
            continue  # An expansion or a trim of the same words, not a different event.
        if _ADVERB.search(hunk.before) or _ADVERB.search(hunk.after):
            continue
        if len(before) >= 2 or len(after) >= 2:
            return True
    return False


def analyze(candidate: str, adopted: str) -> EditAnalysis:
    hunks, total, changed, similarity = diff(candidate, adopted)
    found = features(candidate, adopted)
    style = [item for item in found if item in PATTERNS]
    plot_like = _plot_like(hunks)
    meaningful = len(_PUNCT.sub("", "".join(h.before + h.after for h in hunks)))
    small = changed <= 3 and changed <= max(1, len(candidate)) * 0.2
    if style:
        proposal = PATTERNS[style[0]]["category"]
        reason = "检测到“" + "”“".join(PATTERNS[s]["label"] for s in style) + "”"
    elif small and not plot_like:
        proposal, reason = "correction", "改动很小(不超过 3 个字)，像是纠错"
    elif plot_like:
        proposal, reason = "plot_change", "替换了一处短内容且无风格信号，像是改了发生的事"
    elif meaningful == 0:
        proposal, reason = "correction", "只改了标点或空白"
    else:
        proposal, reason = None, "本地规则无法判断，请作者说明"
    return EditAnalysis(
        hunks=tuple(hunks),
        hunk_count=total,
        changed_characters=changed,
        similarity=similarity,
        features=found,
        plot_like=plot_like,
        proposed_category=proposal,
        proposal_reason=reason,
    )


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------- suggestions


@dataclass(frozen=True)
class EditFacts:
    """What mining needs from one recorded edit (no text)."""

    id: str
    scene_key: str
    scene_label: str
    character: str | None
    category: str | None  # the author's own choice; ``None`` = never classified
    proposed_category: str | None
    features: tuple[str, ...]
    chapter_id: str
    created_at: str


@dataclass
class Suggestion:
    pattern: str
    label: str
    scope_kind: Literal["character", "book"]
    scope_value: str
    category: str
    support: list[EditFacts]
    counter: list[EditFacts]
    exceptions: list[tuple[EditFacts, str]]
    support_scenes: int
    counter_scenes: int
    reason: str
    fingerprint: str = ""
    unlabeled_support: int = 0
    notes: list[str] = field(default_factory=list)


def counts_as_style(item: EditFacts) -> tuple[bool, str]:
    """Whether an edit may support a style preference, and if not, why."""
    if item.category in NON_STYLE_CATEGORIES:
        return False, f"作者标为“{CATEGORY_LABELS[item.category]}”，不计入风格"
    if item.category in STYLE_CATEGORIES:
        return True, ""
    if item.proposed_category in NON_STYLE_CATEGORIES:
        label = CATEGORY_LABELS[item.proposed_category]
        return False, f"未说明，且本地提议为“{label}”，不计入风格"
    return True, ""


def _scenes(items: Iterable[EditFacts]) -> int:
    return len({item.scene_key for item in items})


def fingerprint(pattern: str, scope_kind: str, scope_value: str, ids: Iterable[str]) -> str:
    material = "|".join([pattern, scope_kind, scope_value, *sorted(ids)])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def mine(edits: Sequence[EditFacts], minimum: int = MIN_SCENES) -> list[Suggestion]:
    """Recurring choices across independent scenes; character level before book level."""
    eligible: list[EditFacts] = []
    excluded: list[tuple[EditFacts, str]] = []
    for item in edits:
        ok, why = counts_as_style(item)
        (eligible.append(item) if ok else excluded.append((item, why)))
    found: list[Suggestion] = []
    for pattern, meta in PATTERNS.items():
        opposite = meta["opposite"]
        support = [item for item in eligible if pattern in item.features]
        if _scenes(support) < minimum:
            continue
        counter_all = [item for item in eligible if opposite in item.features]
        by_character: dict[str, list[EditFacts]] = {}
        for item in support:
            if item.character:
                by_character.setdefault(item.character, []).append(item)
        dominant = max(by_character.items(), key=lambda kv: _scenes(kv[1]), default=None)
        base_exceptions = [(item, why) for item, why in excluded if pattern in item.features]
        if (
            dominant is not None
            and _scenes(dominant[1]) >= minimum
            and _scenes(dominant[1]) / _scenes(support) >= CHARACTER_SHARE
        ):
            name, own = dominant
            scope_counter = [item for item in counter_all if item.character == name]
            others = [item for item in support if item.character != name]
            exceptions = base_exceptions + [
                (item, f"发生在“{item.character or '未关联人物'}”的场景，不在本角色范围")
                for item in others
            ]
            suggestion = Suggestion(
                pattern=pattern,
                label=meta["label"],
                scope_kind="character",
                scope_value=name,
                category=meta["character_category"],
                support=own,
                counter=scope_counter,
                exceptions=exceptions,
                support_scenes=_scenes(own),
                counter_scenes=_scenes(scope_counter),
                reason=(
                    f"“{meta['label']}”集中在“{name}”的 {_scenes(own)} 个独立场景"
                    f"(占全部 {_scenes(support)} 个场景的多数)，先建议角色级偏好，不推广到全书"
                ),
            )
        else:
            suggestion = Suggestion(
                pattern=pattern,
                label=meta["label"],
                scope_kind="book",
                scope_value="",
                category=meta["category"],
                support=support,
                counter=counter_all,
                exceptions=base_exceptions,
                support_scenes=_scenes(support),
                counter_scenes=_scenes(counter_all),
                reason=(
                    f"“{meta['label']}”出现在 {_scenes(support)} 个独立场景，"
                    f"涉及 {len(by_character)} 个已关联人物，未集中在单一角色"
                ),
            )
        if suggestion.counter_scenes >= suggestion.support_scenes:
            continue  # Counter-evidence is as strong as the support: do not suggest.
        if suggestion.counter:
            suggestion.notes.append(
                f"有 {suggestion.counter_scenes} 个场景做了相反选择"
                f"({OPPOSITE_LABELS[opposite]})，请一并查看"
            )
        suggestion.unlabeled_support = sum(item.category is None for item in suggestion.support)
        if suggestion.unlabeled_support:
            suggestion.notes.append(
                f"{suggestion.unlabeled_support} 条支持例作者尚未分类，仅按本地提议计入"
            )
        suggestion.fingerprint = fingerprint(
            pattern,
            suggestion.scope_kind,
            suggestion.scope_value,
            [item.id for item in suggestion.support],
        )
        found.append(suggestion)
    return found
