"""Candidate layout, applied text and local draft edits. No storage or model calls."""

import hashlib

from aiwebnovel.ai_writing.application.models import validate_text
from aiwebnovel.ai_writing.chapter_draft_models import (
    MAX_DRAFT_PIECES,
    MAX_SEGMENT_EDIT_CHARACTERS,
    ChapterDraft,
    ChapterDraftConflict,
    ChapterDraftInvalid,
    ChapterDraftQuotaExhausted,
    DraftSegment,
    SegmentAction,
    edit_limit,
    edited_draft_limit,
    has_quota,
    remaining,
    segment_text,
)
from aiwebnovel.ai_writing.errors import InvalidAIInput


def segment_hash(item: DraftSegment) -> str:
    return hashlib.sha256(segment_text(item).encode("utf-8")).hexdigest()


def layout(draft: ChapterDraft) -> list[int]:
    order = draft.segment_order or list(range(len(draft.segments)))
    if sorted(order) != list(range(len(draft.segments))):
        raise ChapterDraftConflict
    return order.copy()


def pending_ids(draft: ChapterDraft) -> list[int]:
    return [i for i in layout(draft) if draft.segments[i].status == "pending"]


def adopted_ids(draft: ChapterDraft) -> list[int]:
    # Non-contiguous adoption can change the visible order (e.g. C, then A+B).
    return [i for receipt in draft.receipts for i in receipt.segment_indexes]


def _prefixes(draft: ChapterDraft) -> dict[int, bytes]:
    """Each later segment was written against the text before it, saved or pending."""
    prefix = hashlib.sha256()
    result = {}
    for index in adopted_ids(draft) + pending_ids(draft):
        result[index] = prefix.digest()
        prefix.update(segment_hash(draft.segments[index]).encode("ascii"))
    return result


def mark_dependencies(before: ChapterDraft, after: ChapterDraft) -> ChapterDraft:
    prior = _prefixes(before)
    current = _prefixes(after)
    updated = [
        item.model_copy(update={"needs_review": True})
        if item.status == "pending"
        and item.index in prior
        and current[item.index] != prior[item.index]
        else item
        for item in after.segments
    ]
    return after.model_copy(update={"segments": updated})


def _clean(text: str | None, limit: int = MAX_SEGMENT_EDIT_CHARACTERS) -> str:
    if text is None:
        raise ChapterDraftInvalid
    try:
        return validate_text(text, limit=limit)
    except InvalidAIInput:
        raise ChapterDraftInvalid from None


def _edit(
    item: DraftSegment, value: str | None, now: str, limit: int = MAX_SEGMENT_EDIT_CHARACTERS
) -> DraftSegment:
    text = _clean(value, limit)
    edited = text != item.text
    return item.model_copy(
        update={
            "edited_text": text if edited else None,
            "edited_characters": sum(not c.isspace() for c in text) if edited else None,
            "edited_at": now if edited else None,
            "needs_review": False,
            "suggestion": None,
            "suggestion_attempt": None,
        }
    )


def change(
    draft: ChapterDraft,
    index: int,
    action: SegmentAction,
    text: str | None,
    split_at: int | None,
    now: str,
) -> ChapterDraft:
    """Edit only pending segments and keep the identities of all previous receipts."""
    if not 0 <= index < len(draft.segments):
        raise ChapterDraftInvalid
    if (action == "split") != (split_at is not None) or (
        text is not None and action not in ("edit", "rewrite")
    ):
        raise ChapterDraftInvalid
    limit = edit_limit(draft)
    pieces = draft.segments.copy()
    item = pieces[index]
    if item.status != ("discarded" if action == "restore" else "pending"):
        raise ChapterDraftInvalid
    if action == "cancel_rewrite":
        if draft.rewrite_index != index:
            raise ChapterDraftConflict
        normal = draft.model_copy(update={"rewrite_index": None, "rewrite_instruction": ""})
        return normal.model_copy(update={"status": "ready" if has_quota(normal) else "exhausted"})
    if draft.rewrite_index is not None:
        raise ChapterDraftConflict
    if any(s.suggestion is not None for s in pieces) and action not in (
        "use_suggestion",
        "dismiss_suggestion",
    ):
        raise ChapterDraftConflict
    order = layout(draft)
    active = pending_ids(draft)
    if action == "rewrite":
        updated = draft.model_copy(
            update={
                "rewrite_index": index,
                "rewrite_instruction": _clean(text, limit) if text is not None else "",
            }
        )
        if not has_quota(updated):
            raise ChapterDraftQuotaExhausted
        return updated.model_copy(update={"status": "ready"})
    if action == "edit":
        pieces[index] = _edit(item, text, now, limit)
    elif action in ("use_suggestion", "dismiss_suggestion"):
        if item.suggestion is None:
            raise ChapterDraftInvalid
        pieces[index] = (
            _edit(item, item.suggestion, now, limit)
            if action == "use_suggestion"
            else item.model_copy(update={"suggestion": None, "suggestion_attempt": None})
        )
    elif action == "reviewed":
        pieces[index] = item.model_copy(update={"needs_review": False})
    elif action == "discard":
        pieces[index] = item.model_copy(update={"status": "discarded", "discarded_at": now})
    elif action == "restore":
        pieces[index] = item.model_copy(
            update={"status": "pending", "discarded_at": None, "needs_review": True}
        )
    elif action == "split":
        if split_at is None or len(pieces) + remaining(draft)[0] >= MAX_DRAFT_PIECES:
            raise ChapterDraftInvalid
        content = segment_text(item)
        left, right = _clean(content[:split_at], limit), _clean(content[split_at:], limit)
        pieces[index] = _edit(item, left, now, limit)
        order.insert(order.index(index) + 1, len(pieces))
        pieces.append(
            DraftSegment(
                index=len(pieces),
                attempt=item.attempt,
                text=right,
                characters=sum(not c.isspace() for c in right),
                model=item.model,
                split_from=index,
            )
        )
    else:
        target = active.index(index) + (-1 if action == "move_up" else 1)
        if not 0 <= target < len(active):
            raise ChapterDraftInvalid
        other = active[target]
        if action == "merge_next":
            pieces[index] = _edit(
                item, segment_text(item) + "\n\n" + segment_text(pieces[other]), now, limit
            )
            pieces[other] = pieces[other].model_copy(
                update={"status": "merged", "merged_into": index}
            )
        else:
            first, second = order.index(index), order.index(other)
            order[first], order[second] = order[second], order[first]
    if sum(len(segment_text(s)) for s in pieces if s.status in ("pending", "adopted")) + remaining(
        draft
    )[1] > edited_draft_limit(draft):
        raise ChapterDraftInvalid
    return mark_dependencies(
        draft, draft.model_copy(update={"segments": pieces, "segment_order": order})
    )
