import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type {
  ApplicablePreview,
  ExperienceList,
  PersonalExperience,
  PersonalExperienceClient,
} from "../../frontend/src/features/novel-structure/api/personal-experiences";
import { parseExperienceList } from "../../frontend/src/features/novel-structure/api/personal-experiences";
import { PersonalExperiencePanel } from "../../frontend/src/features/novel-structure/components/PersonalExperiencePanel";

const experience = (
  over: Partial<PersonalExperience> = {},
): PersonalExperience => ({
  id: "exp-1",
  version: 1,
  status: "active",
  status_label: "生效中",
  carried_in: false,
  origin: "本书",
  current_number: 1,
  versions: [
    {
      number: 1,
      created_at: "2026-12-28T00:00:00Z",
      content_sha256: "a".repeat(64),
      redacted: false,
      scope_label: "角色:阿哑",
      description: "用动作替代解释",
    },
  ],
  current: {
    label: "用动作替代解释",
    topic: "pattern:action_over_explanation",
    stance: "prefer",
    stance_label: "遵循",
    description: "用动作替代解释",
    scope_kind: "character",
    scope_value: "阿哑",
    scope_label: "角色:阿哑",
    exceptions: [],
  },
  uses: 2,
  ...over,
});

const preview: ApplicablePreview = {
  chapter_id: "chp_1",
  included: [],
  excluded: [],
  conflicts: [
    {
      key: "c".repeat(64),
      topic: "pattern:x",
      level: "本书",
      message:
        "「短句」(遵循)、「短句」(避免) 在同一范围内方向相反，请选择保留哪一条，系统不会自动裁决。",
      items: [
        {
          id: "exp-a",
          number: 1,
          label: "短句",
          stance_label: "遵循",
          scope_label: "本书",
        },
        {
          id: "exp-b",
          number: 1,
          label: "短句",
          stance_label: "避免",
          scope_label: "本书",
        },
      ],
    },
  ],
  characters: ["阿哑"],
};

function fakeClient(items: PersonalExperience[]) {
  const calls: { name: string; args: unknown[] }[] = [];
  let current = items;
  const list = (): ExperienceList => ({
    items: current,
    profile: { version: 3, genres: ["悬疑"], resolutions: {} },
    scopes: [],
  });
  const ok = <T,>(name: string, value: () => T) => {
    return (...args: unknown[]) => {
      calls.push({ name, args });
      return Promise.resolve(value());
    };
  };
  const client = {
    list: ok("list", list),
    sources: ok("sources", () => [
      { kind: "author_edit" as const, id: "dec-1", label: "改稿偏好:动作" },
    ]),
    create: ok("create", () => experience()),
    revise: ok("revise", () => experience({ version: 2 })),
    rollback: ok("rollback", () => experience()),
    setEnabled: (...args: unknown[]) => {
      calls.push({ name: "setEnabled", args });
      current = current.map((item) => ({
        ...item,
        version: item.version + 1,
        status: args[3] ? ("active" as const) : ("disabled" as const),
        status_label: args[3] ? "生效中" : "已停用(新请求不再使用)",
      }));
      return Promise.resolve(current[0]);
    },
    remove: ok("remove", () => experience({ status: "deleted" })),
    exportAll: ok("exportAll", () => ({
      format: "aiwebnovel.personal_experience.v1",
      items: [{ id: "exp-1" }],
      contains_manuscript_text: false,
      note: "只含抽象描述、范围、例外与版本信息，不含正文原句、改稿证据或范文。",
    })),
    applicable: ok("applicable", () => preview),
    feedback: ok("feedback", () => ({
      profile_version: 4,
      total: 1,
      items: [
        {
          id: "u1",
          chapter_id: "chp_1",
          experience_id: "exp-1",
          version_number: 1,
          label: "用动作替代解释",
          feedback: { outcome: "harmful", reason: "voice" },
        },
      ],
    })),
    uses: ok("uses", () => ({
      profile_version: 3,
      items: [
        {
          id: "u1",
          chapter_id: "chp_1",
          experience_id: "exp-1",
          version_number: 1,
          created_at: "2026-12-28T01:00:00Z",
          label: "用动作替代解释",
          experience_status: "active",
        },
      ],
      total: 1,
    })),
    saveGenres: ok("saveGenres", () => ({
      version: 4,
      genres: ["悬疑"],
      resolutions: {},
    })),
    resolve: ok("resolve", () => ({
      version: 4,
      genres: ["悬疑"],
      resolutions: {},
    })),
    homogeneity: ok("homogeneity", () => ({
      chapters: 4,
      characters: 2,
      hints: {
        chapter_endings: [
          {
            label: "章尾套路",
            phrase: "悬念问句",
            message: "4 章中有 3 章以悬念问句结束。",
          },
        ],
        voice_blends: [],
      },
      total: 1,
      note: "只做本地统计提示，不会自动改写正文，是否修改由作者决定。",
    })),
  } as unknown as PersonalExperienceClient;
  return { client, calls };
}

function open() {
  fireEvent.click(
    screen.getByRole("button", { name: "我的个人经验(范围、例外与冲突)" }),
  );
}

describe("PersonalExperiencePanel", () => {
  it("does not request anything until expanded", async () => {
    const { client, calls } = fakeClient([experience()]);
    render(
      <PersonalExperiencePanel
        projectId="p1"
        chapterId="chp_1"
        client={client}
      />,
    );
    expect(calls).toHaveLength(0);
    open();
    await screen.findByText(/准备 2 次/u);
    expect(calls.map((call) => call.name).sort()).toEqual([
      "applicable",
      "list",
      "sources",
    ]);
  });

  it("creates an experience with scope and exceptions after explicit confirmation", async () => {
    const { client, calls } = fakeClient([]);
    render(
      <PersonalExperiencePanel
        projectId="p1"
        chapterId="chp_1"
        client={client}
      />,
    );
    open();
    await screen.findByText("还没有个人经验。");
    fireEvent.change(screen.getByLabelText("来源"), {
      target: { value: "author_edit:dec-1" },
    });
    fireEvent.change(screen.getByLabelText("范围"), {
      target: { value: "character" },
    });
    fireEvent.change(screen.getByLabelText("角色名"), {
      target: { value: "阿哑" },
    });
    fireEvent.change(screen.getByLabelText(/例外/u), {
      target: { value: "话痨:善辩角色保留自身表达\n章节 chp_9" },
    });
    fireEvent.click(screen.getByRole("button", { name: "确认生效" }));
    await screen.findByText(/已确认生效/u);
    const create = calls.find((call) => call.name === "create");
    expect(create?.args[1]).toEqual({
      source_kind: "author_edit",
      source_id: "dec-1",
      confirmed: true,
      scope_kind: "character",
      scope_value: "阿哑",
      stance: "prefer",
      exceptions: [
        { kind: "character", value: "话痨", note: "善辩角色保留自身表达" },
        { kind: "chapter", value: "chp_9", note: "" },
      ],
    });
  });

  it("asks the author to choose in a conflict instead of deciding", async () => {
    const { client, calls } = fakeClient([experience()]);
    render(
      <PersonalExperiencePanel
        projectId="p1"
        chapterId="chp_1"
        client={client}
      />,
    );
    open();
    await screen.findByText(/系统不会自动裁决/u);
    fireEvent.click(
      screen.getByRole("button", { name: /保留「短句」\(避免/u }),
    );
    await screen.findByText("已记录你的取舍。");
    expect(calls.find((call) => call.name === "resolve")?.args[1]).toEqual({
      expected_version: 3,
      chapter_id: "chp_1",
      conflict_key: "c".repeat(64),
      keep_id: "exp-b",
    });
  });

  it("disables with the expected version and shows usage, export and homogeneity", async () => {
    const { client, calls } = fakeClient([experience()]);
    render(
      <PersonalExperiencePanel
        projectId="p1"
        chapterId="chp_1"
        client={client}
      />,
    );
    open();
    await screen.findByText(/准备 2 次/u);
    fireEvent.click(screen.getByRole("button", { name: "停用" }));
    await screen.findByText("已停用，新请求不再使用。");
    expect(calls.find((call) => call.name === "setEnabled")?.args).toEqual([
      "p1",
      "exp-1",
      1,
      false,
    ]);
    expect(screen.getByRole("button", { name: "重新启用" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "查看使用记录" }));
    await screen.findByText(/准备后未发送也会计入/u);
    fireEvent.change(screen.getByLabelText("应用结果"), {
      target: { value: "harmful" },
    });
    fireEvent.change(screen.getByLabelText("影响方面"), {
      target: { value: "voice" },
    });
    fireEvent.click(screen.getByText("保存反馈"));
    await screen.findByText(/建议复核文风/u);
    expect(calls.find((c) => c.name === "feedback")?.args).toEqual([
      "p1",
      "u1",
      3,
      { outcome: "harmful", reason: "voice" },
    ]);
    fireEvent.click(screen.getByRole("button", { name: "导出个人经验" }));
    await screen.findByText(/不含正文原句.*共 1 条/u);
    fireEvent.click(screen.getByRole("button", { name: "检查同质化" }));
    await screen.findByText(/4 章中有 3 章以悬念问句结束/u);
  });

  it("requires a second click to delete and hides delete for carried-in items", async () => {
    const { client, calls } = fakeClient([
      experience(),
      experience({ id: "exp-x", carried_in: true, origin: "来自其他作品" }),
    ]);
    render(
      <PersonalExperiencePanel
        projectId="p1"
        chapterId="chp_1"
        client={client}
      />,
    );
    open();
    await screen.findByText("跨书经验只能在所属作品删除");
    fireEvent.click(screen.getByRole("button", { name: "删除" }));
    expect(calls.some((call) => call.name === "remove")).toBe(false);
    fireEvent.click(
      screen.getByRole("button", { name: "确认删除(清除内容，仅留版本信息)" }),
    );
    await waitFor(() =>
      expect(calls.find((call) => call.name === "remove")?.args).toEqual([
        "p1",
        "exp-1",
        1,
      ]),
    );
  });

  it("rejects malformed list payloads", () => {
    expect(() => parseExperienceList({ items: "x" })).toThrow();
  });
});
