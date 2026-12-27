import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ModelProfile } from "../../frontend/src/features/novel-structure/api/ai-workflow";
import type { ReferenceWork } from "../../frontend/src/features/novel-structure/api/reference-library";
import type {
  MechanismAnalysis,
  MechanismEstimate,
  MechanismEvidence,
  MechanismInput,
  ReferenceMechanicsClient,
} from "../../frontend/src/features/novel-structure/api/reference-mechanics";
import { ReferenceMechanics } from "../../frontend/src/features/novel-structure/components/ReferenceMechanics";

const profile: ModelProfile = {
  id: "profile",
  name: "假模型",
  kind: "local",
  base_url: "http://127.0.0.1:1",
  model: "fake",
  max_output_tokens: 100,
  has_key: false,
};

function work(id: string, title: string): ReferenceWork {
  return {
    id,
    version: 3,
    title,
    rights: { declared: true, basis: "公版作品" },
    protected_terms: [],
    suggested_terms: [],
    current_material: 1,
    materials: [],
    upload: null,
    outline: null,
  };
}
const works = [work("w1", "雨城旧书店"), work("w2", "灯塔日志")];

function evidence(
  chapter: number,
  text: string,
  scope = "A",
): MechanismEvidence {
  return {
    ref: `S${chapter}:p1.s1`,
    key: "p1.s1",
    scope,
    work_id: scope === "A" ? "w1" : "w2",
    segment_id: `seg-${scope}-${chapter}`,
    chapter_index: chapter,
    paragraph_index: 1,
    sentence_index: 1,
    text,
  };
}
const prior = evidence(1, "沈砚把伞靠在门边，没有追问那个人是谁。");
const payoff = evidence(3, "铁盒里没有地图，只有一张写着书店地址的旧船票。");

const emptyGaps: MechanismAnalysis["gaps"] = {
  missing_stages: [],
  unanalyzed_segments: [],
  chapters_without_evidence: [],
  missing_neighbour_chapters: [],
  counterexamples_without_evidence: [],
  failed_attempts: [],
};

function analysis(
  overrides: Partial<MechanismAnalysis> = {},
): MechanismAnalysis {
  return {
    id: "mech-1",
    version: 1,
    question: "为什么第2章能让人想翻下一章",
    mode: "chain",
    focus_chapter: 2,
    current_attempt: null,
    last_error: null,
    scopes: [
      {
        key: "A",
        work_id: "w1",
        work_title: "雨城旧书店",
        chapter_from: null,
        chapter_to: null,
        outcome: null,
      },
    ],
    model_snapshot: { name: "假模型", kind: "local" },
    epistemic_notice:
      "解释假设与预期读者反应都是基于文本的假设，不代表真实读者留存或作者本意。",
    result: null,
    page_turn: {
      focus_chapter: 2,
      prior: [],
      focus: [],
      next: [],
      answerable: false,
      missing: ["缺少前章证据", "缺少本章证据", "缺少后章证据"],
    },
    gaps: {
      ...emptyGaps,
      unanalyzed_segments: [
        {
          scope: "A",
          segment_id: "seg-A-4",
          chapter_index: 3,
          label: "第3章「旧址」 场景1",
          reason: "超出单次分析上限，未发送",
        },
      ],
    },
    ...overrides,
  };
}

const parts = {
  text_observation: {
    label: "文本观察",
    kind: "observation" as const,
    text: "第一章末尾不追问，第三章给出船票。",
  },
  interpretive_hypothesis: {
    label: "解释假设",
    kind: "hypothesis" as const,
    text: "可能是用前章悬念推动翻页。",
  },
  alternative_explanation: {
    label: "替代解释",
    kind: "hypothesis" as const,
    text: "也可能只是交代地点。",
  },
  counterexample: {
    label: "反例",
    kind: "observation" as const,
    text: "材料中未见反例",
  },
  expected_reader_response: {
    label: "预期读者反应（假设）",
    kind: "hypothesis" as const,
    text: "可能想知道问地图的人是谁。",
  },
};

const analyzed = analysis({
  version: 3,
  current_attempt: 1,
  result: {
    attempt: 1,
    chains: [
      {
        key: "c1",
        scope: "A",
        label: "地图之谜",
        chapters: [1, 3],
        cross_chapter: true,
        missing_stages: ["误导"],
        links: [
          {
            chain_key: "c1",
            ordinal: 1,
            stage: "读者承诺",
            chapter_index: 1,
            evidence: [prior],
          },
          {
            chain_key: "c1",
            ordinal: 2,
            stage: "兑现",
            chapter_index: 3,
            evidence: [payoff],
          },
        ],
      },
    ],
    conclusions: [
      {
        ordinal: 1,
        chain: "c1",
        scopes: ["A"],
        parts,
        evidence: [prior, payoff],
        counter_evidence: [],
      },
    ],
    comparisons: [],
  },
  page_turn: {
    focus_chapter: 2,
    prior: [prior],
    focus: [evidence(2, "账本上多了一行陌生的笔迹。")],
    next: [payoff],
    answerable: true,
    missing: [],
  },
  gaps: {
    ...emptyGaps,
    missing_stages: [{ chain: "c1", label: "地图之谜", stages: ["误导"] }],
    counterexamples_without_evidence: [1],
  },
});

function estimate(
  decision: "allowed" | "refused" = "allowed",
): MechanismEstimate {
  return {
    next: {
      estimate_method: "utf8_bytes_upper_v1",
      profile_id: "profile",
      input_characters: 100,
      input_tokens_upper: 300,
      output_tokens_upper: 100,
      price: null,
      estimated_cost_upper: null,
      currency: null,
      budget_mode: "strict",
      budget_currency: null,
      task_limit: null,
      monthly_limit: null,
      task_spent_upper: null,
      month_spent_upper: null,
      unpriced_attempts: 0,
      decision,
      reasons: [],
    },
    segments_sent: 3,
    segments_left_out: 1,
  };
}

function fakeClient(
  options: {
    created?: MechanismAnalysis;
    ran?: MechanismAnalysis;
    preview?: MechanismEstimate;
  } = {},
) {
  const calls: string[] = [];
  const inputs: MechanismInput[] = [];
  const client: ReferenceMechanicsClient = {
    list: () => Promise.resolve([]),
    get: () => Promise.resolve(options.created ?? analysis()),
    create: (_p, input) => {
      inputs.push(input);
      calls.push("create");
      return Promise.resolve(options.created ?? analysis());
    },
    estimate: () => {
      calls.push("estimate");
      return Promise.resolve(options.preview ?? estimate());
    },
    run: (_p, _a, input) => {
      calls.push(`run:${input.expected_version}:${input.cloud_consent}`);
      return Promise.resolve(options.ran ?? analyzed);
    },
  };
  return { client, calls, inputs };
}

function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

describe("ReferenceMechanics", () => {
  it("answers why readers turn the page with previous- and next-chapter evidence", async () => {
    const fake = fakeClient();
    render(
      <ReferenceMechanics
        projectId="prj"
        profile={profile}
        works={works}
        client={fake.client}
      />,
    );
    change("机制问题", "为什么第2章能让人想翻下一章");
    change("聚焦章（回答“为何想翻下一章”）", "2");
    fireEvent.click(screen.getByRole("button", { name: "建立机制分析" }));
    await screen.findByLabelText("机制分析");
    expect(fake.inputs[0]).toEqual({
      question: "为什么第2章能让人想翻下一章",
      mode: "chain",
      profile_id: "profile",
      focus_chapter: 2,
      scopes: [
        { work_id: "w1", chapter_from: null, chapter_to: null, outcome: null },
      ],
    });
    expect(screen.getByText(/证据不足：缺少前章证据/u)).toBeTruthy();
    expect(
      screen.getByText(
        "未分析：第3章「旧址」 场景1（超出单次分析上限，未发送）",
      ),
    ).toBeTruthy();
    const start = screen.getByRole("button", { name: "开始机制分析" });
    expect((start as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "机制分析发送前预估" }));
    await screen.findByLabelText("机制分析发送前预估");
    expect(screen.getByLabelText("机制分析发送前预估").textContent).toContain(
      "1 段超出上限未发送",
    );
    fireEvent.click(screen.getByRole("button", { name: "开始机制分析" }));
    await screen.findByLabelText("机制链");
    expect(fake.calls).toEqual(["create", "estimate", "run:1:false"]);
    expect(screen.getByLabelText("前章证据").textContent).toContain(
      "第1章 第1段 第1句：沈砚把伞靠在门边",
    );
    expect(screen.getByLabelText("后章证据").textContent).toContain(
      "第3章 第1段 第1句：铁盒里没有地图",
    );
    expect(screen.getByText(/地图之谜（跨第 1、3 章）/u)).toBeTruthy();
    expect(screen.getByText("预期读者反应（假设） [假设]")).toBeTruthy();
    expect(screen.getByText("文本观察")).toBeTruthy();
    expect(screen.getByText("可能是用前章悬念推动翻页。")).toBeTruthy();
    expect(screen.getByText("地图之谜 缺少环节：误导")).toBeTruthy();
    expect(screen.getByText(/结论 1 的反例未引用原文/u)).toBeTruthy();
    expect(screen.getByText(/不代表真实读者留存或作者本意/u)).toBeTruthy();
  });

  it("compares two works and worked versus failed parts with author labels", async () => {
    const side = (scope: string, title: string, label: string | null) => ({
      scope,
      work_title: title,
      outcome_label: label,
      evidence: [evidence(scope === "A" ? 1 : 3, `${title}的证据句。`, scope)],
    });
    const compared = analysis({
      mode: "compare_outcomes",
      focus_chapter: null,
      page_turn: null,
      current_attempt: 2,
      result: {
        attempt: 2,
        chains: [],
        conclusions: [],
        comparisons: [
          {
            conclusion: 1,
            sides: [
              side("A", "雨城旧书店", "作者标注：成功段落"),
              side("B", "雨城旧书店", "作者标注：失效段落"),
            ],
          },
        ],
      },
      gaps: {
        ...emptyGaps,
        failed_attempts: [{ attempt: 1, error: "LibraryOutputInvalid" }],
      },
    });
    const fake = fakeClient({ created: compared });
    render(
      <ReferenceMechanics
        projectId="prj"
        profile={profile}
        works={works}
        client={fake.client}
      />,
    );
    change("研究方式", "compare_works");
    change("机制问题", "两部作品如何用旧物件提出悬念");
    change("对照作品", "w1");
    fireEvent.click(screen.getByRole("button", { name: "建立机制分析" }));
    await screen.findByRole("alert");
    expect(screen.getByRole("alert").textContent).toBe(
      "对照两部作品时请选择不同的作品。",
    );
    change("对照作品", "w2");
    fireEvent.click(screen.getByRole("button", { name: "建立机制分析" }));
    await waitFor(() => expect(fake.inputs).toHaveLength(1));
    expect(fake.inputs[0]?.scopes.map((scope) => scope.work_id)).toEqual([
      "w1",
      "w2",
    ]);

    change("研究方式", "compare_outcomes");
    change("范围起始章", "1");
    change("范围结束章", "1");
    change("对照起始章", "3");
    fireEvent.click(screen.getByRole("button", { name: "建立机制分析" }));
    await waitFor(() => expect(fake.inputs).toHaveLength(2));
    expect(fake.inputs[1]?.scopes).toEqual([
      { work_id: "w1", chapter_from: 1, chapter_to: 1, outcome: "worked" },
      { work_id: "w1", chapter_from: 3, chapter_to: null, outcome: "failed" },
    ]);
    await screen.findByLabelText("对照");
    expect(screen.getByText("雨城旧书店（作者标注：成功段落）")).toBeTruthy();
    expect(screen.getByText("雨城旧书店（作者标注：失效段落）")).toBeTruthy();
    expect(
      screen.getByText(
        /第 1 次分析失败：LibraryOutputInvalid（不会自动重发）/u,
      ),
    ).toBeTruthy();
  });

  it("keeps running locked behind a refused budget and cloud consent", async () => {
    const cloudy = analysis({ model_snapshot: { name: "云", kind: "cloud" } });
    const fake = fakeClient({ created: cloudy, preview: estimate("refused") });
    render(
      <ReferenceMechanics
        projectId="prj"
        profile={profile}
        works={works}
        client={fake.client}
      />,
    );
    change("机制问题", "为什么想翻下一章");
    fireEvent.click(screen.getByRole("button", { name: "建立机制分析" }));
    await screen.findByLabelText("机制分析");
    fireEvent.click(screen.getByRole("button", { name: "机制分析发送前预估" }));
    await screen.findByLabelText("机制分析发送前预估");
    expect(screen.getByLabelText("机制分析发送前预估").textContent).toContain(
      "将被拒绝",
    );
    fireEvent.click(
      screen.getByLabelText("我同意向该云端模型发送所选范文段落"),
    );
    const start = screen.getByRole("button", { name: "开始机制分析" });
    expect((start as HTMLButtonElement).disabled).toBe(true);
    expect(fake.calls).toEqual(["create", "estimate"]);
  });
});
