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

export const MAX_FORBIDDEN_REVEALS = 10;
export const MAX_REVEAL_LENGTH = 200;

/** 一个场景禁露事项的问题（与服务端校验一致：至多 10 项、每项至多 200 字、不重复）。 */
export function forbiddenRevealProblem(
  reveals: readonly string[],
): string | null {
  const items = reveals.map((item) => item.trim()).filter(Boolean);
  if (items.length > MAX_FORBIDDEN_REVEALS)
    return `禁露事项最多 ${MAX_FORBIDDEN_REVEALS} 项。`;
  if (items.some((item) => item.length > MAX_REVEAL_LENGTH))
    return `每项禁露事项最多 ${MAX_REVEAL_LENGTH} 字。`;
  if (new Set(items).size !== items.length) return "禁露事项不能重复。";
  return null;
}

/** 保存前检查全部场景目标；返回第一个问题，没有问题时为 null。 */
export function sceneGoalsProblem(scenes: readonly PlanScene[]): string | null {
  for (const [index, scene] of scenes.entries()) {
    const problem = scene.goal
      ? forbiddenRevealProblem(scene.goal.forbidden_reveals)
      : null;
    if (problem) return `场景 ${index + 1}：${problem}`;
  }
  return null;
}
