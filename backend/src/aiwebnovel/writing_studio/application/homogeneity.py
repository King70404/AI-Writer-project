"""P3-06 homogeneity hints: local statistics only, never a rewrite and never a model.

Three observations over the book's adopted chapter text:

* ``repeated_phrase`` / ``sentence_template``: the same n-gram, or the same sentence
  opening, recurring across several chapters;
* ``chapter_ending``: many chapters closing on the same ending pattern;
* ``voice_blend``: two characters whose attributed dialogue looks statistically close.

Each hint names where it was seen (chapter ids, counts and short excerpts of the book's
own text) and is only a prompt for the author to look; nothing is changed.
"""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

Payload = dict[str, Any]

NGRAM = 6
MIN_CHAPTERS = 3
TEMPLATE_PREFIX = 4
MIN_TEMPLATE_SENTENCES = 4
ENDING_SHARE = 0.5
MIN_LINES = 3
VOICE_SIMILARITY = 0.8
MAX_HINTS = 8
EXCERPT = 24

_PUNCT = "，。\uff01\uff1f、\uff1b\uff1a“”\u2018\u2019\uff08\uff09《》…—,.!?;:\"'()\n\r\t "
_SENTENCE = re.compile(r"[^。\uff01\uff1f!?…\n]+[。\uff01\uff1f!?…]*")
_QUOTE = re.compile(r"“([^”]{1,300})”")
CLIFF_WORDS = ("就在这时", "没想到", "殊不知", "然而", "突然", "下一刻", "谁也没有想到")


@dataclass(frozen=True, slots=True)
class ChapterText:
    chapter_id: str
    title: str
    position: int
    content: str


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(text) if s.strip()]


def _bare(text: str) -> str:
    return "".join(ch for ch in text if ch not in _PUNCT)


def _excerpt(text: str) -> str:
    text = text.strip()
    return text if len(text) <= EXCERPT else text[:EXCERPT] + "…"


def repeated_phrases(chapters: Sequence[ChapterText], names: Sequence[str]) -> list[Payload]:
    def grams(bare: str) -> list[str]:
        return [bare[i : i + NGRAM] for i in range(len(bare) - NGRAM + 1)]

    where: dict[str, set[str]] = defaultdict(set)
    bares = {c.chapter_id: _bare(c.content) for c in chapters}
    for chapter_id, bare in bares.items():
        for gram in grams(bare):
            if not any(name and name in gram for name in names):  # Names repeat by nature.
                where[gram].add(chapter_id)
    repeated = {gram for gram, ids in where.items() if len(ids) >= MIN_CHAPTERS}
    # Join overlapping repeated windows into the longest repeated phrase.
    phrases: dict[str, set[str]] = defaultdict(set)
    total: Counter[str] = Counter()
    for chapter_id, bare in bares.items():
        windows = grams(bare)
        i = 0
        while i < len(windows):
            if windows[i] not in repeated:
                i += 1
                continue
            j = i
            while j + 1 < len(windows) and windows[j + 1] in repeated:
                j += 1
            phrase = bare[i : j + NGRAM]
            phrases[phrase].add(chapter_id)
            total[phrase] += 1
            i = j + 1
    hints: list[Payload] = []
    for phrase in sorted(phrases, key=lambda p: (-len(phrases[p]), -len(p), p)):
        if len(phrases[phrase]) < MIN_CHAPTERS:
            continue
        hints.append(
            {
                "kind": "repeated_phrase",
                "label": "跨章重复短语",
                "phrase": phrase,
                "chapters": sorted(phrases[phrase]),
                "count": total[phrase],
                "message": f"“{phrase}”在 {len(phrases[phrase])} 章中出现 {total[phrase]} 次，"
                "可留意是否成了固定句式。",
            }
        )
        if len(hints) >= MAX_HINTS:
            break
    return hints


def sentence_templates(chapters: Sequence[ChapterText]) -> list[Payload]:
    where: dict[str, set[str]] = defaultdict(set)
    examples: dict[str, list[str]] = defaultdict(list)
    for chapter in chapters:
        for sentence in sentences(chapter.content):
            bare = _bare(sentence)
            if len(bare) < 8:
                continue
            key = bare[:TEMPLATE_PREFIX]
            where[key].add(chapter.chapter_id)
            examples[key].append(sentence)
    hints = []
    for key in sorted(where, key=lambda k: (-len(examples[k]), k)):
        if len(where[key]) < MIN_CHAPTERS or len(examples[key]) < MIN_TEMPLATE_SENTENCES:
            continue
        hints.append(
            {
                "kind": "sentence_template",
                "label": "固定句式开头",
                "phrase": key + "…",
                "chapters": sorted(where[key]),
                "count": len(examples[key]),
                "examples": [_excerpt(s) for s in examples[key][:3]],
                "message": f"以“{key}”开头的句子在 {len(where[key])} 章中共 "
                f"{len(examples[key])} 句。",
            }
        )
        if len(hints) >= MAX_HINTS:
            break
    return hints


def ending_kind(sentence: str) -> str:
    bare = sentence.strip()
    if any(word in bare for word in CLIFF_WORDS):
        return "cliffhanger_turn"
    if bare.endswith(("\uff1f", "?", "\uff1f”")):
        return "question"
    if bare.endswith(("……", "…", "……”")):
        return "ellipsis"
    if bare.endswith(("\uff01", "!", "\uff01”")):
        return "exclamation"
    return "plain"


ENDING_LABELS = {
    "cliffhanger_turn": "转折悬念句(“就在这时/没想到/然而…”)",
    "question": "问句收尾",
    "ellipsis": "省略号收尾",
    "exclamation": "感叹句收尾",
}


def chapter_endings(chapters: Sequence[ChapterText]) -> list[Payload]:
    endings: dict[str, list[tuple[str, str]]] = defaultdict(list)
    counted = 0
    for chapter in chapters:
        found = sentences(chapter.content)
        if not found:
            continue
        counted += 1
        last = found[-1]
        endings[ending_kind(last)].append((chapter.chapter_id, last))
    hints = []
    for kind, items in endings.items():
        if kind == "plain" or len(items) < MIN_CHAPTERS or len(items) / counted < ENDING_SHARE:
            continue
        hints.append(
            {
                "kind": "chapter_ending",
                "label": "章尾套路",
                "phrase": ENDING_LABELS[kind],
                "chapters": [chapter for chapter, _ in items],
                "count": len(items),
                "examples": [_excerpt(text) for _, text in items[:3]],
                "message": f"{counted} 章中有 {len(items)} 章以{ENDING_LABELS[kind]}结束。",
            }
        )
    return hints


def attributed_lines(text: str, names: Sequence[str]) -> dict[str, list[str]]:
    """Dialogue attributed to the nearest character name just before or after a quote."""
    lines: dict[str, list[str]] = defaultdict(list)
    for match in _QUOTE.finditer(text):
        before = text[max(0, match.start() - 16) : match.start()]
        after = text[match.end() : match.end() + 8]
        speaker = None
        best = -1
        for name in names:
            position = before.rfind(name)
            if position > best:
                best, speaker = position, name
        if speaker is None:
            for name in names:
                if after.startswith(name) or after[:4].find(name) >= 0:
                    speaker = name
                    break
        if speaker is not None:
            lines[speaker].append(match.group(1))
    return lines


def _profile(lines: Sequence[str]) -> tuple[Counter[str], list[float]]:
    grams: Counter[str] = Counter()
    for line in lines:
        bare = _bare(line)
        grams.update(bare[i : i + 2] for i in range(len(bare) - 1))
    joined = "".join(lines)
    count = len(lines) or 1
    style = [
        min(sum(len(_bare(x)) for x in lines) / count / 30, 1.0),
        joined.count("\uff1f") / count,
        joined.count("\uff01") / count,
        joined.count("…") / count / 2,
        joined.count("，") / count / 3,
    ]
    return grams, style


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    dot = sum(a[k] * b[k] for k in a.keys() & b.keys())
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


def voice_blends(chapters: Sequence[ChapterText], names: Sequence[str]) -> list[Payload]:
    lines: dict[str, list[str]] = defaultdict(list)
    for chapter in chapters:
        for name, said in attributed_lines(chapter.content, names).items():
            lines[name].extend(said)
    speakers = sorted(name for name, said in lines.items() if len(said) >= MIN_LINES)
    profiles = {name: _profile(lines[name]) for name in speakers}
    hints = []
    for index, a in enumerate(speakers):
        for b in speakers[index + 1 :]:
            words = _cosine(profiles[a][0], profiles[b][0])
            gap = sum(abs(x - y) for x, y in zip(profiles[a][1], profiles[b][1], strict=True))
            score = round(words * max(0.0, 1 - gap / 2), 3)
            if score < VOICE_SIMILARITY:
                continue
            hints.append(
                {
                    "kind": "voice_blend",
                    "label": "角色声音混同",
                    "phrase": f"{a} / {b}",
                    "characters": [a, b],
                    "similarity": score,
                    "lines": {a: len(lines[a]), b: len(lines[b])},
                    "examples": {a: _excerpt(lines[a][0]), b: _excerpt(lines[b][0])},
                    "message": f"「{a}」与「{b}」的对白在用词、句长和语气符号上很接近"
                    f"(相似度 {score})，可检查两人是否各有说话方式。",
                }
            )
    return hints


def observe(chapters: Sequence[ChapterText], names: Sequence[str]) -> Payload:
    names = sorted({n for n in names if n}, key=len, reverse=True)
    written = [c for c in chapters if c.content.strip()]
    hints = {
        "repeated_phrases": repeated_phrases(written, names),
        "sentence_templates": sentence_templates(written),
        "chapter_endings": chapter_endings(written),
        "voice_blends": voice_blends(written, names),
    }
    return {
        "chapters": len(written),
        "characters": len(names),
        "hints": hints,
        "total": sum(len(v) for v in hints.values()),
        "rules": {
            "ngram": NGRAM,
            "min_chapters": MIN_CHAPTERS,
            "ending_share": ENDING_SHARE,
            "min_lines": MIN_LINES,
            "voice_similarity": VOICE_SIMILARITY,
        },
        "rewrites": False,
        "note": "只做本地统计提示，不会自动改写正文，是否修改由作者决定。",
    }
