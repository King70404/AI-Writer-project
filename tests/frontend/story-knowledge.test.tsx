import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../frontend/src/api/errors";
import { securitySession } from "../../frontend/src/api/security-session";
import {
  StoryControlError,
  parseTimeline,
  storyControlError,
  type ArcPlan,
  type StoryControlClient,
  type StoryEvent,
  type Timeline,
} from "../../frontend/src/features/story-control/api/storyControl";
import {
  parseBoard,
  parseSnapshot,
  storyKnowledgeClient,
  type KnowledgeBoard,
  type KnowledgeSnapshot,
  type Proposition,
  type Stance,
  type StoryKnowledgeClient,
} from "../../frontend/src/features/story-control/api/storyKnowledge";
import { StoryControlPanel } from "../../frontend/src/features/story-control/components/StoryControlPanel";
import { StoryKnowledgePanel } from "../../frontend/src/features/story-control/components/StoryKnowledgePanel";

const projectId = "prj_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const chapterA = "chp_a";
const chapterB = "chp_b";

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

const stored = {
  version: 1,
  revision_id: "rev-1",
  updated_at: "2026-12-15T08:00:00+00:00",
};
const plan: ArcPlan = {
  project_id: projectId,
  goals: [],
  volumes: [{ volume_id: "vol_a", title: "卷一", position: 1 }],
  chapters: [
    {
      chapter_id: chapterA,
      volume_id: "vol_a",
      title: "第十章",
      volume_position: 1,
      position: 1,
      revision_id: "chv_a",
    },
    {
      chapter_id: chapterB,
      volume_id: "vol_a",
      title: "第一百章",
      volume_position: 1,
      position: 2,
      revision_id: "chv_b",
    },
  ],
  characters: [
    { character_id: "chr_elder", name: "哥哥" },
    { character_id: "chr_younger", name: "弟弟" },
  ],
};
const lie: StoryEvent = {
  ...stored,
  id: "event-lie",
  title: "哥哥说父亲病故",
  description: "",
  story_time: "",
  chapter_id: chapterA,
  character_ids: [],
  after_event_ids: [],
  before_event_ids: [],
  archived: false,
};
const letter: StoryEvent = {
  ...lie,
  id: "event-letter",
  title: "弟弟读到信",
  chapter_id: chapterB,
  after_event_ids: ["event-lie"],
  scene_key: "读信",
  scene_step: 1,
  viewpoint_character_id: "chr_younger",
  simultaneous_event_ids: [],
  branch_id: null,
};
const died: Proposition = {
  ...stored,
  id: "prop-died",
  text: "父亲病故",
  fact_id: null,
  truth: "false",
  contradicts_ids: [],
  note: "",
  status: "active",
  withdraw_reason: "",
};
const alive: Proposition = {
  ...died,
  id: "prop-alive",
  text: "父亲尚在人世",
  truth: "true",
  contradicts_ids: ["prop-died"],
};
const believes: Stance = {
  ...stored,
  version: 2,
  id: "stance-believes",
  proposition_id: "prop-died",
  holder: "character",
  character_id: "chr_younger",
  attitude: "believes",
  channel: "told",
  source_character_id: "chr_elder",
  start_event_id: "event-lie",
  end_event_id: null,
  start_chapter_id: null,
  end_chapter_id: null,
  branch_id: null,
  evidence: [
    { chapter_id: chapterA, chapter_revision_id: "chv_old", quote: "病故" },
  ],
  note: "",
  status: "active",
  withdraw_reason: "",
};
const board: KnowledgeBoard = {
  project_id: projectId,
  propositions: [
    { proposition: died, fact_invalid: false, stance_count: 1 },
    { proposition: alive, fact_invalid: true, stance_count: 0 },
  ],
  stances: [
    {
      stance: believes,
      evidence: [
        {
          evidence: believes.evidence[0],
          chapter_title: "第十章",
          stale: true,
        },
      ],
      evidence_stale: true,
      start_narrative_position: [1, 1],
      problems: ["证据所在正文已修改，证据待复核"],
    },
  ],
};
const snapshot: KnowledgeSnapshot = {
  project_id: projectId,
  holder: "character",
  character_id: "chr_younger",
  at_event_id: "event-letter",
  at_chapter_id: null,
  branch_id: null,
  entries: [
    {
      stance: believes,
      proposition: died,
      timing: "in_effect",
      unknown_reason: null,
      alignment: "contradicts_truth",
      contradicted_by: ["prop-alive"],
      evidence_stale: true,
    },
    {
      stance: { ...believes, id: "stance-aware", attitude: "aware" },
      proposition: alive,
      timing: "unknown",
      unknown_reason: "获知事件与所问时点的故事先后未知",
      alignment: "not_applicable",
      contradicted_by: ["prop-died"],
      evidence_stale: false,
    },
  ],
  excluded: { not_yet: 2, ended: 1, withdrawn: 0, other_branch: 0 },
};

function fakeKnowledge(
  overrides: Partial<StoryKnowledgeClient> = {},
): StoryKnowledgeClient {
  return {
    board: vi.fn().mockResolvedValue(board),
    saveProposition: vi.fn().mockResolvedValue(died),
    saveStance: vi.fn().mockResolvedValue(believes),
    history: vi.fn(),
    at: vi.fn().mockResolvedValue(snapshot),
    ...overrides,
  };
}

function json(body: unknown, status = 200): Response {
  return Response.json(body, { status });
}

function apiError(status: number, code: string): ApiError {
  return new ApiError({
    status,
    code,
    message: "server",
    details: {},
    retryable: false,
    suggestedAction: null,
    requestId: null,
  });
}

describe("story knowledge API", () => {
  it("uses CSRF on writes, If-Match on updates and a plain GET for the query", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() => Promise.resolve(json(board)));
    await expect(storyKnowledgeClient.board(projectId)).resolves.toEqual(board);
    fetcher.mockImplementation(() => Promise.resolve(json(died, 201)));
    await storyKnowledgeClient.saveProposition(projectId, null, died, 0);
    fetcher.mockImplementation(() => Promise.resolve(json(believes)));
    await storyKnowledgeClient.saveStance(projectId, believes.id, believes, 2);
    fetcher.mockImplementation(() => Promise.resolve(json(snapshot)));
    await expect(
      storyKnowledgeClient.at(projectId, {
        holder: "character",
        character_id: "chr_younger",
        at_event_id: "event-letter",
      }),
    ).resolves.toEqual(snapshot);
    fetcher.mockImplementation(() =>
      Promise.resolve(
        json({
          kind: "stance",
          entity_id: believes.id,
          revisions: [
            {
              version: 1,
              created_at: "t",
              item: { ...believes, status: "active" },
            },
          ],
        }),
      ),
    );
    await expect(
      storyKnowledgeClient.history(projectId, "stances", believes.id),
    ).resolves.toMatchObject({ revisions: [{ version: 1, status: "active" }] });
    const calls = fetcher.mock.calls.map(([url, options]) => [
      options?.method,
      url,
    ]);
    expect(calls).toEqual([
      ["GET", `/api/v1/projects/${projectId}/story-knowledge`],
      ["POST", `/api/v1/projects/${projectId}/story-knowledge/propositions`],
      [
        "PUT",
        `/api/v1/projects/${projectId}/story-knowledge/stances/stance-believes`,
      ],
      [
        "GET",
        `/api/v1/projects/${projectId}/story-knowledge/at?holder=character&character_id=chr_younger&at_event_id=event-letter`,
      ],
      [
        "GET",
        `/api/v1/projects/${projectId}/story-knowledge/stances/stance-believes/revisions`,
      ],
    ]);
    const post = new Headers(fetcher.mock.calls[1][1]?.headers);
    expect(post.get("X-CSRF-Token")).toBe("fake-csrf-proof".repeat(3));
    expect(post.get("If-Match")).toBeNull();
    const put = new Headers(fetcher.mock.calls[2][1]?.headers);
    expect(put.get("If-Match")).toBe('"2"');
    expect(
      new Headers(fetcher.mock.calls[3][1]?.headers).get("X-CSRF-Token"),
    ).toBeNull();
  });

  it("refuses mismatched or malformed responses and maps conflicts", () => {
    expect(() => parseBoard(board, "prj_other")).toThrow(StoryControlError);
    expect(() =>
      parseSnapshot(
        {
          ...snapshot,
          entries: [{ ...snapshot.entries[0], timing: "maybe" }],
        },
        projectId,
      ),
    ).toThrow(StoryControlError);
    expect(() =>
      parseBoard(
        {
          ...board,
          propositions: [
            { ...board.propositions[0], proposition: { ...died, truth: "x" } },
          ],
        },
        projectId,
      ),
    ).toThrow(StoryControlError);
    expect(
      storyControlError(apiError(412, "STORY_KNOWLEDGE_VERSION_CONFLICT"))
        .message,
    ).toContain("其他窗口修改");
    expect(
      storyControlError(apiError(422, "STORY_KNOWLEDGE_INVALID")).message,
    ).toContain("认知记录无效");
  });

  it("reads legacy events without P1-01 fields as unknown instead of inventing values", () => {
    const legacy = {
      project_id: projectId,
      threads: [],
      events: [
        {
          event: lie,
          story_order: 1,
          narrative_position: [1, 1],
          chapter_title: "第十章",
        },
      ],
      states: [],
      warnings: [],
    };
    const parsed: Timeline = parseTimeline(legacy, projectId);
    expect(parsed.events[0].event.viewpoint_character_id).toBeUndefined();
    expect(parsed.events[0].event.scene_step).toBeUndefined();
    expect(parsed.events[0].order_known).toBeUndefined();
    const current = parseTimeline(
      {
        ...legacy,
        events: [
          {
            ...legacy.events[0],
            event: letter,
            simultaneous_with: [],
            order_known: false,
          },
        ],
      },
      projectId,
    );
    expect(current.events[0].event.scene_key).toBe("读信");
    expect(current.events[0].order_known).toBe(false);
  });
});

describe("knowledge panel", () => {
  it("lists truths, holders and problems, and records propositions and stances", async () => {
    const client = fakeKnowledge();
    render(
      <StoryKnowledgePanel
        projectId={projectId}
        plan={plan}
        events={[lie, letter]}
        client={client}
      />,
    );
    expect(await screen.findByText("父亲病故")).toBeInTheDocument();
    expect(screen.getByText(/关联事实已失效/u)).toBeInTheDocument();
    expect(screen.getByText(/与「父亲病故」矛盾/u)).toBeInTheDocument();
    expect(screen.getByText(/弟弟 · 相信「父亲病故」/u)).toBeInTheDocument();
    expect(screen.getByText(/被告知（来自哥哥）/u)).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent("证据待复核");

    fireEvent.click(screen.getByRole("button", { name: "新建命题" }));
    const form = screen.getByRole("form", { name: "新建命题" });
    fireEvent.change(
      within(form).getByLabelText("命题（一句可真可假的话，如“父亲病故”）"),
      { target: { value: "凶手穿红衣" } },
    );
    fireEvent.change(within(form).getByLabelText("客观真相（作者决定）"), {
      target: { value: "unknown" },
    });
    fireEvent.click(within(form).getByLabelText("父亲尚在人世"));
    fireEvent.click(within(form).getByRole("button", { name: "保存命题" }));
    await screen.findByText("命题已保存。");
    expect(client.saveProposition).toHaveBeenCalledWith(
      projectId,
      null,
      expect.objectContaining({
        text: "凶手穿红衣",
        truth: "unknown",
        contradicts_ids: ["prop-alive"],
        status: "active",
      }),
      0,
    );

    fireEvent.click(screen.getByRole("button", { name: "新建认知记录" }));
    const stance = screen.getByRole("form", { name: "新建认知记录" });
    fireEvent.change(within(stance).getByLabelText("命题"), {
      target: { value: "prop-alive" },
    });
    fireEvent.change(within(stance).getByLabelText("人物"), {
      target: { value: "chr_younger" },
    });
    fireEvent.change(within(stance).getByLabelText("立场"), {
      target: { value: "aware" },
    });
    fireEvent.change(within(stance).getByLabelText("获知途径"), {
      target: { value: "read" },
    });
    fireEvent.change(within(stance).getByLabelText("从哪个故事事件起"), {
      target: { value: "event-letter" },
    });
    fireEvent.change(within(stance).getByLabelText("证据所在章（可留空）"), {
      target: { value: chapterB },
    });
    fireEvent.change(
      within(stance).getByLabelText("证据原文（须与当前正文逐字一致）"),
      { target: { value: " 弟弟读到那封信 " } },
    );
    fireEvent.click(
      within(stance).getByRole("button", { name: "保存认知记录" }),
    );
    await screen.findByText("认知记录已保存。");
    expect(client.saveStance).toHaveBeenCalledWith(
      projectId,
      null,
      expect.objectContaining({
        proposition_id: "prop-alive",
        holder: "character",
        character_id: "chr_younger",
        attitude: "aware",
        channel: "read",
        start_event_id: "event-letter",
        end_event_id: null,
        evidence: [
          {
            chapter_id: chapterB,
            chapter_revision_id: "chv_b",
            quote: "弟弟读到那封信",
          },
        ],
      }),
      0,
    );

    // The reader is placed by chapter and cannot hold "asserts".
    fireEvent.click(screen.getByRole("button", { name: "新建认知记录" }));
    const reader = screen.getByRole("form", { name: "新建认知记录" });
    fireEvent.change(within(reader).getByLabelText("谁"), {
      target: { value: "reader" },
    });
    expect(within(reader).queryByLabelText("人物")).toBeNull();
    expect(
      within(within(reader).getByLabelText("立场")).queryByText("说出/声称"),
    ).toBeNull();
    fireEvent.change(within(reader).getByLabelText("读者在哪一章得知"), {
      target: { value: chapterA },
    });
    fireEvent.change(within(reader).getByLabelText("立场"), {
      target: { value: "knows_false" },
    });
    fireEvent.click(
      within(reader).getByRole("button", { name: "保存认知记录" }),
    );
    await waitFor(() => expect(client.saveStance).toHaveBeenCalledTimes(2));
    expect(vi.mocked(client.saveStance).mock.calls[1][2]).toMatchObject({
      holder: "reader",
      character_id: null,
      attitude: "knows_false",
      start_chapter_id: chapterA,
      start_event_id: null,
      evidence: [],
    });
  });

  it("withdraws with a reason at the current version and keeps the form on conflict", async () => {
    const client = fakeKnowledge({
      saveStance: vi
        .fn()
        .mockRejectedValueOnce(
          storyControlError(apiError(412, "STORY_KNOWLEDGE_VERSION_CONFLICT")),
        )
        .mockResolvedValue({ ...believes, version: 3, status: "withdrawn" }),
    });
    render(
      <StoryKnowledgePanel
        projectId={projectId}
        plan={plan}
        events={[lie, letter]}
        client={client}
      />,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "撤销此条认知" }),
    );
    const form = screen.getByRole("form", { name: "撤销认知" });
    const confirm = within(form).getByRole("button", { name: "确认撤销" });
    expect(confirm).toBeDisabled();
    fireEvent.change(
      within(form).getByLabelText("撤销原因（必填，保留在历史中）"),
      { target: { value: "弟弟其实没听到" } },
    );
    fireEvent.click(confirm);
    expect(await screen.findByRole("alert")).toHaveTextContent("其他窗口修改");
    expect(screen.getByRole("form", { name: "撤销认知" })).toBeInTheDocument();
    fireEvent.click(within(form).getByRole("button", { name: "确认撤销" }));
    await screen.findByText("已撤销，历史版本保留。");
    expect(client.saveStance).toHaveBeenLastCalledWith(
      projectId,
      "stance-believes",
      expect.objectContaining({
        status: "withdrawn",
        withdraw_reason: "弟弟其实没听到",
        attitude: "believes",
        start_event_id: "event-lie",
      }),
      2,
    );
    const sent = vi.mocked(client.saveStance).mock.calls[1][2];
    expect(Object.keys(sent)).not.toContain("version");
    expect(Object.keys(sent)).not.toContain("revision_id");

    fireEvent.click(
      screen.getByRole("button", { name: "撤销命题「父亲病故」" }),
    );
    const proposition = screen.getByRole("form", { name: "撤销认知" });
    fireEvent.change(
      within(proposition).getByLabelText("撤销原因（必填，保留在历史中）"),
      { target: { value: "改设定" } },
    );
    fireEvent.click(
      within(proposition).getByRole("button", { name: "确认撤销" }),
    );
    await waitFor(() =>
      expect(client.saveProposition).toHaveBeenCalledWith(
        projectId,
        "prop-died",
        expect.objectContaining({
          status: "withdrawn",
          withdraw_reason: "改设定",
        }),
        1,
      ),
    );
  });

  it("asks what a holder knows at a story moment and shows unknown honestly", async () => {
    const client = fakeKnowledge();
    render(
      <StoryKnowledgePanel
        projectId={projectId}
        plan={plan}
        events={[lie, letter]}
        client={client}
      />,
    );
    await screen.findByText("父亲病故");
    fireEvent.change(screen.getByLabelText("查询人物"), {
      target: { value: "chr_younger" },
    });
    fireEvent.change(screen.getByLabelText("在哪个故事事件时"), {
      target: { value: "event-letter" },
    });
    fireEvent.click(screen.getByRole("button", { name: "查询认知" }));
    const result = await screen.findByLabelText("认知查询结果");
    expect(client.at).toHaveBeenCalledWith(projectId, {
      holder: "character",
      character_id: "chr_younger",
      at_event_id: "event-letter",
    });
    expect(result).toHaveTextContent("此时有效");
    expect(result).toHaveTextContent("与真相相反（误信或说谎）");
    expect(result).toHaveTextContent("同时持有矛盾命题「父亲尚在人世」");
    expect(result).toHaveTextContent("未知：获知事件与所问时点的故事先后未知");
    expect(result).toHaveTextContent("尚未获知 2 条 · 已结束 1 条");

    fireEvent.change(screen.getByLabelText("查询对象"), {
      target: { value: "reader" },
    });
    fireEvent.change(screen.getByLabelText("在哪个故事事件时"), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByLabelText("读完哪一章时"), {
      target: { value: chapterA },
    });
    fireEvent.click(screen.getByRole("button", { name: "查询认知" }));
    await waitFor(() =>
      expect(client.at).toHaveBeenLastCalledWith(projectId, {
        holder: "reader",
        at_chapter_id: chapterA,
      }),
    );
  });

  it("shows read failures and an empty board", async () => {
    const failing = fakeKnowledge({
      board: vi
        .fn()
        .mockRejectedValue(
          storyControlError(apiError(503, "STORY_CONTROL_UNAVAILABLE")),
        ),
    });
    const { unmount } = render(
      <StoryKnowledgePanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={failing}
      />,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("暂不可用");
    unmount();
    const empty = fakeKnowledge({
      board: vi.fn().mockResolvedValue({
        project_id: projectId,
        propositions: [],
        stances: [],
      }),
      at: vi
        .fn()
        .mockRejectedValue(
          storyControlError(apiError(422, "INVALID_STORY_CONTROL_QUERY")),
        ),
    });
    render(
      <StoryKnowledgePanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={empty}
      />,
    );
    expect(await screen.findByText(/还没有命题/u)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "新建认知记录" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "查询认知" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("筛选条件无效");
  });
});

describe("structure page integration", () => {
  it("keeps knowledge closed until opened and shows event time details as unknown when absent", async () => {
    const timeline: Timeline = {
      project_id: projectId,
      threads: [],
      events: [
        {
          event: lie,
          story_order: 1,
          narrative_position: [1, 1],
          chapter_title: "第十章",
          order_known: false,
        },
        {
          event: letter,
          story_order: 2,
          narrative_position: [1, 2],
          chapter_title: "第一百章",
          simultaneous_with: [],
          order_known: true,
        },
      ],
      states: [],
      warnings: [],
    };
    const client: StoryControlClient = {
      arcPlan: vi.fn().mockResolvedValue(plan),
      saveGoal: vi.fn(),
      timeline: vi.fn().mockResolvedValue(timeline),
      saveThread: vi.fn(),
      saveEvent: vi.fn().mockResolvedValue(letter),
      stateHistory: vi.fn(),
      saveState: vi.fn(),
      guide: vi.fn(),
      searchFacts: vi.fn(),
      recallPolicy: vi.fn(),
      saveRecallPolicy: vi.fn(),
      recallPreview: vi.fn(),
    };
    const knowledge = fakeKnowledge();
    render(
      <StoryControlPanel
        projectId={projectId}
        client={client}
        knowledgeClient={knowledge}
      />,
    );
    const legacyRow = (
      await screen.findByRole("button", {
        name: "编辑事件「哥哥说父亲病故」",
      })
    ).closest("li");
    expect(legacyRow).toHaveTextContent("视角：未知");
    expect(legacyRow).toHaveTextContent("故事先后未知");
    const letterRow = screen
      .getByRole("button", { name: "编辑事件「弟弟读到信」" })
      .closest("li");
    expect(letterRow).toHaveTextContent("场景「读信」第1步");
    expect(letterRow).toHaveTextContent("视角：弟弟");
    expect(knowledge.board).not.toHaveBeenCalled();

    // Editing keeps the saved P1-01 fields and can add simultaneity and a viewpoint.
    fireEvent.click(
      screen.getByRole("button", { name: "编辑事件「哥哥说父亲病故」" }),
    );
    const form = screen.getByRole("form", {
      name: "编辑事件「哥哥说父亲病故」",
    });
    fireEvent.click(
      within(
        within(form).getByRole("group", { name: "与这些事件同时发生" }),
      ).getByLabelText("弟弟读到信"),
    );
    fireEvent.change(within(form).getByLabelText("视角人物"), {
      target: { value: "chr_elder" },
    });
    fireEvent.change(
      within(form).getByLabelText("场景（叙述所在章内，可留空）"),
      { target: { value: "灵堂" } },
    );
    fireEvent.change(
      within(form).getByLabelText(
        "场景内行动步骤（数字越小越早，相同表示同时）",
      ),
      { target: { value: "2" } },
    );
    fireEvent.click(within(form).getByRole("button", { name: "保存事件" }));
    await waitFor(() => expect(client.saveEvent).toHaveBeenCalled());
    expect(client.saveEvent).toHaveBeenCalledWith(
      projectId,
      "event-lie",
      expect.objectContaining({
        simultaneous_event_ids: ["event-letter"],
        viewpoint_character_id: "chr_elder",
        scene_key: "灵堂",
        scene_step: 2,
        branch_id: null,
      }),
      1,
    );

    fireEvent.click(screen.getByText("信息与认知（谁在何时知道、相信什么）"));
    await waitFor(() => expect(knowledge.board).toHaveBeenCalledTimes(1));
    expect(
      await screen.findByText(/弟弟 · 相信「父亲病故」/u),
    ).toBeInTheDocument();
  });
});
