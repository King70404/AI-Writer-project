/**
 * P2-06 定向返修和复核：读取返修轮次、勾选问题开始一轮、记录作者选择。
 * 这些调用都不发模型请求；每轮的返修、复核、再裁决仍在团队任务岗位中逐个准备并许可发送。
 * 返修只产生候选版本，正文采用与事实确认仍由作者分别走原有流程。
 */
import { getJson, postJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";
import { AIWritingError } from "./ai-writing";
import { teamTaskError } from "./team-task";

const STATUSES = [
  "awaiting_ruling",
  "open",
  "in_round",
  "resolved",
  "stopped",
  "rejected",
] as const;
const SOURCES = ["ruling", "addition", "carried", "new"] as const;
const OUTCOMES = ["pending", "resolved", "unresolved"] as const;
const ACTIONS = [
  "reject_version",
  "keep_objection",
  "manual_edit",
  "choose_version",
] as const;
export type RevisionStatus = (typeof STATUSES)[number];
export type AuthorAction = (typeof ACTIONS)[number];

export const REVISION_STATUS_LABELS: Readonly<Record<RevisionStatus, string>> =
  {
    awaiting_ruling: "等待总编裁决",
    open: "可开始返修",
    in_round: "本轮进行中",
    resolved: "本轮问题均已解决（不是通过结论）",
    stopped: "已用满三轮，停止",
    rejected: "最新版本已被作者退回",
  };

export interface RevisionLocation {
  readonly piece_label: string;
  readonly paragraph: number | null;
  readonly occurrence: number;
  readonly occurrences: number;
}
export interface RevisionIssue {
  readonly id: string;
  readonly source: (typeof SOURCES)[number];
  readonly quote: string;
  readonly aspect: string;
  readonly problem: string;
  readonly suggestion: string;
  readonly decision_label: string;
  readonly category: string;
  readonly category_label: string;
  readonly hard: boolean;
  readonly selectable: boolean;
  readonly note: string | null;
  readonly introduced_by_revision: boolean;
  readonly author_action_label: string | null;
}
export interface RevisionPatch {
  readonly issue_id: string;
  readonly find: string;
  readonly replace: string;
  readonly note: string;
  readonly piece_label: string;
  readonly paragraph: number | null;
}
export interface RevisionVersion {
  readonly number: number;
  readonly label: string;
  readonly target_id: string;
  readonly status: "current" | "changed";
  readonly reasons: readonly string[];
  readonly text: string;
  readonly characters: number;
  readonly round: number | null;
  readonly patches: readonly RevisionPatch[];
  readonly rejected: boolean;
  readonly chosen: boolean;
}
export interface RevisionRoundRole {
  readonly key: string;
  readonly label: string;
  readonly state: string;
  readonly reason: string | null;
  readonly status: string | null;
  readonly error: string | null;
  readonly failure_reason: string | null;
  readonly raw_reply: string | null;
  readonly model: { readonly name: string; readonly model: string } | null;
}
export interface RevisionRound {
  readonly round: number;
  readonly issue_ids: readonly string[];
  readonly auto_hard: boolean;
  readonly skipped_soft: readonly string[];
  readonly roles: readonly RevisionRoundRole[];
  readonly revision_summary: string | null;
  readonly patches: readonly RevisionPatch[];
  readonly unaddressed: readonly { issue_id: string; reason: string }[];
  readonly recheck_summary: string | null;
  readonly recheck_items: readonly {
    readonly issue_id: string;
    readonly status_label: string;
    readonly quote: string;
    readonly note: string;
    readonly locations: readonly RevisionLocation[];
  }[];
  readonly new_issues: readonly {
    readonly id: string;
    readonly quote: string;
    readonly aspect: string;
    readonly problem: string;
    readonly evidence_quote: string;
    readonly category_label: string;
    readonly introduced_by_revision: boolean;
    readonly note: string | null;
    readonly locations: readonly RevisionLocation[];
  }[];
  readonly rerule_summary: string | null;
  readonly rulings: readonly {
    readonly issue_id: string;
    readonly decision: string;
    readonly decision_label: string;
    readonly category_label: string;
    readonly model_decision: string;
    readonly reason: string;
    readonly evidence_request: string;
    readonly notes: readonly string[];
  }[];
  readonly outcome: (typeof OUTCOMES)[number];
  readonly outcome_note: string;
}
export interface RevisionCycle {
  readonly task_id: string;
  readonly task_version: number;
  readonly status: RevisionStatus;
  readonly status_note: string;
  readonly max_rounds: number;
  readonly rounds_used: number;
  readonly can_start: boolean;
  readonly blockers: readonly string[];
  readonly issues: readonly RevisionIssue[];
  readonly versions: readonly RevisionVersion[];
  readonly rounds: readonly RevisionRound[];
  readonly decisions: readonly {
    readonly at: string;
    readonly action: AuthorAction;
    readonly action_label: string;
    readonly version_number: number | null;
    readonly issue_id: string | null;
    readonly note: string;
  }[];
  readonly chosen_version: number | null;
  readonly requests_sent: number;
  readonly planned_requests: number;
  readonly cost_note: string;
  readonly model_note: string;
  readonly note: string;
  readonly soft_note: string;
}

function invalid(): never {
  throw new AIWritingError(
    "返修数据无法安全读取，请刷新。",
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
  return value === null ? null : str(value);
}
function int(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
    invalid();
  return value;
}
function nint(value: unknown): number | null {
  return value === null ? null : int(value);
}
function bool(value: unknown): boolean {
  if (typeof value !== "boolean") invalid();
  return value;
}
function oneOf<T extends string>(value: unknown, allowed: readonly T[]): T {
  if (!allowed.includes(value as T)) invalid();
  return value as T;
}
function location(value: unknown): RevisionLocation {
  const item = obj(value);
  return {
    piece_label: str(item.piece_label),
    paragraph: nint(item.paragraph),
    occurrence: int(item.occurrence),
    occurrences: int(item.occurrences),
  };
}
function patch(value: unknown): RevisionPatch {
  const item = obj(value);
  return {
    issue_id: str(item.issue_id),
    find: str(item.find),
    replace: str(item.replace),
    note: str(item.note),
    piece_label: str(item.piece_label),
    paragraph: nint(item.paragraph),
  };
}

export function parseRevisionCycle(
  value: unknown,
  chapter: string,
  taskId: string,
): RevisionCycle {
  const item = obj(value);
  if (item.chapter_id !== chapter || item.task_id !== taskId) invalid();
  const maxRounds = int(item.max_rounds);
  const versions = list(item.versions).map((raw): RevisionVersion => {
    const entry = obj(raw);
    const number = int(entry.number);
    if (number > maxRounds) invalid();
    return {
      number,
      label: str(entry.label),
      target_id: str(entry.target_id),
      status: oneOf(entry.status, ["current", "changed"] as const),
      reasons: list(entry.reasons).map(str),
      text: str(entry.text),
      characters: int(entry.characters),
      round: nint(entry.round),
      patches: list(entry.patches).map(patch),
      rejected: bool(entry.rejected),
      chosen: bool(entry.chosen),
    };
  });
  // The chain starts at the original draft and grows one version per round.
  if (
    versions.some(
      (entry, index) => index > 0 && entry.number <= versions[index - 1].number,
    )
  )
    invalid();
  const rounds = list(item.rounds).map((raw): RevisionRound => {
    const entry = obj(raw);
    return {
      round: int(entry.round),
      issue_ids: list(entry.issue_ids).map(str),
      auto_hard: bool(entry.auto_hard),
      skipped_soft: list(entry.skipped_soft).map(str),
      roles: list(entry.roles).map((roleRaw) => {
        const role = obj(roleRaw);
        const roleModel = role.model === null ? null : obj(role.model);
        return {
          key: str(role.key),
          label: str(role.label),
          state: str(role.state),
          reason: nstr(role.reason),
          status: nstr(role.status),
          error: nstr(role.error),
          failure_reason: nstr(role.failure_reason),
          raw_reply: nstr(role.raw_reply),
          model:
            roleModel === null
              ? null
              : { name: str(roleModel.name), model: str(roleModel.model) },
        };
      }),
      revision_summary: nstr(entry.revision_summary),
      patches: list(entry.patches).map(patch),
      unaddressed: list(entry.unaddressed).map((itemRaw) => {
        const skipped = obj(itemRaw);
        return { issue_id: str(skipped.issue_id), reason: str(skipped.reason) };
      }),
      recheck_summary: nstr(entry.recheck_summary),
      recheck_items: list(entry.recheck_items).map((itemRaw) => {
        const checked = obj(itemRaw);
        return {
          issue_id: str(checked.issue_id),
          status_label: str(checked.status_label),
          quote: str(checked.quote),
          note: str(checked.note),
          locations: list(checked.locations).map(location),
        };
      }),
      new_issues: list(entry.new_issues).map((itemRaw) => {
        const found = obj(itemRaw);
        return {
          id: str(found.id),
          quote: str(found.quote),
          aspect: str(found.aspect),
          problem: str(found.problem),
          evidence_quote: str(found.evidence_quote),
          category_label: str(found.category_label),
          introduced_by_revision: bool(found.introduced_by_revision),
          note: nstr(found.note),
          locations: list(found.locations).map(location),
        };
      }),
      rerule_summary: nstr(entry.rerule_summary),
      rulings: list(entry.rulings).map((itemRaw) => {
        const ruled = obj(itemRaw);
        return {
          issue_id: str(ruled.issue_id),
          decision: str(ruled.decision),
          decision_label: str(ruled.decision_label),
          category_label: str(ruled.category_label),
          model_decision: str(ruled.model_decision),
          reason: str(ruled.reason),
          evidence_request: str(ruled.evidence_request),
          notes: list(ruled.notes).map(str),
        };
      }),
      outcome: oneOf(entry.outcome, OUTCOMES),
      outcome_note: str(entry.outcome_note),
    };
  });
  const roundsUsed = int(item.rounds_used);
  if (roundsUsed !== rounds.length || roundsUsed > maxRounds) invalid();
  return {
    task_id: taskId,
    task_version: int(item.task_version),
    status: oneOf(item.status, STATUSES),
    status_note: str(item.status_note),
    max_rounds: maxRounds,
    rounds_used: roundsUsed,
    can_start: bool(item.can_start),
    blockers: list(item.blockers).map(str),
    issues: list(item.issues).map((raw): RevisionIssue => {
      const entry = obj(raw);
      return {
        id: str(entry.id),
        source: oneOf(entry.source, SOURCES),
        quote: str(entry.quote),
        aspect: str(entry.aspect),
        problem: str(entry.problem),
        suggestion: str(entry.suggestion),
        decision_label: str(entry.decision_label),
        category: str(entry.category),
        category_label: str(entry.category_label),
        hard: bool(entry.hard),
        selectable: bool(entry.selectable),
        note: nstr(entry.note),
        introduced_by_revision: bool(entry.introduced_by_revision),
        author_action_label: nstr(entry.author_action_label),
      };
    }),
    versions,
    rounds,
    decisions: list(item.decisions).map((raw) => {
      const entry = obj(raw);
      return {
        at: str(entry.at),
        action: oneOf(entry.action, ACTIONS),
        action_label: str(entry.action_label),
        version_number: nint(entry.version_number),
        issue_id: nstr(entry.issue_id),
        note: str(entry.note),
      };
    }),
    chosen_version: nint(item.chosen_version),
    requests_sent: int(item.requests_sent),
    planned_requests: int(item.planned_requests),
    cost_note: str(item.cost_note),
    model_note: str(item.model_note),
    note: str(item.note),
    soft_note: str(item.soft_note),
  };
}

function path(chapter: string, taskId: string): string {
  if (
    !/^[A-Za-z0-9_-]{1,60}$/u.test(chapter) ||
    !/^[A-Za-z0-9-]{1,60}$/u.test(taskId)
  )
    invalid();
  return `chapters/${chapter}/team-tasks/${taskId}/revision`;
}

async function post(
  chapter: string,
  taskId: string,
  url: string,
  body: unknown,
  version: number,
): Promise<RevisionCycle> {
  try {
    const session = await securitySession.getValidSession();
    return (
      await postJson(
        url,
        body,
        (value) => parseRevisionCycle(value, chapter, taskId),
        {
          headers: {
            "X-CSRF-Token": session.csrfToken,
            "If-Match": `"${version}"`,
          },
        },
      )
    ).data;
  } catch (error) {
    throw teamTaskError(error);
  }
}

export interface StartRoundInput {
  readonly issue_ids: readonly string[];
  /** 按一次明确许可只选“确定冲突”硬伤；软性问题默认留给作者。 */
  readonly auto_hard: boolean;
}
export interface AuthorDecisionInput {
  readonly action: AuthorAction;
  readonly version_number?: number;
  readonly issue_id?: string;
  readonly note?: string;
}

export const revisionClient = {
  get: async (chapter: string, taskId: string): Promise<RevisionCycle> => {
    try {
      return (
        await getJson(path(chapter, taskId), (value) =>
          parseRevisionCycle(value, chapter, taskId),
        )
      ).data;
    } catch (error) {
      throw teamTaskError(error);
    }
  },
  /** 只追加本轮三个岗位，不发送请求。 */
  start: (
    chapter: string,
    cycle: RevisionCycle,
    input: StartRoundInput,
  ): Promise<RevisionCycle> =>
    post(
      chapter,
      cycle.task_id,
      `${path(chapter, cycle.task_id)}/rounds`,
      input.auto_hard
        ? { auto_hard: true }
        : { issue_ids: [...input.issue_ids] },
      cycle.task_version,
    ),
  decide: (
    chapter: string,
    cycle: RevisionCycle,
    input: AuthorDecisionInput,
  ): Promise<RevisionCycle> =>
    post(
      chapter,
      cycle.task_id,
      `${path(chapter, cycle.task_id)}/decisions`,
      {
        action: input.action,
        ...(input.version_number === undefined
          ? {}
          : { version_number: input.version_number }),
        ...(input.issue_id === undefined ? {} : { issue_id: input.issue_id }),
        note: input.note ?? "",
      },
      cycle.task_version,
    ),
};
export type RevisionClient = typeof revisionClient;
