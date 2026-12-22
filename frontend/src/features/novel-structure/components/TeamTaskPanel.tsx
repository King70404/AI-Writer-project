import { useCallback, useEffect, useRef, useState } from "react";
import {
  REVIEW_TARGET_KIND_LABELS,
  reviewTargetClient,
  reviewTargetError,
  type ReviewTargetClient,
  type ReviewTargetOption,
  type ReviewTargetOptions,
} from "../api/review-target";
import {
  ATTEMPT_STATUS_LABELS,
  ROLE_STATE_LABELS,
  teamTaskClient,
  teamTaskError,
  type TeamMode,
  type TeamOptions,
  type TeamRole,
  type TeamTask,
  type TeamTaskClient,
} from "../api/team-task";
import {
  ARC_REVIEW_KINDS,
  REVIEW_RECORD_KINDS,
  teamReviewClient,
  type TeamReviewClient,
} from "../api/team-review";
import { chiefRulingClient, type ChiefRulingClient } from "../api/chief-ruling";
import { revisionClient, type RevisionClient } from "../api/revision";
import { ChiefRulingPanel } from "./ChiefRulingPanel";
import { RevisionPanel } from "./RevisionPanel";
import { TeamReviewOpinions } from "./TeamReviewOpinions";

const VIEWABLE = ["completed", "reused", "failed", "timeout", "interrupted"];

function optionKey(option: ReviewTargetOption): string {
  return `${option.kind}:${option.source_id ?? ""}:${option.item_ids.join(",")}`;
}
function modelLabel(role: TeamRole): string {
  if (!role.model) return "模型未知";
  return `${role.model.name} · ${role.model.model}（${role.model.kind === "cloud" ? "云端" : "本地"}）`;
}

/**
 * P2-02 团队任务：选择模式与审稿对象，按岗位准备、确认预估并逐岗发送。
 * 首次渲染不读取；只有“发送”会调用模型，每次一个岗位、一次许可。
 */
export function TeamTaskPanel({
  chapterId,
  profileId,
  disabled,
  client = teamTaskClient,
  targetClient = reviewTargetClient,
  reviewClient = teamReviewClient,
  chiefClient = chiefRulingClient,
  revisionApi = revisionClient,
}: {
  readonly chapterId: string;
  readonly profileId: string | undefined;
  readonly disabled: boolean;
  readonly client?: TeamTaskClient;
  readonly targetClient?: ReviewTargetClient;
  readonly reviewClient?: TeamReviewClient;
  readonly chiefClient?: ChiefRulingClient;
  readonly revisionApi?: RevisionClient;
}) {
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<TeamOptions | null>(null);
  const [targets, setTargets] = useState<ReviewTargetOptions | null>(null);
  const [tasks, setTasks] = useState<readonly TeamTask[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [mode, setMode] = useState<TeamMode>("single_check");
  const [checkKind, setCheckKind] = useState("consistency");
  const [targetKey, setTargetKey] = useState("");
  const [limit, setLimit] = useState("");
  const [currency, setCurrency] = useState("CNY");
  // P2-03: drafter settings, only sent when the mode's plan has the drafter.
  const [drafterMode, setDrafterMode] = useState<"unit" | "chapter">("unit");
  const [drafterNote, setDrafterNote] = useState("");
  const [drafterMin, setDrafterMin] = useState("");
  const [drafterMax, setDrafterMax] = useState("");
  const [consent, setConsent] = useState<Record<string, boolean>>({});
  // Roles whose model changed since the task was created: only then may the author
  // explicitly confirm the new model; nothing is ever switched automatically.
  const [changedModel, setChangedModel] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const alive = useRef(true);
  // One idempotency key per prepared attempt: a network retry never sends twice.
  const keys = useRef<Record<string, string>>({});
  const createKey = useRef("");
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const task = tasks.find((item) => item.id === selectedId) ?? tasks[0];
  const modeOption = options?.modes.find((item) => item.mode === mode);
  const chosen = targets?.items.find((item) => optionKey(item) === targetKey);
  // The drafter writes first in a quick draft and in a full team without a target.
  const withDrafter =
    mode === "quick_draft" || (mode === "full_team" && !chosen);

  const load = useCallback(async () => {
    const [nextOptions, nextTargets, nextTasks] = await Promise.all([
      client.options(chapterId),
      targetClient.options(chapterId),
      client.list(chapterId),
    ]);
    if (!alive.current) return;
    setOptions(nextOptions);
    setTargets(nextTargets);
    setTasks(nextTasks);
  }, [chapterId, client, targetClient]);

  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (failure) {
      if (alive.current) setError(teamTaskError(failure).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  const replace = (next: TeamTask) => {
    setTasks((items) => [next, ...items.filter((item) => item.id !== next.id)]);
    setSelectedId(next.id);
  };

  const create = async () => {
    if (!profileId || !modeOption) return;
    let targetId: string | null = null;
    const lengthMin = drafterMin.trim() ? Number(drafterMin) : undefined;
    const lengthMax = drafterMax.trim() ? Number(drafterMax) : undefined;
    if (
      withDrafter &&
      [lengthMin, lengthMax].some(
        (value) =>
          value !== undefined && (!Number.isInteger(value) || value < 1),
      )
    ) {
      setError("主笔建议字数须为正整数，或留空用默认值。");
      return;
    }
    if (chosen && targets && mode !== "quick_draft") {
      try {
        targetId = (
          await targetClient.freeze(chapterId, chosen, targets.revision_id)
        ).id;
      } catch (failure) {
        throw reviewTargetError(failure);
      }
    }
    createKey.current ||= crypto.randomUUID();
    const created = await client.create(chapterId, {
      mode,
      target_id: targetId,
      check_kind: mode === "single_check" ? checkKind : null,
      profile_id: profileId,
      cost_limit: limit.trim() ? limit.trim() : null,
      currency: limit.trim() ? currency : null,
      idempotency_key: createKey.current,
      ...(withDrafter
        ? {
            drafter: {
              mode: drafterMode,
              instruction: drafterNote,
              ...(lengthMin === undefined ? {} : { length_min: lengthMin }),
              ...(lengthMax === undefined ? {} : { length_max: lengthMax }),
            },
          }
        : {}),
    });
    createKey.current = "";
    if (!alive.current) return;
    replace(created);
    setMessage(
      `已创建团队任务（${created.mode_label}，计划 ${created.planned_requests} 次请求）。尚未发送任何请求。`,
    );
  };

  const prepare = async (role: TeamRole, accept = false) => {
    if (!task) return;
    let next: TeamTask;
    try {
      next = await client.prepare(chapterId, task, role.key, accept);
    } catch (failure) {
      const known = teamTaskError(failure);
      if (known.code === "TEAM_ROLE_MODEL_CHANGED" && alive.current)
        setChangedModel((value) => ({ ...value, [role.key]: true }));
      throw known;
    }
    if (!alive.current) return;
    setChangedModel((value) => ({ ...value, [role.key]: false }));
    replace(next);
    setMessage(`已准备“${role.label}”，请查看预估后确认发送。此时未调用模型。`);
  };

  const send = async (role: TeamRole) => {
    if (!task) return;
    const attempt = role.attempts.at(-1);
    if (!attempt || attempt.status !== "prepared") return;
    keys.current[attempt.id] ??= crypto.randomUUID();
    let next: TeamTask;
    try {
      next = await client.send(
        chapterId,
        task,
        role.key,
        attempt,
        consent[role.key] === true,
        keys.current[attempt.id],
      );
    } catch (failure) {
      const known = teamTaskError(failure);
      if (known.code === "TEAM_ROLE_MODEL_CHANGED" && alive.current)
        setChangedModel((value) => ({ ...value, [role.key]: true }));
      throw known;
    }
    if (!alive.current) return;
    replace(next);
    const after = next.roles.find((item) => item.key === role.key);
    setMessage(
      `“${role.label}”${after ? ROLE_STATE_LABELS[after.state] : "已处理"}。${after?.reason ?? ""}`,
    );
  };

  if (!open) {
    return (
      <section aria-label="团队任务">
        <h5>团队任务（岗位、预算与恢复）</h5>
        <button
          type="button"
          disabled={disabled}
          onClick={() => {
            setOpen(true);
            void run(load);
          }}
        >
          打开团队任务
        </button>
      </section>
    );
  }

  return (
    <section aria-label="团队任务">
      <h5>团队任务（岗位、预算与恢复）</h5>
      {error ? <p role="alert">{error}</p> : null}
      {message ? <p role="status">{message}</p> : null}
      <button type="button" disabled={busy} onClick={() => void run(load)}>
        刷新团队任务
      </button>
      {options ? (
        <fieldset disabled={busy || disabled}>
          <legend>新建团队任务</legend>
          <label>
            模式
            <select
              value={mode}
              onChange={(event) => setMode(event.target.value as TeamMode)}
            >
              {options.modes.map((item) => (
                <option
                  key={item.mode}
                  value={item.mode}
                  disabled={!item.available}
                >
                  {item.label}
                  {item.available ? "" : `（缺岗：${item.missing.join("、")}）`}
                </option>
              ))}
            </select>
          </label>
          {modeOption ? (
            <p>
              {modeOption.description}计划 {modeOption.planned_requests}{" "}
              次请求（每岗 1 次，重试另计）。{modeOption.cost_example}
            </p>
          ) : null}
          {mode === "single_check" && modeOption?.check_kinds.length ? (
            <label>
              检查岗位
              <select
                value={checkKind}
                onChange={(event) => setCheckKind(event.target.value)}
              >
                {modeOption.check_kinds.map((item) => (
                  <option
                    key={item.kind}
                    value={item.kind}
                    disabled={!item.available}
                  >
                    {item.label}
                    {item.available ? "" : "（未接入）"}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {mode === "single_check" &&
          (ARC_REVIEW_KINDS as readonly string[]).includes(checkKind) ? (
            <p>
              章卷评审：章末或卷末由作者按需发起，查开篇承诺、有效推进、紧张与舒缓、
              高潮代价、伏笔兑现、追读理由和同类套路重复；会读取本卷章节与卷纲、
              全书分卷计划与分层摘要（若已保存）。安静章节可以合理收束，不要求每章反转；
              读者期待与商业效果只作假设。
            </p>
          ) : null}
          <p>{options.note}</p>
          <label>
            审稿对象
            <select
              value={chosen ? targetKey : ""}
              onChange={(event) => setTargetKey(event.target.value)}
            >
              <option value="">未选择</option>
              {(targets?.items ?? []).map((item) => (
                <option
                  key={optionKey(item)}
                  value={optionKey(item)}
                  disabled={item.problems.length > 0}
                >
                  {REVIEW_TARGET_KIND_LABELS[item.kind]}：{item.label} ·{" "}
                  {item.characters} 字
                </option>
              ))}
            </select>
          </label>
          {withDrafter ? (
            <div aria-label="主笔设置">
              <p>
                主笔按行动写作：只请求一次，产出是候选稿并冻结为审稿对象；采用仍需你在整章候选稿里确认。主笔自检不代替独立评审。
              </p>
              <label>
                主笔写法
                <select
                  value={drafterMode}
                  onChange={(event) =>
                    setDrafterMode(event.target.value as "unit" | "chapter")
                  }
                >
                  <option value="unit">行动单元（建议 500–1000 字）</option>
                  <option value="chapter">整章（建议 2000–3000 字）</option>
                </select>
              </label>
              <label>
                主笔要求
                <textarea
                  value={drafterNote}
                  maxLength={4000}
                  onChange={(event) => setDrafterNote(event.target.value)}
                />
              </label>
              <label>
                建议下限（可空）
                <input
                  type="number"
                  min={1}
                  value={drafterMin}
                  onChange={(event) => setDrafterMin(event.target.value)}
                />
              </label>
              <label>
                建议上限（可空）
                <input
                  type="number"
                  min={1}
                  value={drafterMax}
                  onChange={(event) => setDrafterMax(event.target.value)}
                />
              </label>
            </div>
          ) : null}
          <label>
            团队费用上限（可空）
            <input
              value={limit}
              inputMode="decimal"
              onChange={(event) => setLimit(event.target.value)}
            />
          </label>
          <label>
            币种
            <input
              value={currency}
              onChange={(event) =>
                setCurrency(event.target.value.toUpperCase())
              }
            />
          </label>
          <button
            type="button"
            disabled={
              !profileId ||
              !modeOption?.available ||
              (modeOption.needs_target && !chosen)
            }
            onClick={() => void run(create)}
          >
            创建团队任务（不发送）
          </button>
        </fieldset>
      ) : null}
      {tasks.length > 1 ? (
        <label>
          团队任务
          <select
            value={task?.id ?? ""}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            {tasks.map((item) => (
              <option key={item.id} value={item.id}>
                {item.mode_label} · {item.progress_note}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {task ? (
        <article aria-label="团队任务详情">
          <p>
            {task.mode_label} ·{" "}
            {task.status === "active"
              ? "进行中"
              : task.status === "paused"
                ? "已暂停"
                : "已取消"}
            ；{task.progress_note}
          </p>
          {task.target ? (
            <p>
              审稿对象：{task.target.label}
              {task.target.status === "current"
                ? ""
                : `（已改变：${task.target.reasons.join("；")}）`}
            </p>
          ) : null}
          <p>
            请求：已发送 {task.requests_sent} 次 / 计划 {task.planned_requests}{" "}
            次。
          </p>
          <p>
            费用（{task.cost.currency ?? "币种未定"}）：已结算{" "}
            {task.cost.settled}
            ，上限估算 {task.cost.upper}，在途预留 {task.cost.reserved}
            {task.cost.limit
              ? `，团队上限 ${task.cost.limit}，剩余 ${task.cost.remaining ?? "未知"}`
              : ""}
            {task.cost.pending_attempts
              ? `，${task.cost.pending_attempts} 次费用未结清`
              : ""}
            。{task.cost.note}
          </p>
          <p>使用的模型：</p>
          <ul>
            {task.models.map((item) => (
              <li key={`${item.kind}:${item.model}:${item.name}`}>
                {item.name} · {item.model}（
                {item.kind === "cloud" ? "云端" : "本地"}）：
                {item.roles.join("、")}
              </li>
            ))}
          </ul>
          <p>{task.independence_note}</p>
          {task.drafter ? (
            <p>
              主笔设置：{task.drafter.mode === "unit" ? "行动单元" : "整章"}
              {task.drafter.length_min || task.drafter.length_max
                ? `，建议 ${task.drafter.length_min ?? "默认"}–${task.drafter.length_max ?? "默认"} 字`
                : ""}
              {task.drafter.instruction
                ? `，要求：${task.drafter.instruction}`
                : ""}
            </p>
          ) : null}
          {task.unfinished.length ? (
            <section aria-label="未完成的岗位">
              <p>未完成的岗位：</p>
              <ul>
                {task.unfinished.map((item) => (
                  <li key={item.key}>
                    {item.label}：{ROLE_STATE_LABELS[item.state]}——{item.reason}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          {task.sendable.length > 1 ? (
            <p>
              可同时发送（互不依赖）：
              {task.sendable
                .map(
                  (key) => task.roles.find((item) => item.key === key)?.label,
                )
                .join("、")}
              。每个岗位仍需单独确认。
            </p>
          ) : null}
          <ol aria-label="岗位">
            {task.roles.map((role) => {
              const attempt = role.attempts.at(-1);
              const prepared = attempt?.status === "prepared";
              return (
                <li key={role.key} aria-label={`岗位 ${role.label}`}>
                  <p>
                    {role.label}：{ROLE_STATE_LABELS[role.state]}
                    {role.reason ? `（${role.reason}）` : ""}；模型{" "}
                    {modelLabel(role)}
                    {role.depends_on.length
                      ? `；依赖 ${role.depends_on
                          .map(
                            (key) =>
                              task.roles.find((item) => item.key === key)
                                ?.label ?? key,
                          )
                          .join("、")}`
                      : ""}
                  </p>
                  {role.result_summary !== null ? (
                    <p>
                      结果：{role.result_summary || "已完成"}
                      （候选意见，需作者决定）
                      {role.result_stale
                        ? `；已不是当前稿的结论：${role.result_note ?? "审稿对象已改变"}`
                        : ""}
                    </p>
                  ) : null}
                  {role.attempts.length ? (
                    <ul>
                      {role.attempts.map((item) => (
                        <li key={item.id}>
                          第 {item.sequence} 次：
                          {ATTEMPT_STATUS_LABELS[item.status]}
                          {item.model
                            ? ` · ${item.model.name} · ${item.model.model}`
                            : ""}
                          {item.model_changed ? " · 作者确认换用模型" : ""}
                          {item.estimate
                            ? ` · 预估上限 ${item.estimate.cost_upper ?? "未定价"} ${item.estimate.currency ?? ""}`
                            : ""}
                          {item.cost
                            ? ` · 账本上限 ${item.cost.upper}${item.cost.pending_attempts ? "（未结清）" : ""}`
                            : ""}
                          {item.error ? ` · ${item.error}` : ""}
                          {item.note ? ` · ${item.note}` : ""}
                          {item.ref &&
                          (REVIEW_RECORD_KINDS as readonly string[]).includes(
                            role.kind,
                          ) &&
                          VIEWABLE.includes(item.status) ? (
                            <TeamReviewOpinions
                              chapterId={chapterId}
                              reviewRef={item.ref}
                              client={reviewClient}
                            />
                          ) : null}
                          {item.ref &&
                          role.kind === "chief_editor" &&
                          VIEWABLE.includes(item.status) ? (
                            <ChiefRulingPanel
                              chapterId={chapterId}
                              rulingRef={item.ref}
                              client={chiefClient}
                            />
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {role.sendable && !prepared ? (
                    <button
                      type="button"
                      disabled={busy || disabled}
                      onClick={() => void run(() => prepare(role))}
                    >
                      {role.sent_attempts
                        ? `人工重试：准备${role.label}`
                        : `准备${role.label}`}
                    </button>
                  ) : null}
                  {role.sendable && changedModel[role.key] ? (
                    <button
                      type="button"
                      disabled={busy || disabled}
                      onClick={() => void run(() => prepare(role, true))}
                    >
                      确认换用当前模型配置并准备
                    </button>
                  ) : null}
                  {role.reusable.map((item) => (
                    <button
                      key={item.ref}
                      type="button"
                      disabled={busy || disabled}
                      onClick={() =>
                        void run(async () => {
                          const next = await client.reuse(
                            chapterId,
                            task,
                            role.key,
                            item.ref,
                          );
                          if (alive.current) {
                            replace(next);
                            setMessage(
                              `已复用既有结果（${item.summary}），未发送请求。`,
                            );
                          }
                        })
                      }
                    >
                      复用既有结果（{item.summary || "已完成"}
                      ，同一审稿对象与模型）
                    </button>
                  ))}
                  {prepared && role.sendable ? (
                    <>
                      {role.model?.kind === "cloud" ? (
                        <label>
                          <input
                            type="checkbox"
                            checked={consent[role.key] === true}
                            onChange={(event) =>
                              setConsent((value) => ({
                                ...value,
                                [role.key]: event.target.checked,
                              }))
                            }
                          />
                          同意本次把审稿内容发送到云端模型
                        </label>
                      ) : null}
                      <button
                        type="button"
                        disabled={busy || disabled}
                        onClick={() => void run(() => send(role))}
                      >
                        确认发送{role.label}（1 次请求，预估上限{" "}
                        {attempt.estimate?.cost_upper ?? "未定价"}）
                      </button>
                    </>
                  ) : null}
                </li>
              );
            })}
          </ol>
          {task.mode === "full_team" ? (
            <RevisionPanel
              key={task.id}
              chapterId={chapterId}
              taskId={task.id}
              disabled={disabled}
              client={revisionApi}
              onTaskChanged={async () => {
                const next = await client.list(chapterId);
                if (alive.current) setTasks(next);
              }}
            />
          ) : null}
          {task.status === "active" ? (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(async () =>
                  replace(await client.change(chapterId, task, "pause")),
                )
              }
            >
              暂停团队任务
            </button>
          ) : null}
          {task.status === "paused" ? (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(async () =>
                  replace(await client.change(chapterId, task, "resume")),
                )
              }
            >
              继续团队任务
            </button>
          ) : null}
          {task.status !== "cancelled" ? (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(async () =>
                  replace(await client.change(chapterId, task, "cancel")),
                )
              }
            >
              取消团队任务
            </button>
          ) : null}
        </article>
      ) : (
        <p>本章还没有团队任务。</p>
      )}
    </section>
  );
}
