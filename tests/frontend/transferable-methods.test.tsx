import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type {
  MatchResult,
  MethodApplication,
  MethodFields,
  MethodInput,
  TransferableMethod,
  TransferableMethodClient,
} from "../../frontend/src/features/novel-structure/api/transferable-methods";
import { TransferableMethods } from "../../frontend/src/features/novel-structure/components/TransferableMethods";

const SENTENCE = "沈砚把伞靠在门边，没有追问那个人是谁。";

const emptyFields: MethodFields = {
  name: "",
  purpose: "可能是用前章的悬念把注意力推向后章。",
  preconditions: [],
  operation: "",
  cost: "",
  disable_conditions: [],
  positive_example: SENTENCE,
  negative_example: "材料中未见反例",
  sources: [
    {
      kind: "mechanism",
      conclusion_id: "c1",
      question: "为什么第2章能让人想翻下一章",
      text_observation: "第一章末尾留下未解的问题。",
      evidence: [
        {
          chapter_index: 1,
          paragraph_index: 6,
          sentence_index: 1,
          text: SENTENCE,
        },
      ],
    },
  ],
  layers: [],
};

function method(changes: Partial<TransferableMethod> = {}): TransferableMethod {
  return {
    id: "m1",
    status: "candidate",
    version: 1,
    current_number: 0,
    usable: false,
    draft: emptyFields,
    missing: [
      "name",
      "preconditions",
      "operation",
      "cost",
      "disable_conditions",
      "layers",
    ],
    current: null,
    versions: [],
    ...changes,
  };
}

function fakeClient(state: { method: TransferableMethod }) {
  const calls: { name: string; input?: unknown }[] = [];
  const client: TransferableMethodClient = {
    list: () => Promise.resolve([state.method]),
    create: () => Promise.resolve(state.method),
    draft: (_p, conclusion) => {
      calls.push({ name: "draft", input: conclusion });
      return Promise.resolve(state.method);
    },
    edit: (_p, _m, input) => {
      calls.push({ name: "edit", input });
      const fields = input.fields;
      state.method = method({
        version: state.method.version + 1,
        draft: { ...emptyFields, ...fields, sources: emptyFields.sources },
        missing: [],
      });
      return Promise.resolve(state.method);
    },
    confirm: (_p, _m, expected) => {
      calls.push({ name: "confirm", input: expected });
      state.method = method({
        ...state.method,
        status: "active",
        usable: true,
        version: state.method.version + 1,
        current_number: 1,
        current: {
          id: "v1",
          number: 1,
          confirmed_at: "now",
          fields: state.method.draft,
        },
        versions: [
          {
            id: "v1",
            number: 1,
            confirmed_at: "now",
            fields: state.method.draft,
          },
        ],
      });
      return Promise.resolve(state.method);
    },
    setEnabled: (_p, _m, _v, enabled) => {
      calls.push({ name: enabled ? "enable" : "disable" });
      state.method = method({
        ...state.method,
        status: enabled ? "active" : "disabled",
        version: state.method.version + 1,
      });
      return Promise.resolve(state.method);
    },
    match: (_p, input) => {
      calls.push({ name: "match", input });
      const symmetric = input.features.includes("信息对称");
      const result: MatchResult = {
        layer: input.layer,
        features: input.features,
        matched: symmetric
          ? []
          : [
              {
                method_id: "m1",
                version_id: "v1",
                number: 1,
                name: "误信中的承诺",
                reason: "满足前提: 读者知情、角色误信; 适用层级: 主笔",
              },
            ],
        unmatched: symmetric
          ? [
              {
                method_id: "m1",
                name: "误信中的承诺",
                reason: "触发禁用条件: 信息对称，需重新判断",
              },
            ]
          : [],
        excluded: [],
      };
      return Promise.resolve(result);
    },
    apply: (_p, input) => {
      calls.push({ name: "apply", input });
      const application: MethodApplication = {
        id: "a1",
        layer: input.layer,
        chapter_id: input.chapter_id,
        chosen: input.method_ids.map((id) => ({
          method_id: id,
          name: "误信中的承诺",
          reason: "满足前提",
        })),
        in_use: [],
        dropped: [],
        request_block: "",
      };
      return Promise.resolve(application);
    },
  };
  return { client, calls };
}

describe("TransferableMethods", () => {
  it("keeps a candidate unusable until fields are complete and the author confirms", async () => {
    const state = { method: method() };
    const { client, calls } = fakeClient(state);
    render(
      <TransferableMethods projectId="p1" chapterId="ch1" client={client} />,
    );
    expect(calls).toEqual([]); // nothing is requested before the panel opens
    fireEvent.click(screen.getByRole("button", { name: "可迁移写作方法" }));
    fireEvent.click(await screen.findByRole("button", { name: "(未命名)" }));
    expect(screen.getByText(/候选（未确认，不能使用）/u)).toBeTruthy();
    expect(
      screen.getByText(/待补全：名称、前提、操作、代价、禁用条件、适用层级/u),
    ).toBeTruthy();
    // The source shows the original sentence, which stays in the library.
    expect(
      screen.getByRole("list", { name: "来源原句" }).textContent,
    ).toContain(SENTENCE);
    expect(
      screen.getByRole("button", { name: "确认入库（新版本）" }),
    ).toHaveProperty("disabled", true);

    fireEvent.change(screen.getByLabelText("名称"), {
      target: { value: "误信中的承诺" },
    });
    fireEvent.change(screen.getByLabelText(/^前提/u), {
      target: { value: "读者知情：读者已知危险\n角色误信" },
    });
    fireEvent.change(screen.getByLabelText(/^操作/u), {
      target: { value: "让角色说出真诚的承诺，读者已知的危险让它显得不祥。" },
    });
    fireEvent.change(screen.getByLabelText("代价"), {
      target: { value: "过度使用会被预判。" },
    });
    fireEvent.change(screen.getByLabelText(/^禁用条件/u), {
      target: { value: "信息对称" },
    });
    fireEvent.click(screen.getByLabelText("主笔"));
    fireEvent.click(screen.getByRole("button", { name: "保存草稿" }));
    await waitFor(() =>
      expect(calls.some((c) => c.name === "edit")).toBe(true),
    );
    const edit = calls.find((c) => c.name === "edit")?.input as {
      fields: MethodInput;
    };
    expect(edit.fields.preconditions).toEqual([
      { key: "读者知情", note: "读者已知危险" },
      { key: "角色误信", note: "" },
    ]);
    expect(edit.fields.layers).toEqual(["drafting"]);
    expect(edit.fields.sources).toEqual([
      { kind: "mechanism", conclusion_id: "c1" },
    ]);

    fireEvent.click(await screen.findByLabelText("我已核对全部字段"));
    fireEvent.click(screen.getByRole("button", { name: "确认入库（新版本）" }));
    await waitFor(() =>
      expect(screen.getByText(/已确认版本：第1版/u)).toBeTruthy(),
    );
    fireEvent.click(screen.getByRole("button", { name: "停用" }));
    await waitFor(() =>
      expect(calls.some((c) => c.name === "disable")).toBe(true),
    );
    expect(await screen.findByRole("button", { name: "启用" })).toBeTruthy();
  });

  it("shows match reasons, allows choosing none and lists unmet conditions", async () => {
    const state = {
      method: method({ status: "active", usable: true, current_number: 1 }),
    };
    const { client, calls } = fakeClient(state);
    render(
      <TransferableMethods projectId="p1" chapterId="ch1" client={client} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "可迁移写作方法" }));
    await screen.findByRole("list", { name: "方法列表" });

    fireEvent.change(screen.getByLabelText(/本次情境/u), {
      target: { value: "信息对称、读者知情" },
    });
    fireEvent.click(screen.getByRole("button", { name: "检查匹配" }));
    expect(
      await screen.findByText(/没有匹配的方法，本次可不使用任何方法/u),
    ).toBeTruthy();
    expect(
      screen.getByRole("list", { name: "不匹配的方法" }).textContent,
    ).toContain("触发禁用条件: 信息对称");
    fireEvent.click(screen.getByRole("button", { name: "本次不使用方法" }));
    expect(
      await screen.findByText(/已记录主笔方法选择：不使用方法/u),
    ).toBeTruthy();
    const none = calls.filter((c) => c.name === "apply").at(-1)?.input as {
      method_ids: string[];
      chapter_id: string;
    };
    expect(none.method_ids).toEqual([]);
    expect(none.chapter_id).toBe("ch1");

    fireEvent.change(screen.getByLabelText(/本次情境/u), {
      target: { value: "读者知情，角色误信" },
    });
    fireEvent.click(screen.getByRole("button", { name: "检查匹配" }));
    const option =
      await screen.findByLabelText(/误信中的承诺 第1版：满足前提/u);
    fireEvent.click(option);
    fireEvent.click(screen.getByRole("button", { name: "应用所选 1 条" }));
    expect(
      await screen.findByText(/已记录主笔方法选择：误信中的承诺/u),
    ).toBeTruthy();
    const used = calls.filter((c) => c.name === "apply").at(-1)?.input as {
      method_ids: string[];
      features: string[];
    };
    expect(used.method_ids).toEqual(["m1"]);
    expect(used.features).toEqual(["读者知情", "角色误信"]);

    fireEvent.change(screen.getByLabelText("层级"), {
      target: { value: "planning" },
    });
    fireEvent.click(screen.getByRole("button", { name: "检查匹配" }));
    await screen.findByRole("button", { name: "本次不使用方法" });
    fireEvent.click(screen.getByRole("button", { name: "本次不使用方法" }));
    await waitFor(() =>
      expect(
        (
          calls.filter((c) => c.name === "apply").at(-1)?.input as {
            chapter_id: unknown;
          }
        ).chapter_id,
      ).toBeNull(),
    );
  });
});
