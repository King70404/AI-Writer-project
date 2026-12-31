/**
 * P4-02 regression: an over-budget fact pin refusal (409 AI_RECALL_PINS_INVALID) carries a
 * split plan in `suggested_action`; every client that shows the refusal appends it, and
 * one without a suggestion keeps the old message unchanged.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../frontend/src/api/errors";
import { aiWorkflowClient } from "../../frontend/src/features/novel-structure/api/ai-workflow";
import {
  ChapterDraftError,
  chapterDraftError,
} from "../../frontend/src/features/novel-structure/api/chapter-draft";
import { materialSelectionClient } from "../../frontend/src/features/novel-structure/api/material-selection";

const chapterId = "chp_01HZX0000000000000000000AA";
const PLAN =
  "固定的事实共 13,500 字，超出召回预算 3,500 字：建议拆为 2 次准备，或取消固定“长设定12”；本次未发送、未产生费用。";

function refusal(suggestion: string | null) {
  return new Response(
    JSON.stringify({
      error: {
        code: "AI_RECALL_PINS_INVALID",
        message: "Pinned recall facts are invalid or exceed the recall budget.",
        suggested_action: suggestion,
        details: suggestion
          ? { suggestion, split_plan: { batches: [], over_characters: 3500 } }
          : {},
        retryable: false,
      },
      request_id: "pins-test",
    }),
    { status: 409, headers: { "Content-Type": "application/json" } },
  );
}

function stub(suggestion: string | null) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation(() => Promise.resolve(refusal(suggestion))),
  );
}

async function message(promise: Promise<unknown>): Promise<string> {
  try {
    await promise;
  } catch (error) {
    return (error as Error).message;
  }
  throw new Error("expected a refusal");
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("over-budget fact pin refusal shows the split plan", () => {
  it("ai workflow appends the plan to the recall refusal", async () => {
    stub(PLAN);
    const text = await message(aiWorkflowClient.list(chapterId));
    expect(text).toContain("超出召回预算");
    expect(text).toContain(`（${PLAN}）`);
    stub(null);
    const plain = await message(aiWorkflowClient.list(chapterId));
    expect(plain).toContain("超出召回预算");
    expect(plain.endsWith("未调用模型。")).toBe(true);
    expect(plain).not.toContain(PLAN);
  });

  it("chapter draft appends the plan and keeps the code", () => {
    const error = chapterDraftError(
      new ApiError({
        status: 409,
        code: "AI_RECALL_PINS_INVALID",
        message: "refused",
        details: {},
        retryable: false,
        suggestedAction: PLAN,
        requestId: null,
      }),
    );
    expect(error).toBeInstanceOf(ChapterDraftError);
    expect(error.message).toContain("请按拆分方案分次准备");
    expect(error.message.endsWith(`（${PLAN}）`)).toBe(true);
    const plain = chapterDraftError(
      new ApiError({
        status: 409,
        code: "AI_RECALL_PINS_INVALID",
        message: "refused",
        details: {},
        retryable: false,
        suggestedAction: null,
        requestId: null,
      }),
    );
    expect(plain.message.endsWith("或取消部分固定。")).toBe(true);
    // Unrelated refusals never pick up a suggestion.
    const other = chapterDraftError(
      new ApiError({
        status: 409,
        code: "AI_BUDGET_REFUSED",
        message: "refused",
        details: {},
        retryable: false,
        suggestedAction: "private suggestion",
        requestId: null,
      }),
    );
    expect(other.message).not.toContain("private suggestion");
  });

  it("material selection appends the plan to the policy refusal", async () => {
    stub(PLAN);
    const text = await message(materialSelectionClient.policy(chapterId));
    expect(text).toContain("固定的事实已失效或超出召回预算");
    expect(text).toContain(`（${PLAN}）`);
    stub(null);
    const plain = await message(materialSelectionClient.policy(chapterId));
    expect(plain).toBe("固定的事实已失效或超出召回预算，请调整后再保存。");
  });
});
