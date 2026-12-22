import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { securitySession } from "../../frontend/src/api/security-session";
import {
  parseRevisionCycle,
  revisionClient,
  type RevisionClient,
} from "../../frontend/src/features/novel-structure/api/revision";
import { RevisionPanel } from "../../frontend/src/features/novel-structure/components/RevisionPanel";
import { chapterId } from "./novel-structure-support";

const TASK = "1f8fad5b-d9cb-469f-a165-70867728950e";
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  securitySession.clear();
});

const ORIGINAL = "渡口的雾还没散。\n河面上传来第二声锣。";
const FIXED = "渡口的雾还没散。\n天亮后河面上传来第二声锣。";
const loc = {
  piece: 0,
  piece_label: "已保存正文",
  paragraph: 2,
  start: 0,
  end: 3,
  chapter_start: null,
  chapter_end: null,
  occurrence: 1,
  occurrences: 1,
};
const issue = (id: string, extra: Record<string, unknown> = {}) => ({
  id,
  source: "ruling",
  opinion_ids: [id],
  quote: "河面上传来第二声锣。",
  aspect: "时间",
  problem: "锣声时序不清",
  suggestion: "补时间",
  decision: "accept",
  decision_label: "采信",
  category: "certain_conflict",
  category_label: "确定冲突",
  hard: true,
  selectable: true,
  note: null,
  introduced_by_revision: false,
  author_action: null,
  author_action_label: null,
  ...extra,
});
const patch = {
  issue_id: "continuity#2",
  find: "河面上传来第二声锣。",
  replace: "天亮后河面上传来第二声锣。",
  note: "补时间",
  old_start: 9,
  old_end: 19,
  new_start: 9,
  new_end: 22,
  piece_label: "已保存正文",
  paragraph: 2,
};
const version = (number: number, text: string, extra = {}) => ({
  number,
  label: number ? `第 ${number} 轮返修版本` : "原稿(总编裁决所审版本)",
  target_id: `t-${number}`,
  status: "current",
  reasons: [],
  text,
  characters: text.length,
  round: number || null,
  patches: number ? [patch] : [],
  rejected: false,
  chosen: false,
  ...extra,
});
const role = (key: string, label: string) => ({
  key,
  kind: key.split("_")[0],
  label,
  state: "completed",
  reason: null,
  sendable: false,
  ref: `ref-${key}`,
  model: { ...{ name: "本地模型", model: "writer-1" } },
  status: "completed",
  error: null,
  failure_reason: null,
  raw_reply: null,
});

function rawCycle(
  changes: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    task_id: TASK,
    chapter_id: chapterId,
    task_version: 9,
    status: "open",
    status_note: "可以勾选问题开始下一轮返修",
    max_rounds: 3,
    rounds_used: 0,
    can_start: true,
    blockers: [],
    issues: [
      issue("continuity#2"),
      issue("character_causality#2", {
        quote: "她没有再问。",
        category: "possible_risk",
        category_label: "可能风险",
        hard: false,
      }),
    ],
    versions: [version(0, ORIGINAL)],
    rounds: [],
    decisions: [],
    chosen_version: null,
    requests_sent: 0,
    planned_requests: 0,
    cost_note: "每轮返修 1 次、独立复核 1 次、总编再裁决 1 次……最多合计 14 次",
    model_note: "尚未开始返修。",
    note: "返修只产生候选版本: 返修者不判断是否解决",
    soft_note: "可能风险与审美建议默认留给作者",
    ...changes,
  };
}

const ROUND = {
  round: 1,
  issue_ids: ["continuity#2"],
  auto_hard: true,
  skipped_soft: ["character_causality#2"],
  started_at: "2026-12-22T00:00:00Z",
  roles: [
    role("revision_1", "定向返修(第 1 轮)"),
    role("recheck_1", "返修复核(第 1 轮)"),
    role("rerule_1", "总编再裁决(第 1 轮)"),
  ],
  revision_summary: "1 处补丁",
  patches: [patch],
  unaddressed: [],
  recheck_summary: "独立复核",
  recheck_items: [
    {
      issue_id: "continuity#2",
      status: "resolved",
      status_label: "已解决",
      quote: "",
      note: "时序清楚",
      locations: [],
    },
  ],
  new_issues: [
    {
      id: "r1-new#1",
      quote: "天亮后",
      aspect: "时间",
      problem: "与雾未散矛盾",
      evidence_quote: "渡口的雾还没散。",
      category: "certain_conflict",
      category_label: "确定冲突",
      introduced_by_revision: true,
      note: "修复旧伤时引入的新问题(位于本轮补丁处)",
      locations: [loc],
    },
  ],
  rerule_summary: "再裁决",
  rulings: [
    {
      issue_id: "continuity#2",
      decision: "resolved",
      decision_label: "已解决",
      category: "possible_risk",
      category_label: "可能风险",
      model_decision: "resolved",
      reason: "复核确认",
      evidence_request: "",
      notes: [],
    },
    {
      issue_id: "r1-new#1",
      decision: "unresolved",
      decision_label: "未解决",
      category: "certain_conflict",
      category_label: "确定冲突",
      model_decision: "resolved",
      reason: "新冲突",
      evidence_request: "",
      notes: ["独立复核未确认已解决，总编不能单独判为已解决"],
    },
  ],
  outcome: "unresolved",
  outcome_note: "仍有未解决的问题",
};

function afterRound() {
  return rawCycle({
    task_version: 13,
    rounds_used: 1,
    rounds: [ROUND],
    versions: [version(0, ORIGINAL), version(1, FIXED)],
    issues: [
      issue("continuity#2", {
        decision: "resolved",
        decision_label: "已解决",
        selectable: false,
        hard: false,
      }),
      issue("r1-new#1", {
        source: "new",
        quote: "天亮后",
        introduced_by_revision: true,
      }),
    ],
    requests_sent: 3,
    planned_requests: 3,
  });
}

it("parses the revision cycle strictly", () => {
  const cycle = parseRevisionCycle(afterRound(), chapterId, TASK);
  expect(cycle.versions.map((item) => item.number)).toEqual([0, 1]);
  expect(cycle.rounds[0].new_issues[0].introduced_by_revision).toBe(true);
  expect(() => parseRevisionCycle(afterRound(), "other", TASK)).toThrow();
  expect(() =>
    parseRevisionCycle(rawCycle({ status: "passed" }), chapterId, TASK),
  ).toThrow();
  // Rounds and the count must agree; versions only grow along the chain.
  expect(() =>
    parseRevisionCycle(rawCycle({ rounds_used: 1 }), chapterId, TASK),
  ).toThrow();
  expect(() =>
    parseRevisionCycle(
      rawCycle({ versions: [version(1, FIXED), version(0, ORIGINAL)] }),
      chapterId,
      TASK,
    ),
  ).toThrow();
  expect(() =>
    parseRevisionCycle(
      rawCycle({ max_rounds: 3, rounds_used: 4 }),
      chapterId,
      TASK,
    ),
  ).toThrow();
});

it("starts a round with If-Match and CSRF and never sends a model request", async () => {
  vi.spyOn(securitySession, "getValidSession").mockResolvedValue({
    csrfToken: "proof",
    expiresAtMilliseconds: Date.now() + 60000,
  });
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(Response.json(rawCycle()))
    .mockResolvedValueOnce(Response.json(rawCycle({ task_version: 10 })))
    .mockResolvedValueOnce(Response.json(rawCycle({ task_version: 11 })));
  vi.stubGlobal("fetch", fetcher);
  const cycle = await revisionClient.get(chapterId, TASK);
  const next = await revisionClient.start(chapterId, cycle, {
    issue_ids: [],
    auto_hard: true,
  });
  await revisionClient.decide(chapterId, next, {
    action: "keep_objection",
    issue_id: "continuity#2",
  });
  const calls = fetcher.mock.calls as [string, RequestInit][];
  expect(calls[0][0]).toMatch(new RegExp(`team-tasks/${TASK}/revision$`, "u"));
  expect(calls[1][0]).toMatch(/revision\/rounds$/u);
  expect(new Headers(calls[1][1].headers).get("If-Match")).toBe('"9"');
  expect(new Headers(calls[1][1].headers).get("X-CSRF-Token")).toBe("proof");
  expect(JSON.parse(calls[1][1].body as string)).toEqual({ auto_hard: true });
  expect(calls[2][0]).toMatch(/revision\/decisions$/u);
  expect(new Headers(calls[2][1].headers).get("If-Match")).toBe('"10"');
  expect(JSON.parse(calls[2][1].body as string)).toEqual({
    action: "keep_objection",
    issue_id: "continuity#2",
    note: "",
  });
  expect(calls.some(([url]) => url.includes("/send"))).toBe(false);
  await expect(revisionClient.get(chapterId, "../x")).rejects.toThrow();
});

function fakeClient(cycles: unknown[]) {
  const parsed = cycles.map((item) =>
    parseRevisionCycle(item, chapterId, TASK),
  );
  const client = {
    get: vi.fn().mockResolvedValue(parsed[0]),
    start: vi.fn().mockResolvedValue(parsed[1] ?? parsed[0]),
    decide: vi.fn().mockResolvedValue(parsed[2] ?? parsed[0]),
  };
  return client as typeof client & RevisionClient;
}

it("loads only on click, lets the author tick issues or start hard-only and records objections", async () => {
  const client = fakeClient([rawCycle(), afterRound(), rawCycle()]);
  const changed = vi.fn();
  render(
    <RevisionPanel
      chapterId={chapterId}
      taskId={TASK}
      disabled={false}
      client={client}
      onTaskChanged={changed}
    />,
  );
  expect(client.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "打开定向返修" }));
  const hard = await screen.findByRole("listitem", {
    name: "问题 continuity#2",
  });
  expect(hard.textContent).toContain("硬伤（确定冲突）");
  const soft = screen.getByRole("listitem", {
    name: "问题 character_causality#2",
  });
  expect(soft.textContent).toContain("软性");
  expect(screen.getByText("可能风险与审美建议默认留给作者")).toBeTruthy();
  const start = screen.getByRole("button", { name: /为勾选的 0 个问题/u });
  expect((start as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(within(soft).getByRole("checkbox"));
  fireEvent.click(
    screen.getByRole("button", { name: /为勾选的 1 个问题开始第 1 轮/u }),
  );
  await screen.findByRole("status");
  expect(client.start).toHaveBeenCalledWith(chapterId, expect.anything(), {
    issue_ids: ["character_causality#2"],
    auto_hard: false,
  });
  expect(changed).toHaveBeenCalled();
  expect(screen.getByRole("status").textContent).toContain("未发送");
});

it("shows the version chain, diffs, recheck, re-ruling and author choices", async () => {
  const chosen = afterRound();
  chosen.versions = [version(0, ORIGINAL), version(1, FIXED, { chosen: true })];
  chosen.chosen_version = 1;
  chosen.decisions = [
    {
      at: "2026-12-22T00:00:01Z",
      action: "choose_version",
      action_label: "选定版本去采用",
      version_number: 1,
      issue_id: null,
      note: "",
    },
  ];
  const client = fakeClient([afterRound(), afterRound(), chosen]);
  render(
    <RevisionPanel
      chapterId={chapterId}
      taskId={TASK}
      disabled={false}
      client={client}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "打开定向返修" }));
  const chain = await screen.findByRole("region", { name: "版本链" });
  const v1 = within(chain).getByRole("listitem", { name: "版本 1" });
  const diff = within(v1).getByRole("list", { name: "差异" });
  expect(diff.textContent).toContain(
    "河面上传来第二声锣。 → 天亮后河面上传来第二声锣。",
  );
  // The original cannot be rejected; a revised version can.
  const v0 = within(chain).getByRole("listitem", { name: "版本 0" });
  expect(within(v0).queryByRole("button", { name: "退回此版本" })).toBeNull();
  expect(within(v1).getByRole("button", { name: "退回此版本" })).toBeTruthy();
  const recheck = screen.getByLabelText("第 1 轮复核");
  expect(recheck.textContent).toContain(
    "新问题 r1-new#1（时间 · 确定冲突 · 返修引入）",
  );
  expect(recheck.textContent).toContain("已保存正文 第 2 段");
  const rerule = screen.getByLabelText("第 1 轮再裁决");
  expect(rerule.textContent).toContain("r1-new#1：未解决");
  expect(rerule.textContent).toContain("总编不能单独判为已解决");
  expect(screen.getByText(/返修者不判断是否解决）/u)).toBeTruthy();
  const issueItem = screen.getByRole("listitem", { name: "问题 r1-new#1" });
  expect(issueItem.textContent).toContain("返修引入的新问题");
  fireEvent.click(within(v1).getByRole("button", { name: "选定此版本去采用" }));
  const status = await screen.findByRole("status");
  expect(status.textContent).toContain("正文采用与事实确认仍需你");
  expect(client.decide).toHaveBeenCalledWith(chapterId, expect.anything(), {
    action: "choose_version",
    version_number: 1,
  });
  expect(
    screen.getByRole("region", { name: "作者决定" }).textContent,
  ).toContain("选定版本去采用 · 版本 1");
});

it("shows a stopped cycle and a failed reviser reply without offering a new round", async () => {
  const failed = {
    ...ROUND,
    roles: [
      {
        ...role("revision_1", "定向返修(第 1 轮)"),
        state: "failed",
        status: "failed",
        error: "TeamReviewOutputInvalid",
        failure_reason:
          "不是要求的 JSON 或含多余字段(返修者不能给出通过或已解决结论)",
        raw_reply: '{"verdict":"pass"}',
      },
      role("recheck_1", "返修复核(第 1 轮)"),
      role("rerule_1", "总编再裁决(第 1 轮)"),
    ],
  };
  const stopped = rawCycle({
    status: "stopped",
    status_note:
      "已用满三轮仍有未解决问题，返修停止; 各版本保留供作者选择或手改。",
    can_start: false,
    blockers: ["已用满 3 轮返修; 各版本保留供作者选择"],
    rounds_used: 3,
    rounds: [failed, { ...ROUND, round: 2 }, { ...ROUND, round: 3 }],
    versions: [version(0, ORIGINAL), version(2, FIXED), version(3, FIXED)],
  });
  const client = fakeClient([stopped]);
  render(
    <RevisionPanel
      chapterId={chapterId}
      taskId={TASK}
      disabled={false}
      client={client}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "打开定向返修" }));
  await screen.findByText(/已用满三轮，停止/u);
  expect(screen.getByText(/暂不能开始新一轮/u).textContent).toContain("3 轮");
  for (const button of screen.getAllByRole("button", {
    name: /开始第|只返修确定冲突/u,
  }))
    expect((button as HTMLButtonElement).disabled).toBe(true);
  const first = screen.getByRole("region", { name: "第 1 轮" });
  expect(first.textContent).toContain("返修者不能给出通过");
  expect(first.textContent).toContain('{"verdict":"pass"}');
  expect(client.start).not.toHaveBeenCalled();
});
