import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../frontend/src/api/errors";
import { securitySession } from "../../frontend/src/api/security-session";
import {
  adoptable,
  closureReviewClient,
  closureReviewError,
  parseClosure,
  parseImpact,
  parseSummaries,
  type ClosureReviewClient,
} from "../../frontend/src/features/story-control/api/closureReview";
import type { ArcPlan } from "../../frontend/src/features/story-control/api/storyControl";
import {
  ClosureReviewPanel,
  ClosureReviewSection,
} from "../../frontend/src/features/story-control/components/ClosureReviewPanel";
import { allowedAnalysisEstimate } from "./analysis-estimate-support";

const projectId = "prj_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const chapter = "chp_one";
const later = "chp_three";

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

const plan: ArcPlan = {
  project_id: projectId,
  goals: [],
  volumes: [{ volume_id: "vol_1", title: "第一卷", position: 1 }],
  chapters: [
    {
      chapter_id: chapter,
      volume_id: "vol_1",
      title: "渡口",
      volume_position: 1,
      position: 1,
      revision_id: "rev_one",
    },
    {
      chapter_id: later,
      volume_id: "vol_1",
      title: "对质",
      volume_position: 1,
      position: 3,
      revision_id: "rev_three",
    },
  ],
  characters: [{ character_id: "chr_hero", name: "林舟" }],
};

function rawClosure(overrides: Record<string, unknown> = {}) {
  return {
    id: "cls_1",
    project_id: projectId,
    version: 1,
    scope: "chapter",
    status: "ready",
    attempts: 0,
    model_name: "本机模型",
    model_kind: "local",
    author_request: "",
    chapter_id: chapter,
    chapter_title: "渡口",
    revision_id: "rev_one",
    range_start: 0,
    range_end: 40,
    characters_count: 40,
    scenes: [],
    volume_id: null,
    target_title: "",
    children: [],
    gaps: [],
    stale: false,
    notes: [],
    cards: [],
    error: null,
    evidence: null,
    evidence_truncated: false,
    request_preview: "[system]\n收场\n\n[user]\n正文",
    created_at: "2026-12-20T08:00:00+00:00",
    updated_at: "2026-12-20T08:00:00+00:00",
    ...overrides,
  };
}

const location = {
  chapter_id: chapter,
  offset: 15,
  paragraph: 2,
  occurrences: 1,
  excerpt: "…二当家收下船契…",
};
const completedCards = [
  {
    key: "change:0",
    kind: "event",
    card: { kind: "event", title: "二当家收下船契", quote: "二当家收下船契" },
    original: {},
    edited: false,
    location,
    issues: [],
    receipt: null,
  },
  {
    key: "change:1",
    kind: "relation",
    card: { kind: "relation", title: "信任", detail: "不再信任" },
    original: {},
    edited: false,
    location,
    issues: [{ code: "conflict", detail: "现有记录「信任:信任林舟」仍未结束" }],
    receipt: null,
  },
  {
    key: "change:2",
    kind: "foreshadow",
    card: { kind: "foreshadow", title: "编造的伏笔" },
    original: {},
    edited: false,
    location: null,
    issues: [{ code: "quote_not_found", detail: "引文在选定正文中找不到" }],
    receipt: null,
  },
  {
    key: "chapter_summary",
    kind: "chapter_summary",
    card: { text: "船契易手。" },
    original: { text: "船契易手。" },
    edited: false,
    location: null,
    issues: [],
    receipt: null,
  },
];
const completedRaw = rawClosure({
  version: 2,
  status: "completed",
  attempts: 1,
  notes: ["二当家是否早有预谋由作者决定"],
  cards: completedCards,
});

const rawSummaries = {
  project_id: projectId,
  summaries: [
    {
      summary: {
        id: "sum_1",
        revision_id: "srev_1",
        project_id: projectId,
        version: 1,
        level: "chapter",
        chapter_id: chapter,
        scene_id: null,
        volume_id: null,
        title: "渡口",
        text: "船契易手。",
        coverage: [
          {
            kind: "chapter",
            id: chapter,
            version: "rev_old",
            title: "渡口",
            chapter_id: chapter,
            range_start: 0,
            range_end: 40,
          },
        ],
        gaps: [],
        partial: false,
        source: {
          kind: "closure",
          closure_id: "cls_1",
          card_key: "chapter_summary",
          model_name: "本机模型",
          edited: false,
        },
        status: "active",
        withdraw_reason: "",
        created_at: "x",
        updated_at: "x",
      },
      stale: true,
      stale_sources: [
        {
          kind: "chapter",
          id: chapter,
          title: "渡口",
          reason: "章节正文已改动",
        },
      ],
    },
  ],
};

function item(overrides: Record<string, unknown> = {}) {
  return {
    item_key: `draft:dr_1`,
    category: "candidate",
    certainty: "stale",
    title: "整章候选稿（对质）",
    reason: "选材清单引用的记录所依据的原文已被删改",
    chapter_id: later,
    chapter_title: "对质",
    item_version: "frozen",
    cited_version: "rev_old",
    matched_terms: [],
    locations: [],
    decision: null,
    ...overrides,
  };
}

function possibleItem(overrides: Record<string, unknown> = {}) {
  return item({
    item_key: `chapter:${later}`,
    category: "text",
    certainty: "possible",
    title: "正文《对质》",
    reason: "正文提到 红绳;确认前不会改动正文",
    item_version: "rev_three",
    cited_version: null,
    matched_terms: ["红绳"],
    locations: [
      { chapter_id: later, offset: 4, paragraph: 1, excerpt: "林舟想起红绳" },
    ],
    ...overrides,
  });
}

function rawImpact(overrides: Record<string, unknown> = {}) {
  return {
    project_id: projectId,
    key: `chapter:${chapter}`,
    label: "《渡口》正文",
    exists: true,
    current_version: "rev_two",
    fingerprint: `chapter:${chapter}@rev_two`,
    change: "章节正文已改动;引用旧修订的结果已过期",
    window: "叙述顺序在本章之后",
    terms: ["红绳"],
    stale: [item()],
    possible: [possibleItem()],
    unaffected_chapters: 1,
    truncated: false,
    ...overrides,
  };
}

function apiError(code: string): ApiError {
  return new ApiError({
    status: 409,
    code,
    message: "x",
    details: {},
    retryable: false,
    suggestedAction: null,
    requestId: null,
  });
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ETag: '"2"' },
  });
}

const models = () =>
  Promise.resolve([
    { id: "default-local", name: "本机模型", kind: "local" as const },
  ]);

function fakeClient(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    prepare: vi.fn().mockResolvedValue(parseClosure(rawClosure(), projectId)),
    estimate: vi.fn().mockResolvedValue(allowedAnalysisEstimate()),
    send: vi.fn().mockResolvedValue(parseClosure(completedRaw, projectId)),
    adopt: vi.fn().mockResolvedValue(parseClosure(completedRaw, projectId)),
    summaries: vi
      .fn()
      .mockResolvedValue(parseSummaries(rawSummaries, projectId)),
    withdrawSummary: vi.fn().mockResolvedValue({}),
    impact: vi.fn().mockResolvedValue(parseImpact(rawImpact(), projectId)),
    review: vi.fn().mockResolvedValue(
      parseImpact(
        rawImpact({
          possible: [
            possibleItem({
              decision: {
                decision: "keep",
                note: "另有线索",
                thread_id: null,
                at: "x",
              },
            }),
          ],
        }),
        projectId,
      ),
    ),
    ...overrides,
  } as unknown as ClosureReviewClient & {
    prepare: ReturnType<typeof vi.fn>;
    send: ReturnType<typeof vi.fn>;
    adopt: ReturnType<typeof vi.fn>;
    summaries: ReturnType<typeof vi.fn>;
    withdrawSummary: ReturnType<typeof vi.fn>;
    impact: ReturnType<typeof vi.fn>;
    review: ReturnType<typeof vi.fn>;
  };
}

describe("closure review API", () => {
  it("uses the endpoints with CSRF and If-Match and parses strictly", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() => Promise.resolve(json(rawClosure())));
    const ready = await closureReviewClient.prepare(projectId, {
      profile_id: "default-local",
      scope: "chapter",
      chapter_id: chapter,
      range_start: 0,
      range_end: 40,
      author_request: "",
    });
    fetcher.mockImplementation(() => Promise.resolve(json(completedRaw)));
    const sent = await closureReviewClient.send(projectId, ready, false);
    await closureReviewClient.adopt(
      projectId,
      sent,
      ["change:1"],
      ["change:1"],
    );
    fetcher.mockImplementation(() => Promise.resolve(json(rawSummaries)));
    const [view] = await closureReviewClient.summaries(projectId);
    fetcher.mockImplementation(() =>
      Promise.resolve(json(rawSummaries.summaries[0].summary)),
    );
    await closureReviewClient.withdrawSummary(projectId, view.summary, "重写");
    fetcher.mockImplementation(() => Promise.resolve(json(rawImpact())));
    const report = await closureReviewClient.impact(
      projectId,
      `chapter:${chapter}`,
    );
    await closureReviewClient.review(projectId, report, report.possible[0], {
      decision: "keep",
      note: "另有线索",
    });
    const calls = fetcher.mock.calls.map(([url, options]) => [
      options?.method,
      url,
      new Headers(options?.headers).get("If-Match"),
    ]);
    const root = `/api/v1/projects/${projectId}`;
    expect(calls).toEqual([
      ["POST", `${root}/story-closures`, null],
      ["POST", `${root}/story-closures/cls_1/send`, '"1"'],
      ["POST", `${root}/story-closures/cls_1/adopt`, '"2"'],
      ["GET", `${root}/story-summaries`, null],
      ["PUT", `${root}/story-summaries/sum_1`, '"1"'],
      ["GET", `${root}/story-impact?key=chapter%3Achp_one`, null],
      ["POST", `${root}/story-impact/reviews`, null],
    ]);
    expect(JSON.parse(fetcher.mock.calls[2][1]?.body as string)).toEqual({
      cards: ["change:1"],
      acknowledge_conflicts: ["change:1"],
      edits: {},
    });
    expect(JSON.parse(fetcher.mock.calls[6][1]?.body as string)).toEqual({
      key: `chapter:${chapter}`,
      fingerprint: `chapter:${chapter}@rev_two`,
      item_key: `chapter:${later}`,
      item_version: "rev_three",
      decision: "keep",
      note: "另有线索",
    });
    expect(
      new Headers(fetcher.mock.calls[6][1]?.headers).get("X-CSRF-Token"),
    ).toBe("fake-csrf-proof".repeat(3));
  });

  it("rejects other books and unknown values, and maps errors", () => {
    expect(() =>
      parseClosure(rawClosure({ project_id: "prj_other" }), projectId),
    ).toThrow(/无法安全读取/u);
    expect(() =>
      parseClosure(
        rawClosure({
          cards: [{ ...completedCards[0], kind: "weather" }],
        }),
        projectId,
      ),
    ).toThrow(/无法安全读取/u);
    expect(() =>
      parseImpact(
        rawImpact({ stale: [item({ category: "gossip" })] }),
        projectId,
      ),
    ).toThrow(/无法安全读取/u);
    const closure = parseClosure(completedRaw, projectId);
    expect(closure.cards.map(adoptable)).toEqual([true, true, false, true]);
    expect(
      closureReviewError(apiError("STORY_CLOSURE_STALE")).message,
    ).toContain("重新准备");
    expect(
      closureReviewError(apiError("STORY_IMPACT_CHANGED")).message,
    ).toContain("重新查看影响");
  });
});

describe("closure review panel", () => {
  it("stays collapsed and makes no read until opened", async () => {
    const client = fakeClient();
    const { container } = render(
      <ClosureReviewSection
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
      />,
    );
    expect(client.summaries).not.toHaveBeenCalled();
    expect(screen.queryByText(/收场提取（从选定正文/u)).toBeNull();
    const details = container.querySelector("details");
    if (!details) throw new Error("no details");
    details.open = true;
    fireEvent(details, new Event("toggle"));
    await screen.findByText(/收场提取（从选定正文/u);
    expect(client.summaries).not.toHaveBeenCalled();
    expect(client.impact).not.toHaveBeenCalled();
  });

  it("prepares the selected range, sends once and adopts only ticked cards with conflict acknowledgement", async () => {
    const client = fakeClient();
    const onChanged = vi.fn();
    render(
      <ClosureReviewPanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
        onChanged={onChanged}
      />,
    );
    fireEvent.change(screen.getByLabelText("章节"), {
      target: { value: chapter },
    });
    fireEvent.change(screen.getByLabelText("起始字符（可空，空为整章）"), {
      target: { value: "0" },
    });
    fireEvent.change(screen.getByLabelText("结束字符（不含）"), {
      target: { value: "40" },
    });
    const prepare = screen.getByRole("button", { name: "准备收场提取" });
    await waitFor(() => expect(prepare.hasAttribute("disabled")).toBe(false));
    fireEvent.click(prepare);
    await screen.findByText("查看将发送的完整内容");
    expect(client.prepare).toHaveBeenCalledWith(projectId, {
      scope: "chapter",
      chapter_id: chapter,
      range_start: 0,
      range_end: 40,
      profile_id: "default-local",
      author_request: "",
    });
    expect(client.send).not.toHaveBeenCalled();
    const send = await screen.findByRole("button", {
      name: "发送一次，生成候选",
    });
    await waitFor(() =>
      expect((send as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(send);
    await screen.findByText("二当家是否早有预谋由作者决定");
    expect(client.send).toHaveBeenCalledTimes(1);
    expect(screen.getAllByText(/第 2 段/u).length).toBeGreaterThan(0);
    const invented = screen.getByLabelText(/【伏笔】编造的伏笔/u);
    expect(invented.hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByLabelText(/【事件】二当家收下船契/u));
    fireEvent.click(screen.getByLabelText(/【关系】信任/u));
    const adopt = screen.getByRole("button", { name: "采用所选" });
    expect(adopt.hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByLabelText("已看到冲突，仍要与现有记录并存"));
    fireEvent.click(screen.getByLabelText(/【章摘要】船契易手。/u));
    fireEvent.change(screen.getByLabelText("修改章摘要（可选）"), {
      target: { value: "船契易手，林舟孤立。" },
    });
    fireEvent.click(adopt);
    await waitFor(() => expect(client.adopt).toHaveBeenCalled());
    const [, , cards, acknowledge, edits] = client.adopt.mock
      .calls[0] as unknown[];
    expect(cards).toEqual(["change:0", "change:1", "chapter_summary"]);
    expect(acknowledge).toEqual(["change:1"]);
    expect(edits).toEqual({
      chapter_summary: { text: "船契易手，林舟孤立。" },
    });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("shows summary coverage, why it is stale, and withdraws with a reason", async () => {
    const client = fakeClient();
    render(
      <ClosureReviewPanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "读取已采用的摘要" }));
    await screen.findByText(/章摘要《渡口》/u);
    expect(screen.getByText(/（已过期）/u)).toBeTruthy();
    expect(screen.getByText(/渡口（字符 0–40）/u)).toBeTruthy();
    expect(screen.getByText("需重新生成：渡口——章节正文已改动")).toBeTruthy();
    const withdraw = screen.getByRole("button", { name: "撤回摘要" });
    expect(withdraw.hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("撤回理由（渡口）"), {
      target: { value: "正文已重写" },
    });
    fireEvent.click(withdraw);
    await waitFor(() => expect(client.withdrawSummary).toHaveBeenCalled());
    expect(client.withdrawSummary.mock.calls[0][2]).toBe("正文已重写");
    fireEvent.change(screen.getByLabelText("汇总哪一卷"), {
      target: { value: "vol_1" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "准备卷摘要（汇总本卷章摘要）" }),
    );
    await waitFor(() =>
      expect(client.prepare).toHaveBeenCalledWith(projectId, {
        scope: "volume",
        volume_id: "vol_1",
        profile_id: "default-local",
        author_request: "",
      }),
    );
  });

  it("lists stale apart from possible effects with locations and records reviews without touching text", async () => {
    const client = fakeClient();
    render(
      <ClosureReviewPanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
      />,
    );
    fireEvent.change(screen.getByLabelText("改动的内容"), {
      target: { value: `chapter:${chapter}` },
    });
    fireEvent.click(screen.getByRole("button", { name: "查看影响" }));
    await screen.findByText("明确过期（1）");
    expect(client.impact).toHaveBeenCalledWith(projectId, `chapter:${chapter}`);
    expect(screen.getByText(/1 章未受影响/u)).toBeTruthy();
    const stale = screen.getByRole("list", { name: "明确过期" });
    expect(stale.textContent).toContain("【候选】整章候选稿（对质）");
    const possible = screen.getByRole("list", { name: "可能受影响" });
    expect(possible.textContent).toContain("第 1 段：林舟想起红绳");
    // Local rewrite needs a note and never writes text from here.
    fireEvent.click(screen.getAllByRole("button", { name: "局部改写" })[0]);
    expect(screen.getByText(/这里只记录要改哪里/u)).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "记录复核" }).hasAttribute("disabled"),
    ).toBe(true);
    fireEvent.click(screen.getAllByRole("button", { name: "保留" })[1]);
    fireEvent.change(screen.getAllByLabelText("说明")[1], {
      target: { value: "另有线索" },
    });
    fireEvent.click(screen.getAllByRole("button", { name: "记录复核" })[1]);
    await waitFor(() => expect(client.review).toHaveBeenCalled());
    await screen.findByText(/已复核：保留——另有线索/u);
    // Adding a setup needs a title and names the planned chapter.
    fireEvent.click(screen.getAllByRole("button", { name: "补铺垫" })[0]);
    fireEvent.change(screen.getByLabelText("补铺垫标题"), {
      target: { value: "丫鬟传话" },
    });
    fireEvent.change(screen.getByLabelText("计划补在哪一章"), {
      target: { value: chapter },
    });
    fireEvent.click(screen.getAllByRole("button", { name: "记录复核" })[0]);
    await waitFor(() => expect(client.review).toHaveBeenCalledTimes(2));
    const [, , , input] = client.review.mock.calls[1] as unknown[];
    expect(input).toEqual({
      decision: "setup",
      note: "",
      setup: { title: "丫鬟传话", content: "", chapter_id: chapter },
    });
  });
});
