/**
 * P2-05 总编裁决：读取一次总编裁决记录。只读，不发请求。
 * 裁决逐条对应岗位意见（采信/驳回/留给作者/要求补证），按证据而不是票数；
 * 只是建议，不是通过结论，是否修改由作者决定。
 */
import { getJson } from "../../../api/client";
import { AIWritingError } from "./ai-writing";
import {
  TEAM_REVIEW_STATUS_LABELS,
  teamReviewError,
  type ReviewLocation,
  type TeamReviewStatus,
} from "./team-review";

export { TEAM_REVIEW_STATUS_LABELS };

const STATUSES: readonly TeamReviewStatus[] = [
  "ready",
  "running",
  "completed",
  "failed",
  "interrupted",
];
const DECISIONS = ["accept", "reject", "author", "needs_evidence"] as const;
const CATEGORIES = ["certain_conflict", "possible_risk", "aesthetic"] as const;
const STRENGTHS = ["fact", "text", "none"] as const;
export type ChiefDecision = (typeof DECISIONS)[number];

export interface RuledOpinion {
  readonly id: string;
  readonly role_label: string;
  readonly quote: string;
  readonly aspect: string;
  readonly nature_label: string;
  readonly judgement_label: string;
  readonly disposition_label: string;
  readonly strength: (typeof STRENGTHS)[number];
  readonly strength_label: string;
  readonly suggestion: string;
}
export interface ChiefRuling {
  readonly opinions: readonly RuledOpinion[];
  readonly merged: boolean;
  readonly roles: readonly string[];
  readonly decision: ChiefDecision;
  readonly decision_label: string;
  readonly category: (typeof CATEGORIES)[number];
  readonly category_label: string;
  readonly reason: string;
  readonly evidence_request: string;
  readonly assumption: boolean;
  readonly assumption_note: string;
  readonly evidenced: number;
  readonly unsupported: number;
  readonly notes: readonly string[];
}
export interface ChiefAddition {
  readonly quote: string;
  readonly concern: string;
  readonly category_label: string;
  readonly decision_label: string;
  readonly evidence_request: string;
  readonly notes: readonly string[];
  readonly locations: readonly ReviewLocation[];
}
export interface ChiefRulingRecord {
  readonly target_text?: string;
  readonly id: string;
  readonly label: string;
  readonly status: TeamReviewStatus;
  readonly model: {
    readonly name: string;
    readonly model: string;
    readonly kind: string;
  };
  readonly target: {
    readonly label: string;
    readonly stale: boolean;
    readonly stale_note: string | null;
  };
  readonly reviewers: readonly {
    readonly role_label: string;
    readonly verdict_label: string;
    readonly opinions: number;
    readonly model: { readonly name: string; readonly model: string };
  }[];
  readonly summary: string | null;
  readonly rulings: readonly ChiefRuling[];
  readonly additions: readonly ChiefAddition[];
  readonly error: string | null;
  readonly raw_reply: string | null;
  readonly raw_reply_truncated: boolean;
  readonly model_note: string;
  readonly note: string;
}

function invalid(): never {
  throw new AIWritingError(
    "总编裁决无法安全读取，请刷新。",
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
function location(value: unknown): ReviewLocation {
  const item = obj(value);
  return {
    piece_label: str(item.piece_label),
    paragraph: nint(item.paragraph),
    occurrence: int(item.occurrence),
    occurrences: int(item.occurrences),
  };
}
function ruled(value: unknown): RuledOpinion {
  const item = obj(value);
  return {
    id: str(item.id),
    role_label: str(item.role_label),
    quote: str(item.quote),
    aspect: str(item.aspect),
    nature_label: str(item.nature_label),
    judgement_label: str(item.judgement_label),
    disposition_label: str(item.disposition_label),
    strength: oneOf(item.strength, STRENGTHS),
    strength_label: str(item.strength_label),
    suggestion: str(item.suggestion),
  };
}

export function parseChiefRuling(
  value: unknown,
  chapter: string,
  ref: string,
): ChiefRulingRecord {
  const item = obj(value);
  if (
    item.chapter_id !== chapter ||
    item.id !== ref ||
    item.kind !== "chief_editor"
  )
    invalid();
  const model = obj(item.model);
  const target = obj(item.target);
  const known = new Set(list(item.opinions).map((raw) => ruled(raw).id));
  const rulings = list(item.rulings).map((raw): ChiefRuling => {
    const entry = obj(raw);
    const opinions = list(entry.opinions).map(ruled);
    // A ruling must point at opinions the reviewers actually gave.
    if (!opinions.length || opinions.some((opinion) => !known.has(opinion.id)))
      invalid();
    return {
      opinions,
      merged: bool(entry.merged),
      roles: list(entry.roles).map(str),
      decision: oneOf(entry.decision, DECISIONS),
      decision_label: str(entry.decision_label),
      category: oneOf(entry.category, CATEGORIES),
      category_label: str(entry.category_label),
      reason: str(entry.reason),
      evidence_request: str(entry.evidence_request),
      assumption: bool(entry.assumption),
      assumption_note: str(entry.assumption_note),
      evidenced: int(entry.evidenced),
      unsupported: int(entry.unsupported),
      notes: list(entry.notes).map(str),
    };
  });
  return {
    id: ref,
    target_text: item.target_text === undefined ? "" : str(item.target_text),
    label: str(item.label),
    status: oneOf(item.status, STATUSES),
    model: {
      name: str(model.name),
      model: str(model.model),
      kind: oneOf(model.kind, ["local", "cloud"] as const),
    },
    target: {
      label: str(target.label),
      stale: bool(target.stale),
      stale_note: nstr(target.stale_note),
    },
    reviewers: list(item.reviewers).map((raw) => {
      const entry = obj(raw);
      const reviewerModel = obj(entry.model);
      return {
        role_label: str(entry.role_label),
        verdict_label: str(entry.verdict_label),
        opinions: int(entry.opinions),
        model: {
          name: str(reviewerModel.name),
          model: str(reviewerModel.model),
        },
      };
    }),
    summary: nstr(item.summary),
    rulings,
    additions: list(item.additions).map((raw) => {
      const entry = obj(raw);
      if (entry.decision !== "needs_evidence") invalid();
      return {
        quote: str(entry.quote),
        concern: str(entry.concern),
        category_label: str(entry.category_label),
        decision_label: str(entry.decision_label),
        evidence_request: str(entry.evidence_request),
        notes: list(entry.notes).map(str),
        locations: list(entry.locations).map(location),
      };
    }),
    error: nstr(item.error),
    raw_reply: nstr(item.raw_reply),
    raw_reply_truncated: bool(item.raw_reply_truncated),
    model_note: str(item.model_note),
    note: str(item.note),
  };
}

export const chiefRulingClient = {
  get: async (chapter: string, ref: string): Promise<ChiefRulingRecord> => {
    if (
      !/^[A-Za-z0-9_-]{1,60}$/u.test(chapter) ||
      !/^[A-Za-z0-9-]{1,60}$/u.test(ref)
    )
      invalid();
    try {
      return (
        await getJson(`chapters/${chapter}/chief-rulings/${ref}`, (value) =>
          parseChiefRuling(value, chapter, ref),
        )
      ).data;
    } catch (error) {
      throw teamReviewError(error);
    }
  },
};
export type ChiefRulingClient = typeof chiefRulingClient;
