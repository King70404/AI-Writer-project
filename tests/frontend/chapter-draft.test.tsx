import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { securitySession } from "../../frontend/src/api/security-session";
import {
  chapterDraftClient,
  confirmSegments,
  type DraftConfirmation,
  parseDraft,
  type ChapterDraftClient,
} from "../../frontend/src/features/novel-structure/api/chapter-draft";
import { ChapterDraftPanel } from "../../frontend/src/features/novel-structure/components/ChapterDraftPanel";
import { OPERATION_LABELS } from "../../frontend/src/features/usage/api/usage";
import { allowedAnalysisEstimate } from "./analysis-estimate-support";

const chapterId = "chp_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const baseRevision = "chv_base";
const SEG_A = "甲" + "风".repeat(219);
const SEG_B = "乙" + "风".repeat(219);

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

function segment(index: number, text: string, status = "pending") {
  return {
    index,
    attempt: index + 1,
    text,
    characters: text.length,
    model: "fake",
    status,
    needs_review: false,
    split_from: null,
    suggestion: null,
    adopted_revision_id: status === "adopted" ? "chv_after" : null,
    edited_text: null as string | null,
    edited_characters: null as number | null,
  };
}

function raw(overrides: Record<string, unknown> = {}) {
  return {
    id: "draft-1",
    project_id: "prj_x",
    segment_hashes: ((overrides.segments as unknown[]) ?? []).map(() =>
      "a".repeat(64),
    ),
    segment_order: ((overrides.segments as unknown[]) ?? []).map((_, i) => i),
    requests: [],
    rewrite_index: null,
    rewrite_instruction: "",
    request_context: "",
    chapter_id: chapterId,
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
    max_output_characters: 3000,
    attempts: 0,
    generated_characters: 0,
    remaining_requests: 10,
    remaining_characters: 3000,
    can_send: true,
    base_revision_id: baseRevision,
    current_revision_id: baseRevision,
    included_sources: ["current_chapter"],
    omitted_sources: [],
    context_truncated: false,
    segments: [],
    failures: [],
    receipts: [],
    last_error: null,
    writing_job_id: null,
    created_at: "t",
    updated_at: "t",
    next_request_preview: "[system]\n本次候选稿",
    ...overrides,
  };
}

const ready = parseDraft(raw(), chapterId);
const generated = parseDraft(
  raw({
    version: 4,
    attempts: 2,
    generated_characters: 440,
    remaining_requests: 8,
    remaining_characters: 2560,
    segments: [segment(0, SEG_A), segment(1, SEG_B)],
  }),
  chapterId,
);

function json(body: unknown, status = 200): Response {
  return Response.json(body, { status });
}

function fakeClient(overrides: Partial<ChapterDraftClient> = {}) {
  return {
    list: vi.fn().mockResolvedValue([]),
    get: vi.fn().mockResolvedValue(generated),
    prepare: vi.fn().mockResolvedValue(ready),
    estimate: vi.fn().mockResolvedValue(allowedAnalysisEstimate()),
    send: vi.fn().mockResolvedValue(generated),
    adopt: vi.fn(),
    changeSegment: vi.fn(),
    ...overrides,
  } as unknown as ChapterDraftClient & {
    changeSegment: ReturnType<typeof vi.fn>;
    list: ReturnType<typeof vi.fn>;
    get: ReturnType<typeof vi.fn>;
    prepare: ReturnType<typeof vi.fn>;
    send: ReturnType<typeof vi.fn>;
    adopt: ReturnType<typeof vi.fn>;
    estimate: ReturnType<typeof vi.fn>;
  };
}

describe("chapter draft API", () => {
  it("uses the chapter draft endpoints with CSRF and strict parsing", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() => Promise.resolve(json(raw(), 201)));
    await expect(
      chapterDraftClient.prepare(chapterId, {
        profileId: "default-local",
        instruction: "夜戏",
        maxSegments: 4,
        maxOutputCharacters: 900,
      }),
    ).resolves.toEqual(ready);
    fetcher.mockImplementation(() =>
      Promise.resolve(json(allowedAnalysisEstimate())),
    );
    await chapterDraftClient.estimate(chapterId, ready.id);
    fetcher.mockImplementation(() => Promise.resolve(json(raw())));
    await chapterDraftClient.send(chapterId, ready, 3, false);
    await chapterDraftClient.adopt(
      chapterId,
      confirmSegments(generated, "key-12345678", [0]),
    );
    await chapterDraftClient.adopt(
      chapterId,
      confirmSegments(generated, "key-87654321", [0, 1]),
    );
    const calls = fetcher.mock.calls.map(([url, options]) => [
      options?.method,
      url,
      options?.body ?? null,
    ]);
    const root = `/api/v1/chapters/${chapterId}/ai/drafts`;
    expect(calls).toEqual([
      [
        "POST",
        root,
        JSON.stringify({
          profile_id: "default-local",
          instruction: "夜戏",
          max_segments: 4,
          max_output_characters: 900,
        }),
      ],
      ["GET", `${root}/draft-1/estimate`, null],
      [
        "POST",
        `${root}/draft-1/send`,
        JSON.stringify({
          expected_version: 1,
          cloud_consent: false,
          segments: 3,
        }),
      ],
      [
        "POST",
        `${root}/draft-1/adopt`,
        JSON.stringify(confirmSegments(generated, "key-12345678", [0])),
      ],
      [
        "POST",
        `${root}/draft-1/adopt`,
        JSON.stringify(confirmSegments(generated, "key-87654321", [0, 1])),
      ],
    ]);
    const headers = new Headers(fetcher.mock.calls[0][1]?.headers);
    expect(headers.get("X-CSRF-Token")).toBe("fake-csrf-proof".repeat(3));
  });

  it("rejects foreign or malformed drafts and maps a stale adoption", async () => {
    expect(() => parseDraft(raw(), "chp_other")).toThrow(/无法安全读取/u);
    expect(() =>
      parseDraft(raw({ segments: [segment(1, SEG_A)] }), chapterId),
    ).toThrow();
    expect(() => parseDraft(raw({ status: "done" }), chapterId)).toThrow();
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() =>
      Promise.resolve(
        json(
          {
            error: {
              code: "CHAPTER_DRAFT_STALE",
              message: "changed",
              details: {},
              retryable: false,
              suggested_action: null,
            },
            request_id: "req",
          },
          409,
        ),
      ),
    );
    await expect(
      chapterDraftClient.adopt(
        chapterId,
        confirmSegments(generated, "key-12345678", [0]),
      ),
    ).rejects.toMatchObject({ code: "CHAPTER_DRAFT_STALE" });
    await expect(
      chapterDraftClient.adopt(
        chapterId,
        confirmSegments(generated, "key-12345678", [0]),
      ),
    ).rejects.toThrow(/候选稿已保留/u);
    expect(OPERATION_LABELS.chapter_draft).toBe("章节候选稿");
  });
});

describe("chapter draft panel", () => {
  function renderPanel(
    client: ChapterDraftClient,
    {
      savedRevisionId = baseRevision,
      acceptExternal = vi.fn(async (commit: () => Promise<void>) => {
        await commit();
        return true;
      }),
    } = {},
  ) {
    render(
      <ChapterDraftPanel
        chapterId={chapterId}
        profileId="default-local"
        savedContent="雨😀雨。"
        savedRevisionId={savedRevisionId}
        saved
        acceptExternal={acceptExternal}
        client={client}
      />,
    );
    return acceptExternal;
  }

  it("prepares without sending, then sends only after the estimate allows it", async () => {
    const client = fakeClient();
    renderPanel(client);
    fireEvent.change(screen.getByLabelText("最多请求次数"), {
      target: { value: "4" },
    });
    fireEvent.click(screen.getByRole("button", { name: "准备候选稿" }));
    await screen.findByText(/状态：可以继续生成/u);
    expect(client.prepare).toHaveBeenCalledWith(chapterId, {
      profileId: "default-local",
      instruction: "",
      maxSegments: 4,
      maxOutputCharacters: 3000,
    });
    expect(client.send).not.toHaveBeenCalled();
    const send = await screen.findByRole("button", { name: "确认发送" });
    await waitFor(() => expect(send).toBeEnabled());
    fireEvent.change(screen.getByLabelText("本次生成段数"), {
      target: { value: "2" },
    });
    fireEvent.click(send);
    await waitFor(() =>
      expect(client.send).toHaveBeenCalledWith(chapterId, ready, 2, false),
    );
    expect(await screen.findByText(SEG_A)).toBeInTheDocument();
    expect(screen.getByText(SEG_B)).toBeInTheDocument();
  });

  it("blocks sending when the strict budget refuses", async () => {
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
      get: vi.fn().mockResolvedValue(ready),
      estimate: vi.fn().mockResolvedValue(
        allowedAnalysisEstimate({
          decision: "refused",
          budget_mode: "strict",
        }),
      ),
    });
    renderPanel(client);
    const send = await screen.findByRole("button", { name: "确认发送" });
    await waitFor(() => expect(client.estimate).toHaveBeenCalled());
    expect(send).toBeDisabled();
  });

  it("adopts one selected segment or the whole draft with stable receipts", async () => {
    const adopted = parseDraft(
      raw({
        version: 5,
        current_revision_id: "chv_after",
        segments: [segment(0, SEG_A, "adopted"), segment(1, SEG_B)],
      }),
      chapterId,
    );
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
      adopt: vi.fn().mockImplementation((_: string, c: DraftConfirmation) =>
        Promise.resolve({
          ...adopted,
          receipts: [
            {
              confirmation: c,
              idempotency_key: c.idempotency_key,
              segment_indexes: c.segment_indexes,
              revision_id: "chv_after",
            },
          ],
        }),
      ),
    });
    const accept = renderPanel(client);
    await screen.findByText(SEG_A);
    fireEvent.click(screen.getByLabelText("选择第 1 段"));
    fireEvent.click(screen.getByRole("button", { name: "采用所选段落" }));
    await screen.findByText("已采用，正文已更新。");
    expect(accept).toHaveBeenCalledTimes(1);
    const confirmation = client.adopt.mock.calls[0][1] as DraftConfirmation;
    const key = confirmation.idempotency_key;
    expect(confirmation).toEqual(confirmSegments(generated, key, [0]));
    expect(key).toMatch(/^[A-Za-z0-9_-]{8,}$/u);
  });

  it("keeps the draft and refuses adoption after a hand edit", async () => {
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
    });
    renderPanel(client, { savedRevisionId: "chv_hand_edited" });
    await screen.findByText(SEG_A);
    expect(
      screen.getByText(/正文在候选稿基线之后已被修改，不能采用/u),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "采用全部未采用段落" }),
    ).toBeDisabled();
    expect(screen.queryByRole("button", { name: "确认发送" })).toBeNull();
    expect(client.adopt).not.toHaveBeenCalled();
  });

  it("shows a server stale refusal without losing the draft", async () => {
    const stale = Object.assign(new Error("stale"), {});
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
      adopt: vi.fn().mockRejectedValue(stale),
    });
    renderPanel(client);
    await screen.findByText(SEG_A);
    fireEvent.click(screen.getByRole("button", { name: "采用全部未采用段落" }));
    await screen.findByRole("alert");
    expect(
      (client.adopt.mock.calls[0][1] as DraftConfirmation).segment_indexes,
    ).toEqual([0, 1]);
    expect(screen.getByText(SEG_A)).toBeInTheDocument();
  });

  it("shows failure evidence and offers only an explicit retry", async () => {
    const failed = parseDraft(
      raw({
        status: "failed",
        attempts: 2,
        segments: [segment(0, SEG_A)],
        failures: [
          {
            attempt: 2,
            error: "ChapterDraftOutputInvalid",
            evidence: "太短",
            evidence_truncated: false,
            at: "t",
          },
        ],
        last_error: "ChapterDraftOutputInvalid",
      }),
      chapterId,
    );
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
      get: vi.fn().mockResolvedValue(failed),
    });
    renderPanel(client);
    expect(
      await screen.findByText(/第 2 次请求：模型返回的字数不在本段范围内/u),
    ).toBeInTheDocument();
    expect(screen.getByText("太短")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "确认重试（新的计费请求）" }),
    ).toBeInTheDocument();
    expect(client.send).not.toHaveBeenCalled();
  });
});

describe("chapter draft segment edits", () => {
  const EDITED = "作者把第一段改短了。";
  function renderPanel(client: ChapterDraftClient, draftId?: string) {
    render(
      <ChapterDraftPanel
        chapterId={chapterId}
        profileId="default-local"
        draftId={draftId}
        savedContent="雨😀雨。"
        savedRevisionId={baseRevision}
        saved
        acceptExternal={vi.fn(async (commit: () => Promise<void>) => {
          await commit();
          return true;
        })}
        client={client}
      />,
    );
  }
  function withSegments(...segments: ReturnType<typeof segment>[]) {
    return parseDraft(
      raw({ version: 5, attempts: 2, generated_characters: 440, segments }),
      chapterId,
    );
  }

  it("posts edit, discard and restore to the single segment endpoint", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() =>
      Promise.resolve(
        json(
          raw({
            segments: [
              {
                ...segment(0, SEG_A),
                edited_text: EDITED,
                edited_characters: 10,
              },
              segment(1, SEG_B, "discarded"),
            ],
          }),
        ),
      ),
    );
    const parsed = await chapterDraftClient.changeSegment(
      chapterId,
      generated,
      0,
      "edit",
      EDITED,
    );
    expect(parsed.segments[0]).toMatchObject({
      text: SEG_A,
      edited_text: EDITED,
      edited_characters: 10,
    });
    expect(parsed.segments[1].status).toBe("discarded");
    await chapterDraftClient.changeSegment(chapterId, generated, 1, "discard");
    await chapterDraftClient.changeSegment(chapterId, generated, 1, "restore");
    const root = `/api/v1/chapters/${chapterId}/ai/drafts/draft-1/segments`;
    expect(
      fetcher.mock.calls.map(([url, options]) => [url, options?.body]),
    ).toEqual([
      [
        `${root}/0`,
        JSON.stringify({ expected_version: 4, action: "edit", text: EDITED }),
      ],
      [`${root}/1`, JSON.stringify({ expected_version: 4, action: "discard" })],
      [`${root}/1`, JSON.stringify({ expected_version: 4, action: "restore" })],
    ]);
    const headers = new Headers(fetcher.mock.calls[0][1]?.headers);
    expect(headers.get("X-CSRF-Token")).toBe("fake-csrf-proof".repeat(3));
    expect(() =>
      parseDraft(raw({ segments: [segment(0, SEG_A, "gone")] }), chapterId),
    ).toThrow();
  });

  it("edits a segment without touching the chapter and adopts the edited text", async () => {
    const edited = withSegments(
      { ...segment(0, SEG_A), edited_text: EDITED, edited_characters: 10 },
      segment(1, SEG_B),
    );
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
      changeSegment: vi.fn().mockResolvedValue(edited),
      adopt: vi.fn().mockResolvedValue(edited),
    });
    renderPanel(client);
    await screen.findByText(SEG_A);
    fireEvent.click(screen.getByRole("button", { name: "编辑第 1 段" }));
    const box = screen.getByLabelText("编辑第 1 段");
    expect(box).toHaveValue(SEG_A);
    // A blank edit is refused locally; nothing is sent.
    fireEvent.change(box, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "保存第 1 段修改" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/不能为空/u);
    expect(client.changeSegment).not.toHaveBeenCalled();
    fireEvent.change(box, { target: { value: EDITED } });
    fireEvent.click(screen.getByRole("button", { name: "保存第 1 段修改" }));
    expect(
      await screen.findByText(/第 1 段的修改已保存（正文未改变/u),
    ).toBeInTheDocument();
    expect(client.changeSegment).toHaveBeenCalledWith(
      chapterId,
      generated,
      0,
      "edit",
      EDITED,
    );
    expect(screen.getByText(EDITED)).toBeInTheDocument();
    expect(screen.getByText(/10 字，已编辑；模型原文 220 字/u)).toBeVisible();
    expect(screen.getByText("查看第 1 段模型原文")).toBeInTheDocument();
    expect(client.adopt).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", { name: "恢复第 1 段模型原文" }),
    );
    await waitFor(() =>
      expect(client.changeSegment).toHaveBeenLastCalledWith(
        chapterId,
        edited,
        0,
        "edit",
        SEG_A,
      ),
    );
  });

  it("discards one segment, drops it from the selection and can restore it", async () => {
    const discarded = withSegments(
      segment(0, SEG_A),
      segment(1, SEG_B, "discarded"),
    );
    const restored = withSegments(segment(0, SEG_A), segment(1, SEG_B));
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
      changeSegment: vi
        .fn()
        .mockResolvedValueOnce(discarded)
        .mockResolvedValueOnce(restored),
      adopt: vi.fn().mockResolvedValue(discarded),
    });
    renderPanel(client);
    await screen.findByText(SEG_B);
    fireEvent.click(screen.getByLabelText("选择第 2 段"));
    fireEvent.click(screen.getByRole("button", { name: "丢弃第 2 段" }));
    expect(
      await screen.findByText(/第 2 段已丢弃：不会再发送给模型，也不能采用/u),
    ).toBeInTheDocument();
    expect(client.changeSegment).toHaveBeenCalledWith(
      chapterId,
      generated,
      1,
      "discard",
      undefined,
    );
    expect(screen.queryByLabelText("选择第 2 段")).toBeNull();
    expect(screen.getByRole("button", { name: "采用所选段落" })).toBeDisabled();
    const list = screen.getByRole("list", { name: "已丢弃的段落" });
    expect(list).toHaveTextContent("第 2 段已丢弃（不会再发送，也不能采用）");
    expect(screen.getByText(/已丢弃 1 段/u)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "恢复第 2 段" }));
    expect(
      await screen.findByText("第 2 段已恢复为待采用。"),
    ).toBeInTheDocument();
    expect(client.changeSegment).toHaveBeenLastCalledWith(
      chapterId,
      discarded,
      1,
      "restore",
      undefined,
    );
    expect(screen.getByLabelText("选择第 2 段")).toBeInTheDocument();
  });

  it("reloads the draft when a segment change is refused", async () => {
    const client = fakeClient({
      list: vi.fn().mockResolvedValue([{ id: "draft-1" }]),
      changeSegment: vi.fn().mockRejectedValue(new Error("conflict")),
    });
    renderPanel(client);
    await screen.findByText(SEG_A);
    fireEvent.click(screen.getByRole("button", { name: "丢弃第 1 段" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(client.get).toHaveBeenCalledTimes(2);
    expect(screen.getByText(SEG_A)).toBeInTheDocument();
  });

  it("opens the writing job's own draft instead of the newest one", async () => {
    const client = fakeClient({
      list: vi
        .fn()
        .mockResolvedValue([{ id: "draft-newer" }, { id: "draft-1" }]),
    });
    renderPanel(client, "draft-1");
    await screen.findByText(SEG_A);
    expect(client.get).toHaveBeenCalledWith(chapterId, "draft-1");
  });
});
