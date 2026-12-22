/**
 * P2-02 团队任务：快速起草 / 单项检查 / 完整团队。任务记录岗位、依赖、每岗模型快照、
 * 发送许可、费用上限与预留和结果。只有“发送”会发出请求，每次一个岗位、一次作者许可；
 * 服务端给出可发送的岗位，不会自动重发、换模型或减少岗位后标成完成。
 */
import { getJson, postJson } from "../../../api/client";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { AIWritingError } from "./ai-writing";
import { workflowFailureMessage } from "./ai-workflow";

export type TeamMode = "quick_draft" | "single_check" | "full_team";
export type TeamRoleState =
  | "unavailable"
  | "waiting"
  | "blocked"
  | "pending"
  | "prepared"
  | "running"
  | "completed"
  | "reused"
  | "failed"
  | "timeout"
  | "interrupted"
  | "budget_refused"
  | "cancelled";
export type TeamAttemptStatus =
  | "prepared"
  | "running"
  | "completed"
  | "failed"
  | "timeout"
  | "interrupted"
  | "budget_refused"
  | "cancelled"
  | "discarded"
  | "reused";

export const ROLE_STATE_LABELS: Readonly<Record<TeamRoleState, string>> = {
  unavailable: "未接入",
  waiting: "等待依赖",
  blocked: "受阻",
  pending: "未发送",
  prepared: "已准备",
  running: "进行中",
  completed: "已完成",
  reused: "已复用",
  failed: "失败",
  timeout: "超时",
  interrupted: "中断",
  budget_refused: "预算不足",
  cancelled: "已取消",
};
export const ATTEMPT_STATUS_LABELS: Readonly<
  Record<TeamAttemptStatus, string>
> = {
  prepared: "已准备",
  running: "进行中",
  completed: "已完成",
  failed: "失败",
  timeout: "超时",
  interrupted: "中断",
  budget_refused: "预算不足",
  cancelled: "已取消",
  discarded: "已作废",
  reused: "复用",
};
const ROLE_STATES = Object.keys(ROLE_STATE_LABELS) as TeamRoleState[];
const ATTEMPT_STATUSES = Object.keys(
  ATTEMPT_STATUS_LABELS,
) as TeamAttemptStatus[];
const MODES: readonly TeamMode[] = ["quick_draft", "single_check", "full_team"];

export interface TeamModel {
  readonly id: string;
  readonly name: string;
  readonly kind: "local" | "cloud";
  readonly model: string;
  readonly max_output_tokens: number;
}
export interface TeamEstimate {
  readonly cost_upper: string | null;
  readonly currency: string | null;
  readonly decision: string;
  readonly reasons: readonly string[];
}
export interface TeamCost {
  readonly currency: string | null;
  readonly attempts: number;
  readonly settled: string;
  readonly upper: string;
  readonly unpriced_attempts: number;
  readonly pending_attempts: number;
}
export interface TeamAttempt {
  readonly id: string;
  readonly sequence: number;
  readonly status: TeamAttemptStatus;
  readonly version: number;
  readonly ref: string | null;
  readonly model: TeamModel | null;
  readonly model_changed: boolean;
  readonly estimate: TeamEstimate | null;
  readonly cloud_consent: boolean | null;
  readonly approved_cost_upper: string | null;
  readonly reserved: string | null;
  readonly error: string | null;
  readonly summary: string;
  readonly reused_from: string | null;
  readonly note: string | null;
  readonly cost: TeamCost | null;
}
export interface TeamRole {
  readonly key: string;
  readonly kind: string;
  readonly label: string;
  readonly stage: string;
  readonly available: boolean;
  readonly depends_on: readonly string[];
  readonly model: TeamModel | null;
  readonly state: TeamRoleState;
  readonly reason: string | null;
  readonly sendable: boolean;
  readonly attempts: readonly TeamAttempt[];
  readonly result_summary: string | null;
  readonly result_stale: boolean;
  readonly result_note: string | null;
  readonly reusable: readonly { ref: string; summary: string }[];
  readonly sent_attempts: number;
}
export interface TeamUnfinished {
  readonly key: string;
  readonly label: string;
  readonly state: TeamRoleState;
  readonly reason: string;
}
export interface TeamTask {
  readonly id: string;
  readonly chapter_id: string;
  readonly mode: TeamMode;
  readonly mode_label: string;
  readonly status: "active" | "paused" | "cancelled";
  readonly version: number;
  readonly progress: "completed" | "incomplete" | "cancelled";
  readonly progress_note: string;
  readonly target: {
    readonly id: string;
    readonly label: string;
    readonly status: string;
    readonly reasons: readonly string[];
  } | null;
  readonly roles: readonly TeamRole[];
  readonly sendable: readonly string[];
  readonly unfinished: readonly TeamUnfinished[];
  readonly planned_requests: number;
  readonly requests_sent: number;
  readonly cost: {
    readonly currency: string | null;
    readonly limit: string | null;
    readonly settled: string;
    readonly upper: string;
    readonly reserved: string;
    readonly remaining: string | null;
    readonly unpriced_attempts: number;
    readonly pending_attempts: number;
    readonly note: string;
  };
  readonly models: readonly {
    readonly name: string;
    readonly kind: string;
    readonly model: string;
    readonly roles: readonly string[];
  }[];
  readonly independence_note: string;
  /** P2-03：创建时给主笔的设置；未给为 null。 */
  readonly drafter: DrafterSettings | null;
}
/** P2-03：团队任务里主笔的写法、要求与长度（留空用默认值）。 */
export interface DrafterSettings {
  readonly mode: "unit" | "chapter";
  readonly instruction: string;
  readonly length_min: number | null;
  readonly length_max: number | null;
  readonly length_cap: number | null;
  readonly chapter_min: number | null;
  readonly chapter_max: number | null;
}
export interface TeamModeOption {
  readonly mode: TeamMode;
  readonly label: string;
  readonly description: string;
  readonly available: boolean;
  readonly needs_target: boolean;
  readonly missing: readonly string[];
  readonly planned_requests: number;
  readonly cost_example: string;
  readonly roles: readonly { label: string; available: boolean }[];
  /** 单项检查可选的岗位（P2-04 起含三个审阅岗位）。 */
  readonly check_kinds: readonly {
    kind: string;
    label: string;
    available: boolean;
  }[];
}
export interface TeamOptions {
  readonly chapter_id: string;
  readonly modes: readonly TeamModeOption[];
  readonly note: string;
}

function invalid(): never {
  throw new AIWritingError(
    "团队任务数据无法安全读取，请刷新。",
    "INVALID_RESPONSE",
  );
}
function obj(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) invalid();
  return value as Record<string, unknown>;
}
function list(value: unknown): unknown[] {
  if (!Array.isArray(value)) invalid();
  return value;
}
function str(value: unknown): string {
  if (typeof value !== "string") invalid();
  return value;
}
function nstr(value: unknown): string | null {
  return value === null || value === undefined ? null : str(value);
}
function int(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
    invalid();
  return value;
}
function bool(value: unknown): boolean {
  if (typeof value !== "boolean") invalid();
  return value;
}
function oneOf<T extends string>(value: unknown, allowed: readonly T[]): T {
  if (!allowed.includes(value as T)) invalid();
  return value as T;
}
function model(value: unknown): TeamModel | null {
  if (value === null || value === undefined) return null;
  const item = obj(value);
  return {
    id: str(item.id),
    name: str(item.name),
    kind: oneOf(item.kind, ["local", "cloud"] as const),
    model: str(item.model),
    max_output_tokens: int(item.max_output_tokens),
  };
}
function cost(value: unknown): TeamCost | null {
  if (value === null || value === undefined) return null;
  const item = obj(value);
  return {
    currency: nstr(item.currency),
    attempts: int(item.attempts),
    settled: str(item.settled),
    upper: str(item.upper),
    unpriced_attempts: int(item.unpriced_attempts),
    pending_attempts: int(item.pending_attempts),
  };
}
function attempt(value: unknown): TeamAttempt {
  const item = obj(value);
  const estimate =
    item.estimate === null || item.estimate === undefined
      ? null
      : obj(item.estimate);
  return {
    id: str(item.id),
    sequence: int(item.sequence),
    status: oneOf(item.status, ATTEMPT_STATUSES),
    version: int(item.version),
    ref: nstr(item.ref),
    model: model(item.model),
    model_changed:
      item.model_change !== null && item.model_change !== undefined,
    estimate:
      estimate === null
        ? null
        : {
            cost_upper: nstr(estimate.cost_upper),
            currency: nstr(estimate.currency),
            decision: str(estimate.decision),
            reasons: list(estimate.reasons).map(str),
          },
    cloud_consent:
      item.cloud_consent === null || item.cloud_consent === undefined
        ? null
        : bool(item.cloud_consent),
    approved_cost_upper: nstr(item.approved_cost_upper),
    reserved: nstr(item.reserved),
    error: nstr(item.error),
    summary: str(item.summary),
    reused_from: nstr(item.reused_from),
    note: nstr(item.note),
    cost: cost(item.cost),
  };
}
function role(value: unknown): TeamRole {
  const item = obj(value);
  return {
    key: str(item.key),
    kind: str(item.kind),
    label: str(item.label),
    stage: str(item.stage),
    available: bool(item.available),
    depends_on: list(item.depends_on).map(str),
    model: model(item.model),
    state: oneOf(item.state, ROLE_STATES),
    reason: nstr(item.reason),
    sendable: bool(item.sendable),
    attempts: list(item.attempts).map(attempt),
    result_summary: nstr(item.result_summary),
    result_stale: bool(item.result_stale),
    result_note: nstr(item.result_note),
    reusable: list(item.reusable).map((raw) => {
      const entry = obj(raw);
      return { ref: str(entry.ref), summary: str(entry.summary) };
    }),
    sent_attempts: int(item.sent_attempts),
  };
}

function length(value: unknown): number | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1)
    invalid();
  return value;
}
function drafterSettings(value: unknown): DrafterSettings {
  const item = obj(value);
  if (item.mode !== "unit" && item.mode !== "chapter") invalid();
  return {
    mode: item.mode,
    instruction: str(item.instruction),
    length_min: length(item.length_min),
    length_max: length(item.length_max),
    length_cap: length(item.length_cap),
    chapter_min: length(item.chapter_min),
    chapter_max: length(item.chapter_max),
  };
}

export function parseTeamTask(value: unknown, chapter: string): TeamTask {
  const item = obj(value);
  if (item.chapter_id !== chapter) invalid();
  const roles = list(item.roles).map(role);
  const keys = new Set(roles.map((entry) => entry.key));
  const sendable = list(item.sendable).map(str);
  // The server's sendable set must name roles of this task, and agree with each role.
  if (
    sendable.some(
      (key) => !keys.has(key) || !roles.find((r) => r.key === key)?.sendable,
    )
  )
    invalid();
  if (roles.some((entry) => entry.depends_on.some((key) => !keys.has(key))))
    invalid();
  const target =
    item.target === null || item.target === undefined ? null : obj(item.target);
  const costs = obj(item.cost);
  return {
    id: str(item.id),
    chapter_id: chapter,
    mode: oneOf(item.mode, MODES),
    mode_label: str(item.mode_label),
    status: oneOf(item.status, ["active", "paused", "cancelled"] as const),
    version: int(item.version),
    progress: oneOf(item.progress, [
      "completed",
      "incomplete",
      "cancelled",
    ] as const),
    progress_note: str(item.progress_note),
    target:
      target === null
        ? null
        : {
            id: str(target.id),
            label: str(target.label),
            status: str(target.status),
            reasons: list(target.reasons).map(str),
          },
    roles,
    sendable,
    unfinished: list(item.unfinished).map((raw) => {
      const entry = obj(raw);
      const key = str(entry.key);
      if (!keys.has(key)) invalid();
      return {
        key,
        label: str(entry.label),
        state: oneOf(entry.state, ROLE_STATES),
        reason: str(entry.reason),
      };
    }),
    planned_requests: int(item.planned_requests),
    requests_sent: int(item.requests_sent),
    cost: {
      currency: nstr(costs.currency),
      limit: nstr(costs.limit),
      settled: str(costs.settled),
      upper: str(costs.upper),
      reserved: str(costs.reserved),
      remaining: nstr(costs.remaining),
      unpriced_attempts: int(costs.unpriced_attempts),
      pending_attempts: int(costs.pending_attempts),
      note: str(costs.note),
    },
    models: list(item.models).map((raw) => {
      const entry = obj(raw);
      return {
        name: str(entry.name),
        kind: str(entry.kind),
        model: str(entry.model),
        roles: list(entry.roles).map(str),
      };
    }),
    independence_note: str(item.independence_note),
    drafter:
      item.drafter === null || item.drafter === undefined
        ? null
        : drafterSettings(item.drafter),
  };
}

export function parseTeamOptions(value: unknown, chapter: string): TeamOptions {
  const item = obj(value);
  if (item.chapter_id !== chapter) invalid();
  return {
    chapter_id: chapter,
    note: str(item.note),
    modes: list(item.modes).map((raw) => {
      const mode = obj(raw);
      return {
        mode: oneOf(mode.mode, MODES),
        label: str(mode.label),
        description: str(mode.description),
        available: bool(mode.available),
        needs_target: bool(mode.needs_target),
        missing: list(mode.missing).map(str),
        planned_requests: int(mode.planned_requests),
        cost_example: str(mode.cost_example),
        roles: list(mode.roles).map((entry) => {
          const roleItem = obj(entry);
          return {
            label: str(roleItem.label),
            available: bool(roleItem.available),
          };
        }),
        check_kinds: list(mode.check_kinds).map((entry) => {
          const kindItem = obj(entry);
          return {
            kind: str(kindItem.kind),
            label: str(kindItem.label),
            available: bool(kindItem.available),
          };
        }),
      };
    }),
  };
}

export function teamTaskError(error: unknown): AIWritingError {
  if (error instanceof AIWritingError) return error;
  if (error instanceof ApiError) {
    if (error.status === 401) securitySession.clear();
    const details = error.details;
    const reasons = Array.isArray(details.reasons)
      ? details.reasons.filter(
          (entry): entry is string => typeof entry === "string",
        )
      : [];
    const missing = Array.isArray(details.missing)
      ? details.missing.filter(
          (entry): entry is string => typeof entry === "string",
        )
      : [];
    const messages: Record<string, string> = {
      TEAM_TASK_CONFLICT: `团队任务未执行这一步${reasons.length ? `：${reasons.join("；")}` : ""}。未发送请求。`,
      TEAM_ROLE_UNAVAILABLE: `这个模式有岗位尚未接入${missing.length ? `：${missing.join("、")}` : ""}，不能减少岗位后创建。`,
      TEAM_ROLE_MODEL_CHANGED:
        "该岗位的模型配置已变化，未自动换用。请确认新模型后重新准备。",
      TEAM_BUDGET_INSUFFICIENT:
        "团队费用上限不足或无法证明不超出，未发送。该岗位仍未完成。",
      TEAM_ESTIMATE_CHANGED:
        "发送前预估高于你确认的金额，未发送。请重新查看预估。",
      TEAM_CLOUD_CONSENT_REQUIRED: "该岗位使用云端模型，请勾选本次发送的同意。",
      TEAM_TASK_INVALID:
        "团队任务请求无效，请重新选择模式、审稿对象或费用上限。",
      TEAM_TASK_NOT_FOUND: "团队任务不存在，请刷新。",
      TEAM_TASK_UNAVAILABLE: "团队任务暂不可用，请先点击“备份并启用 AI 协作”。",
      PRECONDITION_REQUIRED: "团队任务版本缺失，请刷新后再操作。",
      AI_BUDGET_REFUSED: "项目严格预算拒绝了这次发送，未发送。该岗位仍未完成。",
    };
    return new AIWritingError(
      messages[error.code] ?? workflowFailureMessage(error.code),
      error.code,
    );
  }
  return new AIWritingError("连接中断，请刷新查看团队任务已保存的状态。");
}

async function request<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    throw teamTaskError(error);
  }
}
function path(chapter: string): string {
  if (!/^[A-Za-z0-9_-]{1,60}$/u.test(chapter)) invalid();
  return `chapters/${chapter}/team-tasks`;
}
async function post<T>(
  url: string,
  body: unknown,
  decode: (value: unknown) => T,
  version?: number,
): Promise<T> {
  return request(async () => {
    const session = await securitySession.getValidSession();
    return postJson(url, body, decode, {
      headers: {
        "X-CSRF-Token": session.csrfToken,
        ...(version === undefined ? {} : { "If-Match": `"${version}"` }),
      },
    });
  });
}

export interface CreateTeamTaskInput {
  readonly mode: TeamMode;
  readonly target_id: string | null;
  /** 单项检查的岗位；省略为一致性评审。 */
  readonly check_kind?: string | null;
  readonly profile_id: string;
  readonly cost_limit: string | null;
  readonly currency: string | null;
  readonly idempotency_key: string;
  /** 只在计划含主笔时给（快速起草，或无审稿对象的完整团队）。 */
  readonly drafter?: {
    readonly mode: "unit" | "chapter";
    readonly instruction: string;
    readonly length_min?: number;
    readonly length_max?: number;
  };
}

export const teamTaskClient = {
  options: (chapter: string) =>
    request(() =>
      getJson(`${path(chapter)}/options`, (value) =>
        parseTeamOptions(value, chapter),
      ),
    ),
  list: (chapter: string) =>
    request(() =>
      getJson(path(chapter), (value) => {
        const item = obj(value);
        if (item.chapter_id !== chapter) invalid();
        return list(item.items).map((entry) => parseTeamTask(entry, chapter));
      }),
    ),
  create: (chapter: string, input: CreateTeamTaskInput) =>
    post(
      path(chapter),
      {
        mode: input.mode,
        target_id: input.target_id,
        ...(input.mode === "single_check" && input.check_kind
          ? { check_kind: input.check_kind }
          : {}),
        profile_id: input.profile_id,
        cost_limit: input.cost_limit,
        currency: input.currency,
        idempotency_key: input.idempotency_key,
        ...(input.drafter ? { drafter: input.drafter } : {}),
      },
      (value) => parseTeamTask(value, chapter),
    ),
  change: (
    chapter: string,
    task: TeamTask,
    action: "pause" | "resume" | "cancel",
  ) =>
    post(
      `${path(chapter)}/${task.id}/${action}`,
      {},
      (value) => parseTeamTask(value, chapter),
      task.version,
    ),
  prepare: (
    chapter: string,
    task: TeamTask,
    role: string,
    acceptModelChange = false,
  ) =>
    post(
      `${path(chapter)}/${task.id}/roles/${role}/prepare`,
      acceptModelChange ? { accept_model_change: true } : {},
      (value) => parseTeamTask(value, chapter),
      task.version,
    ),
  reuse: (chapter: string, task: TeamTask, role: string, ref: string) =>
    post(
      `${path(chapter)}/${task.id}/roles/${role}/reuse`,
      { source_ref: ref },
      (value) => parseTeamTask(value, chapter),
      task.version,
    ),
  /** 一次作者许可发送一个岗位的一个请求；同一幂等键重发只返回原结果。 */
  send: (
    chapter: string,
    task: TeamTask,
    role: string,
    attempt: TeamAttempt,
    cloudConsent: boolean,
    idempotencyKey: string,
  ) =>
    post(
      `${path(chapter)}/${task.id}/roles/${role}/send`,
      {
        attempt_id: attempt.id,
        expected_version: attempt.version,
        cloud_consent: cloudConsent,
        approved_cost_upper: attempt.estimate?.cost_upper ?? null,
        idempotency_key: idempotencyKey,
      },
      (value) => parseTeamTask(value, chapter),
    ),
};
export type TeamTaskClient = typeof teamTaskClient;
