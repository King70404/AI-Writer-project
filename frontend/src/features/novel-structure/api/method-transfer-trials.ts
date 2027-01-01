import { getJson, postJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";
import { parseEstimate, type SendEstimate } from "../../usage/api/budget";

/** P3-04: validate a confirmed transferable method on scenes that did not produce it. */
export type TrialMode = "presence" | "versions";
export type TrialPurpose = "transfer" | "counterexample";
export type VerdictChoice = "A" | "B" | "tie" | "both_bad" | "cannot_judge";
export type TrialStatus =
  | "pending"
  | "running"
  | "failed"
  | "awaiting_verdict"
  | "judged"
  | "abstained"
  | "revealed";
export type EvidenceLevel =
  | "untested"
  | "tried"
  | "author_preference"
  | "multi_scene_support"
  | "insufficient";

export const CHOICE_LABELS: Record<VerdictChoice, string> = {
  A: "A 更符合目标",
  B: "B 更符合目标",
  tie: "打平",
  both_bad: "都差",
  cannot_judge: "无法判断",
};
export const STATUS_LABELS: Record<TrialStatus, string> = {
  pending: "待发送",
  running: "生成中",
  failed: "失败（保留）",
  awaiting_verdict: "待作者判定",
  judged: "已判定",
  abstained: "已弃权（保留）",
  revealed: "已揭晓，未判定（保留，不计入证据）",
};

export interface TrialSlot {
  readonly status: "ready" | "running" | "completed" | "failed";
  readonly text: string | null;
  readonly error: string | null;
}
export interface TrialEvidence {
  readonly slot: "A" | "B";
  readonly quote: string;
  readonly arm?: "with" | "without";
}
export interface TrialVerdict {
  readonly choice: VerdictChoice;
  readonly outcome: string;
  readonly outcome_label: string;
  readonly goal: string;
  readonly reason: string;
  readonly evidence: readonly TrialEvidence[];
  readonly at: string;
}
export interface TrialCost {
  readonly currency: string | null;
  readonly attempts: number;
  readonly upper: string;
  readonly unpriced_attempts?: number;
  readonly unsettled?: number;
}
export interface TransferInfo {
  readonly a_uses_rule?: boolean;
  readonly method_id: string;
  readonly mode: TrialMode;
  readonly layer?: "drafting" | "planning" | "review";
  readonly purpose: TrialPurpose;
  readonly goal: string;
  readonly genre: string;
  readonly source_genre: string;
  readonly genre_changed: boolean;
  readonly features: readonly string[];
  readonly match_reason: string;
  readonly with_number: number;
  readonly without_number: number | null;
  readonly created_at: string;
  readonly status: TrialStatus;
  readonly verdict: TrialVerdict | null;
  readonly abstained: { readonly reason: string; readonly at: string } | null;
  readonly revealed_at: string | null;
}
export interface TransferTrial {
  readonly id: string;
  readonly version: number;
  readonly a: TrialSlot;
  readonly b: TrialSlot;
  readonly complete: boolean;
  readonly unblinded: boolean;
  readonly a_uses_rule?: boolean;
  readonly transfer: TransferInfo;
  readonly cost: TrialCost | null;
}
export interface VersionReport {
  readonly layer?: "drafting" | "planning" | "review";
  readonly version_id: string;
  readonly number: number;
  readonly name: string;
  readonly level: EvidenceLevel;
  readonly label: string;
  readonly gaps: readonly string[];
  readonly trials: number;
  readonly statuses: Readonly<Record<string, number>>;
  readonly transfer_outcomes: Readonly<Record<string, number>>;
  readonly counterexamples: {
    readonly judged: number;
    readonly held: number;
    readonly method_won: number;
  };
  readonly support_scenes: readonly string[];
  readonly rules: { readonly text: string };
}
export interface ValidationReport {
  readonly method_id: string;
  readonly versions: readonly VersionReport[];
  readonly trials: readonly {
    readonly id: string;
    readonly status_label: string;
    readonly outcome: string | null;
    readonly counted: boolean;
  }[];
  readonly total_cost: TrialCost | null;
  readonly auto_upgrade: false;
  readonly note: string;
}
export interface PrepareInput {
  readonly chapter_id: string;
  readonly manuscript_revision_id: string;
  readonly plan_revision_id: string;
  readonly scene_id: string;
  readonly profile_id: string;
  readonly mode: TrialMode;
  readonly with_version_id: string;
  readonly without_version_id: string | null;
  readonly layer?: "drafting" | "planning" | "review";
  readonly purpose: TrialPurpose;
  readonly goal: string;
  readonly genre: string;
  readonly source_genre: string;
  readonly features: readonly string[];
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    throw new Error("方法验证数据无法读取。");
  return value as Record<string, unknown>;
}
function identifier(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,100}$/u.test(value))
    throw new Error("方法验证标识无效。");
  return value;
}
export function parseTrial(value: unknown): TransferTrial {
  const item = record(value);
  for (const key of ["id", "version", "a", "b", "transfer"])
    if (!(key in item)) throw new Error("方法验证数据无法读取。");
  record(item.transfer);
  return item as unknown as TransferTrial;
}
function parseReport(value: unknown): ValidationReport {
  const item = record(value);
  if (!Array.isArray(item.versions) || !Array.isArray(item.trials))
    throw new Error("验证报告无法读取。");
  return item as unknown as ValidationReport;
}
function root(project: string): string {
  return `projects/${identifier(project)}/writing`;
}
async function post<T>(
  path: string,
  input: unknown,
  decode: (value: unknown) => T,
): Promise<T> {
  const proof = await securitySession.getValidSession();
  return (
    await postJson(path, input, decode, {
      headers: { "X-CSRF-Token": proof.csrfToken },
    })
  ).data;
}

export const transferTrialClient = {
  list: async (project: string, method: string) =>
    (
      await getJson(
        `${root(project)}/transferable-methods/${identifier(method)}/trials`,
        (value) => {
          if (!Array.isArray(value)) throw new Error("方法验证数据无法读取。");
          return value.map(parseTrial);
        },
      )
    ).data,
  report: async (project: string, method: string) =>
    (
      await getJson(
        `${root(project)}/transferable-methods/${identifier(method)}/validation-report`,
        parseReport,
      )
    ).data,
  prepare: (project: string, method: string, input: PrepareInput) =>
    post(
      `${root(project)}/transferable-methods/${identifier(method)}/trials`,
      input,
      parseTrial,
    ),
  estimate: async (
    project: string,
    trial: string,
    slot: "A" | "B",
  ): Promise<SendEstimate> =>
    (
      await getJson(
        `${root(project)}/method-trials/${identifier(trial)}/estimate/${slot}`,
        parseEstimate,
      )
    ).data,
  send: (
    project: string,
    trial: string,
    slot: "A" | "B",
    version: number,
    cloudConsent: boolean,
  ) =>
    post(
      `${root(project)}/method-trials/${identifier(trial)}/send`,
      { slot, expected_version: version, cloud_consent: cloudConsent },
      parseTrial,
    ),
  unblind: (project: string, trial: string, version: number) =>
    post(
      `${root(project)}/method-trials/${identifier(trial)}/unblind`,
      { expected_version: version, confirmed: true },
      parseTrial,
    ),
  verdict: (
    project: string,
    trial: string,
    input: {
      expected_version: number;
      choice: VerdictChoice;
      reason: string;
      evidence: readonly { slot: "A" | "B"; quote: string }[];
    },
  ) =>
    post(
      `${root(project)}/method-trials/${identifier(trial)}/verdict`,
      input,
      parseTrial,
    ),
  abstain: (project: string, trial: string, version: number, reason: string) =>
    post(
      `${root(project)}/method-trials/${identifier(trial)}/abstain`,
      { expected_version: version, reason },
      parseTrial,
    ),
};
export type TransferTrialClient = typeof transferTrialClient;
