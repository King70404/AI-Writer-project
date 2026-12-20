import { getJson, postJson, putJson } from "../../../api/client";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { parseEstimate, type SendEstimate } from "../../usage/api/budget";

/**
 * P1-07 收场、纠错与后文复核。从作者选定的正式正文提取带原文定位的变化（事件、资源、认知、
 * 关系、伏笔）与场景/章摘要，卷与全书摘要由下一层摘要汇总，并记录覆盖范围和来源。卡片只是
 * 候选：重复与冲突由服务端标出，只有作者勾选采用的才写入。改动影响把“明确过期”（引用了旧
 * 版本）与“可能受影响”（同一人物、名物或命题）分开列出；复核只记录保留、补铺垫或局部改写，
 * 任何决定都不会覆盖后文。
 */
export type ChangeKind =
  "event" | "resource" | "cognition" | "relation" | "foreshadow";
export type CardKind =
  ChangeKind | "scene_summary" | "chapter_summary" | "rollup_summary";
export type SummaryLevel = "scene" | "chapter" | "volume" | "book";
export type ImpactCategory =
  | "text"
  | "candidate"
  | "handoff"
  | "summary"
  | "retrieval"
  | "review"
  | "record"
  | "extraction";
export type ReviewDecision = "keep" | "setup" | "rewrite";

export const CARD_LABELS: Record<CardKind, string> = {
  event: "事件",
  resource: "资源",
  cognition: "认知",
  relation: "关系",
  foreshadow: "伏笔",
  scene_summary: "场景摘要",
  chapter_summary: "章摘要",
  rollup_summary: "汇总摘要",
};
export const LEVEL_LABELS: Record<SummaryLevel, string> = {
  scene: "场景",
  chapter: "章",
  volume: "卷",
  book: "全书",
};
export const CATEGORY_LABELS: Record<ImpactCategory, string> = {
  text: "正文",
  candidate: "候选",
  handoff: "交接",
  summary: "摘要",
  retrieval: "检索设置",
  review: "评审",
  record: "记录",
  extraction: "提取候选",
};
export const DECISION_LABELS: Record<ReviewDecision, string> = {
  keep: "保留",
  setup: "补铺垫",
  rewrite: "局部改写",
};
// Issues that only warn; the author may acknowledge a conflict and adopt anyway.
export const SOFT_ISSUES = new Set(["conflict"]);

export interface CardIssue {
  readonly code: string;
  readonly detail: string;
}
export interface Location {
  readonly chapter_id: string;
  readonly offset: number;
  readonly paragraph: number;
  readonly occurrences: number;
  readonly excerpt: string;
}
export interface ClosureCard {
  readonly key: string;
  readonly kind: CardKind;
  readonly card: Readonly<Record<string, unknown>>;
  readonly edited: boolean;
  readonly location: Location | null;
  readonly issues: readonly CardIssue[];
  readonly receipt: {
    readonly action: "created" | "appended" | "replaced";
    readonly target_kind: string;
    readonly target_id: string;
  } | null;
}
export interface Closure {
  readonly id: string;
  readonly version: number;
  readonly scope: "chapter" | "volume" | "book";
  readonly status: "ready" | "running" | "completed" | "failed";
  readonly model_name: string;
  readonly model_kind: "local" | "cloud";
  readonly chapter_id: string | null;
  readonly chapter_title: string;
  readonly range_start: number;
  readonly range_end: number;
  readonly characters_count: number;
  readonly target_title: string;
  readonly children: readonly {
    readonly title: string;
    readonly level: string;
  }[];
  readonly gaps: readonly Gap[];
  readonly stale: boolean;
  readonly notes: readonly string[];
  readonly cards: readonly ClosureCard[];
  readonly error: string | null;
  readonly evidence: string | null;
  readonly request_preview: string;
}
export interface Gap {
  readonly target_id: string;
  readonly title: string;
  readonly reason: string;
}
export interface Coverage {
  readonly kind: "chapter" | "scene" | "summary";
  readonly id: string;
  readonly version: string;
  readonly title: string;
  readonly range_start: number | null;
  readonly range_end: number | null;
}
export interface StorySummary {
  readonly id: string;
  readonly version: number;
  readonly level: SummaryLevel;
  readonly title: string;
  readonly text: string;
  readonly coverage: readonly Coverage[];
  readonly gaps: readonly Gap[];
  readonly partial: boolean;
  readonly source: {
    readonly kind: "closure" | "author";
    readonly model_name: string | null;
    readonly edited: boolean;
  };
  readonly status: "active" | "withdrawn";
}
export interface SummaryView {
  readonly summary: StorySummary;
  readonly stale: boolean;
  readonly stale_sources: readonly {
    readonly kind: string;
    readonly title: string;
    readonly reason: string;
  }[];
}
export interface ImpactLocation {
  readonly chapter_id: string;
  readonly offset: number;
  readonly paragraph: number;
  readonly excerpt: string;
}
export interface ImpactItem {
  readonly item_key: string;
  readonly category: ImpactCategory;
  readonly certainty: "stale" | "possible";
  readonly title: string;
  readonly reason: string;
  readonly chapter_id: string | null;
  readonly chapter_title: string | null;
  readonly item_version: string;
  readonly matched_terms: readonly string[];
  readonly locations: readonly ImpactLocation[];
  readonly decision: {
    readonly decision: ReviewDecision;
    readonly note: string;
    readonly thread_id: string | null;
  } | null;
}
export interface ImpactReport {
  readonly key: string;
  readonly label: string;
  readonly exists: boolean;
  readonly fingerprint: string;
  readonly change: string;
  readonly window: string;
  readonly terms: readonly string[];
  readonly stale: readonly ImpactItem[];
  readonly possible: readonly ImpactItem[];
  readonly unaffected_chapters: number;
  readonly truncated: boolean;
}
export interface PrepareClosureInput {
  readonly profile_id: string;
  readonly scope: "chapter" | "volume" | "book";
  readonly chapter_id?: string;
  readonly volume_id?: string;
  readonly range_start?: number;
  readonly range_end?: number;
  readonly author_request: string;
}
export interface ReviewInput {
  readonly decision: ReviewDecision;
  readonly note: string;
  readonly setup?: {
    readonly title: string;
    readonly content: string;
    readonly chapter_id: string | null;
  };
}

export class ClosureReviewError extends Error {
  public readonly code: string;

  public constructor(message: string, code = "NETWORK") {
    super(message);
    this.name = "ClosureReviewError";
    this.code = code;
  }
}

function invalid(): never {
  throw new ClosureReviewError(
    "收场与复核数据无法安全读取，请刷新。",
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
function id(value: unknown): string {
  const result = str(value);
  if (!/^[A-Za-z0-9_-]{1,100}$/u.test(result)) invalid();
  return result;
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
function list<T>(value: unknown, decode: (v: unknown) => T): T[] {
  if (!Array.isArray(value)) invalid();
  return value.map(decode);
}
function nullable<T>(value: unknown, decode: (v: unknown) => T): T | null {
  return value === null || value === undefined ? null : decode(value);
}
function oneOf<T extends string>(labels: Readonly<Record<T, string>>) {
  return (value: unknown): T => {
    const result = str(value);
    if (!Object.prototype.hasOwnProperty.call(labels, result)) invalid();
    return result as T;
  };
}
const cardKind = oneOf(CARD_LABELS);
const level = oneOf(LEVEL_LABELS);
const category = oneOf(CATEGORY_LABELS);
const decision = oneOf(DECISION_LABELS);

function gap(value: unknown): Gap {
  const item = obj(value);
  return {
    target_id: str(item.target_id),
    title: str(item.title),
    reason: str(item.reason),
  };
}

export function parseClosure(value: unknown, projectId: string): Closure {
  const item = obj(value);
  if (item.project_id !== projectId) invalid();
  return {
    id: id(item.id),
    version: int(item.version),
    scope: oneOf<Closure["scope"]>({ chapter: "", volume: "", book: "" })(
      item.scope,
    ),
    status: oneOf<Closure["status"]>({
      ready: "",
      running: "",
      completed: "",
      failed: "",
    })(item.status),
    model_name: str(item.model_name),
    model_kind: oneOf<"local" | "cloud">({ local: "", cloud: "" })(
      item.model_kind,
    ),
    chapter_id: nullable(item.chapter_id, id),
    chapter_title: str(item.chapter_title),
    range_start: int(item.range_start),
    range_end: int(item.range_end),
    characters_count: int(item.characters_count),
    target_title: str(item.target_title),
    children: list(item.children, (raw) => {
      const child = obj(raw);
      return { title: str(child.title), level: str(child.level) };
    }),
    gaps: list(item.gaps, gap),
    stale: bool(item.stale),
    notes: list(item.notes, str),
    cards: list(item.cards, (raw) => {
      const card = obj(raw);
      const location = nullable(card.location, obj);
      const receipt = nullable(card.receipt, obj);
      return {
        key: str(card.key),
        kind: cardKind(card.kind),
        card: obj(card.card),
        edited: bool(card.edited),
        location:
          location === null
            ? null
            : {
                chapter_id: id(location.chapter_id),
                offset: int(location.offset),
                paragraph: int(location.paragraph),
                occurrences: int(location.occurrences),
                excerpt: str(location.excerpt),
              },
        issues: list(card.issues, (rawIssue) => {
          const issue = obj(rawIssue);
          return { code: str(issue.code), detail: str(issue.detail) };
        }),
        receipt:
          receipt === null
            ? null
            : {
                action: oneOf<"created" | "appended" | "replaced">({
                  created: "",
                  appended: "",
                  replaced: "",
                })(receipt.action),
                target_kind: str(receipt.target_kind),
                target_id: id(receipt.target_id),
              },
      };
    }),
    error: nullable(item.error, str),
    evidence: nullable(item.evidence, str),
    request_preview: str(item.request_preview),
  };
}

function summary(value: unknown): StorySummary {
  const item = obj(value);
  const source = obj(item.source);
  return {
    id: id(item.id),
    version: int(item.version),
    level: level(item.level),
    title: str(item.title),
    text: str(item.text),
    coverage: list(item.coverage, (raw) => {
      const cover = obj(raw);
      return {
        kind: oneOf<Coverage["kind"]>({ chapter: "", scene: "", summary: "" })(
          cover.kind,
        ),
        id: str(cover.id),
        version: str(cover.version),
        title: str(cover.title),
        range_start: nullable(cover.range_start, int),
        range_end: nullable(cover.range_end, int),
      };
    }),
    gaps: list(item.gaps, gap),
    partial: bool(item.partial),
    source: {
      kind: oneOf<"closure" | "author">({ closure: "", author: "" })(
        source.kind,
      ),
      model_name: nullable(source.model_name, str),
      edited: bool(source.edited),
    },
    status: oneOf<"active" | "withdrawn">({ active: "", withdrawn: "" })(
      item.status,
    ),
  };
}

export function parseSummaries(
  value: unknown,
  projectId: string,
): SummaryView[] {
  const item = obj(value);
  if (item.project_id !== projectId) invalid();
  return list(item.summaries, (raw) => {
    const view = obj(raw);
    return {
      summary: summary(view.summary),
      stale: bool(view.stale),
      stale_sources: list(view.stale_sources, (rawSource) => {
        const source = obj(rawSource);
        return {
          kind: str(source.kind),
          title: str(source.title),
          reason: str(source.reason),
        };
      }),
    };
  });
}

function impactItem(value: unknown): ImpactItem {
  const item = obj(value);
  const found = nullable(item.decision, obj);
  return {
    item_key: str(item.item_key),
    category: category(item.category),
    certainty: oneOf<"stale" | "possible">({ stale: "", possible: "" })(
      item.certainty,
    ),
    title: str(item.title),
    reason: str(item.reason),
    chapter_id: nullable(item.chapter_id, id),
    chapter_title: nullable(item.chapter_title, str),
    item_version: str(item.item_version),
    matched_terms: list(item.matched_terms, str),
    locations: list(item.locations, (raw) => {
      const location = obj(raw);
      return {
        chapter_id: id(location.chapter_id),
        offset: int(location.offset),
        paragraph: int(location.paragraph),
        excerpt: str(location.excerpt),
      };
    }),
    decision:
      found === null
        ? null
        : {
            decision: decision(found.decision),
            note: str(found.note),
            thread_id: nullable(found.thread_id, id),
          },
  };
}

export function parseImpact(value: unknown, projectId: string): ImpactReport {
  const item = obj(value);
  if (item.project_id !== projectId) invalid();
  return {
    key: str(item.key),
    label: str(item.label),
    exists: bool(item.exists),
    fingerprint: str(item.fingerprint),
    change: str(item.change),
    window: str(item.window),
    terms: list(item.terms, str),
    stale: list(item.stale, impactItem),
    possible: list(item.possible, impactItem),
    unaffected_chapters: int(item.unaffected_chapters),
    truncated: bool(item.truncated),
  };
}

/** Cards the author may tick: no hard problem and not adopted yet. */
export function adoptable(card: ClosureCard): boolean {
  return (
    card.receipt === null &&
    card.issues.every((issue) => SOFT_ISSUES.has(issue.code))
  );
}

const MESSAGES: Record<string, string> = {
  STORY_CLOSURE_CONFLICT:
    "提取状态已变化（可能已发送、失败或已采用），请刷新。",
  STORY_CLOSURE_VERSION_CONFLICT: "提取已在其他窗口修改，请刷新。",
  STORY_CLOSURE_STALE:
    "选定正文或下一层摘要在准备后被修改，没有发送也没有写入。请重新准备。",
  STORY_CLOSURE_INVALID:
    "请求无效：请选择非空、不超过 3 万字的正文范围；卷与全书摘要需先有下一层摘要。",
  STORY_CLOSURE_CARD_INVALID:
    "所选卡片不能采用：引文找不到、引用不存在、重复，或有冲突但未确认并存。",
  STORY_CLOSURE_CONSENT_REQUIRED: "这是云端模型：请先勾选同意发送。",
  STORY_CLOSURE_OUTPUT_INVALID: "模型回复不是有效的提取结果，已保留原文。",
  STORY_SUMMARY_VERSION_CONFLICT: "摘要已在其他地方修改，请刷新后再保存。",
  STORY_SUMMARY_INVALID: "摘要内容无效或已撤回。",
  STORY_SUMMARY_NOT_FOUND: "摘要不存在。",
  STORY_IMPACT_CHANGED:
    "改动或受影响的项已再次变化，没有记录。请重新查看影响后再复核。",
  STORY_IMPACT_INVALID: "复核内容无效（补铺垫的章节或标题无效）。",
  INVALID_STORY_CONTROL_QUERY: "改动项格式无效。",
  AI_BUDGET_REFUSED:
    "按你设定的严格预算，本次没有发送，也没有记录用量。可调整预算后重新预估。",
  PROJECT_NOT_FOUND: "这本小说已不存在或已删除。",
};

export function closureReviewError(error: unknown): ClosureReviewError {
  if (error instanceof ClosureReviewError) return error;
  if (error instanceof ApiError) {
    if (error.status === 401) securitySession.clear();
    return new ClosureReviewError(
      MESSAGES[error.code] ??
        (error.status >= 500
          ? "服务暂不可用；作品资料未改变。"
          : "请求失败，请稍后重试；作品资料未改变。"),
      error.code,
    );
  }
  return new ClosureReviewError("连接中断，请刷新查看结果；作品资料未改变。");
}

async function request<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    throw closureReviewError(error);
  }
}
async function csrf(version?: number): Promise<{
  headers: Record<string, string>;
}> {
  const session = await securitySession.getValidSession();
  return {
    headers: {
      "X-CSRF-Token": session.csrfToken,
      ...(version === undefined ? {} : { "If-Match": `"${version}"` }),
    },
  };
}
const project = (projectId: string) => `projects/${id(projectId)}`;

export const closureReviewClient = {
  prepare: (projectId: string, input: PrepareClosureInput) =>
    request(async () =>
      postJson(
        `${project(projectId)}/story-closures`,
        input,
        (value) => parseClosure(value, projectId),
        await csrf(),
      ),
    ),
  estimate: (projectId: string, closureId: string): Promise<SendEstimate> =>
    request(() =>
      getJson(
        `${project(projectId)}/story-closures/${id(closureId)}/estimate`,
        parseEstimate,
      ),
    ),
  send: (projectId: string, closure: Closure, consent: boolean) =>
    request(async () =>
      postJson(
        `${project(projectId)}/story-closures/${id(closure.id)}/send`,
        { cloud_consent: consent },
        (value) => parseClosure(value, projectId),
        await csrf(closure.version),
      ),
    ),
  adopt: (
    projectId: string,
    closure: Closure,
    cards: readonly string[],
    acknowledge: readonly string[] = [],
    edits: Readonly<Record<string, Readonly<Record<string, unknown>>>> = {},
  ) =>
    request(async () =>
      postJson(
        `${project(projectId)}/story-closures/${id(closure.id)}/adopt`,
        { cards, acknowledge_conflicts: acknowledge, edits },
        (value) => parseClosure(value, projectId),
        await csrf(closure.version),
      ),
    ),
  summaries: (projectId: string) =>
    request(() =>
      getJson(`${project(projectId)}/story-summaries`, (value) =>
        parseSummaries(value, projectId),
      ),
    ),
  withdrawSummary: (projectId: string, item: StorySummary, reason: string) =>
    request(async () =>
      putJson(
        `${project(projectId)}/story-summaries/${id(item.id)}`,
        { withdraw_reason: reason },
        (value) => summary(value),
        await csrf(item.version),
      ),
    ),
  impact: (projectId: string, key: string) =>
    request(() =>
      getJson(
        `${project(projectId)}/story-impact?key=${encodeURIComponent(key)}`,
        (value) => parseImpact(value, projectId),
      ),
    ),
  review: (
    projectId: string,
    report: ImpactReport,
    item: ImpactItem,
    input: ReviewInput,
  ) =>
    request(async () =>
      postJson(
        `${project(projectId)}/story-impact/reviews`,
        {
          key: report.key,
          fingerprint: report.fingerprint,
          item_key: item.item_key,
          item_version: item.item_version,
          ...input,
        },
        (value) => parseImpact(value, projectId),
        await csrf(),
      ),
    ),
};
export type ClosureReviewClient = typeof closureReviewClient;
