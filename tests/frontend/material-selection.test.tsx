import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { securitySession } from "../../frontend/src/api/security-session";
import {
  applySelectionChange,
  materialSelectionClient,
  parseSelectionManifest,
  type SelectionManifest,
} from "../../frontend/src/features/novel-structure/api/material-selection";
import { parseWorkflowRun } from "../../frontend/src/features/novel-structure/api/ai-workflow";
import { MaterialSelectionList } from "../../frontend/src/features/novel-structure/components/MaterialSelectionList";
import { parseMemoryReview } from "../../frontend/src/features/novel-structure/api/story-memory";
import { StoryMemoryWorkbench } from "../../frontend/src/features/novel-structure/components/StoryMemoryWorkbench";
import { MemoryRouter } from "react-router";
import { chapterId, structureProjectId } from "./novel-structure-support";
import {
  memoryClient,
  memoryReview,
  memoryWorkspace,
} from "./story-memory-support";
import { allowFakeAnalysisEstimates } from "./analysis-estimate-support";
import { studyModel } from "./writing-preparation-support";

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.href;
  return input.url;
}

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

const selection: SelectionManifest = {
  purpose: "writer",
  branch_id: null,
  at_event_id: "event-vigil",
  at_event_title: "弟弟守灵",
  time_note: "取本章(本场)关联事件中故事时间最早者作为时点",
  viewpoint_character_id: "chr_younger",
  viewpoint_name: "弟弟",
  policy_version: 2,
  retrieval_mode: "fallback",
  retrieval_note: "词条与别名逐字匹配(不依赖语义服务);语义索引不可用",
  items: [
    {
      key: "source:previous_chapter",
      kind: "chapter",
      title: "上文结尾:第 1 卷《窗台》",
      decision: "included",
      reason: "叙述顺序上的上文结尾;跨卷衔接",
      source: "previous_chapter",
      required: true,
      pinned: false,
      characters: 40,
      visibility: "narrative",
      references: [["chp_1", "rev_1"]],
      matched_terms: [],
    },
    {
      key: "stance:belief",
      kind: "stance",
      title: "弟弟相信:父亲病故",
      decision: "included",
      reason: "视角人物在本场时点的有效认知(必需)",
      source: "character_knowledge",
      required: true,
      pinned: false,
      characters: 50,
      visibility: "character",
      references: [["belief", "r1"]],
      matched_terms: [],
    },
    {
      key: "fact:jade",
      kind: "fact",
      title: "玉玦背面",
      decision: "included",
      reason: "本次请求提及:玉玦",
      source: "story_memory",
      required: false,
      pinned: false,
      characters: 120,
      visibility: "narrative",
      references: [["jade", "r2"]],
      matched_terms: ["玉玦", "那块玉"],
    },
    {
      key: "event:market",
      kind: "event",
      title: "前因《集市》",
      decision: "omitted",
      reason: "作者排除",
      source: "story_causes",
      required: false,
      pinned: false,
      characters: 0,
      visibility: "narrative",
      references: [],
      matched_terms: [],
    },
    {
      key: "fact:weather",
      kind: "fact",
      title: "第1日天气",
      decision: "omitted",
      reason: "事实召回预算不足(24 项 / 10000 字)",
      source: "story_memory",
      required: false,
      pinned: false,
      characters: 0,
      visibility: "narrative",
      references: [],
      matched_terms: [],
    },
  ],
  notes: ["已排除故事时间在本场时点之后的事件 1 项(倒叙不继承未来)"],
  checked: ["权限:未披露的秘密未出现在任何发送来源中"],
};

describe("P1-04 选材清单解析", () => {
  it("旧请求没有选材清单时为 null，格式错误时拒绝", () => {
    expect(parseSelectionManifest(undefined)).toBeNull();
    expect(parseSelectionManifest(null)).toBeNull();
    expect(parseSelectionManifest(selection)).toEqual(selection);
    expect(() =>
      parseSelectionManifest({ ...selection, purpose: "editor" }),
    ).toThrow();
    expect(() =>
      parseSelectionManifest({
        ...selection,
        items: [{ ...selection.items[0], references: [["only-one"]] }],
      }),
    ).toThrow();
  });

  it("任务解析保留选材清单，旧任务不补造", () => {
    const base = {
      run_id: "run-one",
      chapter_id: chapterId,
      operation: "continue",
      status: "ready",
      base_revision_id: "revision-one",
      base_version: 1,
      current_revision_id: "revision-one",
      current_version: 1,
      instruction: "",
      selected_text: "",
      profile_id: null,
      max_steps: 5,
      max_output_characters: 1500,
      generated_steps: 0,
      generated_characters: 0,
      candidates: [],
      last_error: null,
    };
    const manifest = {
      included_sources: ["current_chapter"],
      omitted_sources: [],
      truncated: false,
      character_count: 4,
      sources: [],
    };
    const old = parseWorkflowRun(
      { ...base, context: { text: "", sha256: "a".repeat(64), manifest } },
      chapterId,
    );
    expect(old.context.manifest.selection).toBeUndefined();
    const fresh = parseWorkflowRun(
      {
        ...base,
        context: {
          text: "",
          sha256: "a".repeat(64),
          manifest: { ...manifest, selection },
        },
      },
      chapterId,
    );
    expect(fresh.context.manifest.selection).toEqual(selection);
  });

  it("固定、排除与恢复：事实走事实召回设置，其余走选材设置，同一项只取其一", () => {
    const policy = {
      version: 3,
      pinned_fact_ids: ["old"],
      excluded_fact_ids: ["jade"],
      pinned_items: ["event:market"],
      excluded_items: ["source:story_bible"],
    };
    expect(applySelectionChange(policy, "fact:jade", "pin")).toEqual({
      pinned_fact_ids: ["old", "jade"],
      excluded_fact_ids: [],
      pinned_items: ["event:market"],
      excluded_items: ["source:story_bible"],
    });
    expect(applySelectionChange(policy, "event:market", "exclude")).toEqual({
      pinned_fact_ids: ["old"],
      excluded_fact_ids: ["jade"],
      pinned_items: [],
      excluded_items: ["source:story_bible", "event:market"],
    });
    expect(
      applySelectionChange(policy, "source:story_bible", "restore"),
    ).toEqual({
      pinned_fact_ids: ["old"],
      excluded_fact_ids: ["jade"],
      pinned_items: ["event:market"],
      excluded_items: [],
    });
    // A broad source can only be excluded, never pinned.
    expect(
      applySelectionChange(policy, "source:outline", "pin").pinned_items,
    ).toEqual(["event:market"]);
  });

  it("修改选材设置时读取版本、带 CSRF 写回，并保留其他选择", async () => {
    const fetcher = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetcher);
    const current = {
      chapter_id: chapterId,
      version: 4,
      pinned_fact_ids: [],
      excluded_fact_ids: [],
      updated_at: null,
      pinned_items: [],
      excluded_items: ["source:outline"],
    };
    fetcher.mockResolvedValueOnce(Response.json(current)).mockResolvedValueOnce(
      Response.json({
        ...current,
        version: 5,
        excluded_items: ["source:outline", "source:story_bible"],
      }),
    );
    const saved = await materialSelectionClient.change(
      chapterId,
      "source:story_bible",
      "exclude",
    );
    expect(saved.version).toBe(5);
    const [url, options] = fetcher.mock.calls[1];
    expect(requestUrl(url)).toContain(`/chapters/${chapterId}/recall-policy`);
    expect(options?.method).toBe("PUT");
    expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe(
      "fake-csrf-proof".repeat(3),
    );
    expect(JSON.parse(options?.body as string)).toEqual({
      pinned_fact_ids: [],
      excluded_fact_ids: [],
      pinned_items: [],
      excluded_items: ["source:outline", "source:story_bible"],
      expected_version: 4,
    });
    fetcher.mockResolvedValueOnce(Response.json(current)).mockResolvedValueOnce(
      Response.json(
        {
          error: {
            code: "STORY_CONTROL_CONFLICT",
            message: "x",
            details: {},
            retryable: false,
            suggested_action: null,
          },
          request_id: "r",
        },
        { status: 409 },
      ),
    );
    await expect(
      materialSelectionClient.change(chapterId, "event:a", "pin"),
    ).rejects.toThrow("本章选材设置已在别处修改");
  });
});

describe("P1-04 MaterialSelectionList（写作助手预览）", () => {
  it("列出时点、视角、检索方式、核查、纳入与省略理由", () => {
    render(<MaterialSelectionList selection={selection} />);
    expect(screen.getByText(/故事时点：弟弟守灵/u)).toBeInTheDocument();
    expect(screen.getByText(/视角：弟弟/u)).toBeInTheDocument();
    expect(
      screen.getByText(/语义服务不可用，已降级为词条、别名与文字关联/u),
    ).toBeInTheDocument();
    expect(screen.getByText(/本章选材设置第 2 版/u)).toBeInTheDocument();
    expect(
      screen.getByText("权限:未披露的秘密未出现在任何发送来源中"),
    ).toBeInTheDocument();
    const included = screen.getByRole("list", { name: "纳入的选材" });
    expect(included).toHaveTextContent("上文结尾:第 1 卷《窗台》");
    expect(included).toHaveTextContent("人物所信（非客观事实）");
    expect(included).toHaveTextContent("命中：玉玦、那块玉");
    expect(included).toHaveTextContent("必需");
    const omitted = screen.getByRole("list", { name: "省略的选材" });
    expect(omitted).toHaveTextContent("事实召回预算不足");
    expect(omitted).toHaveTextContent("作者排除");
    // Read-only without a change handler.
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("旧请求显示未记录，不补造清单", () => {
    render(<MaterialSelectionList selection={null} />);
    expect(screen.getByText(/未记录（未知）/u)).toBeInTheDocument();
  });

  it("固定、排除与恢复只用于下次准备；失败时提示且不改变本次清单", async () => {
    const onChange = vi
      .fn<(key: string, change: string) => Promise<void>>()
      .mockResolvedValue(undefined);
    render(<MaterialSelectionList selection={selection} onChange={onChange} />);
    const included = screen.getByRole("list", { name: "纳入的选材" });
    const pins = included.querySelectorAll("button");
    // The previous ending can be excluded but not pinned; facts and beliefs can be both.
    expect([...pins].map((button) => button.textContent)).toEqual([
      "排除",
      "固定",
      "排除",
      "固定",
      "排除",
    ]);
    fireEvent.click(pins[1]);
    await waitFor(() =>
      expect(onChange).toHaveBeenCalledWith("stance:belief", "pin"),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      "将用于下次准备，本次请求不变",
    );
    fireEvent.click(screen.getByRole("button", { name: "恢复默认" }));
    await waitFor(() =>
      expect(onChange).toHaveBeenCalledWith("event:market", "restore"),
    );
    fireEvent.click(screen.getByRole("button", { name: "固定纳入" }));
    await waitFor(() =>
      expect(onChange).toHaveBeenCalledWith("fact:weather", "pin"),
    );
    onChange.mockRejectedValueOnce(
      new Error("选材设置未保存，已准备的任务不受影响。"),
    );
    fireEvent.click(pins[0]);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "选材设置未保存",
    );
    expect(onChange).toHaveBeenLastCalledWith(
      "source:previous_chapter",
      "exclude",
    );
  });
});

describe("P1-04 评审面板只读选材清单", () => {
  const reviewerSelection: SelectionManifest = {
    ...selection,
    purpose: "reviewer",
  };
  function rawReview(material: unknown) {
    return {
      ...memoryReview(),
      project_id: structureProjectId,
      kind: "review",
      revision_id: "review-revision",
      updated_at: "Sat 2026-10-17 8:00 AM CST (UTC+08:00)",
      ...(material === undefined ? {} : { material }),
    };
  }

  it("解析评审冻结的选材清单；旧评审不补造，格式错误拒绝", () => {
    const parsed = parseMemoryReview(
      rawReview({ text: "材料", selection: reviewerSelection }),
      structureProjectId,
      chapterId,
    );
    expect(parsed.material_selection?.purpose).toBe("reviewer");
    expect(parsed.material_selection?.items).toHaveLength(
      reviewerSelection.items.length,
    );
    expect(
      parseMemoryReview(rawReview(undefined), structureProjectId, chapterId)
        .material_selection,
    ).toBeUndefined();
    expect(
      parseMemoryReview(rawReview(null), structureProjectId, chapterId)
        .material_selection,
    ).toBeNull();
    expect(() =>
      parseMemoryReview(
        rawReview({ text: "材料", selection: { purpose: "x" } }),
        structureProjectId,
        chapterId,
      ),
    ).toThrow();
  });

  it("评审面板只读显示选材清单，没有固定或排除按钮", async () => {
    allowFakeAnalysisEstimates();
    const client = memoryClient({
      workspace: vi.fn().mockResolvedValue(
        memoryWorkspace({
          reviews: [memoryReview({ material_selection: reviewerSelection })],
        }),
      ),
    });
    render(
      <MemoryRouter>
        <StoryMemoryWorkbench
          projectId={structureProjectId}
          chapterId={chapterId}
          sourceRevision="chapter-revision-one"
          profile={studyModel}
          disabled={false}
          onRewrite={vi.fn()}
          client={client}
        />
      </MemoryRouter>,
    );
    const region = await screen.findByRole("region", { name: "评审选材清单" });
    expect(region).toHaveTextContent("玉玦背面");
    expect(region).toHaveTextContent("弟弟相信");
    expect(region.querySelectorAll("button")).toHaveLength(0);
  });

  it("旧评审在评审面板显示未记录", async () => {
    allowFakeAnalysisEstimates();
    render(
      <MemoryRouter>
        <StoryMemoryWorkbench
          projectId={structureProjectId}
          chapterId={chapterId}
          sourceRevision="chapter-revision-one"
          profile={studyModel}
          disabled={false}
          onRewrite={vi.fn()}
          client={memoryClient()}
        />
      </MemoryRouter>,
    );
    const region = await screen.findByRole("region", { name: "评审选材清单" });
    expect(region).toHaveTextContent("未记录（未知）");
  });
});
