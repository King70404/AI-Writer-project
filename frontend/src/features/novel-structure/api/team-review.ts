/**
 * P2-04 三岗独立审阅与 P2-05 章末/卷末评审：读取一个审阅岗位的记录。
 * 只读，不发请求；意见只是记录，不代表通过或否决，是否修改由作者决定。
 */
import { getJson } from "../../../api/client";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { AIWritingError } from "./ai-writing";
import { workflowFailureMessage } from "./ai-workflow";

export const REVIEWER_KINDS = [
  "character_causality",
  "continuity",
  "language_narrative",
] as const;
/** P2-05 章末/卷末评审：作者按需发起的单项检查，记录形状与三岗相同。 */
export const ARC_REVIEW_KINDS = ["chapter_review", "volume_review"] as const;
/** 有可读审阅记录（“查看意见”）的岗位。 */
export const REVIEW_RECORD_KINDS = [...REVIEWER_KINDS, ...ARC_REVIEW_KINDS];
export type ReviewerKind = (typeof REVIEW_RECORD_KINDS)[number];
export type TeamReviewStatus =
  "ready" | "running" | "completed" | "failed" | "interrupted";
const STATUSES: readonly TeamReviewStatus[] = [
  "ready",
  "running",
  "completed",
  "failed",
  "interrupted",
];
export const TEAM_REVIEW_STATUS_LABELS: Readonly<
  Record<TeamReviewStatus, string>
> = {
  ready: "已准备，未发送",
  running: "请求进行中",
  completed: "已返回",
  failed: "失败",
  interrupted: "中断（未自动重发）",
};
export const EVIDENCE_LABELS: Readonly<Record<string, string>> = {
  text: "正文",
  material: "资料",
  fact: "事实",
  stats: "结构统计",
};

export interface ReviewLocation {
  readonly piece_label: string;
  readonly paragraph: number | null;
  readonly occurrence: number;
  readonly occurrences: number;
}
export interface ReviewEvidence {
  readonly kind: string;
  readonly quote: string | null;
  readonly fact_id: string | null;
}
export interface ReviewOpinion {
  readonly quote: string;
  readonly occurrence: number | null;
  readonly aspect: string;
  readonly nature_label: string;
  readonly judgement: string;
  readonly judgement_label: string;
  readonly evidence: readonly ReviewEvidence[];
  readonly impact: string;
  readonly suggestion: string;
  readonly disposition_label: string;
  readonly uncertainty: string;
  readonly uncertainty_note: string;
  readonly downgraded: boolean;
  readonly downgrade_note: string | null;
  readonly locations: readonly ReviewLocation[];
  /** P2-05 章卷评审：读者期待/追读等判断只作假设。 */
  readonly assumption: boolean;
  readonly assumption_note: string;
  /** 服务端按规则调整判断时的说明（如安静章节不要求反转）。 */
  readonly notes: readonly string[];
}
export interface ReviewStatsLine {
  readonly kind: string;
  readonly text: string;
  readonly count: number;
  readonly locations: readonly ReviewLocation[];
}
export interface TeamReview {
  readonly id: string;
  readonly kind: ReviewerKind;
  readonly label: string;
  readonly status: TeamReviewStatus;
  readonly model: {
    readonly name: string;
    readonly model: string;
    readonly kind: string;
  };
  readonly target: {
    readonly label: string;
    readonly characters: number;
    readonly pieces: number;
    readonly stale: boolean;
    readonly stale_note: string | null;
  };
  readonly material: readonly {
    readonly label: string;
    readonly characters: number;
    readonly references: number;
  }[];
  readonly stats: readonly ReviewStatsLine[];
  readonly stats_note: string | null;
  readonly verdict_label: string | null;
  readonly summary: string | null;
  readonly opinions: readonly ReviewOpinion[];
  /** P2-05 章卷评审对收尾节奏的判断（安静/过渡/推进/高潮/难以判断）。 */
  readonly pacing_label: string | null;
  readonly error: string | null;
  readonly raw_reply: string | null;
  readonly raw_reply_truncated: boolean;
  readonly independence_note: string;
  readonly note: string;
}

function invalid(): never {
  throw new AIWritingError(
    "审阅记录无法安全读取，请刷新。",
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

export function parseTeamReview(
  value: unknown,
  chapter: string,
  ref: string,
): TeamReview {
  const item = obj(value);
  if (item.chapter_id !== chapter || item.id !== ref) invalid();
  const model = obj(item.model);
  const target = obj(item.target);
  return {
    id: ref,
    kind: oneOf(item.kind, REVIEW_RECORD_KINDS),
    label: str(item.label),
    status: oneOf(item.status, STATUSES),
    model: {
      name: str(model.name),
      model: str(model.model),
      kind: oneOf(model.kind, ["local", "cloud"] as const),
    },
    target: {
      label: str(target.label),
      characters: int(target.characters),
      pieces: int(target.pieces),
      stale: bool(target.stale),
      stale_note: nstr(target.stale_note),
    },
    material: list(item.material).map((raw) => {
      const entry = obj(raw);
      return {
        label: str(entry.label),
        characters: int(entry.characters),
        references: int(entry.references),
      };
    }),
    stats: list(item.stats).map((raw) => {
      const entry = obj(raw);
      return {
        kind: str(entry.kind),
        text: str(entry.text),
        count: int(entry.count),
        locations: list(entry.locations).map(location),
      };
    }),
    stats_note: nstr(item.stats_note),
    verdict_label: nstr(item.verdict_label),
    summary: nstr(item.summary),
    opinions: list(item.opinions).map((raw) => {
      const entry = obj(raw);
      return {
        quote: str(entry.quote),
        occurrence: nint(entry.occurrence),
        aspect: str(entry.aspect),
        nature_label: str(entry.nature_label),
        judgement: str(entry.judgement),
        judgement_label: str(entry.judgement_label),
        evidence: list(entry.evidence).map((evidence) => {
          const part = obj(evidence);
          return {
            kind: str(part.kind),
            quote: nstr(part.quote),
            fact_id: nstr(part.fact_id),
          };
        }),
        impact: str(entry.impact),
        suggestion: str(entry.suggestion),
        disposition_label: str(entry.disposition_label),
        uncertainty: oneOf(entry.uncertainty, [
          "low",
          "medium",
          "high",
        ] as const),
        uncertainty_note: str(entry.uncertainty_note),
        downgraded: bool(entry.downgraded),
        downgrade_note: nstr(entry.downgrade_note),
        locations: list(entry.locations).map(location),
        assumption: bool(entry.assumption),
        assumption_note: str(entry.assumption_note),
        notes: list(entry.notes).map(str),
      };
    }),
    pacing_label: nstr(item.pacing_label),
    error: nstr(item.error),
    raw_reply: nstr(item.raw_reply),
    raw_reply_truncated: bool(item.raw_reply_truncated),
    independence_note: str(item.independence_note),
    note: str(item.note),
  };
}

export function teamReviewError(error: unknown): AIWritingError {
  if (error instanceof AIWritingError) return error;
  if (error instanceof ApiError) {
    if (error.status === 401) securitySession.clear();
    const messages: Record<string, string> = {
      TEAM_REVIEW_NOT_FOUND: "审阅记录不存在或不属于本章，请刷新。",
      TEAM_REVIEW_UNAVAILABLE:
        "审阅记录暂不可用，请先点击“备份并启用 AI 协作”。",
    };
    return new AIWritingError(
      messages[error.code] ?? workflowFailureMessage(error.code),
      error.code,
    );
  }
  return new AIWritingError("连接中断，请稍后重新查看意见。");
}

export const teamReviewClient = {
  get: async (chapter: string, ref: string): Promise<TeamReview> => {
    if (
      !/^[A-Za-z0-9_-]{1,60}$/u.test(chapter) ||
      !/^[A-Za-z0-9-]{1,60}$/u.test(ref)
    )
      invalid();
    try {
      return (
        await getJson(`chapters/${chapter}/team-reviews/${ref}`, (value) =>
          parseTeamReview(value, chapter, ref),
        )
      ).data;
    } catch (error) {
      throw teamReviewError(error);
    }
  },
};
export type TeamReviewClient = typeof teamReviewClient;
