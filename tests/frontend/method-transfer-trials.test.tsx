import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ModelProfile } from "../../frontend/src/features/novel-structure/api/ai-workflow";
import type {
  PrepareInput,
  TransferTrial,
  TransferTrialClient,
  ValidationReport,
} from "../../frontend/src/features/novel-structure/api/method-transfer-trials";
import type {
  MethodFields,
  TransferableMethod,
} from "../../frontend/src/features/novel-structure/api/transferable-methods";
import type { ChapterPlan } from "../../frontend/src/features/novel-structure/api/writing-preparation";
import type { SendEstimate } from "../../frontend/src/features/usage/api/budget";
import { MethodTransferTrials } from "../../frontend/src/features/novel-structure/components/MethodTransferTrials";

const fields: MethodFields = {
  name: "误信中的承诺",
  purpose: "张力",
  preconditions: [{ key: "读者知情", note: "" }],
  operation: "一句承诺同时传达善意与危险",
  cost: "易被预判",
  disable_conditions: [{ key: "信息对称", note: "" }],
  positive_example: "例",
  negative_example: "反例",
  sources: [{ kind: "author", note: "作者经验" }],
  layers: ["drafting"],
};
const version = { id: "v1", number: 1, confirmed_at: "now", fields };
const method: TransferableMethod = {
  id: "m1",
  status: "active",
  version: 2,
  current_number: 1,
  usable: true,
  draft: fields,
  missing: [],
  current: version,
  versions: [version],
};
const plan = {
  chapter_id: "c1",
  project_id: "p1",
  version: 1,
  revision_id: "plan-r1",
  updated_at: "now",
  scenes: [{ id: "quay", title: "渡口盘问", beats: [] }],
} as unknown as ChapterPlan;
const profile = {
  id: "default-local",
  kind: "local",
} as unknown as ModelProfile;

function trial(changes: Partial<TransferTrial> = {}): TransferTrial {
  return {
    id: "t1",
    version: 1,
    a: { status: "ready", text: null, error: null },
    b: { status: "ready", text: null, error: null },
    complete: false,
    unblinded: false,
    cost: null,
    transfer: {
      method_id: "m1",
      mode: "presence",
      purpose: "transfer",
      goal: "让承诺显得不祥",
      genre: "悬疑",
      source_genre: "武侠",
      genre_changed: true,
      features: ["读者知情"],
      match_reason: "满足前提",
      with_number: 1,
      without_number: null,
      created_at: "now",
      status: "pending",
      verdict: null,
      abstained: null,
      revealed_at: null,
    },
    ...changes,
  };
}

function report(
  label: string,
  level: ValidationReport["versions"][0]["level"],
) {
  return {
    method_id: "m1",
    versions: [
      {
        version_id: "v1",
        number: 1,
        name: "误信中的承诺",
        level,
        label,
        gaps: level === "multi_scene_support" ? [] : ["方法胜出的独立场景 1/3"],
        trials: 1,
        statuses: {},
        transfer_outcomes: {},
        counterexamples: { judged: 0, held: 0, method_won: 0 },
        support_scenes: [],
        rules: { text: "多场景支持: 至少 3 个独立场景" },
      },
    ],
    trials: [],
    total_cost: null,
    auto_upgrade: false,
    note: "报告不改变方法状态或版本",
  } as ValidationReport;
}

function fake() {
  const state = {
    trials: [] as TransferTrial[],
    report: report("未试过", "untested"),
  };
  const calls: { name: string; input?: unknown }[] = [];
  const client: TransferTrialClient = {
    list: () => Promise.resolve(state.trials),
    report: () => Promise.resolve(state.report),
    prepare: (_p, _m, input: PrepareInput) => {
      calls.push({ name: "prepare", input });
      state.trials = [trial()];
      state.report = report("试过", "tried");
      return Promise.resolve(state.trials[0]);
    },
    estimate: (_p, _t, slot) => {
      calls.push({ name: "estimate", input: slot });
      return Promise.resolve({
        decision: "allowed",
      } as unknown as SendEstimate);
    },
    send: (_p, _t, slot) => {
      calls.push({ name: "send", input: slot });
      const done = { status: "completed" as const, text: null, error: null };
      const current = state.trials[0];
      const next = trial({
        version: current.version + 1,
        a: slot === "A" ? done : current.a,
        b: slot === "B" ? done : current.b,
      });
      if (next.a.status === "completed" && next.b.status === "completed") {
        state.trials = [
          trial({
            version: next.version,
            complete: true,
            a: { status: "completed", text: "甲的承诺之下暗流", error: null },
            b: { status: "completed", text: "乙平铺直叙", error: null },
            transfer: { ...next.transfer, status: "awaiting_verdict" },
          }),
        ];
      } else state.trials = [next];
      return Promise.resolve(state.trials[0]);
    },
    unblind: () => Promise.resolve(state.trials[0]),
    verdict: (_p, _t, input) => {
      calls.push({ name: "verdict", input });
      const current = state.trials[0];
      state.trials = [
        trial({
          ...current,
          a_uses_rule: true,
          transfer: {
            ...current.transfer,
            a_uses_rule: true,
            status: "judged",
            verdict: {
              choice: input.choice,
              outcome: "win",
              outcome_label: "方法一方胜",
              goal: current.transfer.goal,
              reason: input.reason,
              evidence: input.evidence,
              at: "2026-12-27T13:00:00Z",
            },
          },
        }),
      ];
      // One win is an author preference; the method itself is not changed.
      state.report = report("作者偏好", "author_preference");
      return Promise.resolve(state.trials[0]);
    },
    abstain: (_p, _t, version, reason) => {
      calls.push({ name: "abstain", input: { version, reason } });
      return Promise.resolve(state.trials[0]);
    },
  };
  return { client, calls, state };
}

describe("MethodTransferTrials", () => {
  it("does not request anything before it is opened", () => {
    const { client, calls } = fake();
    let listed = 0;
    render(
      <MethodTransferTrials
        projectId="p1"
        chapterId="c1"
        manuscriptRevision="r1"
        plan={plan}
        profile={profile}
        methods={{ list: () => ((listed += 1), Promise.resolve([method])) }}
        client={client}
      />,
    );
    expect(screen.getByRole("button", { name: "展开方法验证" })).toBeTruthy();
    expect(listed).toBe(0);
    expect(calls).toEqual([]);
  });

  it("freezes one variable, sends blind slots, records a verdict with quotes and keeps the report levels", async () => {
    const { client, calls } = fake();
    render(
      <MethodTransferTrials
        projectId="p1"
        chapterId="c1"
        manuscriptRevision="r1"
        plan={plan}
        profile={profile}
        methods={{ list: () => Promise.resolve([method]) }}
        client={client}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "展开方法验证" }));
    fireEvent.click(
      await screen.findByRole("button", { name: /误信中的承诺/u }),
    );
    expect(await screen.findByText("未试过")).toBeTruthy();
    const create = screen.getByRole("button", { name: "冻结基线并创建试验" });
    expect((create as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("场景"), {
      target: { value: "quay" },
    });
    fireEvent.change(screen.getByLabelText("效果目标"), {
      target: { value: "让承诺显得不祥" },
    });
    fireEvent.change(screen.getByLabelText("本场景题材"), {
      target: { value: "悬疑" },
    });
    fireEvent.change(screen.getByLabelText("方法来源题材"), {
      target: { value: "武侠" },
    });
    fireEvent.change(screen.getByLabelText("本场景情境（关键词，逗号分隔）"), {
      target: { value: "读者知情，角色误信" },
    });
    expect(screen.getByLabelText("试验岗位")).toHaveValue("drafting");
    fireEvent.change(screen.getByLabelText("试验岗位"), {
      target: { value: "planning" },
    });
    expect(screen.getByText(/比较行动选择/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("试验岗位"), {
      target: { value: "drafting" },
    });
    fireEvent.click(create);
    await waitFor(() => expect(calls[0]?.name).toBe("prepare"));
    expect(calls[0]?.input).toEqual({
      chapter_id: "c1",
      manuscript_revision_id: "r1",
      plan_revision_id: "plan-r1",
      scene_id: "quay",
      profile_id: "default-local",
      mode: "presence",
      with_version_id: "v1",
      without_version_id: null,
      purpose: "transfer",
      goal: "让承诺显得不祥",
      genre: "悬疑",
      source_genre: "武侠",
      features: ["读者知情", "角色误信"],
    });
    expect(await screen.findByText("试过")).toBeTruthy();
    expect(screen.getByText("待发送")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "预估并发送 A" }));
    await waitFor(() =>
      expect(calls.map((c) => c.name)).toEqual(["prepare", "estimate", "send"]),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "预估并发送 B" }),
    );
    expect(await screen.findByText("甲的承诺之下暗流")).toBeTruthy();
    // Blind: nothing says which candidate used the method before the verdict.
    expect(screen.queryByText(/揭晓：/u)).toBeNull();

    const record = screen.getByRole("button", { name: "记录判定" });
    fireEvent.click(screen.getByLabelText("A 更符合目标"));
    fireEvent.change(screen.getByLabelText("判定理由"), {
      target: { value: "暗流更贴合目标" },
    });
    // Without a quote from the candidates the verdict cannot be recorded.
    expect((record as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("A 原文依据"), {
      target: { value: "承诺之下暗流" },
    });
    expect(screen.getByLabelText("打平")).toBeTruthy();
    expect(screen.getByLabelText("都差")).toBeTruthy();
    expect(screen.getByLabelText("无法判断")).toBeTruthy();
    fireEvent.click(record);
    await waitFor(() =>
      expect(calls.find((c) => c.name === "verdict")?.input).toEqual({
        expected_version: 3,
        choice: "A",
        reason: "暗流更贴合目标",
        evidence: [{ slot: "A", quote: "承诺之下暗流" }],
      }),
    );
    expect(await screen.findByText("作者偏好")).toBeTruthy();
    expect(screen.getByText(/揭晓：候选 A/u)).toBeTruthy();
    expect(screen.getByText("报告不改变方法状态或版本")).toBeTruthy();
  });

  it("lets the author abstain and keeps the trial", async () => {
    const { client, calls, state } = fake();
    state.trials = [trial()];
    render(
      <MethodTransferTrials
        projectId="p1"
        chapterId="c1"
        manuscriptRevision="r1"
        plan={plan}
        profile={profile}
        methods={{ list: () => Promise.resolve([method]) }}
        client={client}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "展开方法验证" }));
    fireEvent.click(
      await screen.findByRole("button", { name: /误信中的承诺/u }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "弃权" }));
    await waitFor(() =>
      expect(calls).toEqual([
        { name: "abstain", input: { version: 1, reason: "" } },
      ]),
    );
  });
});
