import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type {
  AuthorEdit,
  AuthorEditClient,
  AuthorEditList,
  PreferenceDecision,
  SuggestionState,
} from "../../frontend/src/features/novel-structure/api/author-edits";
import {
  parseEditList,
  parseSuggestions,
} from "../../frontend/src/features/novel-structure/api/author-edits";
import { AuthorEditLearning } from "../../frontend/src/features/novel-structure/components/AuthorEditLearning";

const categories: AuthorEditList["categories"] = [
  { key: "correction", label: "纠错" },
  { key: "plot_change", label: "剧情改变" },
  { key: "character_voice", label: "角色声音" },
  { key: "pacing", label: "节奏" },
  { key: "aesthetic", label: "审美" },
  { key: "unspecified", label: "暂不说明" },
];

const plotEdit: AuthorEdit = {
  id: "edit-1",
  version: 1,
  location: {
    chapter_id: "chp_1",
    draft_id: "draft",
    segment_index: 0,
    revision_id: "rev",
    offset: 6,
  },
  scene: { label: "码头告别", recorded: true },
  character: { name: null, source: null },
  hunks: [
    {
      kind: "replace",
      before: "上了船",
      after: "留在了岸上",
      context_before: "最后还是",
      context_after: "，回头",
      truncated: false,
    },
  ],
  hunk_count: 1,
  features: [],
  category: null,
  category_label: "未说明",
  explained: false,
  proposal: {
    category: "plot_change",
    label: "剧情改变",
    reason: "替换了一处短内容且无风格信号",
  },
  counts_toward_style: false,
  style_exclusion: "未说明，且本地提议为“剧情改变”，不计入风格",
};

const example = (n: number, character = "阿哑") => ({
  record_id: `r${n}`,
  scene: `场景${n}`,
  character,
  before: "因为他知道",
  after: "把船票折了两折",
});

const suggestion = {
  pattern: "action_over_explanation",
  label: "用动作替代解释",
  scope_kind: "character" as const,
  scope_value: "阿哑",
  scope_label: "角色:阿哑",
  category_label: "角色声音",
  reason: "集中在“阿哑”的 3 个独立场景，先建议角色级偏好，不推广到全书",
  notes: ["有 1 个场景做了相反选择(加回解释)，请一并查看"],
  support_scenes: 3,
  counter_scenes: 1,
  support: [example(1), example(2), example(3)],
  counter: [{ ...example(4), before: "", after: "因为她觉得" }],
  exceptions: [
    { ...example(5, "话痨"), why: "发生在“话痨”的场景，不在本角色范围" },
  ],
  fingerprint: "f".repeat(64),
};

const empty: SuggestionState = {
  min_scenes: 3,
  records: 1,
  suggestions: [],
  candidate_preferences: [],
  dismissed: [],
  revoked: [],
};

const decision = (status: "confirmed" | "dismissed"): PreferenceDecision => ({
  id: `d-${status}`,
  version: 1,
  label: "用动作替代解释",
  scope_label: "角色:阿哑",
  status,
  status_label:
    status === "confirmed" ? "候选偏好(已确认，未生效)" : "已拒绝，不再提示",
  active: true,
  revoked_at: null,
});

function fakeClient(initial: SuggestionState) {
  const calls: { name: string; args: unknown[] }[] = [];
  let edit = plotEdit;
  let state = initial;
  const client: AuthorEditClient = {
    list: (...args) => {
      calls.push({ name: "list", args });
      return Promise.resolve({
        items: [edit],
        total: 1,
        unexplained: edit.explained ? 0 : 1,
        categories,
      });
    },
    classify: (...args) => {
      calls.push({ name: "classify", args });
      const input = args[2];
      edit = {
        ...edit,
        version: edit.version + 1,
        category: input.category,
        category_label: categories.find((c) => c.key === input.category)!.label,
        explained: input.category !== "unspecified",
        character: { name: input.character_name ?? null, source: "author" },
      };
      return Promise.resolve(edit);
    },
    suggestions: (...args) => {
      calls.push({ name: "suggestions", args });
      return Promise.resolve(state);
    },
    decide: (...args) => {
      calls.push({ name: "decide", args });
      const made = decision(
        args[1].decision === "confirm" ? "confirmed" : "dismissed",
      );
      state = {
        ...state,
        suggestions: [],
        candidate_preferences: made.status === "confirmed" ? [made] : [],
        dismissed: made.status === "dismissed" ? [made] : [],
      };
      return Promise.resolve(made);
    },
    revoke: (...args) => {
      calls.push({ name: "revoke", args });
      state = { ...initial };
      return Promise.resolve({ ...decision("dismissed"), active: false });
    },
  };
  return { client, calls };
}

describe("AuthorEditLearning", () => {
  it("sends nothing until opened, shows the proposal only and lets the author classify", async () => {
    const { client, calls } = fakeClient(empty);
    render(<AuthorEditLearning projectId="prj_1" client={client} />);
    expect(calls).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "从我的改稿学习" }));
    await screen.findByText("码头告别 · 第1段 · 人物:未关联");
    expect(screen.getByText("上了船")).toBeTruthy();
    expect(screen.getByText("留在了岸上")).toBeTruthy();
    expect(screen.getByText("未说明")).toBeTruthy();
    expect(screen.getByText(/仅提议:剧情改变/)).toBeTruthy();
    expect(screen.getByText("暂无建议。")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("关联人物"), {
      target: { value: "林舟" },
    });
    fireEvent.click(screen.getByRole("button", { name: "剧情改变" }));
    await screen.findByText("已记录作者分类。");
    const classify = calls.find((call) => call.name === "classify")!;
    expect(classify.args).toEqual([
      "prj_1",
      "edit-1",
      { expected_version: 1, category: "plot_change", character_name: "林舟" },
    ]);
    await waitFor(() => expect(screen.queryByText(/仅提议/)).toBeNull());
  });

  it("shows support, counter-evidence and exceptions; dismiss stops repeats until revoked", async () => {
    const { client, calls } = fakeClient({
      ...empty,
      suggestions: [suggestion],
    });
    render(
      <AuthorEditLearning
        projectId="prj_1"
        client={client}
        makeKey={() => "key-0001"}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "从我的改稿学习" }));
    const card = await screen.findByRole("article", {
      name: "建议 用动作替代解释",
    });
    expect(card.textContent).toContain("角色:阿哑");
    expect(card.textContent).toContain("先建议角色级偏好");
    expect(card.textContent).toContain("支持例(3 个场景)");
    expect(card.textContent).toContain("反证(1)");
    expect(card.textContent).toContain("例外(1)");
    expect(card.textContent).toContain("不在本角色范围");
    fireEvent.click(screen.getByRole("button", { name: "不采纳，不再提示" }));
    await screen.findByText("已拒绝，同一建议不再提示。");
    expect(calls.find((call) => call.name === "decide")!.args[1]).toEqual({
      pattern: "action_over_explanation",
      scope_kind: "character",
      scope_value: "阿哑",
      decision: "dismiss",
      evidence_fingerprint: "f".repeat(64),
      idempotency_key: "key-0001",
    });
    expect(screen.queryByRole("article")).toBeNull();
    expect(screen.getByText(/已拒绝，不再提示/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "撤销拒绝" }));
    await screen.findByText("已撤销拒绝。");
    expect(await screen.findByRole("article")).toBeTruthy();
  });

  it("confirms as a candidate preference that is not in effect", async () => {
    const { client } = fakeClient({ ...empty, suggestions: [suggestion] });
    render(<AuthorEditLearning projectId="prj_1" client={client} />);
    fireEvent.click(screen.getByRole("button", { name: "从我的改稿学习" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "确认为候选偏好" }),
    );
    await screen.findByText("已记为候选偏好(尚未生效)。");
    expect(screen.getByText(/候选偏好\(已确认，未生效\)/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "撤销确认" })).toBeTruthy();
  });

  it("rejects malformed responses", () => {
    expect(() => parseEditList({ items: "x" })).toThrow("改稿记录无法读取。");
    expect(() => parseSuggestions({ suggestions: [] })).toThrow();
  });
});
