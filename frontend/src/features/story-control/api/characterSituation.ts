import { getJson, postJson, putJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";
import {
  ATTRIBUTE_LABELS,
  StoryControlError,
  parseState,
  parseStateEvidence,
  storyControlError,
  type CharacterState,
  type StateAttribute,
  type StateEvidence,
} from "./storyControl";
import { parseSnapshot, type KnowledgeSnapshot } from "./storyKnowledge";

/**
 * P1-02 人物此刻的处境：可选的内在档案（欲望、底线、价值取舍、恐惧、习惯、声音、成长节点），
 * 以及按故事事件汇总的时点状态（沿用人物状态区间，含 F03 采用的状态）。查询不调用模型；
 * 没填的项返回“未填写/未知”，不补造。
 */
export type TraitField =
  "desire" | "bottom_line" | "values_tradeoff" | "fear" | "habits" | "voice";

export const TRAIT_LABELS: Record<TraitField, string> = {
  desire: "欲望",
  bottom_line: "底线",
  values_tradeoff: "价值取舍",
  fear: "恐惧",
  habits: "习惯",
  voice: "声音（说话方式）",
};
export const TRAIT_FIELDS = Object.keys(TRAIT_LABELS) as TraitField[];

export interface GrowthNode {
  readonly event_id: string | null;
  readonly description: string;
}
export interface TraitsDocument {
  readonly desire: string;
  readonly bottom_line: string;
  readonly values_tradeoff: string;
  readonly fear: string;
  readonly habits: string;
  readonly voice: string;
  readonly growth_nodes: readonly GrowthNode[];
  readonly note: string;
}
export type CharacterTraits = TraitsDocument & {
  readonly id: string;
  readonly version: number;
  readonly revision_id: string;
  readonly updated_at: string;
};
export interface TraitsView {
  readonly character_id: string;
  readonly traits: CharacterTraits | null;
  readonly unfilled: readonly TraitField[];
}
export interface SituationEntry {
  readonly state: CharacterState;
  readonly timing: "in_effect" | "unknown";
  readonly unknown_reason: string | null;
  readonly target_name: string | null;
  readonly evidence: readonly {
    readonly evidence: StateEvidence;
    readonly chapter_title: string | null;
    readonly stale: boolean;
  }[];
  readonly evidence_stale: boolean;
  readonly invalid_fact_ids: readonly string[];
  readonly latest: boolean;
  readonly problems: readonly string[];
}
export interface CharacterSituation {
  readonly character_id: string;
  readonly at_event_id: string;
  readonly branch_id: string | null;
  readonly traits: CharacterTraits | null;
  readonly unfilled_traits: readonly TraitField[];
  readonly growth_nodes: readonly {
    readonly node: GrowthNode;
    readonly timing: "reached" | "not_yet" | "unknown";
    readonly unknown_reason: string | null;
  }[];
  readonly entries: readonly SituationEntry[];
  readonly about: readonly SituationEntry[];
  readonly missing_kinds: readonly StateAttribute[];
  readonly excluded: {
    readonly not_yet: number;
    readonly ended: number;
    readonly withdrawn: number;
    readonly other_branch: number;
  };
  readonly knowledge: KnowledgeSnapshot | null;
}
export interface SituationQuery {
  readonly character_id: string;
  readonly at_event_id: string;
  readonly branch_id?: string;
}

function invalid(): never {
  throw new StoryControlError(
    "人物处境数据无法安全读取，请刷新。",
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
const traitField = oneOf(TRAIT_LABELS);
const kind = oneOf(ATTRIBUTE_LABELS);
const timing = oneOf<SituationEntry["timing"]>({ in_effect: "", unknown: "" });
const growthTiming = oneOf<
  CharacterSituation["growth_nodes"][number]["timing"]
>({ reached: "", not_yet: "", unknown: "" });

function growthNode(value: unknown): GrowthNode {
  const item = obj(value);
  return {
    event_id: nullable(item.event_id, id),
    description: str(item.description),
  };
}
export function parseTraits(value: unknown): CharacterTraits {
  const item = obj(value);
  return {
    id: id(item.id),
    version: int(item.version),
    revision_id: id(item.revision_id),
    updated_at: str(item.updated_at),
    desire: str(item.desire),
    bottom_line: str(item.bottom_line),
    values_tradeoff: str(item.values_tradeoff),
    fear: str(item.fear),
    habits: str(item.habits),
    voice: str(item.voice),
    growth_nodes: list(item.growth_nodes, growthNode),
    note: str(item.note),
  };
}
export function parseTraitsView(value: unknown, character: string): TraitsView {
  const item = obj(value);
  if (item.character_id !== character) invalid();
  return {
    character_id: character,
    traits: nullable(item.traits, parseTraits),
    unfilled: list(item.unfilled, traitField),
  };
}
function entry(value: unknown): SituationEntry {
  const item = obj(value);
  return {
    state: parseState(item.state),
    timing: timing(item.timing),
    unknown_reason: nullable(item.unknown_reason, str),
    target_name: nullable(item.target_name, str),
    evidence: list(item.evidence, (raw) => {
      const view = obj(raw);
      return {
        evidence: parseStateEvidence(view.evidence),
        chapter_title: nullable(view.chapter_title, str),
        stale: bool(view.stale),
      };
    }),
    evidence_stale: bool(item.evidence_stale),
    invalid_fact_ids: list(item.invalid_fact_ids, id),
    latest: bool(item.latest),
    problems: list(item.problems, str),
  };
}
export function parseSituation(
  value: unknown,
  project: string,
  character: string,
): CharacterSituation {
  const item = obj(value);
  if (item.project_id !== project || item.character_id !== character) invalid();
  const excluded = obj(item.excluded);
  return {
    character_id: character,
    at_event_id: id(item.at_event_id),
    branch_id: nullable(item.branch_id, id),
    traits: nullable(item.traits, parseTraits),
    unfilled_traits: list(item.unfilled_traits, traitField),
    growth_nodes: list(item.growth_nodes, (raw) => {
      const view = obj(raw);
      return {
        node: growthNode(view.node),
        timing: growthTiming(view.timing),
        unknown_reason: nullable(view.unknown_reason, str),
      };
    }),
    entries: list(item.entries, entry),
    about: list(item.about, entry),
    missing_kinds: list(item.missing_kinds, kind),
    excluded: {
      not_yet: int(excluded.not_yet),
      ended: int(excluded.ended),
      withdrawn: int(excluded.withdrawn),
      other_branch: int(excluded.other_branch),
    },
    knowledge: nullable(item.knowledge, (raw) => parseSnapshot(raw, project)),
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
function traitsPath(projectId: string, characterId: string): string {
  return `projects/${id(projectId)}/character-traits/${id(characterId)}`;
}

export const characterSituationClient = {
  traits: (projectId: string, characterId: string, signal?: AbortSignal) =>
    request(() =>
      getJson(
        traitsPath(projectId, characterId),
        (value) => parseTraitsView(value, characterId),
        { signal },
      ),
    ),
  /** version 为 null 时首次保存；否则以 If-Match 版本追加一个完整版本。 */
  saveTraits: (
    projectId: string,
    characterId: string,
    document: TraitsDocument,
    version: number | null,
  ) =>
    request(async () =>
      version === null
        ? postJson(
            traitsPath(projectId, characterId),
            document,
            parseTraits,
            await csrf(),
          )
        : putJson(
            traitsPath(projectId, characterId),
            document,
            parseTraits,
            await csrf(version),
          ),
    ),
  /** 只读：按故事时间截断；先后未记录的项返回“未知”。 */
  at: (projectId: string, query: SituationQuery, signal?: AbortSignal) => {
    const params = new URLSearchParams();
    params.set("character_id", id(query.character_id));
    params.set("at_event_id", id(query.at_event_id));
    if (query.branch_id) params.set("branch_id", id(query.branch_id));
    return request(() =>
      getJson(
        `projects/${id(projectId)}/character-situation?${params.toString()}`,
        (value) => parseSituation(value, projectId, query.character_id),
        { signal },
      ),
    );
  },
};
export type CharacterSituationClient = typeof characterSituationClient;
