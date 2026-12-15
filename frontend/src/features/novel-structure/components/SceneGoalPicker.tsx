import { useEffect, useState } from "react";
import {
  characterApiClient,
  type CharacterApiClient,
} from "../../character/api/client";
import type {
  PlannedSceneProgress,
  SceneAction,
  StepSceneProgress,
} from "../../writing-jobs/client";
import type { SceneGoalSelection, SceneTarget } from "../api/scene-goal";
import {
  preparationError,
  type ChapterPlan,
  type WritingPreparationClient,
} from "../api/writing-preparation";

const STATUS: Record<PlannedSceneProgress["status"], string> = {
  pending: "待写",
  done: "已完成",
  skipped: "已跳过",
};
const BASIS: Record<string, string> = {
  adoption: "依据本场采用记录",
  manual: "作者手动确认",
  unknown: "依据未记录（旧记录），需重新核对",
};

/**
 * P1-03 写作台的“本步目标”：选择本场后，逐段生成、整章候选稿和一致性评审的准备
 * 请求都带上该场景及其版本；切换只影响之后新准备的请求，不改写已冻结的任务。
 */
export function SceneGoalPicker({
  projectId,
  chapterId,
  client,
  value,
  onChange,
  refreshKey,
  activeTarget,
  progress,
  progressBusy = false,
  onMark,
  characterClient = characterApiClient,
}: {
  readonly projectId: string;
  readonly chapterId: string;
  readonly client: Pick<WritingPreparationClient, "plan">;
  readonly value: SceneGoalSelection | null;
  readonly onChange: (value: SceneGoalSelection | null) => void;
  /** 规划保存后变化，用于重新读取规划。 */
  readonly refreshKey?: unknown;
  /** 当前逐段任务冻结的本步目标，用于提示切换或重核。 */
  readonly activeTarget?: SceneTarget | null;
  /** 当前跨章任务本章步骤的场景进度；没有任务时不显示进度操作。 */
  readonly progress?: StepSceneProgress | null;
  readonly progressBusy?: boolean;
  readonly onMark?: (
    action: SceneAction,
    sceneId?: string,
    basis?: "adoption" | "manual",
  ) => void;
  readonly characterClient?: Pick<CharacterApiClient, "listCharacters">;
}) {
  const [plan, setPlan] = useState<ChapterPlan | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [names, setNames] = useState<Readonly<Record<string, string>>>({});

  useEffect(() => {
    let cancelled = false;
    void client
      .plan(projectId, chapterId)
      .then((current) => {
        if (cancelled) return;
        setPlan(current);
        setLoaded(true);
        setError("");
      })
      .catch((failure: unknown) => {
        if (cancelled) return;
        setLoaded(true);
        setError(preparationError(failure).message);
      });
    return () => {
      cancelled = true;
    };
  }, [client, projectId, chapterId, refreshKey, reload]);

  useEffect(() => {
    let cancelled = false;
    void characterClient
      .listCharacters({ projectId, limit: 100 })
      .then((page) => {
        if (cancelled) return;
        setNames(
          Object.fromEntries(
            page.items.map((item) => [item.character_id, item.name]),
          ),
        );
      })
      .catch(() => {
        // 人物名只用于显示；读取失败时显示“已指定”。
      });
    return () => {
      cancelled = true;
    };
  }, [characterClient, projectId]);

  const scene = plan?.scenes.find((item) => item.id === value?.scene_id);
  const currentVersion = scene ? plan?.scene_versions?.[scene.id] : undefined;
  // 重新读取后，只把作者正在查看的场景更新到当前显示的版本；场景被删除则取消选择。
  useEffect(() => {
    if (!loaded || !value) return;
    if (!scene || !currentVersion) onChange(null);
    else if (currentVersion !== value.scene_version)
      onChange({ scene_id: scene.id, scene_version: currentVersion });
  }, [loaded, value, scene, currentVersion, onChange]);

  const goal = scene?.goal;
  const row = progress?.scenes.find((item) => item.scene_id === scene?.id);
  const progressCurrent =
    !!progress &&
    !progress.needs_recheck &&
    progress.plan_revision_id === plan?.revision_id;
  const evidence = row?.evidence ?? [];
  const locked = progressBusy || !onMark;

  return (
    <section className="scene-goal-picker" aria-label="本步目标">
      <label>
        本步目标场景
        <select
          value={value?.scene_id ?? ""}
          disabled={!plan || plan.scenes.length === 0}
          onChange={(event) => {
            const next = plan?.scenes.find(
              (item) => item.id === event.target.value,
            );
            const version = next ? plan?.scene_versions?.[next.id] : undefined;
            onChange(
              next && version
                ? { scene_id: next.id, scene_version: version }
                : null,
            );
          }}
        >
          <option value="">不指定场景（按整章规划）</option>
          {plan?.scenes.map((item, index) => (
            <option
              key={item.id}
              value={item.id}
              disabled={!plan.scene_versions?.[item.id]}
            >
              {`场景 ${index + 1}：${item.title || item.id}`}
            </option>
          ))}
        </select>
      </label>{" "}
      <button type="button" onClick={() => setReload((count) => count + 1)}>
        重新读取规划并核对目标
      </button>
      {error ? <p>本步目标读取失败：{error}</p> : null}
      {loaded && !error && (!plan || plan.scenes.length === 0) ? (
        <p>本章还没有保存场景规划；可在“准备”中按顺序添加场景和本场目标。</p>
      ) : null}
      {plan && !value && plan.scenes.length > 0 ? (
        <p>
          未指定本步目标：新准备的逐段任务、整章候选稿和评审只按整章规划，不会标明本场目标。
        </p>
      ) : null}
      {scene ? (
        <div>
          <p>
            规划第 {plan?.version} 版 · {scene.title || scene.id} ·{" "}
            {scene.beats.length} 个推进点
          </p>
          {goal ? (
            <dl>
              <dt>视角人物</dt>
              <dd>
                {goal.pov_character_id
                  ? (names[goal.pov_character_id] ?? "已指定")
                  : "未指定"}
              </dd>
              <dt>开场局面</dt>
              <dd>{goal.opening_situation || "未填写"}</dd>
              <dt>行动目的</dt>
              <dd>{goal.action_purpose || "未填写"}</dd>
              <dt>未决问题</dt>
              <dd>{goal.open_questions || "未填写"}</dd>
              <dt>结束条件</dt>
              <dd>{goal.end_condition || "未填写"}</dd>
              <dt>禁露事项</dt>
              <dd>
                {goal.forbidden_reveals.length
                  ? goal.forbidden_reveals.join("；")
                  : "无"}
              </dd>
            </dl>
          ) : (
            <p>
              此场景尚未记录本场目标（未知）。请求会标明“未记录”，模型不得自行补设；可在“准备”的章节规划中填写。
            </p>
          )}
          <p>
            完成依据：为本场准备并经你采用的候选，或你手动确认完成；采用其他段落不会让本场自动算完成。
          </p>
        </div>
      ) : null}
      {activeTarget && value ? (
        activeTarget.scene_id !== value.scene_id ? (
          <p role="note">
            当前逐段任务按“{activeTarget.title || activeTarget.scene_id}
            ”准备；切换目标后需重新准备，新请求才使用本场目标。
          </p>
        ) : activeTarget.scene_version !== value.scene_version ? (
          <p role="note">
            本场目标或推进点已修改，当前任务按旧目标准备，发送会被拒绝；请重新准备（重核）。
          </p>
        ) : null
      ) : null}
      {scene && progress ? (
        progress.needs_recheck ? (
          <div role="note">
            <p>章节规划已更新，跨章任务的场景进度仍按原规划显示。</p>
            <button
              type="button"
              disabled={locked || !progress.current_plan_revision_id}
              onClick={() => onMark?.("recheck")}
            >
              按新规划重新核对场景进度
            </button>
          </div>
        ) : progressCurrent && row ? (
          <div className="scene-goal-progress">
            <p>
              任务进度：{STATUS[row.status]}
              {row.status === "done" && row.done_basis
                ? ` · ${BASIS[row.done_basis]}`
                : ""}
              {progress.target_scene_id === row.scene_id
                ? " · 已设为任务本步目标"
                : ""}
              {` · 本场采用记录 ${evidence.length} 条`}
            </p>
            {row.status === "pending" ? (
              <>
                {progress.target_scene_id !== row.scene_id ? (
                  <button
                    type="button"
                    disabled={locked}
                    onClick={() => onMark?.("target", row.scene_id)}
                  >
                    设为任务本步目标
                  </button>
                ) : null}{" "}
                <button
                  type="button"
                  disabled={locked || evidence.length === 0}
                  onClick={() => onMark?.("done", row.scene_id, "adoption")}
                >
                  按本场采用记录完成
                </button>{" "}
                <button
                  type="button"
                  disabled={locked}
                  onClick={() => onMark?.("done", row.scene_id, "manual")}
                >
                  手动确认本场完成
                </button>
              </>
            ) : (
              <button
                type="button"
                disabled={locked}
                onClick={() => onMark?.("pending", row.scene_id)}
              >
                重开本场
              </button>
            )}
          </div>
        ) : null
      ) : null}
    </section>
  );
}
