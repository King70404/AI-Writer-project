/** P1-03 本步目标：请求冻结的场景目标（场景及其版本）。 */
export interface SceneTarget {
  readonly scene_id: string;
  readonly title: string;
  readonly plan_revision_id: string;
  readonly plan_version: number;
  readonly scene_version: string;
  /** false 表示旧规划未记录目标：各字段为未知，而非作者填写的空值。 */
  readonly goal_recorded: boolean;
  readonly pov_character_id: string | null;
  readonly pov_character_name: string | null;
  readonly opening_situation: string;
  readonly action_purpose: string;
  readonly open_questions: string;
  readonly end_condition: string;
  readonly forbidden_reveals: readonly string[];
}

/** 准备请求时带上的本步目标；版本必须是作者当前看到的场景版本。 */
export interface SceneGoalSelection {
  readonly scene_id: string;
  readonly scene_version: string;
}

function text(value: unknown): value is string {
  return typeof value === "string";
}

/** 解析服务端返回的 scene_target；缺失视为 null（旧任务未绑定场景）。 */
export function parseSceneTarget(
  value: unknown,
  fail: () => never,
): SceneTarget | null {
  if (value === undefined || value === null) return null;
  if (typeof value !== "object" || Array.isArray(value)) fail();
  const item = value as Record<string, unknown>;
  if (
    !text(item.scene_id) ||
    !text(item.title) ||
    !text(item.plan_revision_id) ||
    typeof item.plan_version !== "number" ||
    !Number.isSafeInteger(item.plan_version) ||
    !text(item.scene_version) ||
    typeof item.goal_recorded !== "boolean" ||
    !(item.pov_character_id === null || text(item.pov_character_id)) ||
    !(item.pov_character_name === null || text(item.pov_character_name)) ||
    !text(item.opening_situation) ||
    !text(item.action_purpose) ||
    !text(item.open_questions) ||
    !text(item.end_condition) ||
    !Array.isArray(item.forbidden_reveals) ||
    !item.forbidden_reveals.every(text)
  )
    fail();
  return {
    scene_id: item.scene_id,
    title: item.title,
    plan_revision_id: item.plan_revision_id,
    plan_version: item.plan_version,
    scene_version: item.scene_version,
    goal_recorded: item.goal_recorded,
    pov_character_id: item.pov_character_id,
    pov_character_name: item.pov_character_name,
    opening_situation: item.opening_situation,
    action_purpose: item.action_purpose,
    open_questions: item.open_questions,
    end_condition: item.end_condition,
    forbidden_reveals: item.forbidden_reveals,
  };
}

export function sceneTargetLabel(target: SceneTarget | null): string {
  return target
    ? `本步目标：${target.title || target.scene_id}（规划第 ${target.plan_version} 版）`
    : "未绑定本步目标场景";
}
