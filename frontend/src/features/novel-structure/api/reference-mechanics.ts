import { getJson, postJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";
import { parseEstimate, type SendEstimate } from "../../usage/api/budget";

export type MechanismMode = "chain" | "compare_works" | "compare_outcomes";
export type ConclusionField =
  | "text_observation"
  | "interpretive_hypothesis"
  | "alternative_explanation"
  | "counterexample"
  | "expected_reader_response";
export const CONCLUSION_FIELDS: readonly ConclusionField[] = [
  "text_observation",
  "interpretive_hypothesis",
  "alternative_explanation",
  "counterexample",
  "expected_reader_response",
];

export interface MechanismEvidence {
  readonly ref: string;
  readonly key: string;
  readonly scope: string;
  readonly work_id: string;
  readonly segment_id: string;
  readonly chapter_index: number;
  readonly paragraph_index: number;
  readonly sentence_index: number;
  readonly text: string;
}
export interface MechanismScope {
  readonly key: string;
  readonly work_id: string;
  readonly work_title: string;
  readonly chapter_from: number | null;
  readonly chapter_to: number | null;
  readonly outcome: "worked" | "failed" | null;
}
export interface MechanismChain {
  readonly key: string;
  readonly scope: string;
  readonly label: string;
  readonly chapters: readonly number[];
  readonly cross_chapter: boolean;
  readonly missing_stages: readonly string[];
  readonly links: readonly {
    readonly chain_key: string;
    readonly ordinal: number;
    readonly stage: string;
    readonly chapter_index: number;
    readonly evidence: readonly MechanismEvidence[];
  }[];
}
export interface MechanismConclusion {
  readonly id?: string;
  readonly ordinal: number;
  readonly chain: string | null;
  readonly scopes: readonly string[];
  readonly parts: Record<
    ConclusionField,
    {
      readonly label: string;
      readonly kind: "observation" | "hypothesis";
      readonly text: string;
    }
  >;
  readonly evidence: readonly MechanismEvidence[];
  readonly counter_evidence: readonly MechanismEvidence[];
}
export interface MechanismAnalysis {
  readonly id: string;
  readonly version: number;
  readonly question: string;
  readonly mode: MechanismMode;
  readonly focus_chapter: number | null;
  readonly current_attempt: number | null;
  readonly last_error: string | null;
  readonly scopes: readonly MechanismScope[];
  readonly model_snapshot: { readonly name: string; readonly kind: string };
  readonly epistemic_notice: string;
  readonly result: {
    readonly attempt: number;
    readonly chains: readonly MechanismChain[];
    readonly conclusions: readonly MechanismConclusion[];
    readonly comparisons: readonly {
      readonly conclusion: number;
      readonly sides: readonly {
        readonly scope: string;
        readonly work_title: string;
        readonly outcome_label: string | null;
        readonly evidence: readonly MechanismEvidence[];
      }[];
    }[];
  } | null;
  readonly page_turn: {
    readonly focus_chapter: number;
    readonly prior: readonly MechanismEvidence[];
    readonly focus: readonly MechanismEvidence[];
    readonly next: readonly MechanismEvidence[];
    readonly answerable: boolean;
    readonly missing: readonly string[];
  } | null;
  readonly gaps: {
    readonly missing_stages: readonly {
      readonly chain: string;
      readonly label: string;
      readonly stages: readonly string[];
    }[];
    readonly unanalyzed_segments: readonly {
      readonly scope: string;
      readonly segment_id: string;
      readonly chapter_index: number;
      readonly label: string;
      readonly reason: string | null;
    }[];
    readonly chapters_without_evidence: readonly {
      readonly scope: string;
      readonly chapter_index: number;
    }[];
    readonly missing_neighbour_chapters: readonly {
      readonly chapter_index: number;
      readonly message: string;
    }[];
    readonly counterexamples_without_evidence: readonly number[];
    readonly failed_attempts: readonly {
      readonly attempt: number;
      readonly error: string | null;
    }[];
  };
}
export interface MechanismEstimate {
  readonly next: SendEstimate;
  readonly segments_sent: number;
  readonly segments_left_out: number;
}
export interface MechanismInput {
  readonly question: string;
  readonly mode: MechanismMode;
  readonly profile_id: string;
  readonly focus_chapter: number | null;
  readonly scopes: readonly {
    readonly work_id: string;
    readonly chapter_from: number | null;
    readonly chapter_to: number | null;
    readonly outcome: "worked" | "failed" | null;
  }[];
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("机制分析数据无法读取。");
  return value as Record<string, unknown>;
}
function identifier(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,100}$/u.test(value))
    throw new Error("机制分析标识无效。");
  return value;
}
export function parseAnalysis(value: unknown): MechanismAnalysis {
  const item = record(value);
  for (const key of [
    "id",
    "version",
    "mode",
    "scopes",
    "gaps",
    "result",
    "page_turn",
    "epistemic_notice",
  ])
    if (!(key in item)) throw new Error("机制分析数据无法读取。");
  if (typeof item.id !== "string" || typeof item.version !== "number")
    throw new Error("机制分析数据无法读取。");
  return item as unknown as MechanismAnalysis;
}
function parseMechanismEstimate(value: unknown): MechanismEstimate {
  const item = record(value);
  return {
    next: parseEstimate(item.next),
    segments_sent: Number(item.segments_sent),
    segments_left_out: Number(item.segments_left_out),
  };
}
function root(project: string): string {
  return `projects/${identifier(project)}/writing/reference-mechanisms`;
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

export const referenceMechanicsClient = {
  list: async (project: string) =>
    (
      await getJson(root(project), (value) => {
        if (!Array.isArray(value)) throw new Error("机制分析数据无法读取。");
        return value as { id: string; question: string; version: number }[];
      })
    ).data,
  get: async (project: string, analysis: string) =>
    (await getJson(`${root(project)}/${identifier(analysis)}`, parseAnalysis))
      .data,
  create: (project: string, input: MechanismInput) =>
    post(root(project), input, parseAnalysis),
  estimate: async (project: string, analysis: string) =>
    (
      await getJson(
        `${root(project)}/${identifier(analysis)}/estimate`,
        parseMechanismEstimate,
      )
    ).data,
  run: (
    project: string,
    analysis: string,
    input: { expected_version: number; cloud_consent: boolean },
  ) =>
    post(`${root(project)}/${identifier(analysis)}/run`, input, parseAnalysis),
};
export type ReferenceMechanicsClient = typeof referenceMechanicsClient;
