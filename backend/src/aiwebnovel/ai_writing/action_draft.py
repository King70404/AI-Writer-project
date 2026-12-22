"""P2-03 主笔按行动写作: the action brief, the strict reply format, the local self-check
and the read-only chapter status of an action-mode chapter draft.

Nothing here calls a model or writes storage. The drafter's own self-check and the
server's local check are records next to the candidate text; neither replaces an
independent review, and neither ever marks the chapter or a scene finished.
"""

import json
import re
from typing import Any

from aiwebnovel.ai_writing.chapter_draft_editor import layout
from aiwebnovel.ai_writing.chapter_draft_models import ChapterDraft, segment_characters
from aiwebnovel.ai_writing.scene_goal import SceneTargetRecord

SELF_CHECK_NOTE = "自检不代替独立评审"
STATUS_NOTE = "章节状态只读计算:不修改章节编辑状态，不把场景进度标为完成"
UNSTATED = "未说明"

STOP_REASONS = {
    "自然停顿": "natural_pause",
    "场景结束": "scene_end",
    "章末": "chapter_end",
    "篇幅上限": "length_cap",
}
STOP_LABELS = {value: key for key, value in STOP_REASONS.items()}
CHECK_KINDS = {
    "明显重复": "repetition",
    "叙述视角": "point_of_view",
    "行动缺口": "action_gap",
    "提前泄露": "early_reveal",
}
VERDICTS = {"无问题": "ok", "有问题": "issue", "不确定": "uncertain"}
MAX_FIELD = 500
REPEAT_MIN = 8
_ENDS = "。\uff01\uff1f!?\uff1b;…"
_SENTENCE = re.compile(f"[^{_ENDS}\\n]+[{_ENDS}]*")


class ActionReplyInvalid(Exception):
    """The reply is not the strict JSON the drafter was asked for; nothing is retried."""


def _count(text: str) -> int:
    return sum(not character.isspace() for character in text)


def brief(scene: SceneTargetRecord | None) -> dict[str, Any] | None:
    """Freeze the P1-03 scene goal as the drafter's action brief; unrecorded stays unknown."""
    if scene is None:
        return None

    def field(value: str) -> str:
        return value.strip() or "未记录"

    return {
        "scene_id": scene.scene_id,
        "scene_title": scene.title,
        "scene_version": scene.scene_version,
        "goal_recorded": scene.goal_recorded,
        "pov": scene.pov_character_name or "未记录",
        "action_purpose": field(scene.action_purpose),
        "opening_situation": field(scene.opening_situation),
        "end_condition": field(scene.end_condition),
        "forbidden_reveals": [item for item in scene.forbidden_reveals if item.strip()],
        "open_questions": field(scene.open_questions),
        "visible_material": "视角人物可见资料见小说上下文中的选材(P1-04);未入选的资料不得使用",
    }


def brief_text(value: dict[str, Any]) -> str:
    forbidden = "、".join(value["forbidden_reveals"]) or "未记录"
    return (
        "行动简报(发送前冻结，不是正文):\n"
        f"场景: {value['scene_title']}\n"
        f"视角人物: {value['pov']}\n"
        f"行动目的: {value['action_purpose']}\n"
        f"开场局面: {value['opening_situation']}\n"
        f"结束条件: {value['end_condition']}\n"
        f"禁露事项: {forbidden}\n"
        f"未决问题: {value['open_questions']}\n"
        f"可用资料: {value['visible_material']}"
    )


def system_prompt(draft: ChapterDraft, upper: int) -> str:
    low, high = draft.length_min or 1, draft.length_max or upper
    if draft.mode == "unit":
        scope = (
            "本次只写一个完整行动单元:视角人物带着行动目的，从当前局面出发行动、遇到阻力或变化，"
            "写到自然停顿处停下;一场戏可以跨多个单元，不必在本单元写完。"
            f"建议{low}至{high}个非空白Unicode字符，最多{upper}个。"
        )
    else:
        scope = (
            "本次按行动写本章剩余部分，写到章末或自然停顿处停下，不要把后续章节的情节写进来。"
            f"本章目标约{draft.chapter_min}至{draft.chapter_max}个非空白字符;"
            f"本次建议{low}至{high}个，最多{upper}个。"
        )
    return (
        "你是本书主笔。保持已有语言、叙事人称和风格，遵守提供的设定、大纲与角色信息。"
        + scope
        + "只依据视角人物此时能知道、能看见的资料写作，人物不得知道其不可见的信息。"
        "短对话或短场景不需要凑字;低于建议下限时在“偏短原因”里写明。"
        "不要重复已有正文和本次候选稿。"
        "只返回一个JSON对象，不要代码块或解释，字段固定为:"
        '{"正文":"纯文本正文","停顿原因":"自然停顿|场景结束|章末|篇幅上限",'
        '"场景是否继续":true或false,"偏短原因":"字符串或null",'
        '"自检":[{"项目":"明显重复|叙述视角|行动缺口|提前泄露",'
        '"结论":"无问题|有问题|不确定","引文":"正文中的原句或空字符串","说明":"简短说明"}]}。'
        "自检必须四项各一条;引文必须逐字摘自本次正文。"
    )


def _text(value: object, limit: int = MAX_FIELD) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ActionReplyInvalid
    return value.strip()


def local_check(text: str, forbidden: list[str]) -> dict[str, Any]:
    """Server-side check: repeated sentences and literal forbidden reveals, with positions."""
    seen: dict[str, list[int]] = {}
    for match in _SENTENCE.finditer(text):
        sentence = match.group().strip()
        if _count(sentence) >= REPEAT_MIN:
            start = match.start() + (len(match.group()) - len(match.group().lstrip()))
            seen.setdefault(sentence, []).append(start)
    repeats = [
        {"sentence": sentence[:MAX_FIELD], "positions": positions[:20]}
        for sentence, positions in seen.items()
        if len(positions) >= 2
    ][:20]
    hits = []
    for item in forbidden:
        needle = item.strip()
        if not needle:
            continue
        positions = [m.start() for m in re.finditer(re.escape(needle), text)]
        if positions:
            hits.append({"item": needle[:MAX_FIELD], "positions": positions[:20]})
    return {
        "repeats": repeats,
        "forbidden_hits": hits,
        "forbidden_checked": len([item for item in forbidden if item.strip()]),
        "method": f"重复句:同一句(不少于{REPEAT_MIN}个非空白字符)出现两次及以上;"
        "禁露事项:逐字查找，近义改写查不出",
        "note": SELF_CHECK_NOTE,
    }


def parse_reply(
    raw: str, draft: ChapterDraft, upper: int, edit_limit: int
) -> tuple[str, dict[str, Any]]:
    """Read the strict JSON reply; any deviation fails the request with its evidence kept."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ActionReplyInvalid from None
    expected = {"正文", "停顿原因", "场景是否继续", "偏短原因", "自检"}
    if not isinstance(data, dict) or set(data) != expected:
        raise ActionReplyInvalid
    text = data["正文"]
    if not isinstance(text, str) or len(text) > edit_limit:
        raise ActionReplyInvalid
    text = text.strip()
    count = _count(text)
    if not 1 <= count <= upper:
        raise ActionReplyInvalid
    stop = data["停顿原因"]
    if stop not in STOP_REASONS or not isinstance(data["场景是否继续"], bool):
        raise ActionReplyInvalid
    short = data["偏短原因"]
    if short is not None:
        short = _text(short) or None
    items = data["自检"]
    if not isinstance(items, list) or len(items) != len(CHECK_KINDS):
        raise ActionReplyInvalid
    checks = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"项目", "结论", "引文", "说明"}:
            raise ActionReplyInvalid
        if item["项目"] not in CHECK_KINDS or item["结论"] not in VERDICTS:
            raise ActionReplyInvalid
        quote = _text(item["引文"])
        checks.append(
            {
                "kind": CHECK_KINDS[item["项目"]],
                "label": item["项目"],
                "verdict": VERDICTS[item["结论"]],
                "verdict_label": item["结论"],
                "quote": quote,
                # A quote that is not in the text is shown apart, never trusted.
                "quote_found": None if not quote else quote in text,
                "note": _text(item["说明"]),
            }
        )
    if {item["kind"] for item in checks} != set(CHECK_KINDS.values()):
        raise ActionReplyInvalid
    below = draft.length_min is not None and count < draft.length_min
    forbidden = list((draft.action_brief or {}).get("forbidden_reveals") or [])
    record = {
        "stop_reason": STOP_REASONS[stop],
        "stop_label": stop,
        "scene_continues": data["场景是否继续"],
        "below_suggested": below,
        "short_reason": (short or UNSTATED) if below else short,
        "self_check": checks,
        "self_check_note": SELF_CHECK_NOTE,
        "local_check": local_check(text, forbidden),
    }
    return text, record


def chapter_status(draft: ChapterDraft) -> dict[str, Any]:
    """Read-only: short segments do not apply; action drafts are never marked finished."""
    if draft.mode == "segment":
        return {"state": "not_applicable", "label": "不适用(短段路径)", "note": STATUS_NOTE}
    live = [draft.segments[i] for i in layout(draft)]
    live = [item for item in live if item.status in ("pending", "adopted")]
    drafted = sum(segment_characters(item) for item in live)
    base = draft.base_characters
    written = None if base is None else base + drafted
    last = next((item.action for item in reversed(live) if item.action is not None), None)
    low, high = draft.chapter_min, draft.chapter_max
    goal = f"目标 {low}-{high} 字"
    shown = "未知(旧稿未记录正文字数)" if written is None else f"约 {written} 字(含本稿未采用候选)"
    if last is not None and last["stop_reason"] == "chapter_end" and not last["scene_continues"]:
        notes = ["待作者核对，不是完稿"]
        if written is not None and low is not None and written < low:
            notes.append("低于章节目标下限")
        return {
            "state": "drafter_says_end",
            "label": "主笔认为已到章末",
            "written": written,
            "drafted": drafted,
            "detail": f"已写 {shown}，{goal}; " + "，".join(notes),
            "finished": False,
            "note": STATUS_NOTE,
        }
    return {
        "state": "unfinished",
        "label": "章节未写完",
        "written": written,
        "drafted": drafted,
        "detail": f"已写 {shown}，{goal}",
        "finished": False,
        "note": STATUS_NOTE,
    }
