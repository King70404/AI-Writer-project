import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../../frontend/src/api/errors";
import { securitySession } from "../../frontend/src/api/security-session";
import type {
  ReviewTargetClient,
  ReviewTargetOption,
} from "../../frontend/src/features/novel-structure/api/review-target";
import {
  parseTeamReview,
  teamReviewClient,
  teamReviewError,
  type TeamReviewClient,
} from "../../frontend/src/features/novel-structure/api/team-review";
import {
  parseTeamOptions,
  parseTeamTask,
  type TeamTaskClient,
} from "../../frontend/src/features/novel-structure/api/team-task";
import { TeamTaskPanel } from "../../frontend/src/features/novel-structure/components/TeamTaskPanel";
import { chapterId } from "./novel-structure-support";

const DIGEST = "c".repeat(64);
const REF = "0f8fad5b-d9cb-469f-a165-70867728950e";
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
const location = (occurrence: number, paragraph: number, occurrences = 1) => ({
  piece: 0,
  piece_label: "已保存正文",
  paragraph,
  start: 0,
  end: 4,
  chapter_start: null,
  chapter_end: null,
  occurrence,
  occurrences,
});

function rawReview(patch: Record<string, unknown> = {}) {
  return {
    id: REF,
    chapter_id: chapterId,
    kind: "continuity",
    label: "连续性",
    operation: "continuity_review",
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
        source: "character_knowledge",
        label: "认知与信息传播",
        characters: 120,
        references: 2,
      },
    ],
    fact_ids: ["fact-1"],
    stats: [],
    stats_note: null,
    verdict: "issues",
    verdict_label: "有问题",
    summary: "两处待核",
    opinions: [
      {
        quote: "弟弟信了。",
        occurrence: null,
        aspect: "认知",
        nature: "character_misbelief",
        nature_label: "角色误信",
        judgement: "aesthetic",
        judgement_label: "审美建议",
        evidence: [{ kind: "material", quote: "父亲病故", fact_id: null }],
        impact: "读者需知道这是误信",
        suggestion: "保留",
        disposition: "keep",
        disposition_label: "建议保留",
        uncertainty: "low",
        uncertainty_note: "",
        downgraded: false,
        downgrade_note: null,
        assumption: false,
        assumption_note: "",
        notes: [],
        locations: [location(1, 3)],
      },
      {
        quote: "父亲明日才下葬。",
        occurrence: null,
        aspect: "时间",
        nature: "fact_conflict",
        nature_label: "事实冲突",
        judgement: "certain_conflict",
        judgement_label: "确定冲突",
        evidence: [{ kind: "fact", quote: null, fact_id: "fact-1" }],
        impact: "与下葬时间冲突",
        suggestion: "改为已下葬",
        disposition: "revise",
        disposition_label: "修改",
        uncertainty: "medium",
        uncertainty_note: "可能是作者有意改动",
        downgraded: false,
        downgrade_note: null,
        assumption: false,
        assumption_note: "",
        notes: [],
        locations: [location(1, 4)],
      },
    ],
    pacing: null,
    pacing_label: null,
    error: null,
    raw_reply: null,
    raw_reply_truncated: false,
    independence_note: "本岗准备与发送时未读取其他岗位的意见。",
    note: "意见只是记录，不代表通过或否决。",
    created_at: "now",
    updated_at: "now",
    ...patch,
  };
}

function rawAttempt(patch: Record<string, unknown> = {}) {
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
    summary: "有问题 · 2 条意见",
    findings: 2,
    reused_from: null,
    note: null,
    cost: null,
    created_at: "now",
    updated_at: "now",
    ...patch,
  };
}
function rawTask(role: Record<string, unknown>) {
  return {
    id: "task-one",
    project_id: "project",
    chapter_id: chapterId,
    mode: "single_check",
    mode_label: "单项检查",
    check_kind: role.kind,
    status: "active",
    version: 4,
    progress: "completed",
    progress_note:
      "全部 1 个岗位已有结果。这只表示各岗位都已完成，不代表稿件通过",
    target: {
      id: "target-one",
      kind: "manuscript",
      label: "已保存正文: 本章",
      status: "current",
      reasons: [],
      fingerprint: DIGEST,
    },
    writing_job_id: null,
    roles: [
      {
        key: "check",
        label: "连续性",
        stage: "P2-04",
        available: true,
        depends_on: [],
        profile_id: "default-local",
        model: local,
        state: "completed",
        reason: null,
        sendable: false,
        result_ref: REF,
        result_summary: "有问题 · 2 条意见",
        result_stale: false,
        result_note: null,
        output_target_id: null,
        reusable: [],
        sent_attempts: 1,
        attempts: [],
        ...role,
      },
    ],
    sendable: [],
    unfinished: [],
    planned_requests: 1,
    requests_sent: 1,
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
      { name: "本地模型", kind: "local", model: "writer-1", roles: ["连续性"] },
    ],
    independence_note: "单一岗位，一次请求。",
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
].map(([kind, label]) => ({
  key: "check",
  kind,
  label,
  stage: "P2-04",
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

function setup(role: Record<string, unknown>, review: unknown) {
  const task = parseTeamTask(rawTask(role), chapterId);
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
  const reviews = {
    get: vi.fn().mockResolvedValue(parseTeamReview(review, chapterId, REF)),
  } as unknown as TeamReviewClient;
  render(
    <TeamTaskPanel
      chapterId={chapterId}
      profileId="default-local"
      disabled={false}
      client={client}
      targetClient={targets}
      reviewClient={reviews}
    />,
  );
  return { client, reviews };
}

it("parses reviewer records strictly and maps read errors", () => {
  const review = parseTeamReview(rawReview(), chapterId, REF);
  expect(review.opinions.map((item) => item.nature_label)).toEqual([
    "角色误信",
    "事实冲突",
  ]);
  expect(() =>
    parseTeamReview(rawReview({ chapter_id: "other" }), chapterId, REF),
  ).toThrow();
  expect(() => parseTeamReview(rawReview(), chapterId, "other")).toThrow();
  expect(() =>
    parseTeamReview(rawReview({ status: "passed" }), chapterId, REF),
  ).toThrow();
  expect(() =>
    parseTeamReview(rawReview({ kind: "chief_editor" }), chapterId, REF),
  ).toThrow();
  expect(
    teamReviewError(
      new ApiError({
        code: "TEAM_REVIEW_NOT_FOUND",
        status: 404,
        message: "private",
        details: {},
        retryable: false,
        suggestedAction: null,
        requestId: null,
      }),
    ).message,
  ).toContain("不属于本章");
});

it("reads one record by chapter and reference without sending anything", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json(rawReview()));
  vi.stubGlobal("fetch", fetcher);
  const review = await teamReviewClient.get(chapterId, REF);
  expect(review.verdict_label).toBe("有问题");
  const [[url, init]] = fetcher.mock.calls as [string, RequestInit][];
  expect(url).toMatch(
    new RegExp(`chapters/${chapterId}/team-reviews/${REF}$`, "u"),
  );
  expect((init?.method ?? "GET").toUpperCase()).toBe("GET");
  await expect(teamReviewClient.get(chapterId, "../x")).rejects.toThrow();
});

it("lets a single check pick any registered reviewer role", async () => {
  const { client } = setup({ kind: "continuity" }, rawReview());
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  const role = await screen.findByRole("combobox", { name: "检查岗位" });
  expect(
    within(role)
      .getAllByRole("option")
      .map((item) => item.textContent),
  ).toEqual(["一致性评审", "人物与因果", "连续性", "语言叙事"]);
  fireEvent.change(role, { target: { value: "continuity" } });
  fireEvent.change(screen.getByRole("combobox", { name: "审稿对象" }), {
    target: { value: "manuscript::" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: "创建团队任务（不发送）" }),
  );
  await screen.findByText(/尚未发送任何请求/u);
  expect(client.create).toHaveBeenCalledWith(
    chapterId,
    expect.objectContaining({ mode: "single_check", check_kind: "continuity" }),
  );
  expect(client.send).not.toHaveBeenCalled();
});

it("reads opinions only on click and shows nature, judgement, evidence and locations", async () => {
  const { reviews } = setup(
    { kind: "continuity", attempts: [rawAttempt()] },
    rawReview(),
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  const view = await screen.findByRole("button", { name: "查看意见" });
  expect(reviews.get).not.toHaveBeenCalled();
  fireEvent.click(view);
  const region = await screen.findByRole("region", { name: "连续性意见" });
  expect(reviews.get).toHaveBeenCalledWith(chapterId, REF);
  const text = region.textContent ?? "";
  expect(text).toContain("结论：有问题");
  expect(text).toContain("原句：“弟弟信了。”");
  expect(text).toContain(
    "性质：角色误信 · 判断：审美建议 · 处理意见：建议保留",
  );
  expect(text).toContain("性质：事实冲突 · 判断：确定冲突 · 处理意见：修改");
  expect(text).toContain("已保存正文 第 3 段（第 1/1 处）");
  expect(text).toContain("事实（事实 fact-1）");
  expect(text).toContain("不确定性：中（可能是作者有意改动）");
  expect(text).toContain("未读取其他岗位的意见");
  expect(text).toContain("不代表通过或否决");
});

it("shows repeated-sentence locations, a downgraded statistics opinion and a failed raw reply", async () => {
  const line = "他又抬手摸了摸腰间的刀。";
  const repeated = rawReview({
    kind: "language_narrative",
    label: "语言叙事",
    operation: "language_review",
    stats: [
      {
        kind: "repeated_sentence",
        text: line,
        count: 20,
        locations: Array.from({ length: 20 }, (_, index) =>
          location(index + 1, index + 1, 20),
        ),
      },
    ],
    stats_note: "以下为本地确定性结构统计，只作线索",
    opinions: [
      {
        ...rawReview().opinions[0],
        quote: line,
        aspect: "重复动作",
        nature: "craft",
        nature_label: "写法问题",
        judgement: "possible_risk",
        judgement_label: "可能风险",
        evidence: [{ kind: "stats", quote: line, fact_id: null }],
        disposition: "keep",
        disposition_label: "建议保留",
        downgraded: true,
        downgrade_note: "仅以结构统计为证据，已由确定冲突降为可能风险",
        assumption: false,
        assumption_note: "",
        notes: [],
        locations: Array.from({ length: 20 }, (_, index) =>
          location(index + 1, index + 1, 20),
        ),
      },
    ],
  });
  setup(
    {
      kind: "language_narrative",
      label: "语言叙事",
      attempts: [rawAttempt()],
    },
    repeated,
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  fireEvent.click(await screen.findByRole("button", { name: "查看意见" }));
  const region = await screen.findByRole("region", { name: "语言叙事意见" });
  const text = region.textContent ?? "";
  expect(text).toContain("已由确定冲突降为可能风险");
  expect(text).toContain("第 20/20 处");
  expect(text).toContain("证据：结构统计");
  expect(text).toContain("结构统计（只作线索）");
  expect(text).toContain(`重复句：“${line}” ×20`);
});

it("shows the raw reply of a failed reviewer request", async () => {
  setup(
    {
      kind: "character_causality",
      label: "人物与因果",
      state: "failed",
      reason: "失败(TeamReviewOutputInvalid)，未自动重发，可人工重试",
      result_ref: null,
      result_summary: null,
      attempts: [
        rawAttempt({ status: "failed", error: "TeamReviewOutputInvalid" }),
      ],
    },
    rawReview({
      kind: "character_causality",
      label: "人物与因果",
      status: "failed",
      verdict: null,
      verdict_label: null,
      summary: null,
      opinions: [],
      error: "TeamReviewOutputInvalid",
      raw_reply: "这不是 JSON",
      raw_reply_truncated: false,
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "打开团队任务" }));
  fireEvent.click(await screen.findByRole("button", { name: "查看意见" }));
  const region = await screen.findByRole("region", { name: "人物与因果意见" });
  expect(region.textContent).toContain("失败原因：TeamReviewOutputInvalid");
  expect(region.textContent).toContain("未自动重发");
  expect(within(region).getByText("这不是 JSON")).toBeInTheDocument();
});
