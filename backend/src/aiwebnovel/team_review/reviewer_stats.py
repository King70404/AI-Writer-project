"""P2-04 local, deterministic structure statistics for the language and narrative role.

These are clues only: repeated sentences and where they are, repeated sentence openings,
frequent four-character phrases, sentences repeated from the previous chapter and counts
of explanatory words. Nothing here calls a model, scores the draft or decides anything.
"""

import re
from collections import Counter

SENTENCE = re.compile("[^。\uff01\uff1f!?…\n]+[。\uff01\uff1f!?…]*")
NON_WORD = re.compile(r"[\s\W_]+")
EXPLANATORY = ("因为", "所以", "其实", "显然", "意味着", "也就是说", "换句话说", "原来", "不由得")
MAX_LINES = 40
NOTE = (
    "以下为本地确定性结构统计，只作线索: 重复不一定是问题(刻意反复可保留)，"
    "不能单独作为确定冲突的依据。"
)


def sentences(text: str) -> list[str]:
    return [item.strip() for item in SENTENCE.findall(text) if len(item.strip()) >= 4]


def structure_stats(text: str, previous: str = "") -> list[dict[str, str | int]]:
    """Clue lines as ``{"kind", "text", "count"}``; kinds are stable identifiers."""
    lines: list[dict[str, str | int]] = []
    items = sentences(text)
    for sentence, count in Counter(items).most_common():
        if count < 2:
            break
        lines.append({"kind": "repeated_sentence", "text": sentence, "count": count})
    openings = Counter(item[:2] for item in items if len(NON_WORD.sub("", item[:2])) == 2)
    for opening, count in openings.most_common(5):
        if count < 3:
            break
        lines.append({"kind": "repeated_opening", "text": opening, "count": count})
    plain = NON_WORD.sub("", text)
    grams = Counter(plain[index : index + 4] for index in range(max(0, len(plain) - 3)))
    repeated = {line["text"] for line in lines if line["kind"] == "repeated_sentence"}
    for gram, count in grams.most_common(30):
        if count < 4:
            break
        if any(gram in str(sentence) for sentence in repeated):
            continue
        lines.append({"kind": "frequent_phrase", "text": gram, "count": count})
        if sum(line["kind"] == "frequent_phrase" for line in lines) >= 8:
            break
    earlier = set(sentences(previous))
    for sentence in dict.fromkeys(items):
        if sentence in earlier:
            lines.append(
                {
                    "kind": "previous_chapter_sentence",
                    "text": sentence,
                    "count": items.count(sentence),
                }
            )
    for word in EXPLANATORY:
        count = text.count(word)
        if count:
            lines.append({"kind": "explanatory_word", "text": word, "count": count})
    return lines[:MAX_LINES]


STATS_LABELS = {
    "repeated_sentence": "重复句",
    "repeated_opening": "句首重复",
    "frequent_phrase": "高频词组",
    "previous_chapter_sentence": "与上章重复的句子",
    "explanatory_word": "解释性词语",
}
