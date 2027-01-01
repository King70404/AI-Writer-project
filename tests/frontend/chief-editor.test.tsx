import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { securitySession } from "../../frontend/src/api/security-session";
import {
  chiefRulingClient,
  parseChiefRuling,
  type ChiefRulingClient,
} from "../../frontend/src/features/novel-structure/api/chief-ruling";
import type {
  ReviewTargetClient,
  ReviewTargetOption,
} from "../../frontend/src/features/novel-structure/api/review-target";
import {
  parseTeamReview,
  type TeamReviewClient,
} from "../../frontend/src/features/novel-structure/api/team-review";
import {
  parseTeamOptions,
  parseTeamTask,
  type TeamTaskClient,
} from "../../frontend/src/features/novel-structure/api/team-task";
import { TeamTaskPanel } from "../../frontend/src/features/novel-structure/components/TeamTaskPanel";
import { chapterId } from "./novel-structure-support";

const DIGEST = "d".repeat(64);
const REF = "1f8fad5b-d9cb-469f-a165-70867728950e";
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
const location = (paragraph: number) => ({
  piece: 0,
  piece_label: "已保存正文",
  paragraph,
  start: 0,
  end: 4,
  chapter_start: null,
  chapter_end: null,
  occurrence: 1,
  occurrences: 1,
});
const ruled = (
  id: string,
  role: string,
  roleLabel: string,
  strength = "none",
) => ({
  id,
  role,
  role_label: roleLabel,
  review_id: "review-" + role,
  quote: "掌柜说那艘船昨夜就走了。",
  aspect: "因果",
  nature_label: "写法问题",
  judgement_label: "确定冲突",
  disposition_label: "修改",
  strength,
  strength_label: strength === "none" ? "无独立证据" : "有正文证据",
  evidence: [{ kind: "text", quote: "第二声锣", fact_id: null }],
  suggestion: "按作者意图处理",
});
const opinions = [
  ruled("character_causality#1", "character_causality", "人物与因果"),
  ruled("language_narrative#1", "language_narrative", "语言叙事"),
  ruled("continuity#1", "continuity", "连续性", "text"),
  ruled("continuity#2", "continuity", "连续性", "text"),
];

function rawRuling(patch: Record<string, unknown> = {}) {
  return {
    target_text:
      "夜雨。掌柜说那艘船昨夜就走了。\n清晨。掌柜说那艘船昨夜就走了。",
    id: REF,
    chapter_id: chapterId,
    kind: "chief_editor",
    label: "总编裁决",
    operation: "chief_editor_review",
    status: "completed",
    version: 3,
    model: local,
    target: {
      id: "target-one",
      kind: "manuscript",
      label: "已保存正文: 本章",
      fingerprint: DIGEST,
      characters: 40,
      pieces: 1,
      stale: false,
      stale_note: null,
    },
    reviewers: [
      ["character_causality", "人物与因果"],
      ["continuity", "连续性"],
      ["language_narrative", "语言叙事"],
    ].map(([role, label]) => ({
      role,
      role_label: label,
      review_id: "review-" + role,
      verdict_label: "有问题",
      summary: "",
      opinions: 1,
      model: local,
    })),
    opinions,
    summary: "按证据裁决",
    rulings: [
      {
        opinions: opinions.slice(0, 3),
        merged: true,
        roles: ["人物与因果", "语言叙事", "连续性"],
        decision: "reject",
        decision_label: "驳回",
        category: "aesthetic",
        category_label: "审美建议",
        model_category: "aesthetic",
        reason: "连续性岗有正文证据表明是有意留白",
        evidence_request: "",
        assumption: false,
        assumption_note: "",
        evidenced: 1,
        unsupported: 2,
        notes: [],
      },
      {
        opinions: [opinions[3]],
        merged: false,
        roles: ["连续性"],
        decision: "needs_evidence",
        decision_label: "要求补证",
        category: "possible_risk",
        category_label: "可能风险",
        model_category: "possible_risk",
        reason: "回头一眼能制造读者期待",
        evidence_request: "请补充船票来历",
        assumption: true,
        assumption_note: "涉及读者期待或商业效果，只能作为假设(服务端标注)",
        evidenced: 1,
        unsupported: 0,
        notes: ["涉及读者期待或商业效果，只能作为假设(服务端标注)"],
      },
    ],
    additions: [
      {
        quote: "河面上传来第二声锣。",
        occurrence: null,
        concern: "第一声锣没有出现",
        category: "possible_risk",
        category_label: "可能风险",
        decision: "needs_evidence",
        decision_label: "要求补证",
        evidence_request: "请确认前文是否写过第一声锣",
        notes: ["总编新增，未出现在岗位意见中; 只能要求补证，不能定为确定冲突"],
        locations: [location(5)],
      },
    ],
    counts: {
      accept: 0,
      reject: 1,
      author: 0,
      needs_evidence: 1,
      additions: 1,
      merged: 1,
    },
    error: null,
    raw_reply: null,
    raw_reply_truncated: false,
    model_note:
      "三个岗位与总编都使用同一模型的独立请求; 同一模型的多次回答不是独立专家共识。",
    note: "总编裁决只是建议，不是通过结论; 是否修改正文或事实由作者决定。",
    created_at: "now",
    updated_at: "now",
    ...patch,
  };
}

const roleBase = {
  stage: "P2-04",
  available: true,
  profile_id: "default-local",
  model: local,
  reason: null,
  sendable: false,
  result_stale: false,
  result_note: null,
  output_target_id: null,
  reusable: [],
};
function attempt(patch: Record<string, unknown> = {}) {
  return {
    id: "a".repeat(36),
    sequence: 1,
    status: "completed",
    version: 3,
    ref: REF,
    model: local,
    model_change: null,
    estimate: null,
    cloud_consent: null,
    approved_cost_upper: null,
    permitted_at: null,
    reserved: null,
    error: null,
    summary: "2 项裁决",
    findings: 3,
    reused_from: null,
    note: null,
    cost: null,
    created_at: "now",
    updated_at: "now",
    ...patch,
  };
}
const REVIEWERS = [
  ["character_causality", "人物与因果"],
  ["continuity", "连续性"],
  ["language_narrative", "语言叙事"],
] as const;

function rawTask(
  chief: Record<string, unknown>,
  mode = "full_team",
  extra: unknown[] = [],
) {
  const reviewerRoles = REVIEWERS.map(([kind, label]) => ({
    ...roleBase,
    key: kind,
    kind,
    label,
    depends_on: [],
    state: "completed",
    result_ref: null,
    result_summary: "有问题 · 1 条意见",
    sent_attempts: 1,
    attempts: [],
  }));
  const roles =
    mode === "full_team"
      ? [
          ...reviewerRoles,
          {
            ...roleBase,
            key: "chief_editor",
            kind: "chief_editor",
            label: "总编裁决",
            stage: "P2-05",
            depends_on: REVIEWERS.map(([kind]) => kind),
            state: "completed",
            result_ref: REF,
            result_summary: "2 项裁决",
            sent_attempts: 1,
            attempts: [attempt()],
            ...chief,
          },
        ]
      : extra;
  return {
    id: "task-one",
    project_id: "project",
    chapter_id: chapterId,
    mode,
    mode_label: mode === "full_team" ? "完整团队" : "单项检查",
    check_kind: mode === "full_team" ? null : "chapter_review",
    status: "active",
    version: 4,
    progress: "completed",
    progress_note: "全部岗位已有结果。这只表示各岗位都已完成，不代表稿件通过",
    target: {
      id: "target-one",
      kind: "manuscript",
      label: "已保存正文: 本章",
      status: "current",
      reasons: [],
      fingerprint: DIGEST,
    },
    writing_job_id: null,
    roles,
    sendable: [],
    unfinished: [],
    planned_requests: roles.length,
    requests_sent: roles.length,
    cost: {
      currency: null,
      limit: null,
      settled: "0.00",
      upper: "0.00",
      reserved: "0.00",
      remaining: null,
      unpriced_attempts: 0,
      pending_attempts: 0,
      note: "金额为上限估算",
    },
    models: [
      {
        name: "本地模型",
        kind: "local",
        model: "writer-1",
        roles: roles.map((item) => (item as { label: string }).label),
      },
    ],
    independence_note: "同一模型的多次回答不是独立专家共识。",
    events: [],
    created_at: "now",
    updated_at: "now",
  };
}
const kinds = [
  ["consistency", "一致性评审"],
  ["character_causality", "人物与因果"],
  ["continuity", "连续性"],
  ["language_narrative", "语言叙事"],
  ["chapter_review", "章末评审"],
  ["volume_review", "卷末评审"],
].map(([kind, label]) => ({
  key: "check",
  kind,
  label,
  stage: "P2-05",
  available: true,
  depends_on: [],
}));
const rawOptions = {
  chapter_id: chapterId,
  note: "未接入的岗位不能用其他岗位代替",
  modes: [
    {
      mode: "single_check",
      label: "单项检查",
      description: "一项检查。",
      available: true,
      needs_target: true,
      check_kinds: kinds,
      roles: [kinds[0]],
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

function setup(raw: unknown, ruling: unknown, review: unknown = null) {
  const task = parseTeamTask(raw, chapterId);
  const client = {
    options: vi.fn().mockResolvedValue(parseTeamOptions(rawOptions, chapterId)),
    list: vi.fn().mockResolvedValue([task]),
    create: vi.fn().mockResolvedValue(task),
    change: vi.fn(),
    prepare: vi.fn(),
    reuse: vi.fn(),
    send: vi.fn(),
  } as unknown as TeamTaskClient;
  const targets = {
    options: vi.fn().mockResolvedValue({
      chapter_id: chapterId,
      revision_id: "revision-one",
      items: [target],
    }),
    freeze: vi.fn().mockResolvedValue({ id: "target-one" }),
  } as unknown as ReviewTargetClient;
  const chief = {
    get: vi.fn().mockResolvedValue(parseChiefRuling(ruling, chapterId, REF)),
  } as unknown as ChiefRulingClient;
  const reviews = {
    get: vi
      .fn()
      .mockResolvedValue(
        review === null ? null : parseTeamReview(review, chapterId, REF),
      ),
  } as unknown as TeamReviewClient;
  render(
    <TeamTaskPanel
      chapterId={chapterId}
      profileId="default-local"
      disabled={false}
      client={client}
      targetClient={targets}
      reviewClient={reviews}
      chiefClient={chief}
    />,
  );
  return { client, chief, reviews };
}

it("parses chief rulings strictly", () => {
  const ruling = parseChiefRuling(rawRuling(), chapterId, REF);
  expect(ruling.rulings.map((item) => item.decision_label)).toEqual([
    "驳回",
    "要求补证",
  ]);
  expect(ruling.rulings[0].opinions.map((item) => item.id)).toEqual([
    "character_causality#1",
    "language_narrative#1",
    "continuity#1",
  ]);
  expect(() =>
    parseChiefRuling(rawRuling({ chapter_id: "other" }), chapterId, REF),
  ).toThrow();
  expect(() =>
    parseChiefRuling(rawRuling({ kind: "continuity" }), chapterId, REF),
  ).toThrow();
  expect(() =>
    parseChiefRuling(rawRuling({ status: "passed" }), chapterId, REF),
  ).toThrow();
  // A ruling must point at an opinion the reviewers gave.
  const raw = rawRuling();
  expect(() =>
    parseChiefRuling(
      {
        ...raw,
        rulings: [
          {
            ...raw.rulings[0],
            opinions: [ruled("continuity#9", "continuity", "连续性")],
          },
        ],
      },
      chapterId,
      REF,
    ),
  ).toThrow();
  expect(() =>
    parseChiefRuling(
      { ...raw, rulings: [{ ...raw.rulings[0], decision: "pass" }] },
      chapterId,
      REF,
    ),
  ).toThrow();
  // A chief-editor addition can only ask for evidence.
  expect(() =>
    parseChiefRuling(
      { ...raw, additions: [{ ...raw.additions[0], decision: "accept" }] },
      chapterId,
      REF,
    ),
  ).toThrow();
});

it("reads one ruling by chapter and reference without sending anything", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json(rawRuling()));
  vi.stubGlobal("fetch", fetcher);
  const ruling = await chiefRulingClient.get(chapterId, REF);
  expect(ruling.summary).toBe("按证据裁决");
  const [[url, init]] = fetcher.mock.calls as [string, RequestInit][];
  expect(url).toMatch(
    new RegExp(`chapters/${chapterId}/chief-rulings/${REF}$`, "u"),
  );
  expect((init?.method ?? "GET").toUpperCase()).toBe("GET");
  await expect(chiefRulingClient.get(chapterId, "../x")).rejects.toThrow();
});

it("shows each ruling against its reviewer opinions only after a click", async () => {
  const { chief, reviews } = setup(rawTask({}), rawRuling());
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  const view = await screen.findByRole("button", { name: "查看总编裁决" });
  expect(chief.get).not.toHaveBeenCalled();
  fireEvent.click(view);
  const region = await screen.findByRole("region", { name: "总编裁决" });
  expect(chief.get).toHaveBeenCalledWith(chapterId, REF);
  expect(reviews.get).not.toHaveBeenCalled();
  const items = within(
    within(region).getByRole("list", { name: "逐条裁决" }),
  ).getAllByRole("listitem");
  const evidence = within(items[0]).getAllByText("对照送审原稿（2 处匹配）")[0];
  fireEvent.click(evidence);
  const source = within(evidence.closest("details")!);
  expect(source.getByText("送审稿第 1 行 · 第 1 处")).toBeTruthy();
  fireEvent.click(source.getByRole("button", { name: "下一处" }));
  expect(source.getByText("送审稿第 2 行 · 第 2 处")).toBeTruthy();
  const first = items[0].textContent ?? "";
  expect(first).toContain("裁决：驳回 · 类别：审美建议");
  expect(first).toContain("合并 3 条重复意见（人物与因果、语言叙事、连续性）");
  expect(first).toContain("1 条有证据、2 条无独立证据（按证据而不是票数）");
  expect(first).toContain("character_causality#1 · 人物与因果");
  expect(first).toContain("continuity#1 · 连续性");
  const text = region.textContent ?? "";
  expect(text).toContain("裁决：要求补证 · 类别：可能风险");
  expect(text).toContain("需补证：请补充船票来历");
  expect(text).toContain("假设：涉及读者期待");
  expect(text).toContain("总编新增（岗位未提出，只能要求补证）");
  expect(text).toContain("已保存正文 第 5 段");
  expect(text).toContain("不是独立专家共识");
  expect(text).toContain("不是通过结论");
  expect(text).not.toContain("通过 ·");
});

it("shows a failed ruling's raw reply", async () => {
  setup(
    rawTask({
      attempts: [
        attempt({ status: "failed", error: "TeamReviewOutputInvalid" }),
      ],
    }),
    rawRuling({
      status: "failed",
      summary: null,
      rulings: [],
      additions: [],
      counts: {},
      error: "TeamReviewOutputInvalid",
      raw_reply: '{"summary": "漏了一条"}',
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  fireEvent.click(await screen.findByRole("button", { name: "查看总编裁决" }));
  const region = await screen.findByRole("region", { name: "总编裁决" });
  const text = region.textContent ?? "";
  expect(text).toContain("失败原因：TeamReviewOutputInvalid。未自动重发");
  expect(text).toContain("漏了一条");
});

function rawArcReview() {
  return {
    id: REF,
    chapter_id: chapterId,
    kind: "chapter_review",
    label: "章末评审",
    operation: "chapter_review",
    status: "completed",
    version: 3,
    model: local,
    target: {
      id: "target-one",
      kind: "manuscript",
      label: "已保存正文: 本章",
      fingerprint: DIGEST,
      characters: 40,
      pieces: 1,
      stale: false,
      stale_note: null,
    },
    material: [
      {
        source: "volume_outline",
        label: "本卷章节与卷纲",
        characters: 80,
        references: 3,
      },
      {
        source: "book_plan",
        label: "全书分卷计划(主线、阶段与伏笔)",
        characters: 60,
        references: 1,
      },
    ],
    fact_ids: [],
    stats: [],
    stats_note: null,
    verdict: "issues",
    verdict_label: "有问题",
    summary: "安静收束",
    opinions: [
      {
        quote: "夜里没有人说话。",
        occurrence: null,
        aspect: "紧张与舒缓",
        nature: "craft",
        nature_label: "写法问题",
        judgement: "aesthetic",
        judgement_label: "审美建议",
        evidence: [{ kind: "text", quote: "靠着船舷睡了", fact_id: null }],
        impact: "节奏放缓",
        suggestion: "结尾加一个反转",
        disposition: "revise",
        disposition_label: "修改",
        uncertainty: "medium",
        uncertainty_note: "",
        downgraded: false,
        downgrade_note: null,
        locations: [location(1)],
        assumption: true,
        assumption_note: "涉及读者期待或商业效果，只能作为假设(服务端标注)",
        notes: [
          "安静或过渡章节可以合理收束，不要求每章反转或高潮; 已改为审美建议",
        ],
      },
    ],
    pacing: "quiet",
    pacing_label: "安静/收束",
    error: null,
    raw_reply: null,
    raw_reply_truncated: false,
    independence_note: "本岗准备与发送时未读取其他岗位的意见。",
    note: "意见只是记录，不代表通过或否决。",
    created_at: "now",
    updated_at: "now",
  };
}

it("offers chapter and volume reviews as an explicit single check and shows their rules", async () => {
  const check = {
    ...roleBase,
    key: "check",
    kind: "chapter_review",
    label: "章末评审",
    stage: "P2-05",
    depends_on: [],
    state: "completed",
    result_ref: REF,
    result_summary: "有问题 · 1 条意见",
    sent_attempts: 1,
    attempts: [attempt()],
  };
  const { client, reviews } = setup(
    rawTask({}, "single_check", [check]),
    rawRuling(),
    rawArcReview(),
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  const role = await screen.findByRole("combobox", { name: "检查岗位" });
  expect(
    within(role)
      .getAllByRole("option")
      .map((item) => item.textContent),
  ).toContain("章末评审");
  expect(screen.queryByText(/章卷评审：章末或卷末由作者按需发起/u)).toBeNull();
  fireEvent.change(role, { target: { value: "volume_review" } });
  expect(
    screen.getByText(/章卷评审：章末或卷末由作者按需发起/u).textContent,
  ).toContain("不要求每章反转");
  fireEvent.change(screen.getByRole("combobox", { name: "审稿对象" }), {
    target: { value: "manuscript::" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: "创建团队任务（不发送）" }),
  );
  await screen.findByText(/尚未发送任何请求|全部岗位已有结果/u);
  expect(client.create).toHaveBeenCalledWith(
    chapterId,
    expect.objectContaining({
      mode: "single_check",
      check_kind: "volume_review",
    }),
  );
  expect(client.send).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button", { name: "查看意见" }));
  const region = await screen.findByRole("region", { name: "章末评审意见" });
  expect(reviews.get).toHaveBeenCalledWith(chapterId, REF);
  const text = region.textContent ?? "";
  expect(text).toContain("收尾节奏：安静/收束");
  expect(text).toContain("判断：审美建议");
  expect(text).toContain("假设：涉及读者期待");
  expect(text).toContain("说明：安静或过渡章节可以合理收束");
  expect(text).toContain("本卷章节与卷纲");
});
