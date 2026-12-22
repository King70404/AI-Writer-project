"""Single source for chapter draft previews, estimates, request snapshots and sends."""

from aiwebnovel.ai_writing.action_draft import brief_text, system_prompt
from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.ai_writing.application.services import (
    CONTINUE_PROMPT,
    DATA_BOUNDARY,
    REWRITE_PROMPT,
    SCENE_GOAL_PROMPT,
)
from aiwebnovel.ai_writing.chapter_draft_editor import adopted_ids, pending_ids
from aiwebnovel.ai_writing.chapter_draft_models import (
    SEGMENT_MIN_CHARACTERS,
    ChapterDraft,
    DraftMessage,
    DraftRequest,
    segment_text,
    step_upper,
)


def freeze(draft: ChapterDraft, attempt: int) -> DraftRequest:
    """Keep the actual messages. Only the immutable original context is shared."""
    ids = pending_ids(draft)
    target = draft.rewrite_index
    if target is None and draft.mode != "segment":
        prompt = system_prompt(draft, step_upper(draft))
    elif target is None:
        prompt = (
            CONTINUE_PROMPT + "本次任务是章节候选稿:在作者确认的单章范围内，逐段续写当前章节。"
            "只推进紧接本次候选稿之后的下一小段，不要重复已有内容，不要把整章剩余情节压缩在一段内。"
            f"本段必须为{SEGMENT_MIN_CHARACTERS}至{max(SEGMENT_MIN_CHARACTERS, step_upper(draft))}个非空白Unicode字符。"
        )
    else:
        prompt = (
            REWRITE_PROMPT
            + "本次任务是章节候选稿的局部重写。只返回替换目标段的文本，不要复述前后段，不续写。"
            f"遵循作者的篇幅要求，无额外要求时保持原段篇幅，最多{step_upper(draft)}个非空白Unicode字符。"
        )
    if "chapter_plan" in draft.context.included_sources:
        prompt += "章节规划覆盖整章，目标字数指整章而非本次输出。"
    if draft.scene_target is not None:
        prompt += SCENE_GOAL_PROMPT
    messages = [
        DraftMessage(role="system", content=prompt + DATA_BOUNDARY),
        DraftMessage(role="user", content=None),
    ]
    if draft.mode != "segment" and draft.action_brief is not None:
        messages.append(DraftMessage(role="user", content=brief_text(draft.action_brief)))
    adopted = [segment_text(draft.segments[i]) for i in adopted_ids(draft)]
    if adopted:
        messages.append(
            DraftMessage(
                role="user",
                content="已采用正文(按实际写入顺序紧接原正文):\n" + "\n\n".join(adopted),
            )
        )
    messages.append(DraftMessage(role="user", content="额外创作要求:\n" + draft.instruction))
    if target is None:
        pending = "\n\n".join(segment_text(draft.segments[i]) for i in ids)
        messages.append(
            DraftMessage(
                role="user", content="本次候选稿(作者尚未采用,不是正式正文或事实):\n" + pending
            )
        )
    else:
        pos = ids.index(target)
        before = "\n\n".join(segment_text(draft.segments[i]) for i in ids[:pos])
        after = "\n\n".join(segment_text(draft.segments[i]) for i in ids[pos + 1 :])
        messages.extend(
            [
                DraftMessage(role="user", content="本次候选稿(未采用，仅作衔接)· 前段:\n" + before),
                DraftMessage(
                    role="user", content="待改写text:\n" + segment_text(draft.segments[target])
                ),
                DraftMessage(role="user", content="本次候选稿(未采用，仅作衔接)· 后段:\n" + after),
                DraftMessage(role="user", content="本段修改要求:\n" + draft.rewrite_instruction),
            ]
        )
    return DraftRequest(
        attempt=attempt,
        revision_id=draft.current_revision_id,
        rewrite_index=target,
        messages=messages,
    )


def thaw(draft: ChapterDraft, request: DraftRequest) -> tuple[GenerationMessage, ...]:
    return tuple(
        GenerationMessage(
            m.role, m.content if m.content is not None else "小说上下文:\n" + draft.context.text
        )
        for m in request.messages
    )


def messages(draft: ChapterDraft) -> tuple[GenerationMessage, ...]:
    return thaw(draft, freeze(draft, draft.attempts + 1))
