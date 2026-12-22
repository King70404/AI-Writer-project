import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { securitySession } from "../../frontend/src/api/security-session";
import {
  chapterDraftClient,
  parseDraft,
  type ChapterDraftClient,
} from "../../frontend/src/features/novel-structure/api/chapter-draft";
import { ChapterDraftPanel } from "../../frontend/src/features/novel-structure/components/ChapterDraftPanel";
import { OPERATION_LABELS } from "../../frontend/src/features/usage/api/usage";
import { allowedAnalysisEstimate } from "./analysis-estimate-support";

const chapterId = "chp_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const revision = "chv_base";
const UNIT = "她把船票攥得发皱了。" + "风".repeat(40);

beforeEach(() => {
  vi.spyOn(securitySession, "getValidSession").mockResolvedValue({
    csrfToken: "fake-csrf-proof".repeat(3),
    expiresAtMilliseconds: Date.now() + 60_000,
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  securitySession.clear();
});

const action = {
  stop_reason: "chapter_end",
  stop_label: "章末",
  scene_continues: false,
  below_suggested: true,
  short_reason: "未说明",
  self_check: [
    {
      kind: "action_gap",
      label: "行动缺口",
      verdict: "uncertain",
      verdict_label: "不确定",
      quote: "正文里没有这句",
      quote_found: false,
      note: "存疑",
    },
  ],
  self_check_note: "自检不代替独立评审",
  local_check: {
    repeats: [],
    forbidden_hits: [{ item: "父亲仍在世", positions: [12] }],
    forbidden_checked: 1,
    method: "逐字查找",
    note: "自检不代替独立评审",
  },
};

function raw(overrides: Record<string, unknown> = {}) {
  const segments = (overrides.segments as unknown[]) ?? [];
  return {
    id: "draft-1",
    project_id: "prj_x",
    chapter_id: chapterId,
    segment_hashes: segments.map(() => "a".repeat(64)),
    segment_order: segments.map((_, i) => i),
    requests: [],
    rewrite_index: null,
    rewrite_instruction: "",
    request_context: "",
    version: 1,
    status: "ready",
    model: {
      id: "default-local",
      name: "本机模型",
      kind: "local",
      base_url: "http://127.0.0.1:1",
      model: "fake",
      max_output_tokens: 100,
    },
    instruction: "",
    max_segments: 10,
    max_output_characters: 20000,
    attempts: 0,
    generated_characters: 0,
    remaining_requests: 10,
    remaining_characters: 20000,
    can_send: true,
    base_revision_id: revision,
    current_revision_id: revision,
    included_sources: ["current_chapter"],
    omitted_sources: [],
    segments: [],
    failures: [],
    receipts: [],
    last_error: null,
    writing_job_id: null,
    next_request_preview: "[system]\n行动简报",
    mode: "unit",
    length_min: 500,
    length_max: 1000,
    length_cap: 2000,
    chapter_min: 2000,
    chapter_max: 3000,
    team_task_id: null,
    review_target_id: null,
    chapter_status: {
      state: "unfinished",
      label: "章节未写完",
      detail: "已写约 0 字，目标 2000-3000 字",
      finished: false,
      note: "章节状态只读计算",
    },
    ...overrides,
  };
}

const unit = {
  index: 0,
  attempt: 1,
  text: UNIT,
  characters: UNIT.length,
  model: "fake",
  status: "pending",
  adopted_revision_id: null,
  edited_text: null,
  edited_characters: null,
  needs_review: false,
  split_from: null,
  suggestion: null,
  action,
};

describe("P2-03 action drafts", () => {
  it("parses action modes, records and the read-only chapter status strictly", () => {
    const draft = parseDraft(
      raw({
        segments: [unit],
        chapter_status: { ...raw().chapter_status, state: "drafter_says_end" },
      }),
      chapterId,
    );
    expect(draft.mode).toBe("unit");
    expect(draft.segments[0].action?.stop_label).toBe("章末");
    expect(draft.segments[0].action?.self_check[0].quote_found).toBe(false);
    expect(draft.chapter_status?.state).toBe("drafter_says_end");
    // Drafts saved before P2-03 read back as the short-segment path.
    const legacy = raw();
    for (const key of ["mode", "length_min", "chapter_status", "team_task_id"])
      delete (legacy as Record<string, unknown>)[key];
    const old = parseDraft(legacy, chapterId);
    expect(old.mode).toBe("segment");
    expect(old.chapter_status).toBeNull();
    // A chapter status claiming "finished" is never accepted.
    expect(() =>
      parseDraft(
        raw({ chapter_status: { ...raw().chapter_status, finished: true } }),
        chapterId,
      ),
    ).toThrow();
    expect(OPERATION_LABELS.action_draft).toBe("主笔按行动写作");
  });

  it("sends the mode and lengths, never the short-segment total", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValue(Response.json(raw(), { status: 201 }));
    vi.stubGlobal("fetch", fetcher);
    await chapterDraftClient.prepare(chapterId, {
      profileId: "default-local",
      instruction: "",
      maxSegments: 3,
      mode: "chapter",
      lengthCap: 6000,
    });
    const [, init] = fetcher.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      profile_id: "default-local",
      instruction: "",
      max_segments: 3,
      mode: "chapter",
      length_cap: 6000,
    });
  });

  it("prepares an action unit and shows stop reason, self-check evidence and status", async () => {
    const ready = parseDraft(raw(), chapterId);
    const sent = parseDraft(
      raw({
        version: 3,
        attempts: 1,
        segments: [unit],
        chapter_status: {
          state: "drafter_says_end",
          label: "主笔认为已到章末",
          detail: "待作者核对，不是完稿，低于章节目标下限",
          finished: false,
          note: "章节状态只读计算",
        },
      }),
      chapterId,
    );
    const client = {
      list: vi.fn().mockResolvedValue([]),
      get: vi.fn().mockResolvedValue(sent),
      prepare: vi.fn().mockResolvedValue(ready),
      estimate: vi.fn().mockResolvedValue(allowedAnalysisEstimate()),
      send: vi.fn().mockResolvedValue(sent),
      adopt: vi.fn(),
      changeSegment: vi.fn(),
    } as unknown as ChapterDraftClient & {
      prepare: ReturnType<typeof vi.fn>;
      send: ReturnType<typeof vi.fn>;
    };
    render(
      <ChapterDraftPanel
        chapterId={chapterId}
        profileId="default-local"
        savedContent="雨。"
        savedRevisionId={revision}
        saved
        acceptExternal={vi.fn(async (commit: () => Promise<void>) => {
          await commit();
          return true;
        })}
        client={client}
      />,
    );
    fireEvent.change(screen.getByLabelText("写法"), {
      target: { value: "unit" },
    });
    fireEvent.change(screen.getByLabelText("建议上限"), {
      target: { value: "800" },
    });
    fireEvent.click(screen.getByRole("button", { name: "准备候选稿" }));
    await screen.findByText(/章节状态：章节未写完/u);
    expect(client.prepare).toHaveBeenCalledWith(chapterId, {
      profileId: "default-local",
      instruction: "",
      maxSegments: 10,
      mode: "unit",
      lengthMin: undefined,
      lengthMax: 800,
      lengthCap: undefined,
      chapterMin: undefined,
      chapterMax: undefined,
    });
    const send = await screen.findByRole("button", { name: "确认发送" });
    await waitFor(() => expect(send).toBeEnabled());
    fireEvent.click(send);
    expect(await screen.findByText(UNIT)).toBeInTheDocument();
    const record = screen.getByLabelText("主笔停顿与自检");
    expect(record.textContent).toContain("停顿原因：章末");
    expect(record.textContent).toContain("本场已结束");
    expect(record.textContent).toContain("主笔说明：未说明");
    expect(record.textContent).toContain("引文在正文中找不到");
    expect(record.textContent).toContain("命中禁露事项");
    expect(record.textContent).toContain("自检不代替独立评审");
    const status = screen.getByLabelText("章节状态").textContent ?? "";
    expect(status).toContain("主笔认为已到章末");
    expect(status).toContain("不是完稿");
  });
});
