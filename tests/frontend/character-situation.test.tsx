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
  characterSituationClient,
  parseSituation,
  parseTraitsView,
  type CharacterSituation,
  type CharacterSituationClient,
  type CharacterTraits,
  type TraitsView,
} from "../../frontend/src/features/story-control/api/characterSituation";
import {
  StoryControlError,
  parseTimeline,
  storyControlError,
  type ArcPlan,
  type CharacterState,
  type StoryControlClient,
  type StoryEvent,
  type Timeline,
} from "../../frontend/src/features/story-control/api/storyControl";
import {
  CharacterSituationPanel,
  CharacterSituationSection,
} from "../../frontend/src/features/story-control/components/CharacterSituationPanel";

const projectId = "prj_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const self = "chr_a";
const other = "chr_b";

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
  updated_at: "2026-12-16T00:00:00+00:00",
};
const plan: ArcPlan = {
  project_id: projectId,
  goals: [],
  volumes: [{ volume_id: "vol_a", title: "卷一", position: 1 }],
  chapters: [
    {
      chapter_id: "chp_a",
      volume_id: "vol_a",
      title: "第二章",
      volume_position: 1,
      position: 2,
      revision_id: "chv_a",
    },
  ],
  characters: [
    { character_id: self, name: "甲" },
    { character_id: other, name: "乙" },
  ],
};
const hurt: StoryEvent = {
  ...stored,
  id: "event-hurt",
  title: "甲中箭",
  description: "",
  story_time: "",
  chapter_id: "chp_a",
  character_ids: [],
  after_event_ids: [],
  before_event_ids: [],
  archived: false,
};
const heal: StoryEvent = {
  ...hurt,
  id: "event-heal",
  title: "伤愈",
  after_event_ids: ["event-hurt"],
};
const wound: CharacterState = {
  ...stored,
  id: "state-wound",
  character_id: self,
  attribute: "injury",
  label: "左臂",
  value: "中箭",
  start_event_id: "event-hurt",
  end_event_id: "event-heal",
  fact_ids: [],
  archived: false,
  target_character_id: null,
  measure: null,
  holding: null,
  branch_id: null,
  evidence: [
    { chapter_id: "chp_a", chapter_revision_id: "chv_a", quote: "甲左臂中箭" },
  ],
  note: "",
  withdraw_reason: "",
};
const trust: CharacterState = {
  ...wound,
  id: "state-trust",
  attribute: "relation",
  label: "信任",
  value: "托付性命",
  target_character_id: other,
  measure: 80,
  start_event_id: null,
  end_event_id: null,
  evidence: [],
};
const distrust: CharacterState = {
  ...trust,
  id: "state-distrust",
  character_id: other,
  value: "提防",
  target_character_id: self,
  measure: -20,
};
const timeline: Timeline = {
  project_id: projectId,
  threads: [],
  events: [
    {
      event: hurt,
      story_order: 1,
      narrative_position: [1, 2],
      chapter_title: "第二章",
    },
    {
      event: heal,
      story_order: 2,
      narrative_position: [1, 2],
      chapter_title: "第二章",
    },
  ],
  states: [
    { state: wound, invalid_fact_ids: [] },
    { state: trust, invalid_fact_ids: [] },
    { state: distrust, invalid_fact_ids: [] },
  ],
  warnings: [],
};
const traits: CharacterTraits = {
  ...stored,
  id: self,
  version: 3,
  desire: "找到父亲",
  bottom_line: "",
  values_tradeoff: "",
  fear: "被背叛",
  habits: "",
  voice: "",
  growth_nodes: [{ event_id: "event-heal", description: "不再盲从" }],
  note: "",
};
const traitsView: TraitsView = {
  character_id: self,
  traits,
  unfilled: ["bottom_line", "values_tradeoff", "habits", "voice"],
};
const situation: CharacterSituation = {
  character_id: self,
  at_event_id: "event-hurt",
  branch_id: null,
  traits,
  unfilled_traits: ["bottom_line", "values_tradeoff", "habits", "voice"],
  growth_nodes: [
    {
      node: traits.growth_nodes[0],
      timing: "not_yet",
      unknown_reason: null,
    },
  ],
  entries: [
    {
      state: wound,
      timing: "in_effect",
      unknown_reason: null,
      target_name: null,
      evidence: [
        { evidence: wound.evidence![0], chapter_title: "第二章", stale: true },
      ],
      evidence_stale: true,
      invalid_fact_ids: [],
      latest: false,
      problems: ["证据所在正文已修改，证据待复核"],
    },
    {
      state: trust,
      timing: "unknown",
      unknown_reason: "开始时点未记录，无法判断此时是否生效",
      target_name: "乙",
      evidence: [],
      evidence_stale: false,
      invalid_fact_ids: [],
      latest: false,
      problems: ["未附原文证据"],
    },
  ],
  about: [
    {
      state: distrust,
      timing: "in_effect",
      unknown_reason: null,
      target_name: "甲",
      evidence: [],
      evidence_stale: false,
      invalid_fact_ids: [],
      latest: false,
      problems: [],
    },
  ],
  missing_kinds: ["promise", "location", "stance"],
  excluded: { not_yet: 1, ended: 2, withdrawn: 1, other_branch: 0 },
  knowledge: null,
};

function wire(value: CharacterSituation) {
  return { ...value, project_id: projectId };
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
function fakeClient(
  overrides: Partial<CharacterSituationClient> = {},
): CharacterSituationClient {
  return {
    traits: vi.fn().mockResolvedValue(traitsView),
    saveTraits: vi.fn().mockResolvedValue(traits),
    at: vi.fn().mockResolvedValue(situation),
    ...overrides,
  };
}
function fakeControl(
  overrides: Partial<StoryControlClient> = {},
): StoryControlClient {
  return {
    arcPlan: vi.fn().mockResolvedValue(plan),
    timeline: vi.fn().mockResolvedValue(timeline),
    stateHistory: vi.fn().mockResolvedValue([
      { ...wound, version: 2, value: "伤口结痂" },
      { ...wound, version: 1 },
    ]),
    saveState: vi.fn().mockResolvedValue(wound),
    ...overrides,
  } as unknown as StoryControlClient;
}

describe("character situation API", () => {
  it("uses CSRF on writes, If-Match on updates and a plain GET for the query", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() =>
      Promise.resolve(json({ ...traitsView, project_id: projectId })),
    );
    await expect(
      characterSituationClient.traits(projectId, self),
    ).resolves.toEqual(traitsView);
    fetcher.mockImplementation(() => Promise.resolve(json(traits, 201)));
    await characterSituationClient.saveTraits(projectId, self, traits, null);
    fetcher.mockImplementation(() => Promise.resolve(json(traits)));
    await characterSituationClient.saveTraits(projectId, self, traits, 3);
    fetcher.mockImplementation(() => Promise.resolve(json(wire(situation))));
    await expect(
      characterSituationClient.at(projectId, {
        character_id: self,
        at_event_id: "event-hurt",
        branch_id: "if-safe",
      }),
    ).resolves.toEqual(situation);
    const calls = fetcher.mock.calls.map(([url, options]) => [
      options?.method,
      url,
    ]);
    const base = `/api/v1/projects/${projectId}`;
    expect(calls).toEqual([
      ["GET", `${base}/character-traits/${self}`],
      ["POST", `${base}/character-traits/${self}`],
      ["PUT", `${base}/character-traits/${self}`],
      [
        "GET",
        `${base}/character-situation?character_id=${self}&at_event_id=event-hurt&branch_id=if-safe`,
      ],
    ]);
    const post = new Headers(fetcher.mock.calls[1][1]?.headers);
    expect(post.get("X-CSRF-Token")).toBe("fake-csrf-proof".repeat(3));
    expect(post.get("If-Match")).toBeNull();
    expect(new Headers(fetcher.mock.calls[2][1]?.headers).get("If-Match")).toBe(
      '"3"',
    );
    expect(
      new Headers(fetcher.mock.calls[3][1]?.headers).get("X-CSRF-Token"),
    ).toBeNull();
  });

  it("refuses mismatched or malformed responses and maps conflicts", () => {
    expect(() => parseSituation(wire(situation), "prj_other", self)).toThrow(
      StoryControlError,
    );
    expect(() => parseSituation(wire(situation), projectId, other)).toThrow(
      StoryControlError,
    );
    expect(() =>
      parseSituation(
        {
          ...wire(situation),
          entries: [{ ...situation.entries[0], timing: "maybe" }],
        },
        projectId,
        self,
      ),
    ).toThrow(StoryControlError);
    expect(() =>
      parseSituation(
        { ...wire(situation), missing_kinds: ["mood"] },
        projectId,
        self,
      ),
    ).toThrow(StoryControlError);
    expect(() => parseTraitsView({ ...traitsView }, other)).toThrow(
      StoryControlError,
    );
    expect(
      storyControlError(apiError(412, "CHARACTER_TRAITS_VERSION_CONFLICT"))
        .message,
    ).toContain("其他窗口修改");
  });

  it("reads states saved before P1-02 without inventing the new fields", () => {
    const legacy = {
      ...wound,
      start_event_id: "event-hurt",
    } as Record<string, unknown>;
    for (const key of [
      "target_character_id",
      "measure",
      "holding",
      "branch_id",
      "evidence",
      "note",
      "withdraw_reason",
    ])
      delete legacy[key];
    const parsed = parseTimeline(
      { ...timeline, states: [{ state: legacy, invalid_fact_ids: [] }] },
      projectId,
    );
    expect(parsed.states[0].state.evidence).toBeUndefined();
    expect(parsed.states[0].state.target_character_id).toBeUndefined();
    const unknownStart = parseTimeline(
      {
        ...timeline,
        states: [
          { state: { ...wound, start_event_id: null }, invalid_fact_ids: [] },
        ],
      },
      projectId,
    );
    expect(unknownStart.states[0].state.start_event_id).toBeNull();
    expect(() =>
      parseTimeline(
        {
          ...timeline,
          states: [
            { state: { ...wound, holding: "stolen" }, invalid_fact_ids: [] },
          ],
        },
        projectId,
      ),
    ).toThrow(StoryControlError);
  });
});

describe("character situation panel", () => {
  it("edits inner traits with the current version and keeps the draft on conflict", async () => {
    const saveTraits = vi
      .fn()
      .mockRejectedValueOnce(
        storyControlError(apiError(412, "CHARACTER_TRAITS_VERSION_CONFLICT")),
      )
      .mockResolvedValueOnce(traits);
    const client = fakeClient({ saveTraits });
    render(
      <CharacterSituationPanel
        projectId={projectId}
        characterId={self}
        client={client}
        control={fakeControl()}
      />,
    );
    const form = await screen.findByRole("form", { name: "人物内在档案" });
    expect(
      screen.getAllByText(/未填写：底线、价值取舍、习惯/u)[0],
    ).toBeVisible();
    expect(within(form).getByLabelText("欲望")).toHaveValue("找到父亲");
    expect(within(form).getByText(/伤愈：不再盲从/u)).toBeInTheDocument();
    fireEvent.change(within(form).getByLabelText("底线"), {
      target: { value: "不伤无辜" },
    });
    fireEvent.change(within(form).getByLabelText("节点内容"), {
      target: { value: "终于原谅哥哥" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "添加成长节点" }));
    fireEvent.click(within(form).getByRole("button", { name: "保存内在档案" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("其他窗口修改");
    expect(within(form).getByLabelText("底线")).toHaveValue("不伤无辜");
    fireEvent.click(within(form).getByRole("button", { name: "保存内在档案" }));
    await screen.findByText("内在档案已保存，历史版本保留。");
    expect(saveTraits).toHaveBeenLastCalledWith(
      projectId,
      self,
      expect.objectContaining({
        desire: "找到父亲",
        bottom_line: "不伤无辜",
        growth_nodes: [
          { event_id: "event-heal", description: "不再盲从" },
          { event_id: null, description: "终于原谅哥哥" },
        ],
      }),
      3,
    );
  });

  it("first save creates the traits without a version", async () => {
    const client = fakeClient({
      traits: vi.fn().mockResolvedValue({
        character_id: self,
        traits: null,
        unfilled: [
          "desire",
          "bottom_line",
          "values_tradeoff",
          "fear",
          "habits",
          "voice",
        ],
      }),
    });
    render(
      <CharacterSituationPanel
        projectId={projectId}
        characterId={self}
        client={client}
        control={fakeControl()}
      />,
    );
    const form = await screen.findByRole("form", { name: "人物内在档案" });
    fireEvent.change(within(form).getByLabelText("恐惧"), {
      target: { value: "黑夜" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "保存内在档案" }));
    await waitFor(() =>
      expect(client.saveTraits).toHaveBeenCalledWith(
        projectId,
        self,
        expect.objectContaining({ fear: "黑夜", desire: "" }),
        null,
      ),
    );
  });

  it("lists only this character's states, records a loan with evidence and withdraws with a reason", async () => {
    const control = fakeControl();
    render(
      <CharacterSituationPanel
        projectId={projectId}
        characterId={self}
        client={fakeClient()}
        control={control}
      />,
    );
    expect(
      await screen.findByText(
        /伤势「左臂」：中箭 · 甲中箭 → 伤愈 · 证据 1 条/u,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/单向关系「信任」：托付性命 · 对乙 · 度量 80 · 未知/u),
    ).toBeInTheDocument();
    expect(screen.queryByText(/提防/u)).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("读取或刷新处境历史"));
    expect(await screen.findByLabelText("处境版本对照")).toBeInTheDocument();
    expect(
      screen.getByText("伤口结痂", { selector: "mark" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "修改「左臂：中箭」" }));
    const update = screen.getByRole("form", { name: "修改时点状态" });
    expect(within(update).getByLabelText("内容")).toHaveValue("中箭");
    fireEvent.change(within(update).getByLabelText("内容"), {
      target: { value: "箭伤未愈" },
    });
    fireEvent.click(
      within(update).getByRole("button", { name: "保存时点状态" }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("form", { name: "修改时点状态" })).toBeNull(),
    );
    expect(control.saveState).toHaveBeenCalledWith(
      projectId,
      "state-wound",
      expect.objectContaining({ value: "箭伤未愈", evidence: wound.evidence }),
      1,
    );
    fireEvent.click(screen.getByRole("button", { name: "新建时点状态" }));
    const form = screen.getByRole("form", { name: "新建时点状态" });
    fireEvent.change(within(form).getByLabelText("种类"), {
      target: { value: "possession" },
    });
    fireEvent.change(
      within(form).getByLabelText("项目（如“信任”“左臂”“青铜剑”）"),
      {
        target: { value: "青铜剑" },
      },
    );
    fireEvent.change(within(form).getByLabelText("内容"), {
      target: { value: "借给乙防身" },
    });
    fireEvent.change(within(form).getByLabelText("归属"), {
      target: { value: "lent_out" },
    });
    fireEvent.change(within(form).getByLabelText("对方人物（必填）"), {
      target: { value: other },
    });
    fireEvent.change(
      within(form).getByLabelText("从哪个故事事件起（可留空为未知）"),
      { target: { value: "event-hurt" } },
    );
    fireEvent.change(
      within(form).getByLabelText("到哪个故事事件止（可留空）"),
      {
        target: { value: "event-heal" },
      },
    );
    fireEvent.change(within(form).getByLabelText("证据所在章（可留空）"), {
      target: { value: "chp_a" },
    });
    fireEvent.change(
      within(form).getByLabelText("证据原文（须与当前正文逐字一致）"),
      { target: { value: "甲把青铜剑借给乙" } },
    );
    fireEvent.click(within(form).getByRole("button", { name: "保存时点状态" }));
    await screen.findByText("时点状态已保存。");
    expect(control.saveState).toHaveBeenCalledWith(
      projectId,
      null,
      expect.objectContaining({
        character_id: self,
        attribute: "possession",
        holding: "lent_out",
        target_character_id: other,
        measure: null,
        start_event_id: "event-hurt",
        end_event_id: "event-heal",
        evidence: [
          {
            chapter_id: "chp_a",
            chapter_revision_id: "chv_a",
            quote: "甲把青铜剑借给乙",
          },
        ],
      }),
      0,
    );

    fireEvent.click(screen.getByRole("button", { name: "撤销「左臂：中箭」" }));
    const withdraw = screen.getByRole("form", { name: "撤销时点状态" });
    const confirm = within(withdraw).getByRole("button", { name: "确认撤销" });
    expect(confirm).toBeDisabled();
    fireEvent.change(
      within(withdraw).getByLabelText("撤销原因（必填，保留在历史中）"),
      { target: { value: "改设定" } },
    );
    fireEvent.click(confirm);
    await screen.findByText("已撤销，历史版本保留。");
    expect(control.saveState).toHaveBeenLastCalledWith(
      projectId,
      "state-wound",
      expect.objectContaining({
        archived: true,
        withdraw_reason: "改设定",
        evidence: wound.evidence,
      }),
      1,
    );
  });

  it("shows the situation at an event with unknowns, evidence and one-way views", async () => {
    const client = fakeClient();
    render(
      <CharacterSituationPanel
        projectId={projectId}
        characterId={self}
        client={client}
        control={fakeControl()}
      />,
    );
    const ask = await screen.findByRole("button", { name: "查看处境" });
    expect(ask).toBeDisabled();
    fireEvent.change(screen.getByLabelText("在哪个故事事件时"), {
      target: { value: "event-hurt" },
    });
    fireEvent.click(ask);
    const result = await screen.findByLabelText("处境查询结果");
    expect(client.at).toHaveBeenCalledWith(projectId, {
      character_id: self,
      at_event_id: "event-hurt",
    });
    expect(within(result).getByText(/欲望：找到父亲/u)).toBeInTheDocument();
    expect(
      within(result).getByText(/成长节点「不再盲从」 · 尚未到达/u),
    ).toBeInTheDocument();
    expect(
      within(result).getByText(
        /证据（第二章）：“甲左臂中箭” · 正文已修改，待复核/u,
      ),
    ).toBeInTheDocument();
    expect(
      within(result).getByText(/未知：开始时点未记录/u),
    ).toBeInTheDocument();
    expect(
      within(result).getByText("未记录（显示为未知）：承诺、所在地点、立场"),
    ).toBeInTheDocument();
    expect(
      within(result).getByText(/乙的信任」：提防 · 对甲 · 度量 -20/u),
    ).toBeInTheDocument();
    expect(
      within(result).getByText("此时没有已记录的认知。"),
    ).toBeInTheDocument();
    expect(
      within(result).getByText(/尚未开始 1 条 · 已结束 2 条 · 已撤销 1 条/u),
    ).toBeInTheDocument();
  });

  it("reports a failed load without inventing content", async () => {
    render(
      <CharacterSituationPanel
        projectId={projectId}
        characterId={self}
        client={fakeClient({
          traits: vi.fn().mockRejectedValue(new Error("offline")),
        })}
        control={fakeControl()}
      />,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("连接中断");
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });

  it("makes no request until the section is opened", async () => {
    const client = fakeClient();
    const control = fakeControl();
    const { container } = render(
      <CharacterSituationSection
        projectId={projectId}
        characterId={self}
        client={client}
        control={control}
      />,
    );
    expect(client.traits).not.toHaveBeenCalled();
    expect(control.timeline).not.toHaveBeenCalled();
    const details = container.querySelector("details");
    expect(details).not.toBeNull();
    details!.open = true;
    fireEvent(details!, new Event("toggle"));
    await screen.findByRole("form", { name: "人物内在档案" });
    expect(control.timeline).toHaveBeenCalledWith(
      projectId,
      {},
      expect.anything(),
    );
  });
});
