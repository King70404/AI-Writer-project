import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState, type ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";
import { ChapterPlanningEditor } from "../../frontend/src/features/novel-structure/components/ChapterPlanningEditor";
import { SceneGoalPicker } from "../../frontend/src/features/novel-structure/components/SceneGoalPicker";
import type { SceneGoalSelection } from "../../frontend/src/features/novel-structure/api/scene-goal";
import type {
  PlanScene,
  SceneGoal,
} from "../../frontend/src/features/novel-structure/api/writing-preparation";
import { characterClient, characterId } from "./character-support";
import { chapterId, structureProjectId } from "./novel-structure-support";
import { chapterPlan, preparationClient } from "./writing-preparation-support";

function goal(overrides: Partial<SceneGoal> = {}): SceneGoal {
  return {
    pov_character_id: null,
    opening_situation: "",
    action_purpose: "",
    open_questions: "",
    end_condition: "",
    forbidden_reveals: [],
    ...overrides,
  };
}

function scene(id: string, title: string, extra: Partial<PlanScene> = {}) {
  return {
    id,
    title,
    setting: "雨夜",
    character_ids: [],
    beats: [{ id: `${id}-1`, action: "停步", change: "察觉" }],
    ...extra,
  } satisfies PlanScene;
}

function change(name: string, value: string) {
  fireEvent.change(screen.getByRole("textbox", { name }), {
    target: { value },
  });
}

function mountEditor(
  overrides: Partial<ComponentProps<typeof ChapterPlanningEditor>> = {},
) {
  const props: ComponentProps<typeof ChapterPlanningEditor> = {
    projectId: structureProjectId,
    chapterId,
    plan: chapterPlan({ scenes: [scene("courtyard", "庭院试探")] }),
    rules: [],
    content: "",
    client: preparationClient(),
    characterClient: characterClient(),
    onSaved: vi.fn(),
    onDirty: vi.fn(),
    onBusy: vi.fn(),
    ...overrides,
  };
  return { ...render(<ChapterPlanningEditor {...props} />), props };
}

describe("P1-03 SceneGoalFields（章节规划中的本场目标）", () => {
  it("旧规划未记录目标时显示未知；填写后保存，禁露事项去掉空白与空行", async () => {
    const savePlan = vi.fn().mockResolvedValue(chapterPlan());
    mountEditor({ client: preparationClient({ savePlan }) });
    expect(
      screen.getByText(
        "此场景尚未记录本场目标（旧规划视为未知，不会自动补设）。",
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "读取可关联人物" }));
    fireEvent.click(
      screen.getByRole("button", { name: "为场景 1填写本场目标" }),
    );
    await screen.findByRole("option", { name: "林砚" });
    fireEvent.change(
      screen.getByRole("combobox", { name: "场景 1 视角人物" }),
      {
        target: { value: characterId },
      },
    );
    change("场景 1 开场局面", "来客站在门外");
    change("场景 1 行动目的", "逼来客说出来意");
    change("场景 1 结束条件", "来客留下信物");
    change(
      "场景 1 禁露事项（每行一项，最多 10 项）",
      "  来客真名 \n\n信物来历",
    );
    fireEvent.click(screen.getByRole("button", { name: "保存章节规划" }));
    await waitFor(() => expect(savePlan).toHaveBeenCalledOnce());
    expect(savePlan).toHaveBeenCalledWith(
      structureProjectId,
      chapterId,
      expect.objectContaining({
        scenes: [
          expect.objectContaining({
            id: "courtyard",
            goal: goal({
              pov_character_id: characterId,
              opening_situation: "来客站在门外",
              action_purpose: "逼来客说出来意",
              end_condition: "来客留下信物",
              forbidden_reveals: ["来客真名", "信物来历"],
            }),
          }),
        ],
      }),
      1,
    );
  });

  it("禁露事项重复时提示并阻止保存", async () => {
    const savePlan = vi.fn().mockResolvedValue(chapterPlan());
    mountEditor({
      client: preparationClient({ savePlan }),
      plan: chapterPlan({
        scenes: [scene("courtyard", "庭院试探", { goal: goal() })],
      }),
    });
    change("场景 1 禁露事项（每行一项，最多 10 项）", "来客真名\n 来客真名 ");
    expect(screen.getByText("场景 1：禁露事项不能重复。")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "保存章节规划" }));
    expect(
      await screen.findByText("场景 1：禁露事项不能重复。", {
        selector: "p:not(fieldset p)",
      }),
    ).toBeInTheDocument();
    expect(savePlan).not.toHaveBeenCalled();
  });

  it("禁露事项最多保留 10 项并提示已达上限；单项超过 200 字阻止保存", async () => {
    const savePlan = vi.fn().mockResolvedValue(chapterPlan());
    mountEditor({
      client: preparationClient({ savePlan }),
      plan: chapterPlan({
        scenes: [scene("courtyard", "庭院试探", { goal: goal() })],
      }),
    });
    const name = "场景 1 禁露事项（每行一项，最多 10 项）";
    change(
      name,
      Array.from({ length: 12 }, (_, index) => `事项${index + 1}`).join("\n"),
    );
    expect(screen.getByRole("textbox", { name })).toHaveValue(
      Array.from({ length: 10 }, (_, index) => `事项${index + 1}`).join("\n"),
    );
    expect(
      screen.getByText("场景 1：禁露事项已达 10 项上限。"),
    ).toBeInTheDocument();
    change(name, "长".repeat(201));
    expect(
      screen.getByText("场景 1：每项禁露事项最多 200 字。"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "保存章节规划" }));
    await waitFor(() =>
      expect(
        screen.getAllByText("场景 1：每项禁露事项最多 200 字。"),
      ).toHaveLength(2),
    );
    expect(savePlan).not.toHaveBeenCalled();
  });

  it("可以清除本场目标，保存为未填写", async () => {
    const savePlan = vi.fn().mockResolvedValue(chapterPlan());
    mountEditor({
      client: preparationClient({ savePlan }),
      plan: chapterPlan({
        scenes: [
          scene("courtyard", "庭院试探", {
            goal: goal({ action_purpose: "试探" }),
          }),
        ],
      }),
    });
    fireEvent.click(
      screen.getByRole("button", { name: "清除场景 1的本场目标" }),
    );
    expect(screen.getByText("此场景未填写本场目标。")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "保存章节规划" }));
    await waitFor(() => expect(savePlan).toHaveBeenCalledOnce());
    expect(savePlan.mock.calls[0]?.[2]).toMatchObject({
      scenes: [{ id: "courtyard", goal: null }],
    });
  });
});

const pickerPlan = chapterPlan({
  revision_id: "plan-1",
  version: 3,
  scenes: [
    scene("quay", "渡口盘问", {
      goal: goal({
        pov_character_id: characterId,
        opening_situation: "船靠岸",
        action_purpose: "混过盘问",
        open_questions: "谁在跟踪",
        end_condition: "登船",
        forbidden_reveals: ["真实身份", "密信"],
      }),
    }),
    scene("deck", "甲板夜谈"),
  ],
  scene_versions: { quay: "v-quay-1", deck: "v-deck-1" },
});

function Picker(
  props: Partial<ComponentProps<typeof SceneGoalPicker>> & {
    readonly initial?: SceneGoalSelection | null;
    readonly spy?: (value: SceneGoalSelection | null) => void;
  },
) {
  const { initial = null, spy, ...rest } = props;
  const [value, setValue] = useState<SceneGoalSelection | null>(initial);
  return (
    <SceneGoalPicker
      projectId={structureProjectId}
      chapterId={chapterId}
      client={preparationClient({
        plan: vi.fn().mockResolvedValue(pickerPlan),
      })}
      characterClient={characterClient()}
      value={value}
      onChange={(next) => {
        spy?.(next);
        setValue(next);
      }}
      {...rest}
    />
  );
}

describe("P1-03 SceneGoalPicker（写作台本步目标）", () => {
  it("切换场景后显示该场的目标字段；未记录目标的场景显示未知", async () => {
    const spy = vi.fn();
    render(<Picker spy={spy} />);
    const select = await screen.findByRole("combobox", {
      name: "本步目标场景",
    });
    await screen.findByRole("option", { name: "场景 1：渡口盘问" });
    expect(
      screen.getByText(/未指定本步目标：新准备的逐段任务/u),
    ).toBeInTheDocument();
    fireEvent.change(select, { target: { value: "quay" } });
    expect(spy).toHaveBeenLastCalledWith({
      scene_id: "quay",
      scene_version: "v-quay-1",
    });
    expect(screen.getByText("混过盘问")).toBeInTheDocument();
    expect(screen.getByText("真实身份；密信")).toBeInTheDocument();
    expect(await screen.findByText("林砚")).toBeInTheDocument();
    expect(
      screen.getByText(/规划第 3 版 · 渡口盘问 · 1 个推进点/u),
    ).toBeInTheDocument();
    fireEvent.change(select, { target: { value: "deck" } });
    expect(spy).toHaveBeenLastCalledWith({
      scene_id: "deck",
      scene_version: "v-deck-1",
    });
    expect(screen.queryByText("混过盘问")).toBeNull();
    expect(
      screen.getByText(/此场景尚未记录本场目标（未知）/u),
    ).toBeInTheDocument();
    fireEvent.change(select, { target: { value: "" } });
    expect(spy).toHaveBeenLastCalledWith(null);
  });

  it("当前任务按其他场景准备时，提示切换后需重新准备", async () => {
    render(
      <Picker
        initial={{ scene_id: "deck", scene_version: "v-deck-1" }}
        activeTarget={{
          scene_id: "quay",
          title: "渡口盘问",
          plan_revision_id: "plan-1",
          plan_version: 3,
          scene_version: "v-quay-1",
          goal_recorded: true,
          pov_character_id: null,
          pov_character_name: null,
          opening_situation: "",
          action_purpose: "",
          open_questions: "",
          end_condition: "",
          forbidden_reveals: [],
        }}
      />,
    );
    expect(
      await screen.findByText(/切换目标后需重新准备，新请求才使用本场目标/u),
    ).toBeInTheDocument();
  });

  it("本场目标改版后，读取规划会更新所选版本并提示按旧目标准备的任务需重核", async () => {
    const spy = vi.fn();
    render(
      <Picker
        spy={spy}
        initial={{ scene_id: "quay", scene_version: "v-quay-0" }}
        activeTarget={{
          scene_id: "quay",
          title: "渡口盘问",
          plan_revision_id: "plan-0",
          plan_version: 2,
          scene_version: "v-quay-0",
          goal_recorded: true,
          pov_character_id: null,
          pov_character_name: null,
          opening_situation: "",
          action_purpose: "",
          open_questions: "",
          end_condition: "",
          forbidden_reveals: [],
        }}
      />,
    );
    await waitFor(() =>
      expect(spy).toHaveBeenLastCalledWith({
        scene_id: "quay",
        scene_version: "v-quay-1",
      }),
    );
    expect(
      await screen.findByText(/本场目标或推进点已修改，当前任务按旧目标准备/u),
    ).toBeInTheDocument();
  });

  it("所选场景已从规划删除时取消选择", async () => {
    const spy = vi.fn();
    render(
      <Picker
        spy={spy}
        initial={{ scene_id: "gone", scene_version: "v-gone" }}
      />,
    );
    await waitFor(() => expect(spy).toHaveBeenLastCalledWith(null));
  });
});
