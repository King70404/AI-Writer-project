import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { bookPlanClient } from "../../frontend/src/features/story-control/api/bookPlan";
import { securitySession } from "../../frontend/src/api/security-session";
import {
  mergeOptions,
  parseSimulation,
  storySimulationClient,
  type AuthorReview,
  type StorySimulationClient,
} from "../../frontend/src/features/story-control/api/storySimulation";
import { StorySimulationPanel } from "../../frontend/src/features/story-control/components/StorySimulationPanel";
import { ApiError } from "../../frontend/src/api/errors";
import { allowedAnalysisEstimate } from "./analysis-estimate-support";

const projectId = "prj_01ARZ3NDEKTSV4RRFFQ69G5FAV";
const chapterId = "chp_sign";
const a = "chr_a";
const b = "chr_b";
const scene = { scene_id: "sign", scene_version: "v1" };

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

function option(title: string, actions: Record<string, unknown>[], extra = {}) {
  return {
    title,
    actions,
    cost: "",
    expected: "",
    reactions: "",
    risks: "",
    infeasible: [],
    reaches_outcome: "not_applicable",
    missing: [],
    setups: [],
    ...extra,
  };
}
function act(characterId: string, text: string, basis: string[] = []) {
  return {
    character_id: characterId,
    action: text,
    motive: "",
    basis,
    prerequisites: [],
  };
}

const signOption = option(
  "甲签字换预支",
  [act(a, "先预支再签", ["state:debt"])],
  {
    cost: "失去余地",
    expected: "协议签成",
  },
);
const threatOption = option(
  "甲借账本要挟",
  [
    {
      ...act(a, "拿账本要挟乙", ["stance:secret"]),
      prerequisites: [
        { kind: "knowledge", need: "知道账本有问题", met: "no", supply: "" },
      ],
    },
  ],
  { infeasible: ["甲不知道账本"] },
);

function raw(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: "sim-1",
    project_id: projectId,
    chapter_id: chapterId,
    version: 1,
    mode: "situation",
    status: "ready",
    attempts: 0,
    model: {
      id: "default-local",
      name: "本机模型",
      kind: "local",
      base_url: "http://127.0.0.1:1",
      model: "fake",
      max_output_tokens: 100,
    },
    situation: "三人在茶楼对坐",
    outcome: "",
    author_request: "",
    scene: {
      scene_id: "sign",
      title: "签约",
      plan_version: 1,
      scene_version: "v1",
      opening_situation: "三人在茶楼对坐",
    },
    at_event_id: "evt",
    branch_id: null,
    characters: [
      {
        character_id: a,
        name: "甲",
        items: [
          { key: "state:debt", text: "[处境·甲] 资源余量·赌债:欠三百两" },
        ],
        manifest: {
          purpose: "character",
          items: [
            {
              key: "state:debt",
              title: "甲·资源余量·赌债",
              reason: "本场时点生效的处境",
              decision: "included",
            },
            {
              key: "event:audit",
              title: "前因《乙核对账本》",
              reason: "甲未参与此事件，是否知情未记录，不作为推演依据",
              decision: "omitted",
            },
          ],
          notes: [
            "推演只用该人物可接触的资料;正文事实、设定与作者计划不默认附带",
          ],
        },
      },
      {
        character_id: b,
        name: "乙",
        items: [{ key: "stance:secret", text: "[人物认知·乙] 乙已获知" }],
        manifest: { purpose: "character", items: [], notes: [] },
      },
    ],
    summary: null,
    quiet: false,
    options: [],
    error: null,
    evidence: null,
    evidence_truncated: false,
    review: { edits: {}, discarded: [], merged: [], anomalies: [] },
    adoption: null,
    created_at: "t",
    updated_at: "t",
    request_preview: "[system]\n只输出 JSON\n\n[user]\n{}",
    choices: [],
    ...overrides,
  };
}

function choice(index: number, value: Record<string, unknown>, extra = {}) {
  return {
    choice: `option:${index}`,
    title: value.title,
    option: value,
    edited: false,
    discarded: false,
    merged_from: [],
    issues: [],
    ...extra,
  };
}

const ready = parseSimulation(raw(), projectId);
const completedRaw = raw({
  version: 2,
  status: "completed",
  attempts: 1,
  summary: "两条路径",
  options: [signOption, threatOption],
  choices: [
    choice(0, signOption),
    choice(1, threatOption, {
      issues: [
        {
          code: "unreachable_basis",
          character_id: a,
          detail: "甲引用了乙的资料 stance:secret，该人物无从得知",
        },
        {
          code: "unsupplied_prerequisite",
          character_id: a,
          detail: "甲缺少前提“知道账本有问题”，没有给出补足条件",
        },
      ],
    }),
  ],
});
const completed = parseSimulation(completedRaw, projectId);

function json(body: unknown, status = 200): Response {
  return Response.json(body, { status });
}

function fakeClient(overrides: Partial<StorySimulationClient> = {}) {
  return {
    list: vi.fn().mockResolvedValue([]),
    get: vi.fn(),
    prepare: vi.fn().mockResolvedValue(ready),
    estimate: vi.fn().mockResolvedValue(allowedAnalysisEstimate()),
    send: vi.fn().mockResolvedValue(completed),
    review: vi.fn(),
    adopt: vi.fn(),
    ...overrides,
  } as unknown as StorySimulationClient & {
    prepare: ReturnType<typeof vi.fn>;
    send: ReturnType<typeof vi.fn>;
    review: ReturnType<typeof vi.fn>;
    adopt: ReturnType<typeof vi.fn>;
  };
}

function characters() {
  return {
    listCharacters: vi.fn().mockResolvedValue({
      items: [
        { character_id: a, name: "甲" },
        { character_id: b, name: "乙" },
      ],
      next_cursor: null,
    }),
  };
}

const models = () =>
  Promise.resolve([
    { id: "default-local", name: "本机模型", kind: "local" as const },
  ]);

describe("story simulation API", () => {
  it("uses the simulation endpoints with CSRF, If-Match and strict parsing", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockImplementation(() => Promise.resolve(json(raw(), 201)));
    await expect(
      storySimulationClient.prepare(projectId, {
        chapter_id: chapterId,
        profile_id: "default-local",
        mode: "situation",
        character_ids: [a, b],
        situation: "",
        outcome: "",
        author_request: "",
        ...scene,
      }),
    ).resolves.toEqual(ready);
    fetcher.mockImplementation(() =>
      Promise.resolve(json(allowedAnalysisEstimate())),
    );
    await storySimulationClient.estimate(projectId, ready.id);
    fetcher.mockImplementation(() => Promise.resolve(json(completedRaw)));
    await storySimulationClient.send(projectId, ready, false);
    const review = {
      edits: {},
      discarded: [1],
      merged: [],
      anomalies: ["丙为何在场"],
    };
    await storySimulationClient.review(projectId, completed, review);
    await storySimulationClient.adopt(projectId, completed, "option:0", scene);
    const calls = fetcher.mock.calls.map(([url, options]) => [
      options?.method,
      url,
      options?.body ?? null,
      new Headers(options?.headers).get("If-Match"),
    ]);
    const root = `/api/v1/projects/${projectId}/story-simulations`;
    expect(calls).toEqual([
      [
        "POST",
        root,
        JSON.stringify({
          chapter_id: chapterId,
          profile_id: "default-local",
          mode: "situation",
          character_ids: [a, b],
          situation: "",
          outcome: "",
          author_request: "",
          ...scene,
        }),
        null,
      ],
      ["GET", `${root}/sim-1/estimate`, null, null],
      [
        "POST",
        `${root}/sim-1/send`,
        JSON.stringify({ cloud_consent: false }),
        '"1"',
      ],
      ["PUT", `${root}/sim-1/review`, JSON.stringify(review), '"2"'],
      [
        "POST",
        `${root}/sim-1/adopt`,
        JSON.stringify({ choice: "option:0", ...scene }),
        '"2"',
      ],
    ]);
    const headers = new Headers(fetcher.mock.calls[0][1]?.headers);
    expect(headers.get("X-CSRF-Token")).toBe("fake-csrf-proof".repeat(3));
  });

  it("rejects another project's record and unknown issue codes, maps errors", async () => {
    expect(() => parseSimulation(raw(), "prj_other")).toThrow(/无法安全读取/u);
    expect(() =>
      parseSimulation(
        raw({
          choices: [
            choice(0, signOption, {
              issues: [{ code: "made_up", character_id: a, detail: "" }],
            }),
          ],
        }),
        projectId,
      ),
    ).toThrow(/无法安全读取/u);
    expect(completed.characters[0].lines[1].reason).toContain("未参与此事件");
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockResolvedValue(
      json(
        {
          error: {
            code: "AI_SELECTION_CHANGED",
            message: "changed",
            details: {},
            retryable: false,
            suggested_action: null,
          },
          request_id: "req_x",
        },
        409,
      ),
    );
    await expect(
      storySimulationClient.send(projectId, ready, false),
    ).rejects.toThrow(/人物的认知、处境或内在档案已被修改/u);
  });

  it("merges options keeping each character's first action", () => {
    const merged = mergeOptions("合并", [
      completed.options[0],
      completed.options[1],
    ]);
    expect(merged.title).toBe("合并");
    expect(merged.actions.map((item) => item.action)).toEqual(["先预支再签"]);
    expect(merged.cost).toBe("失去余地");
    expect(merged.infeasible).toEqual(["甲不知道账本"]);
  });
});

describe("story simulation panel", () => {
  function open() {
    fireEvent.click(screen.getByText("推演关键选择（可选）"));
  }

  it("freezes only the chosen active offstage plan", async () => {
    const client = fakeClient();
    const agenda = {
      character_id: a,
      id: "plan1",
      version: 3,
      decided: true,
      status: "active",
      title: "封桥",
      misjudgments: [],
    };
    vi.spyOn(bookPlanClient, "board").mockResolvedValue({
      agendas: [
        { agenda, needs_review: false },
        {
          agenda: { ...agenda, id: "plan2", title: "撤退" },
          needs_review: true,
        },
      ],
    } as unknown as Awaited<ReturnType<typeof bookPlanClient.board>>);
    render(
      <StorySimulationPanel
        projectId={projectId}
        chapterId={chapterId}
        scene={scene}
        client={client}
        models={models}
        characterClient={characters()}
      />,
    );
    open();
    fireEvent.click(await screen.findByRole("checkbox", { name: "甲" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "乙" }));
    fireEvent.click(screen.getByText("选择配角场外计划"));
    const select = await screen.findByRole("combobox", {
      name: /甲的场外计划/,
    });
    expect(screen.getByRole("option", { name: /撤退/ })).toBeDisabled();
    fireEvent.change(select, { target: { value: "plan1" } });
    fireEvent.click(screen.getByText("准备推演（冻结请求，不调用模型）"));
    await waitFor(() => expect(client.prepare).toHaveBeenCalled());
    expect(client.prepare.mock.calls[0][1]).toMatchObject({
      agenda_versions: { plan1: 3 },
    });
  });

  it("reads nothing until opened, prepares with the chosen scene and shows each reach", async () => {
    const client = fakeClient();
    const people = characters();
    render(
      <StorySimulationPanel
        projectId={projectId}
        chapterId={chapterId}
        scene={scene}
        client={client}
        models={models}
        characterClient={people}
      />,
    );
    expect(people.listCharacters).not.toHaveBeenCalled();
    open();
    fireEvent.click(await screen.findByRole("checkbox", { name: "甲" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "乙" }));
    fireEvent.click(
      screen.getByRole("button", { name: "准备推演（冻结请求，不调用模型）" }),
    );
    await waitFor(() => expect(client.prepare).toHaveBeenCalled());
    expect(client.prepare.mock.calls[0][1]).toEqual({
      chapter_id: chapterId,
      profile_id: "default-local",
      mode: "situation",
      character_ids: [a, b],
      situation: "",
      outcome: "",
      author_request: "",
      ...scene,
    });
    expect(await screen.findByText(/甲：纳入 1 条/u)).toBeInTheDocument();
    expect(
      screen.getByText(/未纳入：前因《乙核对账本》——甲未参与此事件/u),
    ).toBeInTheDocument();
    const sendButton = await screen.findByRole("button", {
      name: "发送一次，生成推演方案",
    });
    await waitFor(() => expect(sendButton).toBeEnabled());
    fireEvent.click(sendButton);
    expect(await screen.findByText("思路：两条路径")).toBeInTheDocument();
    // The flagged option shows why and cannot be adopted; the clean one can.
    expect(
      screen.getByText("甲引用了乙的资料 stance:secret，该人物无从得知"),
    ).toBeInTheDocument();
    const adoptButtons = screen.getAllByRole("button", {
      name: "采用此方案，写入本场目标",
    });
    expect(adoptButtons[0]).toBeEnabled();
    expect(adoptButtons[1]).toBeDisabled();
  });

  it("outcome entry needs a result before preparing", async () => {
    const client = fakeClient();
    render(
      <StorySimulationPanel
        projectId={projectId}
        chapterId={chapterId}
        scene={null}
        client={client}
        models={models}
        characterClient={characters()}
      />,
    );
    open();
    fireEvent.click(await screen.findByRole("checkbox", { name: "甲" }));
    fireEvent.click(
      screen.getByRole("radio", { name: "给定结局，逆推缺失的动机与条件" }),
    );
    const prepare = screen.getByRole("button", {
      name: "准备推演（冻结请求，不调用模型）",
    });
    expect(prepare).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/要达成的结局/u), {
      target: { value: "甲乙共同签下协议" },
    });
    expect(prepare).toBeEnabled();
    expect(screen.getByText(/未选择本步目标场景/u)).toBeInTheDocument();
  });

  it("discards, merges, keeps anomalies and adopts only the chosen option", async () => {
    const discarded = parseSimulation(
      {
        ...completedRaw,
        version: 3,
        review: { edits: {}, discarded: [1], merged: [], anomalies: [] },
        choices: [
          choice(0, signOption),
          choice(1, threatOption, { discarded: true }),
        ],
      },
      projectId,
    );
    const adopted = parseSimulation(
      {
        ...completedRaw,
        version: 4,
        adoption: {
          choice: "option:0",
          scene_id: "sign",
          plan_version: 2,
          plan_revision_id: "r",
          scene_version: "v2",
          adopted_at: "t",
        },
      },
      projectId,
    );
    const client = fakeClient({
      prepare: vi.fn().mockResolvedValue(completed),
      review: vi.fn().mockResolvedValue(discarded),
      adopt: vi.fn().mockResolvedValue(adopted),
    });
    const onAdopted = vi.fn();
    render(
      <StorySimulationPanel
        projectId={projectId}
        chapterId={chapterId}
        scene={scene}
        client={client}
        models={models}
        characterClient={characters()}
        onAdopted={onAdopted}
      />,
    );
    open();
    fireEvent.click(await screen.findByRole("checkbox", { name: "甲" }));
    fireEvent.click(
      screen.getByRole("button", { name: "准备推演（冻结请求，不调用模型）" }),
    );
    await screen.findByText("思路：两条路径");
    fireEvent.change(screen.getByLabelText(/暂不解释的异常/u), {
      target: { value: "丙为何在场\n丙为何在场\n" },
    });
    fireEvent.click(screen.getAllByRole("button", { name: "舍弃" })[1]);
    await waitFor(() => expect(client.review).toHaveBeenCalledTimes(1));
    expect(client.review.mock.calls[0][2]).toEqual({
      edits: {},
      discarded: [1],
      merged: [],
      anomalies: ["丙为何在场"],
    });
    expect(await screen.findByText(/（已舍弃）/u)).toBeInTheDocument();
    // Merge the two model options into one author option.
    for (const box of screen.getAllByRole("checkbox", { name: "选入合并" }))
      fireEvent.click(box);
    fireEvent.change(screen.getByLabelText("合并方案名"), {
      target: { value: "预支加见证" },
    });
    fireEvent.click(screen.getByRole("button", { name: "合并所选方案" }));
    await waitFor(() => expect(client.review).toHaveBeenCalledTimes(2));
    const saved = client.review.mock.calls[1][2] as AuthorReview;
    const merged = saved.merged;
    expect(merged).toHaveLength(1);
    expect(merged[0].merged_from).toEqual([0, 1]);
    expect(merged[0].option.title).toBe("预支加见证");
    fireEvent.click(
      screen.getAllByRole("button", { name: "采用此方案，写入本场目标" })[0],
    );
    await waitFor(() => expect(client.adopt).toHaveBeenCalled());
    expect(client.adopt.mock.calls[0].slice(2)).toEqual(["option:0", scene]);
    expect(onAdopted).toHaveBeenCalled();
    expect(
      await screen.findByText(/已采用「甲签字换预支」，写入本场目标/u),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "采用此方案，写入本场目标" }),
    ).toBeNull();
  });

  it("shows a refused send without losing the frozen request", async () => {
    const client = fakeClient({
      send: vi.fn().mockRejectedValue(
        new ApiError({
          status: 409,
          code: "AI_SELECTION_CHANGED",
          message: "changed",
          details: {},
          retryable: false,
          suggestedAction: null,
          requestId: null,
        }),
      ),
    });
    render(
      <StorySimulationPanel
        projectId={projectId}
        chapterId={chapterId}
        scene={scene}
        client={client}
        models={models}
        characterClient={characters()}
      />,
    );
    open();
    fireEvent.click(await screen.findByRole("checkbox", { name: "甲" }));
    fireEvent.click(
      screen.getByRole("button", { name: "准备推演（冻结请求，不调用模型）" }),
    );
    const sendButton = await screen.findByRole("button", {
      name: "发送一次，生成推演方案",
    });
    await waitFor(() => expect(sendButton).toBeEnabled());
    fireEvent.click(sendButton);
    expect(
      await screen.findByText(/人物的认知、处境或内在档案已被修改/u),
    ).toBeInTheDocument();
    expect(screen.getByText("查看将发送的完整内容")).toBeInTheDocument();
  });
});
