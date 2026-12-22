/**
 * P2-01 统一审稿对象：采用前冻结要审的稿件（已保存正文/选定范围、逐段候选、整章候选稿、
 * 选区新稿、外部交回候选），记录正文基线、各段有效文本与顺序、前后文、保护范围和来源版本。
 * 读取可审对象与冻结都不调用模型、不写正文；候选改变后旧审稿对象与评审只供追溯。
 */
import { getJson, postJson } from "../../../api/client";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { AIWritingError } from "./ai-writing";
import { workflowFailureMessage } from "./ai-workflow";

export type ReviewTargetKind =
  | "manuscript"
  | "segment_candidate"
  | "chapter_draft"
  | "selection_rewrite"
  | "external_candidate"
  | "revision";

export const REVIEW_TARGET_KIND_LABELS: Readonly<
  Record<ReviewTargetKind, string>
> = {
  manuscript: "已保存正文",
  segment_candidate: "逐段候选",
  chapter_draft: "整章候选稿",
  selection_rewrite: "选区新稿",
  external_candidate: "外部交回候选",
  revision: "返修版本",
};

const KINDS = Object.keys(REVIEW_TARGET_KIND_LABELS) as ReviewTargetKind[];

export interface ReviewTargetOption {
  readonly kind: ReviewTargetKind;
  readonly label: string;
  readonly source_id: string | null;
  readonly item_ids: readonly string[];
  readonly baseline_revision_id: string;
  readonly fingerprint: string;
  readonly characters: number;
  readonly pieces: number;
  readonly preview: string;
  readonly problems: readonly string[];
  readonly dependency_note: string | null;
}
export interface ReviewTargetOptions {
  readonly chapter_id: string;
  readonly revision_id: string;
  readonly items: readonly ReviewTargetOption[];
}
export interface ReviewTargetPiece {
  readonly key: string;
  readonly label: string;
  readonly origin: "manuscript" | "model" | "author_edit" | "external";
  readonly start: number;
  readonly end: number;
}
export interface ReviewTargetContext {
  readonly before: string;
  readonly before_truncated: boolean;
  readonly after: string;
  readonly after_truncated: boolean;
  readonly original: string | null;
}
/** 评审冻结的审稿对象（评审请求中的那一份）。 */
export interface ReviewTargetRef {
  readonly id: string;
  readonly kind: ReviewTargetKind;
  readonly label: string;
  readonly fingerprint: string;
  readonly baseline_revision_id: string;
  readonly pieces: readonly ReviewTargetPiece[];
  readonly context: ReviewTargetContext;
  readonly protected: readonly string[];
  readonly protection_note: string;
  readonly truncated: boolean;
}
export interface ReviewTarget extends ReviewTargetRef {
  readonly chapter_id: string;
  readonly text: string;
  readonly characters: number;
  readonly status: "current" | "changed";
  readonly reasons: readonly string[];
  readonly dependency_note: string | null;
}
export interface TargetLocation {
  readonly piece: number | null;
  readonly piece_label: string;
  readonly paragraph: number | null;
  readonly start: number;
  readonly end: number;
  readonly chapter_start: number | null;
  readonly chapter_end: number | null;
  readonly occurrence: number;
  readonly occurrences: number;
}

function invalid(): never {
  throw new AIWritingError(
    "审稿对象数据无法安全读取，请刷新。",
    "INVALID_RESPONSE",
  );
}
function obj(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) invalid();
  return value as Record<string, unknown>;
}
function str(value: unknown): string {
  if (typeof value !== "string") invalid();
  return value;
}
function nullableStr(value: unknown): string | null {
  return value === null || value === undefined ? null : str(value);
}
function int(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
    invalid();
  return value;
}
function nullableInt(value: unknown): number | null {
  return value === null || value === undefined ? null : int(value);
}
function bool(value: unknown): boolean {
  if (typeof value !== "boolean") invalid();
  return value;
}
function strings(value: unknown): string[] {
  if (!Array.isArray(value)) invalid();
  return value.map(str);
}
function kind(value: unknown): ReviewTargetKind {
  if (!KINDS.includes(value as ReviewTargetKind)) invalid();
  return value as ReviewTargetKind;
}
function digest(value: unknown): string {
  const result = str(value);
  if (!/^[0-9a-f]{64}$/u.test(result)) invalid();
  return result;
}

export function parseTargetOptions(
  value: unknown,
  chapter: string,
): ReviewTargetOptions {
  const item = obj(value);
  if (item.chapter_id !== chapter || !Array.isArray(item.items)) invalid();
  return {
    chapter_id: chapter,
    revision_id: str(item.revision_id),
    items: item.items.map((raw): ReviewTargetOption => {
      const option = obj(raw);
      return {
        kind: kind(option.kind),
        label: str(option.label),
        source_id: nullableStr(option.source_id),
        item_ids: strings(option.item_ids),
        baseline_revision_id: str(option.baseline_revision_id),
        fingerprint: digest(option.fingerprint),
        characters: int(option.characters),
        pieces: int(option.pieces),
        preview: str(option.preview),
        problems: strings(option.problems),
        dependency_note: nullableStr(option.dependency_note),
      };
    }),
  };
}

function piece(value: unknown): ReviewTargetPiece {
  const item = obj(value);
  const origin = str(item.origin);
  if (!["manuscript", "model", "author_edit", "external"].includes(origin))
    invalid();
  const start = int(item.start),
    end = int(item.end);
  if (end < start) invalid();
  return {
    key: str(item.key),
    label: str(item.label),
    origin: origin as ReviewTargetPiece["origin"],
    start,
    end,
  };
}

export function parseTargetRef(
  value: unknown,
  content: string,
): ReviewTargetRef | null {
  if (value === undefined || value === null) return null;
  const item = obj(value);
  const context = obj(item.context);
  if (!Array.isArray(item.pieces) || item.pieces.length === 0) invalid();
  const pieces = item.pieces.map(piece);
  // Every piece must point inside the exact text the reviewer was sent.
  if (pieces.some((entry) => entry.end > [...content].length)) invalid();
  return {
    id: str(item.id),
    kind: kind(item.kind),
    label: str(item.label),
    fingerprint: digest(item.fingerprint),
    baseline_revision_id: str(item.baseline_revision_id),
    pieces,
    context: {
      before: str(context.before),
      before_truncated: bool(context.before_truncated),
      after: str(context.after),
      after_truncated: bool(context.after_truncated),
      original: nullableStr(context.original),
    },
    protected: strings(item.protected),
    protection_note: str(item.protection_note ?? ""),
    truncated: bool(item.truncated ?? false),
  };
}

export function parseReviewTarget(
  value: unknown,
  chapter: string,
): ReviewTarget {
  const item = obj(value);
  if (item.chapter_id !== chapter) invalid();
  const text = str(item.text);
  const ref = parseTargetRef(item, text);
  if (ref === null) invalid();
  const status = str(item.status);
  if (status !== "current" && status !== "changed") invalid();
  return {
    ...ref,
    chapter_id: chapter,
    text,
    characters: int(item.characters),
    status,
    reasons: strings(item.reasons),
    dependency_note: nullableStr(item.dependency_note),
  };
}

export function parseLocations(
  value: unknown,
  findings: number,
): readonly (readonly TargetLocation[])[] | null {
  if (value === undefined || value === null) return null;
  if (!Array.isArray(value) || value.length !== findings) invalid();
  return value.map((group) => {
    if (!Array.isArray(group)) invalid();
    return group.map((raw): TargetLocation => {
      const item = obj(raw);
      return {
        piece: nullableInt(item.piece),
        piece_label: str(item.piece_label),
        paragraph: nullableInt(item.paragraph),
        start: int(item.start),
        end: int(item.end),
        chapter_start: nullableInt(item.chapter_start),
        chapter_end: nullableInt(item.chapter_end),
        occurrence: int(item.occurrence),
        occurrences: int(item.occurrences),
      };
    });
  });
}

/** 一处定位的中文说明：第几段候选、第几段落、第几字（按字符计，从 1 开始）。 */
export function locationLabel(location: TargetLocation): string {
  const place =
    location.paragraph === null
      ? location.piece_label
      : `${location.piece_label} 第 ${location.paragraph} 段落`;
  const chars = `第 ${location.start + 1}–${location.end} 字`;
  const chapter =
    location.chapter_start === null
      ? ""
      : `（正文第 ${location.chapter_start + 1} 字起）`;
  const count =
    location.occurrences > 1
      ? `，第 ${location.occurrence}/${location.occurrences} 处`
      : "";
  return `${place} ${chars}${chapter}${count}`;
}

export function reviewTargetError(error: unknown): AIWritingError {
  if (error instanceof AIWritingError) return error;
  if (error instanceof ApiError) {
    if (error.status === 401 || error.status === 403) securitySession.clear();
    if (error.code === "REVIEW_TARGET_CHANGED") {
      const reasons = Array.isArray(error.details.reasons)
        ? error.details.reasons.filter(
            (item): item is string => typeof item === "string",
          )
        : [];
      return new AIWritingError(
        `候选或正文已变化，未冻结审稿对象${reasons.length ? `：${reasons.join("；")}` : ""}。请刷新后核对；未调用模型。`,
        error.code,
      );
    }
    const messages: Record<string, string> = {
      REVIEW_TARGET_INVALID:
        "审稿对象请求无效：请重新选择候选或范围（范围不能为空，也不能超过 24000 字）。",
      REVIEW_TARGET_NOT_FOUND: "审稿对象或其来源已不存在，请刷新。",
      REVIEW_TARGET_UNAVAILABLE:
        "审稿对象暂不可用，请先点击“备份并启用 AI 协作”。",
      AI_WORKFLOW_SCHEMA_REQUIRED:
        "请先点击“备份并启用 AI 协作”，再审阅候选稿。",
    };
    return new AIWritingError(
      messages[error.code] ?? workflowFailureMessage(error.code),
      error.code,
    );
  }
  return new AIWritingError("连接中断，请刷新查看已保存状态。");
}

async function request<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    throw reviewTargetError(error);
  }
}
function path(chapter: string): string {
  if (!/^[A-Za-z0-9_-]{1,60}$/u.test(chapter)) invalid();
  return `chapters/${chapter}/review-targets`;
}

export const reviewTargetClient = {
  options: (chapter: string) =>
    request(() =>
      getJson(`${path(chapter)}/options`, (value) =>
        parseTargetOptions(value, chapter),
      ),
    ),
  /** 冻结作者看到的那一版（带指纹）；同一份稿件再次冻结返回同一个审稿对象。 */
  freeze: (chapter: string, option: ReviewTargetOption, revision: string) =>
    request(async () => {
      const session = await securitySession.getValidSession();
      return postJson(
        path(chapter),
        {
          kind: option.kind,
          source_id: option.source_id,
          item_ids: option.item_ids,
          expected_revision_id: revision,
          expected_fingerprint: option.fingerprint,
        },
        (value) => parseReviewTarget(value, chapter),
        { headers: { "X-CSRF-Token": session.csrfToken } },
      );
    }),
};
export type ReviewTargetClient = typeof reviewTargetClient;
