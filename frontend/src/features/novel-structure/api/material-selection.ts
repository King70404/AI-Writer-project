import { getJson, putJson } from "../../../api/client";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";

/**
 * P1-04 开新章与跨卷选材：每次准备冻结的选材清单（纳入 / 省略 / 理由 / 来源版本），
 * 以及作者对本章选材的固定与排除（保存在本章召回设置里，按版本保存，只影响以后的准备）。
 * 读取与修改都不调用模型。
 */
export type SelectionDecision = "included" | "omitted";

export interface SelectionItem {
  readonly key: string;
  readonly kind: string;
  readonly title: string;
  readonly decision: SelectionDecision;
  readonly reason: string;
  readonly source: string;
  readonly required: boolean;
  readonly pinned: boolean;
  readonly characters: number;
  readonly visibility: string;
  readonly references: readonly (readonly [string, string])[];
  readonly matched_terms: readonly string[];
}

export interface SelectionManifest {
  readonly purpose: "writer" | "reviewer";
  readonly branch_id: string | null;
  readonly at_event_id: string | null;
  readonly at_event_title: string | null;
  readonly time_note: string;
  readonly viewpoint_character_id: string | null;
  readonly viewpoint_name: string | null;
  readonly policy_version: number;
  readonly retrieval_mode: string;
  readonly retrieval_note: string | null;
  readonly items: readonly SelectionItem[];
  readonly notes: readonly string[];
  readonly checked: readonly string[];
}

export const SELECTION_SOURCE_LABELS: Record<string, string> = {
  previous_chapter: "上文结尾（叙述衔接）",
  open_actions: "未完行动",
  due_threads: "到期伏笔",
  story_causes: "故事前因",
  character_knowledge: "人物认知",
  character_situation: "人物处境",
  story_terms: "名物与别名",
  story_memory: "已确认的前文事实",
  story_bible: "小说设定",
  outline: "小说大纲",
  volume: "当前卷",
  project: "小说简介",
  characters: "人物列表",
};

export const VISIBILITY_LABELS: Record<string, string> = {
  narrative: "正文已有",
  character: "人物所信（非客观事实）",
  reader_known: "读者已知、人物未知",
  truth: "真相（仅评审）",
  plan: "作者计划",
};

const RETRIEVAL_LABELS: Record<string, string> = {
  deterministic: "按词条、别名与文字关联",
  semantic: "语义相似度与文字关联混合",
  fallback: "语义服务不可用，已降级为词条、别名与文字关联",
};

export function retrievalLabel(mode: string): string {
  return RETRIEVAL_LABELS[mode] ?? mode;
}

/** 可由作者固定或排除的选材：事实走事实召回设置，其余走选材设置。 */
export function canPin(item: SelectionItem): boolean {
  return /^(fact|event|stance|state|thread|goal|entity|proposition):/u.test(
    item.key,
  );
}
export function canExclude(item: SelectionItem): boolean {
  return (
    canPin(item) ||
    /^source:(story_bible|outline|volume|project|characters|previous_chapter)$/u.test(
      item.key,
    )
  );
}

function fail(): never {
  throw new ApiError({
    status: 502,
    code: "INVALID_RESPONSE",
    message: "invalid selection manifest",
    details: {},
    retryable: false,
    suggestedAction: null,
    requestId: null,
  });
}
function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function text(value: unknown): value is string {
  return typeof value === "string";
}
function texts(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(text);
}
function nullableText(value: unknown): value is string | null {
  return value === null || text(value);
}

function parseItem(value: unknown): SelectionItem {
  if (
    !record(value) ||
    !text(value.key) ||
    !text(value.kind) ||
    !text(value.title) ||
    (value.decision !== "included" && value.decision !== "omitted") ||
    !text(value.reason) ||
    !text(value.source) ||
    typeof value.required !== "boolean" ||
    typeof value.pinned !== "boolean" ||
    typeof value.characters !== "number" ||
    !Number.isSafeInteger(value.characters) ||
    !text(value.visibility) ||
    !Array.isArray(value.references) ||
    !texts(value.matched_terms)
  )
    fail();
  const references = value.references.map(
    (reference: unknown): readonly [string, string] => {
      if (
        !Array.isArray(reference) ||
        reference.length !== 2 ||
        !text(reference[0]) ||
        !text(reference[1])
      )
        fail();
      return [reference[0], reference[1]];
    },
  );
  return {
    key: value.key,
    kind: value.kind,
    title: value.title,
    decision: value.decision,
    reason: value.reason,
    source: value.source,
    required: value.required,
    pinned: value.pinned,
    characters: value.characters,
    visibility: value.visibility,
    references,
    matched_terms: value.matched_terms,
  };
}

/** 旧请求没有选材清单：返回 null（界面显示“未记录”），不补造。 */
export function parseSelectionManifest(
  value: unknown,
): SelectionManifest | null {
  if (value === undefined || value === null) return null;
  if (
    !record(value) ||
    (value.purpose !== "writer" && value.purpose !== "reviewer") ||
    !nullableText(value.branch_id) ||
    !nullableText(value.at_event_id) ||
    !nullableText(value.at_event_title) ||
    !text(value.time_note) ||
    !nullableText(value.viewpoint_character_id) ||
    !nullableText(value.viewpoint_name) ||
    typeof value.policy_version !== "number" ||
    !Number.isSafeInteger(value.policy_version) ||
    !text(value.retrieval_mode) ||
    !nullableText(value.retrieval_note) ||
    !Array.isArray(value.items) ||
    !texts(value.notes) ||
    !texts(value.checked)
  )
    fail();
  return {
    purpose: value.purpose,
    branch_id: value.branch_id,
    at_event_id: value.at_event_id,
    at_event_title: value.at_event_title,
    time_note: value.time_note,
    viewpoint_character_id: value.viewpoint_character_id,
    viewpoint_name: value.viewpoint_name,
    policy_version: value.policy_version,
    retrieval_mode: value.retrieval_mode,
    retrieval_note: value.retrieval_note,
    items: value.items.map(parseItem),
    notes: value.notes,
    checked: value.checked,
  };
}

/** 本章选材设置（召回设置的一部分）。 */
export interface SelectionPolicy {
  readonly version: number;
  readonly pinned_fact_ids: readonly string[];
  readonly excluded_fact_ids: readonly string[];
  readonly pinned_items: readonly string[];
  readonly excluded_items: readonly string[];
}

export type SelectionChange = "pin" | "exclude" | "restore";

function parsePolicy(value: unknown, chapterId: string): SelectionPolicy {
  if (
    !record(value) ||
    value.chapter_id !== chapterId ||
    typeof value.version !== "number" ||
    !Number.isSafeInteger(value.version) ||
    !texts(value.pinned_fact_ids) ||
    !texts(value.excluded_fact_ids) ||
    !(value.pinned_items === undefined || texts(value.pinned_items)) ||
    !(value.excluded_items === undefined || texts(value.excluded_items))
  )
    fail();
  return {
    version: value.version,
    pinned_fact_ids: value.pinned_fact_ids,
    excluded_fact_ids: value.excluded_fact_ids,
    pinned_items: value.pinned_items ?? [],
    excluded_items: value.excluded_items ?? [],
  };
}

/** 纯函数：把一次“固定 / 排除 / 恢复”应用到选材设置上（同一项只能固定或排除其一）。 */
export function applySelectionChange(
  policy: SelectionPolicy,
  key: string,
  change: SelectionChange,
): Omit<SelectionPolicy, "version"> {
  const fact = key.startsWith("fact:") ? key.slice(5) : null;
  const drop = (list: readonly string[], value: string) =>
    list.filter((item) => item !== value);
  if (fact !== null) {
    const pinned = drop(policy.pinned_fact_ids, fact);
    const excluded = drop(policy.excluded_fact_ids, fact);
    return {
      pinned_fact_ids: change === "pin" ? [...pinned, fact] : pinned,
      excluded_fact_ids: change === "exclude" ? [...excluded, fact] : excluded,
      pinned_items: policy.pinned_items,
      excluded_items: policy.excluded_items,
    };
  }
  const pinned = drop(policy.pinned_items, key);
  const excluded = drop(policy.excluded_items, key);
  return {
    pinned_fact_ids: policy.pinned_fact_ids,
    excluded_fact_ids: policy.excluded_fact_ids,
    pinned_items:
      change === "pin" && !key.startsWith("source:")
        ? [...pinned, key]
        : pinned,
    excluded_items: change === "exclude" ? [...excluded, key] : excluded,
  };
}

const path = (chapterId: string) =>
  `/chapters/${encodeURIComponent(chapterId)}/recall-policy`;

async function guarded<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    if (error instanceof ApiError) {
      if ([401, 403].includes(error.status)) securitySession.clear();
      const messages: Record<string, string> = {
        STORY_CONTROL_CONFLICT:
          "本章选材设置已在别处修改，请刷新后重新选择；已准备的任务不受影响。",
        STORY_CONTROL_INVALID:
          "选材设置无效：所选记录可能已删除，或同一项同时被固定和排除。",
        AI_RECALL_PINS_INVALID:
          "固定的事实已失效或超出召回预算，请调整后再保存。",
      };
      const plan =
        error.code === "AI_RECALL_PINS_INVALID" && error.suggestedAction
          ? `（${error.suggestedAction}）`
          : "";
      throw new Error(
        (messages[error.code] ?? "选材设置未保存，已准备的任务不受影响。") +
          plan,
      );
    }
    throw error;
  }
}

export const materialSelectionClient = {
  policy: (chapterId: string, signal?: AbortSignal) =>
    guarded(() =>
      getJson(path(chapterId), (value) => parsePolicy(value, chapterId), {
        signal,
      }),
    ),
  /** 读取当前设置后按版本保存一次修改；版本冲突时提示刷新。 */
  change: async (chapterId: string, key: string, change: SelectionChange) => {
    const current = await materialSelectionClient.policy(chapterId);
    const next = applySelectionChange(current, key, change);
    const session = await securitySession.getValidSession();
    return guarded(() =>
      putJson(
        path(chapterId),
        { ...next, expected_version: current.version },
        (value) => parsePolicy(value, chapterId),
        { headers: { "X-CSRF-Token": session.csrfToken } },
      ),
    );
  },
};
export type MaterialSelectionClient = typeof materialSelectionClient;
