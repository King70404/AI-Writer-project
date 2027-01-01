import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../frontend/src/api/errors";
import { securitySession } from "../../frontend/src/api/security-session";
import {
  bookPlanClient,
  bookPlanError,
  goalWithStages,
  nodeOptions,
  parseBlueprint,
  parseBoard,
  type BookPlanClient,
} from "../../frontend/src/features/story-control/api/bookPlan";
import type {
  ArcPlan,
  Goal,
} from "../../frontend/src/features/story-control/api/storyControl";
import {
  BookPlanPanel,
  BookPlanSection,
} from "../../frontend/src/features/story-control/components/BookPlanPanel";
import { allowedAnalysisEstimate } from "./analysis-estimate-support";

const projectId = "prj_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const hero = "chr_hero";
const elder = "chr_elder";
const chapter = "chp_one";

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

const goal: Goal = {
  id: "goal_main",
  version: 3,
  revision_id: "rev_1",
  updated_at: "2026-12-20T00:00:00Z",
  scope: "book",
  volume_id: null,
  parent_goal_ids: [],
  title: "林舟夺回渡口",
  conflict: "船帮与官府",
  desire: "",
  obstacle: "",
  turn: "",
  outcome: "",
  opening_state: "",
  target_characters: null,
  status: "active",
  links: [],
};
const plan: ArcPlan = {
  project_id: projectId,
  goals: [{ goal, links: [], child_goal_ids: [], reflected: 0, open_links: 0 }],
  volumes: [{ volume_id: "vol_1", title: "第一卷", position: 1 }],
  chapters: [
    {
      chapter_id: chapter,
      volume_id: "vol_1",
      title: "渡口",
      volume_position: 1,
      position: 1,
      revision_id: "rev_chapter",
    },
  ],
  characters: [
    { character_id: hero, name: "林舟" },
    { character_id: elder, name: "二当家" },
  ],
};

function stage(id: string, title: string, extra = {}) {
  return {
    id,
    title,
    change: "",
    payoff_conditions: [],
    required_scenes: [],
    depends_on: [],
    status: "planned",
    reason: "",
    basis: [],
    ...extra,
  };
}

function rawBoard(overrides: Record<string, unknown> = {}) {
  return {
    project_id: projectId,
    lines: [
      {
        goal_id: "goal_main",
        goal_version: 3,
        title: "林舟夺回渡口",
        scope: "book",
        volume_id: null,
        line: "main",
        status: "active",
        conflict: "船帮与官府",
        ending: "undecided",
        outcome: "",
        ending_options: [
          { id: "e1", title: "放弃渡口", text: "远走", source: "blueprint" },
        ],
        stages: [
          {
            key: "stage:goal_main/choice",
            stage: stage("choice", "林舟拒绝官府"),
            version: "a".repeat(64),
            needs_review: false,
            changed: [],
            scenes: [],
          },
          {
            key: "stage:goal_main/push",
            stage: stage("push", "清查船帮", {
              depends_on: ["stage:goal_main/choice"],
            }),
            version: "b".repeat(64),
            needs_review: true,
            changed: [
              {
                key: "stage:goal_main/choice",
                title: "《林舟夺回渡口》阶段“林舟拒绝官府”",
                change: "changed",
              },
            ],
            scenes: [
              {
                title: "码头夜谈",
                chapter_id: chapter,
                chapter_title: "渡口",
                scene_id: null,
                problem: null,
              },
            ],
          },
        ],
      },
    ],
    agendas: [
      {
        agenda: {
          id: "agd_1",
          version: 2,
          revision_id: "r",
          project_id: projectId,
          created_at: "t",
          updated_at: "t",
          kind: "agenda",
          basis: [],
          character_id: elder,
          title: "二当家联络盐商",
          plan: "趁乱接手船帮",
          goal: "当帮主",
          alliances: [{ character_id: hero, kind: "uses", note: "" }],
          misjudgments: [
            { about: "林舟", belief: "不会低头", proposition_id: null },
          ],
          depends_on: ["stage:goal_main/choice"],
          reaction: {
            kind: "comply",
            text: "表面支持",
            reason: "以为林舟会败",
          },
          decided: false,
          status: "active",
          note: "",
          archived: false,
          withdraw_reason: "",
        },
        character_name: "二当家",
        ally_names: { [hero]: "林舟" },
        needs_review: true,
        changed: [
          {
            key: "stage:goal_main/choice",
            title: "《林舟夺回渡口》阶段“林舟拒绝官府”",
            change: "changed",
          },
        ],
      },
    ],
    threads: [
      {
        thread_id: "thr_bell",
        title: "门后的铜铃",
        status: "planted",
        version: 4,
        dispositions: [
          {
            kind: "delayed",
            reason: "先让官差起疑",
            at: "t",
            previous_title: "门后的铜铃",
            previous_content: "",
            previous_status: "planted",
            previous_payoff_chapter_id: null,
            previous_payoff_volume_id: null,
            evidence: null,
          },
        ],
      },
    ],
    dormant_after: 10,
    last_written_chapter_id: chapter,
    dormant: [
      {
        kind: "promise",
        key: "state:s1",
        title: "阿青的承诺《三年后回来》",
        last_chapter_id: chapter,
        last_chapter_title: "渡口",
        gap: 11,
        reason: "最后一次出现在《渡口》,之后已写 11 章",
      },
    ],
    dormant_unknown: [
      {
        kind: "character",
        key: "character:x",
        title: "人物 路人",
        last_chapter_id: null,
        last_chapter_title: null,
        gap: null,
        reason: "没有任何带章节的记录,无法判断",
      },
    ],
    open_decisions: [
      "全书目标《林舟夺回渡口》的结局尚未由作者决定(有 1 个备选结局)",
    ],
    ...overrides,
  };
}
const board = parseBoard(rawBoard(), projectId);

function rawBlueprint(overrides: Record<string, unknown> = {}) {
  return {
    id: "bp_1",
    project_id: projectId,
    version: 1,
    source: "inspiration",
    status: "ready",
    attempts: 0,
    model_name: "本机模型",
    model_kind: "local",
    inspiration: "渡口少年",
    author_request: "",
    chapters: [],
    total_characters: 0,
    characters: [{ id: hero, name: "林舟" }],
    summary: null,
    questions: [],
    cards: [],
    error: null,
    evidence: null,
    evidence_truncated: false,
    request_preview: "[system]\n...\n\n[user]\n渡口少年",
    created_at: "t",
    updated_at: "t",
    ...overrides,
  };
}
const completedRaw = rawBlueprint({
  version: 2,
  status: "completed",
  summary: "一个渡口少年",
  questions: ["结局由作者决定"],
  cards: [
    {
      key: "conflict:0",
      kind: "conflict",
      card: { title: "渡口之争" },
      original: { title: "渡口之争" },
      edited: false,
      issues: [],
      receipt: null,
    },
    {
      key: "growth:0",
      kind: "growth",
      card: { character_id: null, name: "林舟", start: "a", end: "b" },
      original: {},
      edited: false,
      issues: [{ code: "needs_character", detail: "不是已有人物" }],
      receipt: null,
    },
    {
      key: "ending:0",
      kind: "ending",
      card: { title: "放弃渡口", text: "远走" },
      original: {},
      edited: false,
      issues: [],
      receipt: null,
    },
  ],
});

function json(body: unknown, status = 200): Response {
  return Response.json(body, { status });
}

function fakeClient(overrides: Partial<BookPlanClient> = {}) {
  return {
    board: vi.fn().mockResolvedValue(board),
    impact: vi.fn().mockResolvedValue({
      key: "stage:goal_main/choice",
      title: "《林舟夺回渡口》阶段“林舟拒绝官府”",
      affected: [
        {
          key: "stage:goal_main/push",
          kind: "stage",
          title: "清查船帮",
          depth: 1,
        },
        {
          key: "agenda:agd_1",
          kind: "agenda",
          title: "二当家联络盐商",
          depth: 1,
        },
      ],
      unaffected_stages: 3,
      unaffected_agendas: 2,
    }),
    saveStages: vi.fn().mockResolvedValue({}),
    saveAgenda: vi.fn().mockResolvedValue({}),
    disposeThread: vi.fn().mockResolvedValue({}),
    prepareBlueprint: vi
      .fn()
      .mockResolvedValue(parseBlueprint(rawBlueprint(), projectId)),
    estimateBlueprint: vi.fn().mockResolvedValue(allowedAnalysisEstimate()),
    sendBlueprint: vi
      .fn()
      .mockResolvedValue(parseBlueprint(completedRaw, projectId)),
    adoptBlueprint: vi
      .fn()
      .mockResolvedValue(parseBlueprint(completedRaw, projectId)),
    ...overrides,
  } as unknown as BookPlanClient & {
    board: ReturnType<typeof vi.fn>;
    impact: ReturnType<typeof vi.fn>;
    saveStages: ReturnType<typeof vi.fn>;
    saveAgenda: ReturnType<typeof vi.fn>;
    disposeThread: ReturnType<typeof vi.fn>;
    prepareBlueprint: ReturnType<typeof vi.fn>;
    sendBlueprint: ReturnType<typeof vi.fn>;
    adoptBlueprint: ReturnType<typeof vi.fn>;
  };
}

const models = () =>
  Promise.resolve([
    { id: "default-local", name: "本机模型", kind: "local" as const },
  ]);

describe("book plan API", () => {
  it("uses the endpoints with CSRF and If-Match and keeps goal fields on stage saves", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() => Promise.resolve(json(rawBoard())));
    await expect(bookPlanClient.board(projectId, 12)).resolves.toEqual(board);
    fetcher.mockImplementation(() =>
      Promise.resolve(
        json({
          project_id: projectId,
          key: "stage:goal_main/choice",
          title: "x",
          affected: [],
          unaffected_stages: 0,
          unaffected_agendas: 0,
        }),
      ),
    );
    await bookPlanClient.impact(projectId, "stage:goal_main/choice");
    fetcher.mockImplementation(() =>
      Promise.resolve(json({ id: "goal_main" })),
    );
    const stages = board.lines[0].stages.map((view) => view.stage);
    await bookPlanClient.saveStages(projectId, goal, stages, ["push"]);
    const agenda = board.agendas[0].agenda;
    fetcher.mockImplementation(() =>
      Promise.resolve(json(rawBoard().agendas[0].agenda)),
    );
    await bookPlanClient.saveAgenda(projectId, agenda, {
      ...agenda,
      reaction: { kind: "leave", text: "走", reason: "谈不拢" },
      status: "departed",
    });
    fetcher.mockImplementation(() => Promise.resolve(json({})));
    await bookPlanClient.disposeThread(projectId, board.threads[0], {
      kind: "abandoned",
      reason: "不再需要",
    });
    fetcher.mockImplementation(() => Promise.resolve(json(rawBlueprint())));
    const ready = await bookPlanClient.prepareBlueprint(projectId, {
      profile_id: "default-local",
      source: "inspiration",
      inspiration: "渡口少年",
      chapter_ids: [],
      author_request: "",
    });
    fetcher.mockImplementation(() => Promise.resolve(json(completedRaw)));
    const sent = await bookPlanClient.sendBlueprint(projectId, ready, false);
    await bookPlanClient.adoptBlueprint(
      projectId,
      sent,
      ["ending:0"],
      {},
      "goal_main",
    );
    const calls = fetcher.mock.calls.map(([url, options]) => [
      options?.method,
      url,
      new Headers(options?.headers).get("If-Match"),
    ]);
    const root = `/api/v1/projects/${projectId}`;
    expect(calls).toEqual([
      ["GET", `${root}/book-plan?dormant_after=12`, null],
      ["GET", `${root}/book-plan/impact?key=stage%3Agoal_main%2Fchoice`, null],
      ["PUT", `${root}/arc-plans/goal_main`, null],
      ["PUT", `${root}/story-agendas/agd_1`, '"2"'],
      ["POST", `${root}/plot-threads/thr_bell/dispositions`, '"4"'],
      ["POST", `${root}/book-blueprints`, null],
      ["POST", `${root}/book-blueprints/bp_1/send`, '"1"'],
      ["POST", `${root}/book-blueprints/bp_1/adopt`, '"2"'],
    ]);
    const stageBody = JSON.parse(
      fetcher.mock.calls[2][1]?.body as string,
    ) as Record<string, unknown>;
    expect(stageBody).toEqual(goalWithStages(goal, stages, ["push"]));
    expect(stageBody.expected_version).toBe(3);
    expect(stageBody.conflict).toBe("船帮与官府");
    const agendaBody = JSON.parse(
      fetcher.mock.calls[3][1]?.body as string,
    ) as Record<string, unknown>;
    expect(agendaBody).not.toHaveProperty("id");
    expect(agendaBody).not.toHaveProperty("version");
    expect(agendaBody.reconfirm).toBe(false);
    expect(JSON.parse(fetcher.mock.calls[7][1]?.body as string)).toEqual({
      cards: ["ending:0"],
      edits: {},
      ending_goal_id: "goal_main",
    });
    const headers = new Headers(fetcher.mock.calls[3][1]?.headers);
    expect(headers.get("X-CSRF-Token")).toBe("fake-csrf-proof".repeat(3));
  });

  it("rejects other books and unknown values and maps errors", () => {
    expect(() => parseBoard(rawBoard(), "prj_other")).toThrow(/无法安全读取/u);
    expect(() =>
      parseBoard(
        rawBoard({
          threads: [
            {
              ...rawBoard().threads[0],
              dispositions: [
                { ...rawBoard().threads[0].dispositions[0], kind: "vanished" },
              ],
            },
          ],
        }),
        projectId,
      ),
    ).toThrow(/无法安全读取/u);
    expect(() => parseBlueprint(rawBlueprint(), "prj_other")).toThrow(
      /无法安全读取/u,
    );
    const error = bookPlanError(
      new ApiError({
        status: 412,
        code: "STORY_AGENDA_VERSION_CONFLICT",
        message: "x",
        details: {},
        retryable: false,
        suggestedAction: null,
        requestId: null,
      }),
    );
    expect(error.message).toContain("已在其他地方修改");
    expect(nodeOptions(board, plan, []).map((item) => item.key)).toEqual([
      "stage:goal_main/choice",
      "stage:goal_main/push",
      "goal:goal_main",
      "thread:thr_bell",
    ]);
  });
});

describe("book plan panel", () => {
  it("stays collapsed and makes no read until opened", async () => {
    const client = fakeClient();
    const { container } = render(
      <BookPlanSection
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
      />,
    );
    expect(client.board).not.toHaveBeenCalled();
    const details = container.querySelector("details");
    expect(details).not.toBeNull();
    if (details) {
      details.open = true;
      fireEvent(details, new Event("toggle"));
    }
    await screen.findByText(/等待作者决定/u);
    expect(client.board).toHaveBeenCalledWith(projectId, 10);
  });

  it("shows only dependents as needing review, confirms a stage and previews impact", async () => {
    const client = fakeClient();
    render(
      <BookPlanPanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
      />,
    );
    await screen.findByText(/结局：未决定（备选：放弃渡口）/u);
    expect(screen.getAllByText(/需复核/u).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByRole("button", { name: "确认仍成立" })).toHaveLength(
      1,
    );
    fireEvent.click(screen.getByRole("button", { name: "确认仍成立" }));
    await waitFor(() => expect(client.saveStages).toHaveBeenCalled());
    const [, savedGoal, stages, reconfirm] = client.saveStages.mock
      .calls[0] as unknown[];
    expect(savedGoal).toBe(goal);
    expect((stages as { id: string }[]).map((item) => item.id)).toEqual([
      "choice",
      "push",
    ]);
    expect(reconfirm).toEqual(["push"]);
    fireEvent.click(screen.getAllByRole("button", { name: "查看改动影响" })[0]);
    await screen.findByText(/不受影响：3 个阶段、2/u);
    expect(client.impact).toHaveBeenCalledWith(
      projectId,
      "stage:goal_main/choice",
    );
    expect(screen.getByText(/码头夜谈（渡口）/u)).toBeTruthy();
  });

  it("records a supporting character leaving, with a required reason", async () => {
    const client = fakeClient();
    render(
      <BookPlanPanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
      />,
    );
    await screen.findByText(/请重新确定反应（可拒绝、谈判或离开）/u);
    expect(screen.getByText(/（暂定，不作为场外事实）/u)).toBeTruthy();
    fireEvent.click(screen.getByText("追踪行动后果"));
    await waitFor(() =>
      expect(client.impact).toHaveBeenCalledWith(
        projectId,
        expect.stringMatching(/^agenda:/),
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "记录反应" }));
    expect(screen.getByText("行动结果影响哪些节点")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("反应"), {
      target: { value: "leave" },
    });
    fireEvent.change(screen.getByLabelText("理由（未定以外必填）"), {
      target: { value: "" },
    });
    const submit = screen
      .getAllByRole("button", { name: "记录反应" })
      .find(
        (button) => button.getAttribute("type") === "submit",
      ) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("理由（未定以外必填）"), {
      target: { value: "谈不拢就走" },
    });
    fireEvent.change(screen.getByLabelText("具体做法"), {
      target: { value: "连夜离开渡口" },
    });
    expect(submit.disabled).toBe(false);
    fireEvent.click(submit);
    await waitFor(() => expect(client.saveAgenda).toHaveBeenCalled());
    const [, agenda, document, reconfirm] = client.saveAgenda.mock
      .calls[0] as unknown[];
    expect((agenda as { id: string }).id).toBe("agd_1");
    expect(document).toMatchObject({
      status: "departed",
      reaction: { kind: "leave", text: "连夜离开渡口", reason: "谈不拢就走" },
    });
    expect(document).not.toHaveProperty("id");
    expect(reconfirm).toBe(false);
  });

  it("records thread turns with reasons and lists dormant items", async () => {
    const client = fakeClient();
    render(
      <BookPlanPanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
      />,
    );
    await screen.findByText(/阿青的承诺《三年后回来》/u);
    expect(screen.getByText(/没有任何带章节的记录/u)).toBeTruthy();
    expect(screen.getByText(/延迟（先让官差起疑）/u)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "记录去向" }));
    fireEvent.change(screen.getByLabelText("去向"), {
      target: { value: "abandoned" },
    });
    const submit = screen
      .getAllByRole("button", { name: "记录去向" })
      .find(
        (button) => button.getAttribute("type") === "submit",
      ) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("理由（必填）"), {
      target: { value: "主线不再需要" },
    });
    expect(submit.disabled).toBe(false);
    fireEvent.click(submit);
    await waitFor(() =>
      expect(client.disposeThread).toHaveBeenCalledWith(
        projectId,
        board.threads[0],
        { kind: "abandoned", reason: "主线不再需要" },
      ),
    );
  });

  it("prepares, sends once and adopts only the chosen cards; growth needs a character", async () => {
    const client = fakeClient();
    const onChanged = vi.fn();
    render(
      <BookPlanPanel
        projectId={projectId}
        plan={plan}
        events={[]}
        client={client}
        models={models}
        onChanged={onChanged}
      />,
    );
    await screen.findByText(/全书构想候选/u);
    fireEvent.change(screen.getByLabelText("灵感"), {
      target: { value: "渡口少年夺回船契" },
    });
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "准备全书构想" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "准备全书构想" }));
    await screen.findByText("查看将发送的完整内容");
    expect(client.prepareBlueprint).toHaveBeenCalledWith(projectId, {
      profile_id: "default-local",
      source: "inspiration",
      inspiration: "渡口少年夺回船契",
      chapter_ids: [],
      author_request: "",
    });
    expect(client.sendBlueprint).not.toHaveBeenCalled();
    const send = await screen.findByRole("button", {
      name: "发送一次，生成构想候选",
    });
    await waitFor(() =>
      expect((send as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(send);
    await screen.findByText("结局由作者决定");
    expect(client.sendBlueprint).toHaveBeenCalledTimes(1);
    const growth = screen.getByLabelText(/【人物成长】林舟/u);
    expect(growth.hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("成长归属的已有人物"), {
      target: { value: hero },
    });
    expect(growth.hasAttribute("disabled")).toBe(false);
    fireEvent.click(growth);
    fireEvent.click(screen.getByLabelText(/【结局选项】放弃渡口/u));
    expect(screen.getByText("（备选结局）")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("结局备选挂到哪个全书目标"), {
      target: { value: "goal_main" },
    });
    fireEvent.click(screen.getByRole("button", { name: "采用所选" }));
    await waitFor(() => expect(client.adoptBlueprint).toHaveBeenCalled());
    const [, , cards, edits, endingGoal] = client.adoptBlueprint.mock
      .calls[0] as unknown[];
    expect(cards).toEqual(["growth:0", "ending:0"]);
    expect(edits).toEqual({
      "growth:0": {
        character_id: hero,
        name: "林舟",
        start: "a",
        end: "b",
      },
    });
    expect(endingGoal).toBe("goal_main");
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });
});
