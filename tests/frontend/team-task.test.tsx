import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../../frontend/src/api/errors";
import { securitySession } from "../../frontend/src/api/security-session";
import type {
  ReviewTargetClient,
  ReviewTargetOption,
} from "../../frontend/src/features/novel-structure/api/review-target";
import {
  parseTeamOptions,
  parseTeamTask,
  teamTaskClient,
  teamTaskError,
  type TeamTask,
  type TeamTaskClient,
} from "../../frontend/src/features/novel-structure/api/team-task";
import { TeamTaskPanel } from "../../frontend/src/features/novel-structure/components/TeamTaskPanel";
import { chapterId } from "./novel-structure-support";

const DIGEST = "b".repeat(64);
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  securitySession.clear();
});

const local = {
  id: "default-local",
  name: "本地模型",
  kind: "local",
  base_url: "http://127.0.0.1:1",
  model: "writer-1",
  max_output_tokens: 2048,
};

function rawRole(patch: Record<string, unknown> = {}) {
  return {
    key: "check",
    kind: "consistency",
    label: "一致性评审",
    stage: "P2-02",
    available: true,
    depends_on: [],
    profile_id: "default-local",
    model: local,
    state: "pending",
    reason: "尚未发送",
    sendable: true,
    attempts: [],
    result_ref: null,
    result_summary: null,
    result_stale: false,
    result_note: null,
    output_target_id: null,
    reusable: [],
    sent_attempts: 0,
    ...patch,
  };
}
function rawAttempt(patch: Record<string, unknown> = {}) {
  return {
    id: "a".repeat(36),
    sequence: 1,
    status: "prepared",
    version: 1,
    ref: "review-one",
    model: local,
    model_change: null,
    estimate: {
      cost_upper: "0.02",
      currency: "CNY",
      decision: "allowed",
      reasons: [],
      input_tokens_upper: 100,
      output_tokens_upper: 2048,
    },
    cloud_consent: null,
    approved_cost_upper: null,
    permitted_at: null,
    reserved: null,
    error: null,
    summary: "",
    findings: null,
    reused_from: null,
    note: null,
    cost: null,
    created_at: "now",
    updated_at: "now",
    ...patch,
  };
}
function rawTask(patch: Record<string, unknown> = {}) {
  return {
    id: "task-one",
    project_id: "project",
    chapter_id: chapterId,
    mode: "single_check",
    mode_label: "单项检查",
    check_kind: "consistency",
    status: "active",
    version: 3,
    progress: "incomplete",
    progress_note: "1/1 个岗位未完成",
    target: {
      id: "target-one",
      kind: "manuscript",
      label: "已保存正文: 本章",
      status: "current",
      reasons: [],
      fingerprint: DIGEST,
    },
    writing_job_id: null,
    roles: [rawRole()],
    sendable: ["check"],
    unfinished: [
      {
        key: "check",
        label: "一致性评审",
        state: "pending",
        reason: "尚未发送",
      },
    ],
    planned_requests: 1,
    requests_sent: 0,
    cost: {
      currency: "CNY",
      limit: "1.00",
      settled: "0.00",
      upper: "0.00",
      reserved: "0.00",
      remaining: "1.00",
      unpriced_attempts: 0,
      pending_attempts: 0,
      note: "金额为上限估算",
    },
    models: [
      {
        name: "本地模型",
        kind: "local",
        model: "writer-1",
        roles: ["一致性评审"],
      },
    ],
    independence_note: "单一岗位，一次请求。",
    events: [],
    created_at: "now",
    updated_at: "now",
    ...patch,
  };
}
const rawOptions = {
  chapter_id: chapterId,
  note: "未接入的岗位不能用其他岗位代替",
  modes: [
    {
      mode: "quick_draft",
      label: "快速起草",
      description: "只有主笔。",
      available: false,
      needs_target: false,
      check_kinds: [],
      roles: [
        {
          key: "drafter",
          kind: "drafter",
          label: "主笔",
          stage: "P2-03",
          available: false,
          depends_on: [],
        },
      ],
      missing: ["主笔"],
      planned_requests: 1,
      cost_example: "",
    },
    {
      mode: "single_check",
      label: "单项检查",
      description: "一项检查。",
      available: true,
      needs_target: true,
      check_kinds: [],
      roles: [
        {
          key: "check",
          kind: "consistency",
          label: "一致性评审",
          stage: "P2-02",
          available: true,
          depends_on: [],
        },
      ],
      missing: [],
      planned_requests: 1,
      cost_example: "",
    },
  ],
};
const target: ReviewTargetOption = {
  kind: "manuscript",
  label: "本章正文",
  source_id: null,
  item_ids: [],
  baseline_revision_id: "revision-one",
  fingerprint: DIGEST,
  characters: 4,
  pieces: 1,
  preview: "雨",
  problems: [],
  dependency_note: null,
};

it("parses team tasks strictly and maps coordinator refusals", () => {
  const task = parseTeamTask(rawTask(), chapterId);
  expect(task.roles[0].model?.model).toBe("writer-1");
  expect(task.unfinished[0].reason).toBe("尚未发送");
  expect(() =>
    parseTeamTask(rawTask({ chapter_id: "other" }), chapterId),
  ).toThrow();
  // The sendable set must agree with the roles it names.
  expect(() =>
    parseTeamTask(rawTask({ sendable: ["ghost"] }), chapterId),
  ).toThrow();
  expect(() =>
    parseTeamTask(
      rawTask({ roles: [rawRole({ sendable: false })] }),
      chapterId,
    ),
  ).toThrow();
  expect(() =>
    parseTeamTask(
      rawTask({ roles: [rawRole({ state: "passed" })] }),
      chapterId,
    ),
  ).toThrow();
  expect(() =>
    parseTeamTask(
      rawTask({ roles: [rawRole({ depends_on: ["chief"] })], sendable: [] }),
      chapterId,
    ),
  ).toThrow();
  expect(parseTeamOptions(rawOptions, chapterId).modes[0].missing).toEqual([
    "主笔",
  ]);
  const error = (code: string, details = {}) =>
    teamTaskError(
      new ApiError({
        code,
        status: 409,
        message: "private",
        details,
        retryable: false,
        suggestedAction: null,
        requestId: null,
      }),
    ).message;
  expect(
    error("TEAM_ROLE_UNAVAILABLE", { missing: ["主笔(P2-03)"] }),
  ).toContain("不能减少岗位");
  expect(error("TEAM_BUDGET_INSUFFICIENT")).toContain("未发送");
  expect(error("TEAM_ROLE_MODEL_CHANGED")).toContain("未自动换用");
  expect(
    error("TEAM_TASK_CONFLICT", { reasons: ["团队任务已暂停"] }),
  ).toContain("团队任务已暂停");
});

it("sends If-Match, CSRF, the approved estimate and one idempotency key per send", async () => {
  vi.spyOn(securitySession, "getValidSession").mockResolvedValue({
    csrfToken: "proof",
    expiresAtMilliseconds: Date.now() + 60000,
  });
  const prepared = rawTask({
    roles: [rawRole({ state: "prepared", attempts: [rawAttempt()] })],
  });
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json(prepared))
    .mockResolvedValueOnce(Response.json(prepared));
  vi.stubGlobal("fetch", fetcher);
  const task = parseTeamTask(rawTask(), chapterId);
  const next = await teamTaskClient.prepare(chapterId, task, "check");
  await teamTaskClient.send(
    chapterId,
    next,
    "check",
    next.roles[0].attempts[0],
    false,
    "key-0001",
  );
  const [prepareCall, sendCall] = fetcher.mock.calls as [string, RequestInit][];
  expect(prepareCall[0]).toMatch(
    /team-tasks\/task-one\/roles\/check\/prepare$/u,
  );
  expect(new Headers(prepareCall[1].headers).get("If-Match")).toBe('"3"');
  expect(new Headers(prepareCall[1].headers).get("X-CSRF-Token")).toBe("proof");
  expect(JSON.parse(prepareCall[1].body as string)).toEqual({});
  expect(sendCall[0]).toMatch(/roles\/check\/send$/u);
  expect(new Headers(sendCall[1].headers).get("If-Match")).toBeNull();
  expect(JSON.parse(sendCall[1].body as string)).toEqual({
    attempt_id: "a".repeat(36),
    expected_version: 1,
    cloud_consent: false,
    approved_cost_upper: "0.02",
    idempotency_key: "key-0001",
  });
});

function clients(overrides: Partial<TeamTaskClient> = {}) {
  const client = {
    options: vi.fn().mockResolvedValue(parseTeamOptions(rawOptions, chapterId)),
    list: vi.fn().mockResolvedValue([]),
    create: vi.fn().mockResolvedValue(parseTeamTask(rawTask(), chapterId)),
    change: vi.fn(),
    prepare: vi.fn(),
    reuse: vi.fn(),
    send: vi.fn(),
    ...overrides,
  };
  const targets = {
    options: vi.fn().mockResolvedValue({
      chapter_id: chapterId,
      revision_id: "revision-one",
      items: [target],
    }),
    freeze: vi.fn().mockResolvedValue({ id: "target-one" }),
  } as unknown as ReviewTargetClient;
  return { client, targets };
}

it("reads nothing until opened and refuses modes whose roles are missing", async () => {
  const { client, targets } = clients();
  render(
    <TeamTaskPanel
      chapterId={chapterId}
      profileId="default-local"
      disabled={false}
      client={client}
      targetClient={targets}
    />,
  );
  expect(client.options).not.toHaveBeenCalled();
  expect(targets.options).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  const mode = await screen.findByRole("combobox", { name: "模式" });
  const draft = within(mode).getByRole("option", { name: /快速起草/u });
  expect(draft).toBeDisabled();
  expect(draft.textContent).toContain("缺岗：主笔");
  const create = screen.getByRole("button", { name: "创建团队任务（不发送）" });
  expect(create).toBeDisabled(); // single check needs a frozen target
  fireEvent.change(screen.getByRole("combobox", { name: "审稿对象" }), {
    target: { value: "manuscript::" },
  });
  fireEvent.change(
    screen.getByRole("textbox", { name: "团队费用上限（可空）" }),
    {
      target: { value: "1" },
    },
  );
  fireEvent.click(create);
  await screen.findByText(/尚未发送任何请求/u);
  expect(targets.freeze).toHaveBeenCalledWith(
    chapterId,
    target,
    "revision-one",
  );
  expect(client.create).toHaveBeenCalledWith(
    chapterId,
    expect.objectContaining({
      mode: "single_check",
      target_id: "target-one",
      profile_id: "default-local",
      cost_limit: "1",
      currency: "CNY",
    }),
  );
  expect(client.send).not.toHaveBeenCalled();
  expect(screen.getByText("单一岗位，一次请求。")).toBeInTheDocument();
  expect(
    screen.getByRole("region", { name: "未完成的岗位" }).textContent,
  ).toContain("一致性评审：未发送——尚未发送");
});

it("shows each role's model, asks cloud consent per send and never swaps models", async () => {
  const cloud = { ...local, kind: "cloud", name: "云模型", model: "cloud-1" };
  const shared = rawTask({
    mode: "full_team",
    mode_label: "完整团队",
    roles: [
      rawRole({
        key: "continuity",
        kind: "continuity",
        label: "连续性",
        model: cloud,
      }),
      rawRole({
        key: "language_narrative",
        kind: "language_narrative",
        label: "语言叙事",
        model: cloud,
      }),
      rawRole({
        key: "chief_editor",
        kind: "chief_editor",
        label: "总编裁决",
        depends_on: ["continuity", "language_narrative"],
        state: "waiting",
        reason: "等待依赖岗位完成: 连续性、语言叙事",
        sendable: false,
        model: cloud,
      }),
    ],
    sendable: ["continuity", "language_narrative"],
    unfinished: [],
    models: [
      {
        name: "云模型",
        kind: "cloud",
        model: "cloud-1",
        roles: ["连续性", "语言叙事", "总编裁决"],
      },
    ],
    independence_note:
      "连续性、语言叙事、总编裁决使用同一模型(云模型 · cloud-1)的独立请求。同一模型的多次回答不是独立专家共识。",
  });
  const preparedTask = rawTask({
    ...shared,
    roles: [
      rawRole({
        key: "continuity",
        kind: "continuity",
        label: "连续性",
        model: cloud,
        state: "prepared",
        attempts: [rawAttempt({ model: cloud })],
      }),
      ...(shared.roles as unknown[]).slice(1),
    ],
  });
  const modelChanged = new ApiError({
    code: "TEAM_ROLE_MODEL_CHANGED",
    status: 409,
    message: "private",
    details: {},
    retryable: false,
    suggestedAction: null,
    requestId: null,
  });
  const network = new TypeError("offline");
  const { client, targets } = clients({
    list: vi.fn().mockResolvedValue([parseTeamTask(shared, chapterId)]),
    prepare: vi
      .fn()
      .mockRejectedValueOnce(modelChanged)
      .mockResolvedValue(parseTeamTask(preparedTask, chapterId)),
    send: vi
      .fn()
      .mockRejectedValueOnce(network)
      .mockResolvedValue(parseTeamTask(preparedTask, chapterId)),
  });
  render(
    <TeamTaskPanel
      chapterId={chapterId}
      profileId="default-local"
      disabled={false}
      client={client}
      targetClient={targets}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  await screen.findByText(/不是独立专家共识/u);
  expect(
    screen.getByText(/可同时发送（互不依赖）：连续性、语言叙事/u),
  ).toBeInTheDocument();
  const chief = screen.getByRole("listitem", { name: "岗位 总编裁决" });
  expect(chief.textContent).toContain("等待依赖");
  expect(chief.textContent).toContain("云模型 · cloud-1（云端）");
  expect(within(chief).queryByRole("button")).toBeNull();
  const continuity = screen.getByRole("listitem", { name: "岗位 连续性" });
  // A changed model is reported; the author has to confirm it explicitly.
  expect(
    within(continuity).queryByRole("button", { name: /确认换用/u }),
  ).toBeNull();
  fireEvent.click(
    within(continuity).getByRole("button", { name: "准备连续性" }),
  );
  await screen.findByText(/未自动换用/u);
  fireEvent.click(
    within(screen.getByRole("listitem", { name: "岗位 连续性" })).getByRole(
      "button",
      {
        name: "确认换用当前模型配置并准备",
      },
    ),
  );
  await screen.findByText(/已准备“连续性”/u);
  expect(client.prepare).toHaveBeenLastCalledWith(
    chapterId,
    expect.objectContaining({ id: "task-one" }),
    "continuity",
    true,
  );
  const ready = screen.getByRole("listitem", { name: "岗位 连续性" });
  fireEvent.click(within(ready).getByRole("checkbox", { name: /云端模型/u }));
  fireEvent.click(
    within(ready).getByRole("button", { name: /确认发送连续性/u }),
  );
  await screen.findByText(/连接中断/u);
  fireEvent.click(
    within(screen.getByRole("listitem", { name: "岗位 连续性" })).getByRole(
      "button",
      {
        name: /确认发送连续性/u,
      },
    ),
  );
  await waitFor(() => expect(client.send).toHaveBeenCalledTimes(2));
  const calls = (client.send as ReturnType<typeof vi.fn>).mock.calls;
  // The retried permission reuses its key: the server answers without a second request.
  expect(calls[0][5]).toBe(calls[1][5]);
  expect(calls[0][4]).toBe(true);
  expect(calls[0][2]).toBe("continuity");
});

it("keeps unfinished roles visible after a budget refusal", async () => {
  const task: TeamTask = parseTeamTask(
    rawTask({
      roles: [
        rawRole({
          state: "prepared",
          reason: "已准备，上次发送被拒: 团队费用上限不足",
          attempts: [rawAttempt()],
        }),
      ],
      unfinished: [
        {
          key: "check",
          label: "一致性评审",
          state: "prepared",
          reason: "已准备，上次发送被拒: 团队费用上限不足",
        },
      ],
    }),
    chapterId,
  );
  const refusal = new ApiError({
    code: "TEAM_BUDGET_INSUFFICIENT",
    status: 409,
    message: "private",
    details: { unfinished: ["check"] },
    retryable: false,
    suggestedAction: null,
    requestId: null,
  });
  const { client, targets } = clients({
    list: vi.fn().mockResolvedValue([task]),
    send: vi.fn().mockRejectedValue(refusal),
  });
  render(
    <TeamTaskPanel
      chapterId={chapterId}
      profileId="default-local"
      disabled={false}
      client={client}
      targetClient={targets}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  fireEvent.click(
    await screen.findByRole("button", { name: /确认发送一致性评审/u }),
  );
  await screen.findByText(/团队费用上限不足或无法证明不超出/u);
  expect(
    screen.getByRole("region", { name: "未完成的岗位" }).textContent,
  ).toContain("团队费用上限不足");
});

it("quick draft sends the drafter settings and never freezes a target", async () => {
  const options = {
    ...rawOptions,
    modes: rawOptions.modes.map((item) =>
      item.mode === "quick_draft"
        ? {
            ...item,
            available: true,
            missing: [],
            roles: item.roles.map((r) => ({ ...r, available: true })),
          }
        : item,
    ),
  };
  const created = parseTeamTask(
    rawTask({
      mode: "quick_draft",
      mode_label: "快速起草",
      check_kind: null,
      target: null,
      drafter: {
        mode: "chapter",
        instruction: "写码头",
        length_min: 300,
        length_max: null,
        length_cap: null,
        chapter_min: null,
        chapter_max: null,
      },
    }),
    chapterId,
  );
  const { client, targets } = clients({
    options: vi.fn().mockResolvedValue(parseTeamOptions(options, chapterId)),
    create: vi.fn().mockResolvedValue(created),
  });
  render(
    <TeamTaskPanel
      chapterId={chapterId}
      profileId="default-local"
      disabled={false}
      client={client}
      targetClient={targets}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  const mode = await screen.findByRole("combobox", { name: "模式" });
  fireEvent.change(mode, { target: { value: "quick_draft" } });
  const settings = screen.getByLabelText("主笔设置");
  expect(settings.textContent).toContain("主笔自检不代替独立评审");
  fireEvent.change(
    within(settings).getByRole("combobox", { name: "主笔写法" }),
    {
      target: { value: "chapter" },
    },
  );
  fireEvent.change(
    within(settings).getByRole("textbox", { name: "主笔要求" }),
    {
      target: { value: "写码头" },
    },
  );
  fireEvent.change(within(settings).getByLabelText("建议下限（可空）"), {
    target: { value: "300" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: "创建团队任务（不发送）" }),
  );
  await screen.findByText(/尚未发送任何请求/u);
  expect(targets.freeze).not.toHaveBeenCalled();
  expect(client.create).toHaveBeenCalledWith(
    chapterId,
    expect.objectContaining({
      mode: "quick_draft",
      target_id: null,
      drafter: { mode: "chapter", instruction: "写码头", length_min: 300 },
    }),
  );
  expect(screen.getByText(/主笔设置：整章/u).textContent).toContain("写码头");
  expect(() =>
    parseTeamTask(rawTask({ drafter: { mode: "segment" } }), chapterId),
  ).toThrow();
});
