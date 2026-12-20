import { getJson, postJson, putJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";
import { StoryControlError, storyControlError } from "./storyControl";

/**
 * P1-01 信息与认知：命题（含作者定的客观真相）与各人/读者/作者计划对命题的立场。
 * 全部由作者录入；保存为追加式修订，撤销只追加一条带原因的修订。查询不调用模型。
 */
export type Truth = "true" | "false" | "unknown";
export type HolderKind = "character" | "reader" | "author";
export type Attitude =
  | "aware"
  | "asserts"
  | "believes"
  | "doubts"
  | "disbelieves"
  | "knows_false"
  | "plans";
export type Channel =
  | "witnessed"
  | "heard"
  | "told"
  | "read"
  | "inferred"
  | "narrated"
  | "planned"
  | "unknown";
export type RecordStatus = "active" | "withdrawn";
export type Alignment =
  "matches_truth" | "contradicts_truth" | "truth_unknown" | "not_applicable";

export const TRUTH_LABELS: Record<Truth, string> = {
  true: "属实",
  false: "不实",
  unknown: "真相未定",
};
export const HOLDER_LABELS: Record<HolderKind, string> = {
  character: "人物",
  reader: "读者",
  author: "作者计划",
};
export const ATTITUDE_LABELS: Record<Attitude, string> = {
  aware: "已获知（未表态）",
  asserts: "说出/声称",
  believes: "相信",
  doubts: "怀疑",
  disbelieves: "不信",
  knows_false: "识破",
  plans: "计划",
};
export const CHANNEL_LABELS: Record<Channel, string> = {
  witnessed: "亲眼所见",
  heard: "听说",
  told: "被告知",
  read: "读到",
  inferred: "推断",
  narrated: "叙述呈现（读者）",
  planned: "作者计划",
  unknown: "途径未知",
};
export const ALIGNMENT_LABELS: Record<Alignment, string> = {
  matches_truth: "与真相一致",
  contradicts_truth: "与真相相反（误信或说谎）",
  truth_unknown: "真相未定",
  not_applicable: "不涉对错",
};
export const ATTITUDES_BY_HOLDER: Record<HolderKind, readonly Attitude[]> = {
  character: [
    "aware",
    "asserts",
    "believes",
    "doubts",
    "disbelieves",
    "knows_false",
  ],
  reader: ["aware", "believes", "doubts", "disbelieves", "knows_false"],
  author: ["plans"],
};

interface StoredFields {
  readonly id: string;
  readonly version: number;
  readonly revision_id: string;
  readonly updated_at: string;
}
export interface PropositionDocument {
  readonly text: string;
  readonly fact_id: string | null;
  readonly truth: Truth;
  readonly contradicts_ids: readonly string[];
  readonly note: string;
  readonly status: RecordStatus;
  readonly withdraw_reason: string;
}
export type Proposition = PropositionDocument & StoredFields;
export interface KnowledgeEvidence {
  readonly chapter_id: string;
  readonly chapter_revision_id: string;
  readonly quote: string;
}
export interface StanceDocument {
  readonly proposition_id: string;
  readonly holder: HolderKind;
  readonly character_id: string | null;
  readonly attitude: Attitude;
  readonly channel: Channel;
  readonly source_character_id: string | null;
  readonly start_event_id: string | null;
  readonly end_event_id: string | null;
  readonly start_chapter_id: string | null;
  readonly end_chapter_id: string | null;
  readonly branch_id: string | null;
  readonly evidence: readonly KnowledgeEvidence[];
  readonly note: string;
  readonly status: RecordStatus;
  readonly withdraw_reason: string;
}
export type Stance = StanceDocument & StoredFields;
export interface StanceView {
  readonly stance: Stance;
  readonly evidence: readonly {
    readonly evidence: KnowledgeEvidence;
    readonly chapter_title: string | null;
    readonly stale: boolean;
  }[];
  readonly evidence_stale: boolean;
  readonly start_narrative_position: readonly number[] | null;
  readonly problems: readonly string[];
}
export interface KnowledgeBoard {
  readonly project_id: string;
  readonly propositions: readonly {
    readonly proposition: Proposition;
    readonly fact_invalid: boolean;
    readonly stance_count: number;
  }[];
  readonly stances: readonly StanceView[];
}
export interface KnowledgeEntry {
  readonly stance: Stance;
  readonly proposition: Proposition;
  readonly timing: "in_effect" | "unknown";
  readonly unknown_reason: string | null;
  readonly alignment: Alignment;
  readonly contradicted_by: readonly string[];
  readonly evidence_stale: boolean;
}
export interface KnowledgeSnapshot {
  readonly project_id: string;
  readonly holder: HolderKind;
  readonly character_id: string | null;
  readonly at_event_id: string | null;
  readonly at_chapter_id: string | null;
  readonly branch_id: string | null;
  readonly entries: readonly KnowledgeEntry[];
  readonly excluded: {
    readonly not_yet: number;
    readonly ended: number;
    readonly withdrawn: number;
    readonly other_branch: number;
  };
}
export interface KnowledgeHistory {
  readonly kind: "proposition" | "stance";
  readonly entity_id: string;
  readonly revisions: readonly {
    readonly version: number;
    readonly created_at: string;
    readonly status: RecordStatus;
    readonly withdraw_reason: string;
  }[];
}
export interface KnowledgeQuery {
  readonly holder: HolderKind;
  readonly character_id?: string;
  readonly at_event_id?: string;
  readonly at_chapter_id?: string;
  readonly branch_id?: string;
}

function invalid(): never {
  throw new StoryControlError(
    "认知记录数据无法安全读取，请刷新。",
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
  if (!/^[A-Za-z0-9_-]{1,60}$/u.test(result)) invalid();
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
  return value === null ? null : decode(value);
}
function oneOf<T extends string>(labels: Record<T, string>) {
  return (value: unknown): T => {
    const result = str(value);
    if (!Object.hasOwn(labels, result)) invalid();
    return result as T;
  };
}
const truth = oneOf(TRUTH_LABELS);
const holder = oneOf(HOLDER_LABELS);
const attitude = oneOf(ATTITUDE_LABELS);
const channel = oneOf(CHANNEL_LABELS);
const alignment = oneOf(ALIGNMENT_LABELS);
const status = oneOf<RecordStatus>({ active: "", withdrawn: "" });
const timing = oneOf<KnowledgeEntry["timing"]>({ in_effect: "", unknown: "" });

function stored(item: Record<string, unknown>): StoredFields {
  return {
    id: id(item.id),
    version: int(item.version),
    revision_id: id(item.revision_id),
    updated_at: str(item.updated_at),
  };
}
export function parseProposition(value: unknown): Proposition {
  const item = obj(value);
  return {
    ...stored(item),
    text: str(item.text),
    fact_id: nullable(item.fact_id, id),
    truth: truth(item.truth),
    contradicts_ids: list(item.contradicts_ids, id),
    note: str(item.note),
    status: status(item.status),
    withdraw_reason: str(item.withdraw_reason),
  };
}
function evidence(value: unknown): KnowledgeEvidence {
  const item = obj(value);
  return {
    chapter_id: id(item.chapter_id),
    chapter_revision_id: id(item.chapter_revision_id),
    quote: str(item.quote),
  };
}
export function parseStance(value: unknown): Stance {
  const item = obj(value);
  return {
    ...stored(item),
    proposition_id: id(item.proposition_id),
    holder: holder(item.holder),
    character_id: nullable(item.character_id, id),
    attitude: attitude(item.attitude),
    channel: channel(item.channel),
    source_character_id: nullable(item.source_character_id, id),
    start_event_id: nullable(item.start_event_id, id),
    end_event_id: nullable(item.end_event_id, id),
    start_chapter_id: nullable(item.start_chapter_id, id),
    end_chapter_id: nullable(item.end_chapter_id, id),
    branch_id: nullable(item.branch_id, id),
    evidence: list(item.evidence, evidence),
    note: str(item.note),
    status: status(item.status),
    withdraw_reason: str(item.withdraw_reason),
  };
}
export function parseBoard(value: unknown, project: string): KnowledgeBoard {
  const item = obj(value);
  if (item.project_id !== project) invalid();
  return {
    project_id: project,
    propositions: list(item.propositions, (raw) => {
      const view = obj(raw);
      return {
        proposition: parseProposition(view.proposition),
        fact_invalid: bool(view.fact_invalid),
        stance_count: int(view.stance_count),
      };
    }),
    stances: list(item.stances, (raw) => {
      const view = obj(raw);
      return {
        stance: parseStance(view.stance),
        evidence: list(view.evidence, (rawEvidence) => {
          const entry = obj(rawEvidence);
          return {
            evidence: evidence(entry.evidence),
            chapter_title: nullable(entry.chapter_title, str),
            stale: bool(entry.stale),
          };
        }),
        evidence_stale: bool(view.evidence_stale),
        start_narrative_position: nullable(view.start_narrative_position, (v) =>
          list(v, int),
        ),
        problems: list(view.problems, str),
      };
    }),
  };
}
export function parseSnapshot(
  value: unknown,
  project: string,
): KnowledgeSnapshot {
  const item = obj(value);
  if (item.project_id !== project) invalid();
  const excluded = obj(item.excluded);
  return {
    project_id: project,
    holder: holder(item.holder),
    character_id: nullable(item.character_id, id),
    at_event_id: nullable(item.at_event_id, id),
    at_chapter_id: nullable(item.at_chapter_id, id),
    branch_id: nullable(item.branch_id, id),
    entries: list(item.entries, (raw) => {
      const entry = obj(raw);
      return {
        stance: parseStance(entry.stance),
        proposition: parseProposition(entry.proposition),
        timing: timing(entry.timing),
        unknown_reason: nullable(entry.unknown_reason, str),
        alignment: alignment(entry.alignment),
        contradicted_by: list(entry.contradicted_by, id),
        evidence_stale: bool(entry.evidence_stale),
      };
    }),
    excluded: {
      not_yet: int(excluded.not_yet),
      ended: int(excluded.ended),
      withdrawn: int(excluded.withdrawn),
      other_branch: int(excluded.other_branch),
    },
  };
}
export function parseHistory(value: unknown): KnowledgeHistory {
  const item = obj(value);
  const kind = oneOf<KnowledgeHistory["kind"]>({ proposition: "", stance: "" })(
    item.kind,
  );
  return {
    kind,
    entity_id: id(item.entity_id),
    revisions: list(item.revisions, (raw) => {
      const revision = obj(raw);
      const record = obj(revision.item);
      return {
        version: int(revision.version),
        created_at: str(revision.created_at),
        status: status(record.status),
        withdraw_reason: str(record.withdraw_reason),
      };
    }),
  };
}

async function request<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    throw storyControlError(error);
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
function base(projectId: string, path = ""): string {
  return `projects/${id(projectId)}/story-knowledge${path}`;
}

export const storyKnowledgeClient = {
  board: (projectId: string, signal?: AbortSignal) =>
    request(() =>
      getJson(base(projectId), (value) => parseBoard(value, projectId), {
        signal,
      }),
    ),
  /** 新建（version 为 0）或以 If-Match 版本保存命题。 */
  saveProposition: (
    projectId: string,
    propositionId: string | null,
    document: PropositionDocument,
    version: number,
  ) =>
    request(async () =>
      propositionId === null
        ? postJson(
            base(projectId, "/propositions"),
            document,
            parseProposition,
            await csrf(),
          )
        : putJson(
            base(projectId, `/propositions/${id(propositionId)}`),
            document,
            parseProposition,
            await csrf(version),
          ),
    ),
  saveStance: (
    projectId: string,
    stanceId: string | null,
    document: StanceDocument,
    version: number,
  ) =>
    request(async () =>
      stanceId === null
        ? postJson(
            base(projectId, "/stances"),
            document,
            parseStance,
            await csrf(),
          )
        : putJson(
            base(projectId, `/stances/${id(stanceId)}`),
            document,
            parseStance,
            await csrf(version),
          ),
    ),
  history: (
    projectId: string,
    kind: "propositions" | "stances",
    entityId: string,
    signal?: AbortSignal,
  ) =>
    request(() =>
      getJson(
        base(projectId, `/${kind}/${id(entityId)}/revisions`),
        parseHistory,
        { signal },
      ),
    ),
  /** 只读：人物按故事时间截断，读者按叙述顺序，时序未知时返回“未知”。 */
  at: (projectId: string, query: KnowledgeQuery, signal?: AbortSignal) => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query) as [string, string][])
      if (value) params.set(key, value);
    return request(() =>
      getJson(
        base(projectId, `/at?${params.toString()}`),
        (value) => parseSnapshot(value, projectId),
        { signal },
      ),
    );
  },
};
export type StoryKnowledgeClient = typeof storyKnowledgeClient;
