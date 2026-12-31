import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "../../frontend/src/api/errors";
import { securitySession } from "../../frontend/src/api/security-session";
import {
  locationLabel,
  parseLocations,
  parseReviewTarget,
  parseTargetOptions,
  reviewTargetClient,
  reviewTargetError,
  type ReviewTarget,
  type ReviewTargetClient,
  type ReviewTargetOption,
  type ReviewTargetRef,
  type TargetLocation,
} from "../../frontend/src/features/novel-structure/api/review-target";
import { parseMemoryReview } from "../../frontend/src/features/novel-structure/api/story-memory";
import { StoryMemoryWorkbench } from "../../frontend/src/features/novel-structure/components/StoryMemoryWorkbench";
import { allowFakeAnalysisEstimates } from "./analysis-estimate-support";
import { chapterId, structureProjectId } from "./novel-structure-support";
import {
  memoryClient,
  memoryReview,
  memoryWorkspace,
} from "./story-memory-support";
import { studyModel } from "./writing-preparation-support";

const REPEAT = "他把门推开，又把门关上。";
const CANDIDATE = REPEAT.repeat(20);
const DIGEST = "a".repeat(64);

beforeEach(allowFakeAnalysisEstimates);
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  securitySession.clear();
});

function option(patch: Partial<ReviewTargetOption> = {}): ReviewTargetOption {
  return {
    kind: "segment_candidate",
    label: "逐段候选(1 段)",
    source_id: "run-one",
    item_ids: ["candidate-one"],
    baseline_revision_id: "chapter-revision-one",
    fingerprint: DIGEST,
    characters: 240,
    pieces: 1,
    preview: CANDIDATE.slice(0, 80),
    problems: [],
    dependency_note: null,
    ...patch,
  };
}
function ref(patch: Partial<ReviewTargetRef> = {}): ReviewTargetRef {
  return {
    id: "target-one",
    kind: "segment_candidate",
    label: "逐段候选(1 段)",
    fingerprint: DIGEST,
    baseline_revision_id: "chapter-revision-one",
    pieces: [
      {
        key: "candidate:candidate-one",
        label: "第 1 个候选",
        origin: "model",
        start: 0,
        end: CANDIDATE.length,
      },
    ],
    context: {
      before: "雨😀雨。",
      before_truncated: false,
      after: "",
      after_truncated: false,
      original: null,
    },
    protected: [],
    protection_note: "",
    truncated: false,
    ...patch,
  };
}
function target(patch: Partial<ReviewTarget> = {}): ReviewTarget {
  return {
    ...ref(),
    chapter_id: chapterId,
    text: CANDIDATE,
    characters: 240,
    status: "current",
    reasons: [],
    dependency_note: null,
    ...patch,
  };
}
function locations(): TargetLocation[] {
  return Array.from({ length: 20 }, (_, index) => ({
    piece: 0,
    piece_label: "第 1 个候选",
    paragraph: 1,
    start: index * REPEAT.length,
    end: (index + 1) * REPEAT.length,
    chapter_start: null,
    chapter_end: null,
    occurrence: index + 1,
    occurrences: 20,
  }));
}
function targetClient(
  patch: Partial<ReviewTargetClient> = {},
): ReviewTargetClient {
  return {
    options: vi.fn().mockResolvedValue({
      chapter_id: chapterId,
      revision_id: "chapter-revision-one",
      items: [
        option({
          kind: "manuscript",
          label: "已保存正文(全文)",
          source_id: null,
          item_ids: [],
        }),
        option(),
        option({
          kind: "chapter_draft",
          label: "整章候选稿(2 段)",
          source_id: "draft-one",
          item_ids: ["0", "1"],
          problems: ["正文已在候选准备后修改"],
        }),
      ],
    }),
    freeze: vi.fn().mockResolvedValue(target()),
    ...patch,
  };
}
async function setup(
  client = memoryClient(),
  targets: ReviewTargetClient = targetClient(),
) {
  const onRewrite = vi.fn();
  render(
    <MemoryRouter>
      <StoryMemoryWorkbench
        projectId={structureProjectId}
        chapterId={chapterId}
        sourceRevision="chapter-revision-one"
        profile={studyModel}
        disabled={false}
        onRewrite={onRewrite}
        client={client}
        targetClient={targets}
      />
    </MemoryRouter>,
  );
  await waitFor(() => expect(client.workspace).toHaveBeenCalled());
  await act(() => Promise.resolve());
  return { client, targets, onRewrite };
}

it("parses options, targets and locations strictly and labels positions", () => {
  const raw = { chapter_id: chapterId, revision_id: "r", items: [option()] };
  expect(parseTargetOptions(raw, chapterId).items[0]).toEqual(option());
  expect(() => parseTargetOptions(raw, "chp_other")).toThrow(/无法安全读取/u);
  expect(() =>
    parseTargetOptions(
      { ...raw, items: [{ ...option(), kind: "unknown" }] },
      chapterId,
    ),
  ).toThrow(/无法安全读取/u);
  const full = { ...target(), project_id: structureProjectId, extra: 1 };
  expect(parseReviewTarget(full, chapterId)).toEqual(target());
  expect(() => parseReviewTarget({ ...full, text: "短" }, chapterId)).toThrow(
    /无法安全读取/u,
  );
  expect(() => parseLocations([[]], 2)).toThrow(/无法安全读取/u);
  const [first, , third] = locations();
  expect(locationLabel(first)).toBe(
    "第 1 个候选 第 1 段落 第 1–12 字，第 1/20 处",
  );
  expect(locationLabel(third)).toContain("第 25–36 字，第 3/20 处");
  expect(
    locationLabel({
      ...first,
      occurrences: 1,
      piece_label: "已保存正文",
      paragraph: 3,
      start: 2,
      end: 4,
      chapter_start: 20,
      chapter_end: 22,
    }),
  ).toBe("已保存正文 第 3 段落 第 3–4 字（正文第 21 字起）");
});

it("decodes a review frozen on a target with every repeated location", () => {
  const raw = {
    ...memoryReview({ content: CANDIDATE, status: "completed" }),
    project_id: structureProjectId,
    kind: "review",
    revision_id: "review-revision",
    updated_at: "now",
    result: {
      summary: "重复",
      facts: [],
      findings: [
        {
          quote: REPEAT,
          explanation: "重复",
          instruction: "核对",
          fact_ids: [],
        },
      ],
    },
    target: ref(),
    locations: [locations()],
    target_note: "第 1 个候选(作者修改版)的有效文本已修改",
  };
  const parsed = parseMemoryReview(raw, structureProjectId, chapterId);
  expect(parsed.target).toEqual(ref());
  expect(parsed.locations?.[0]).toHaveLength(20);
  expect(parsed.target_note).toContain("有效文本已修改");
  // A frozen piece outside the reviewed text cannot be trusted.
  expect(() =>
    parseMemoryReview(
      {
        ...raw,
        target: ref({
          pieces: [{ ...ref().pieces[0], end: CANDIDATE.length + 1 }],
        }),
      },
      structureProjectId,
      chapterId,
    ),
  ).toThrow(/无法安全读取/u);
  expect(() =>
    parseMemoryReview({ ...raw, locations: [] }, structureProjectId, chapterId),
  ).toThrow(/无法安全读取/u);
});

it("freezes exactly the option the author saw with CSRF and maps changes", async () => {
  vi.spyOn(securitySession, "getValidSession").mockResolvedValue({
    csrfToken: "test-proof",
    expiresAtMilliseconds: Date.now() + 60000,
  });
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({
        chapter_id: chapterId,
        revision_id: "chapter-revision-one",
        items: [option()],
      }),
    )
    .mockResolvedValueOnce(Response.json({ ...target(), status: "current" }));
  vi.stubGlobal("fetch", fetcher);
  const listed = await reviewTargetClient.options(chapterId);
  await reviewTargetClient.freeze(
    chapterId,
    listed.items[0],
    "chapter-revision-one",
  );
  const [optionsCall, freezeCall] = fetcher.mock.calls as [
    string,
    RequestInit,
  ][];
  expect(optionsCall[0]).toContain(
    `chapters/${chapterId}/review-targets/options`,
  );
  expect(freezeCall[0]).toMatch(/review-targets$/u);
  expect(freezeCall[1].method).toBe("POST");
  expect(new Headers(freezeCall[1].headers).get("X-CSRF-Token")).toBe(
    "test-proof",
  );
  expect(JSON.parse(freezeCall[1].body as string)).toEqual({
    kind: "segment_candidate",
    source_id: "run-one",
    item_ids: ["candidate-one"],
    expected_revision_id: "chapter-revision-one",
    expected_fingerprint: DIGEST,
  });
  const changed = reviewTargetError(
    new ApiError({
      code: "REVIEW_TARGET_CHANGED",
      status: 409,
      message: "private",
      details: { reasons: ["第 1 个候选已采用"] },
      retryable: false,
      suggestedAction: null,
      requestId: null,
    }),
  );
  expect(changed.message).toContain("第 1 个候选已采用");
  expect(changed.message).toContain("未调用模型");
});

it("reads candidates only on request, freezes the chosen one and reviews that target", async () => {
  const client = memoryClient({
    prepare: vi.fn().mockResolvedValue(memoryReview({ id: "review-two" })),
  });
  const { targets } = await setup(client);
  expect(targets.options).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "查找可在采用前审阅的候选" }),
  );
  await waitFor(() => expect(targets.options).toHaveBeenCalledWith(chapterId));
  const picker = screen.getByRole("combobox", { name: "审稿对象" });
  const optionLabels = () =>
    within(picker)
      .getAllByRole("option")
      .map((item) => item.textContent ?? "");
  // Candidate options render after the request resolves; wait for them on slow runners.
  await waitFor(() =>
    expect(
      optionLabels().some((item) => item.includes("逐段候选：逐段候选(1 段)")),
    ).toBe(true),
  );
  const labels = optionLabels();
  // The saved text keeps the original path; candidates with problems cannot be chosen.
  expect(labels[0]).toContain("已保存正文");
  const blocked = within(picker).getByRole("option", { name: /不可审/u });
  expect(blocked).toBeDisabled();
  fireEvent.change(picker, {
    target: { value: "segment_candidate:run-one:candidate-one" },
  });
  fireEvent.click(screen.getByRole("button", { name: "冻结候选并准备评审" }));
  await screen.findByText(/已冻结审稿对象/u);
  expect(targets.freeze).toHaveBeenCalledWith(
    chapterId,
    option(),
    "chapter-revision-one",
  );
  expect(client.prepare).toHaveBeenCalledWith(
    structureProjectId,
    chapterId,
    "chapter-revision-one",
    studyModel.id,
    null,
    "target-one",
  );
  expect(client.send).not.toHaveBeenCalled();
});

it("shows the frozen target, every location and keeps changed opinions only as history", async () => {
  const review = memoryReview({
    content: CANDIDATE,
    status: "completed",
    stale: true,
    target: ref(),
    target_note: "第 1 个候选(作者修改版)的有效文本已修改",
    locations: [locations()],
    result: {
      summary: "同一句重复",
      facts: [],
      findings: [
        {
          quote: REPEAT,
          explanation: "重复 20 次",
          instruction: "确认是否刻意",
          fact_ids: [],
        },
      ],
    },
  });
  const client = memoryClient({
    workspace: vi
      .fn()
      .mockResolvedValue(memoryWorkspace({ reviews: [review] })),
  });
  const { onRewrite } = await setup(client);
  const section = screen.getByRole("region", { name: "评审的审稿对象" });
  expect(section).toHaveTextContent("审稿对象：逐段候选");
  expect(section).toHaveTextContent("第 1 个候选（模型原稿，第 1–240 字）");
  expect(section).toHaveTextContent("候选尚未采用");
  expect(section).toHaveTextContent(
    "审稿对象已改变：第 1 个候选(作者修改版)的有效文本已修改",
  );
  expect(section).toHaveTextContent("不再是当前稿的结论");
  const positions = within(screen.getByRole("list", { name: "意见位置" }))
    .getAllByRole("listitem")
    .map((item) => item.textContent);
  expect(positions).toHaveLength(20);
  expect(positions[19]).toContain("第 229–240 字，第 20/20 处");
  const rewrite = screen.getByRole("button", { name: "按此建议准备改写" });
  expect(rewrite).toBeDisabled();
  expect(
    screen.getByText(/请在候选处修改后重新冻结并审阅/u),
  ).toBeInTheDocument();
  fireEvent.click(rewrite);
  expect(onRewrite).not.toHaveBeenCalled();
});
