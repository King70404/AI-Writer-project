import type { PlanScene, SceneGoal } from "./writing-preparation";

export const EMPTY_SCENE_GOAL: SceneGoal = {
  pov_character_id: null,
  opening_situation: "",
  action_purpose: "",
  open_questions: "",
  end_condition: "",
  forbidden_reveals: [],
};

/** 保存前整理禁露事项：去掉首尾空白和空行；其余字段原样保留。 */
export function normalizeSceneGoal(scene: PlanScene): PlanScene {
  if (!scene.goal) return scene;
  return {
    ...scene,
    goal: {
      ...scene.goal,
      forbidden_reveals: scene.goal.forbidden_reveals
        .map((item) => item.trim())
        .filter(Boolean),
    },
  };
}
