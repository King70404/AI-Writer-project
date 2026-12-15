import type { CharacterListItemResponse } from "../../character/api/contracts";
import type { PlanScene, SceneGoal } from "../api/writing-preparation";
import {
  EMPTY_SCENE_GOAL,
  forbiddenRevealProblem,
  MAX_FORBIDDEN_REVEALS,
} from "../api/scene-goal-form";

const TEXT_FIELDS: readonly {
  readonly key: Exclude<
    keyof SceneGoal,
    "pov_character_id" | "forbidden_reveals"
  >;
  readonly label: string;
}[] = [
  { key: "opening_situation", label: "开场局面" },
  { key: "action_purpose", label: "行动目的" },
  { key: "open_questions", label: "未决问题" },
  { key: "end_condition", label: "结束条件" },
];

/** P1-03：在章节规划中为一个场景填写本场目标；只填关键项也可以。 */
export function SceneGoalFields({
  index,
  scene,
  characters,
  onChange,
}: {
  readonly index: number;
  readonly scene: PlanScene;
  readonly characters: readonly CharacterListItemResponse[];
  readonly onChange: (goal: SceneGoal | null) => void;
}) {
  const goal = scene.goal;
  const label = `场景 ${index + 1}`;
  if (!goal) {
    return (
      <div className="scene-goal-fields">
        <p>
          {goal === null
            ? "此场景未填写本场目标。"
            : "此场景尚未记录本场目标（旧规划视为未知，不会自动补设）。"}
        </p>
        <button type="button" onClick={() => onChange(EMPTY_SCENE_GOAL)}>
          为{label}填写本场目标
        </button>
      </div>
    );
  }
  const revealProblem = forbiddenRevealProblem(goal.forbidden_reveals);
  const revealCount = goal.forbidden_reveals.filter((item) =>
    item.trim(),
  ).length;
  const unknownPov =
    goal.pov_character_id !== null &&
    !characters.some((item) => item.character_id === goal.pov_character_id);
  return (
    <fieldset className="scene-goal-fields">
      <legend>{label} 本场目标</legend>
      <label>
        {label} 视角人物
        <select
          value={goal.pov_character_id ?? ""}
          onChange={(event) =>
            onChange({
              ...goal,
              pov_character_id: event.target.value || null,
            })
          }
        >
          <option value="">未指定</option>
          {unknownPov ? (
            <option value={goal.pov_character_id ?? ""}>
              已选人物（读取人物列表后可调整）
            </option>
          ) : null}
          {characters.map((item) => (
            <option key={item.character_id} value={item.character_id}>
              {item.name}
            </option>
          ))}
        </select>
      </label>
      {TEXT_FIELDS.map((field) => (
        <label key={field.key}>
          {label} {field.label}
          <textarea
            maxLength={1000}
            rows={2}
            value={goal[field.key]}
            onChange={(event) =>
              onChange({ ...goal, [field.key]: event.target.value })
            }
          />
        </label>
      ))}
      <label>
        {label} 禁露事项（每行一项，最多 10 项）
        <textarea
          rows={3}
          value={goal.forbidden_reveals.join("\n")}
          onChange={(event) =>
            onChange({
              ...goal,
              forbidden_reveals: event.target.value
                .split("\n")
                .slice(0, MAX_FORBIDDEN_REVEALS),
            })
          }
        />
      </label>
      {revealProblem ? (
        <p role="alert">
          {label}：{revealProblem}
        </p>
      ) : revealCount >= MAX_FORBIDDEN_REVEALS ? (
        <p>
          {label}：禁露事项已达 {MAX_FORBIDDEN_REVEALS} 项上限。
        </p>
      ) : null}
      <button type="button" onClick={() => onChange(null)}>
        清除{label}的本场目标
      </button>
    </fieldset>
  );
}
