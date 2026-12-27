import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ModelProfile } from "../../frontend/src/features/novel-structure/api/ai-workflow";
import type {
  ReferenceLibraryClient,
  ReferenceWork,
  Study,
} from "../../frontend/src/features/novel-structure/api/reference-library";
import { splitChunks } from "../../frontend/src/features/novel-structure/api/reference-library";
import { ReferenceLibrary } from "../../frontend/src/features/novel-structure/components/ReferenceLibrary";

const profile: ModelProfile = {
  id: "profile",
  name: "假模型",
  kind: "local",
  base_url: "http://127.0.0.1:1",
  model: "fake",
  max_output_tokens: 100,
  has_key: false,
};

const emptyWork: ReferenceWork = {
  id: "work",
  version: 1,
  title: "雨城旧书店",
  rights: { declared: true, basis: "公版作品" },
  protected_terms: [],
  suggested_terms: [],
  current_material: null,
  materials: [],
  upload: null,
  outline: null,
};

const imported: ReferenceWork = {
  ...emptyWork,
  version: 3,
  current_material: 1,
  suggested_terms: ["沈砚"],
  materials: [
    {
      number: 1,
      status: "ready",
      chunk_count: 2,
      characters: 10,
      counts: {
        volumes: 2,
        chapters: 3,
        scenes: 4,
        segments: 4,
        paragraphs: 12,
        sentences: 14,
        characters: 300,
      },
      changes: null,
    },
  ],
};

const evidence = {
  key: "p1.s1",
  segment_id: "seg-1",
  chapter_index: 1,
  paragraph_index: 1,
  sentence_index: 1,
};

function study(overrides: Partial<Study> = {}): Study {
  return {
    id: "study",
    work_id: "work",
    version: 1,
    question: "为什么想翻下一章",
    material_number: 1,
    status: "ready",
    last_error: null,
    model: { name: "假模型", kind: "local" },
    progress: { selected: 2, analyzed: 0, reused: 0, failed: 0, pending: 2 },
    coverage: {
      book_segments: 4,
      analyzed_segments: 0,
      not_selected_segments: 2,
      whole_book: false,
      label: "仅基于 0/4 段，不代表全书",
    },
    missed: [
      {
        segment_id: "seg-1",
        label: "第1卷 第1章 场景1",
        status: "pending",
        error: null,
      },
    ],
    cost: {
      currency: null,
      attempts: 0,
      upper: "0.00",
      unpriced_attempts: 0,
      unsettled_attempts: 0,
    },
    summary: {
      book: {
        label: "仅基于 0/4 段，不代表全书",
        whole_book: false,
        aspects: {},
      },
      chapters: [],
    },
    ...overrides,
  };
}

function fakeClient(): ReferenceLibraryClient & {
  calls: string[];
} {
  const calls: string[] = [];
  let work = emptyWork;
  const analyzed = study({
    version: 2,
    status: "partial",
    last_error: "LibraryOutputInvalid",
    progress: { selected: 2, analyzed: 1, reused: 0, failed: 1, pending: 0 },
    coverage: {
      book_segments: 4,
      analyzed_segments: 1,
      not_selected_segments: 2,
      whole_book: false,
      label: "仅基于 1/4 段，不代表全书",
    },
    missed: [
      {
        segment_id: "seg-2",
        label: "第1卷 第1章 场景2",
        status: "failed",
        error: "LibraryOutputInvalid",
      },
    ],
    cost: {
      currency: "CNY",
      attempts: 2,
      upper: "0.12",
      unpriced_attempts: 0,
      unsettled_attempts: 0,
    },
    summary: {
      book: {
        label: "仅基于 1/4 段，不代表全书",
        whole_book: false,
        aspects: {
          铺垫: {
            count: 1,
            chapters: [1],
            items: [
              {
                ref: "f#0",
                chapter_index: 1,
                claim: "先给异常细节再不追问。",
                kind: "observation",
                evidence: [evidence],
              },
            ],
          },
        },
      },
      chapters: [],
    },
  });
  const client: ReferenceLibraryClient = {
    listWorks: () => {
      calls.push("list");
      return Promise.resolve([]);
    },
    getWork: () => Promise.resolve(work),
    createWork: (_p, input) => {
      calls.push(`create:${input.rights_declared}`);
      return Promise.resolve(work);
    },
    setTerms: (_p, _w, input) => {
      calls.push(`terms:${input.terms.join("|")}`);
      work = { ...work, protected_terms: input.terms };
      return Promise.resolve(work);
    },
    startMaterial: (_p, _w, input) => {
      calls.push(`start:${input.chunk_count}:${input.sha256}`);
      work = {
        ...work,
        version: 2,
        upload: {
          material_number: 1,
          chunk_count: input.chunk_count,
          received: [],
        },
      };
      return Promise.resolve(work);
    },
    putChunk: (_p, _w, _m, ordinal) => {
      calls.push(`chunk:${ordinal}`);
      return Promise.resolve({ stored: true, received: [ordinal] });
    },
    finalize: (_p, _w, _m, version) => {
      calls.push(`finalize:${version}`);
      work = imported;
      return Promise.resolve(work);
    },
    segment: () =>
      Promise.resolve({
        id: "seg-1",
        label: "第1卷 第1章「第1章 雨夜」 场景1",
        material_number: 1,
        sentences: [
          { ...evidence, text: "沈砚推开旧书店的门。" },
          { ...evidence, key: "p1.s2", sentence_index: 2, text: "铜铃响了。" },
        ],
      }),
    listStudies: () => Promise.resolve([]),
    createStudy: (_p, _w, input) => {
      calls.push(`study:${input.chapter_from}-${input.chapter_to}`);
      return Promise.resolve(study());
    },
    estimate: () => {
      calls.push("estimate");
      return Promise.resolve({
        next: null,
        remaining_requests: 2,
        remaining_input_tokens_upper: 900,
      });
    },
    run: (_p, _s, input) => {
      calls.push(`run:${input.expected_version}:${input.retry_failed}`);
      return Promise.resolve(analyzed);
    },
    pause: () => Promise.resolve(study({ status: "paused" })),
    rebase: () => Promise.resolve(study()),
  };
  return { ...client, calls };
}

describe("ReferenceLibrary", () => {
  it("stays closed until opened, so the workbench makes no library request", () => {
    const client = fakeClient();
    render(
      <ReferenceLibrary
        projectId="project"
        profile={profile}
        client={client}
      />,
    );
    expect(client.calls).toEqual([]);
    expect(
      screen.getByText(/范文原句与受保护名称默认不会进入原创写作请求/u),
    ).toBeTruthy();
  });

  it("requires the rights declaration, imports in chunks, studies, shows coverage, cost and evidence", async () => {
    const client = fakeClient();
    render(
      <ReferenceLibrary
        projectId="project"
        profile={profile}
        client={client}
        hash={() => Promise.resolve("a".repeat(64))}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "打开全书范文区" }));
    await screen.findByText("还没有范文作品。");
    fireEvent.change(screen.getByLabelText("作品名"), {
      target: { value: "雨城旧书店" },
    });
    fireEvent.change(screen.getByLabelText("使用依据"), {
      target: { value: "公版作品" },
    });
    fireEvent.click(screen.getByRole("button", { name: "新建范文作品" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "请先声明你有权使用",
    );
    expect(client.calls).toEqual(["list"]);
    fireEvent.click(screen.getByLabelText(/我声明有权使用这份材料/u));
    fireEvent.click(screen.getByRole("button", { name: "新建范文作品" }));
    await screen.findByLabelText("导入材料");
    const material = "甲".repeat(150_000);
    fireEvent.change(screen.getByLabelText("整本材料"), {
      target: { value: material },
    });
    fireEvent.click(screen.getByRole("button", { name: "导入材料" }));
    await screen.findByText(/材料第 1 版已导入/u);
    expect(client.calls).toEqual([
      "list",
      "create:true",
      `start:2:${"a".repeat(64)}`,
      "chunk:1",
      "chunk:2",
      "finalize:2",
    ]);
    expect(screen.getByText(/2 卷 3 章 4 场景/u)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "沈砚" }));
    fireEvent.click(screen.getByRole("button", { name: "保存受保护名称" }));
    await waitFor(() => expect(client.calls).toContain("terms:沈砚"));
    fireEvent.change(screen.getByLabelText("问题"), {
      target: { value: "为什么想翻下一章" },
    });
    fireEvent.change(screen.getByLabelText("从第几章"), {
      target: { value: "1" },
    });
    fireEvent.change(screen.getByLabelText("到第几章"), {
      target: { value: "1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "按问题选材料" }));
    expect(await screen.findByLabelText("覆盖范围")).toHaveTextContent(
      "仅基于 0/4 段，不代表全书",
    );
    const runButton = screen.getByRole("button", { name: /继续分析下一批/u });
    expect(runButton).toBeDisabled(); // estimate first
    fireEvent.click(screen.getByRole("button", { name: "发送前预估" }));
    expect(await screen.findByLabelText("发送前预估")).toHaveTextContent(
      "剩余 2 次请求",
    );
    fireEvent.click(screen.getByRole("button", { name: /继续分析下一批/u }));
    expect(await screen.findByLabelText("费用")).toHaveTextContent(
      "2 次请求，上限 0.12 CNY",
    );
    expect(screen.getByLabelText("覆盖范围")).toHaveTextContent(
      "仅基于 1/4 段，不代表全书",
    );
    expect(screen.getByText(/漏读与待分析（1）/u)).toBeTruthy();
    expect(screen.getByText(/失败（LibraryOutputInvalid）/u)).toBeTruthy();
    expect(screen.getByRole("alert")).toHaveTextContent("LibraryOutputInvalid");
    fireEvent.click(screen.getByRole("button", { name: "第1章 第1段 第1句" }));
    const proof = await screen.findByLabelText("原文证据");
    expect(proof.querySelector("mark")?.textContent).toBe(
      "沈砚推开旧书店的门。",
    );
    fireEvent.click(screen.getByRole("button", { name: "重试失败段落" }));
    await waitFor(() => expect(client.calls).toContain("run:2:true"));
    expect(client.calls).toContain("study:1-1");
  });

  it("splits material into ordered chunks of the server's chunk size", () => {
    expect(splitChunks("abcde", 2)).toEqual(["ab", "cd", "e"]);
  });
});
