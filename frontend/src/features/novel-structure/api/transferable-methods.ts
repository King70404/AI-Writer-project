import { getJson, postJson, putJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";

export type MethodLayer = "planning" | "drafting" | "review";
export const METHOD_LAYERS: readonly MethodLayer[] = [
  "planning",
  "drafting",
  "review",
];
export const LAYER_LABELS: Record<MethodLayer, string> = {
  planning: "情节规划",
  drafting: "主笔",
  review: "评审",
};
export type MethodFieldName =
  | "name"
  | "purpose"
  | "preconditions"
  | "operation"
  | "cost"
  | "disable_conditions"
  | "positive_example"
  | "negative_example"
  | "sources"
  | "layers";
export const FIELD_LABELS: Record<MethodFieldName, string> = {
  name: "名称",
  purpose: "目的",
  preconditions: "前提",
  operation: "操作",
  cost: "代价",
  disable_conditions: "禁用条件",
  positive_example: "正例",
  negative_example: "反例",
  sources: "来源",
  layers: "适用层级",
};

export interface MethodCondition {
  readonly key: string;
  readonly note: string;
}
export interface MethodSourceEvidence {
  readonly chapter_index: number;
  readonly paragraph_index: number;
  readonly sentence_index: number;
  readonly text: string;
}
export interface MethodSource {
  readonly kind: "mechanism" | "author";
  readonly conclusion_id?: string;
  readonly note?: string;
  readonly missing?: boolean;
  readonly question?: string;
  readonly text_observation?: string;
  readonly interpretive_hypothesis?: string;
  readonly evidence?: readonly MethodSourceEvidence[];
}
export interface MethodFields {
  readonly name: string;
  readonly purpose: string;
  readonly preconditions: readonly MethodCondition[];
  readonly operation: string;
  readonly cost: string;
  readonly disable_conditions: readonly MethodCondition[];
  readonly positive_example: string;
  readonly negative_example: string;
  readonly sources: readonly MethodSource[];
  readonly layers: readonly MethodLayer[];
}
export interface MethodVersion {
  readonly id: string;
  readonly number: number;
  readonly confirmed_at: string;
  readonly fields: MethodFields;
}
export interface TransferableMethod {
  readonly id: string;
  readonly status: "candidate" | "active" | "disabled";
  readonly version: number;
  readonly current_number: number;
  readonly usable: boolean;
  readonly draft: MethodFields;
  readonly missing: readonly MethodFieldName[];
  readonly current: MethodVersion | null;
  readonly versions: readonly MethodVersion[];
}
export interface MatchEntry {
  readonly method_id: string;
  readonly version_id?: string;
  readonly number?: number;
  readonly name: string;
  readonly reason: string;
}
export interface MatchResult {
  readonly layer: MethodLayer;
  readonly features: readonly string[];
  readonly matched: readonly MatchEntry[];
  readonly unmatched: readonly MatchEntry[];
  readonly excluded: readonly MatchEntry[];
}
export interface MethodApplication {
  readonly id: string;
  readonly layer: MethodLayer;
  readonly chapter_id: string | null;
  readonly chosen: readonly MatchEntry[];
  readonly in_use: readonly MatchEntry[];
  readonly dropped: readonly MatchEntry[];
  readonly request_block: string;
}
/** What the author edits; sources are sent by reference, never as resolved text. */
export interface MethodInput {
  readonly name: string;
  readonly purpose: string;
  readonly preconditions: readonly MethodCondition[];
  readonly operation: string;
  readonly cost: string;
  readonly disable_conditions: readonly MethodCondition[];
  readonly positive_example: string;
  readonly negative_example: string;
  readonly sources: readonly (
    | { readonly kind: "mechanism"; readonly conclusion_id: string }
    | { readonly kind: "author"; readonly note: string }
  )[];
  readonly layers: readonly MethodLayer[];
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    throw new Error("写作方法数据无法读取。");
  return value as Record<string, unknown>;
}
function identifier(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,100}$/u.test(value))
    throw new Error("写作方法标识无效。");
  return value;
}
export function parseMethod(value: unknown): TransferableMethod {
  const item = record(value);
  for (const key of ["id", "status", "version", "draft", "missing", "versions"])
    if (!(key in item)) throw new Error("写作方法数据无法读取。");
  return item as unknown as TransferableMethod;
}
function parseMatch(value: unknown): MatchResult {
  const item = record(value);
  for (const key of ["matched", "unmatched", "excluded"])
    if (!Array.isArray(item[key])) throw new Error("匹配结果无法读取。");
  return item as unknown as MatchResult;
}
function parseApplication(value: unknown): MethodApplication {
  const item = record(value);
  if (!Array.isArray(item.chosen)) throw new Error("方法使用记录无法读取。");
  return item as unknown as MethodApplication;
}
function root(project: string): string {
  return `projects/${identifier(project)}/writing`;
}
async function headers() {
  const proof = await securitySession.getValidSession();
  return { headers: { "X-CSRF-Token": proof.csrfToken } };
}
async function post<T>(
  path: string,
  input: unknown,
  decode: (value: unknown) => T,
): Promise<T> {
  return (await postJson(path, input, decode, await headers())).data;
}

/** Turn a resolved draft into what the author may send back (sources by id). */
export function toInput(fields: MethodFields): MethodInput {
  return {
    name: fields.name,
    purpose: fields.purpose,
    preconditions: fields.preconditions,
    operation: fields.operation,
    cost: fields.cost,
    disable_conditions: fields.disable_conditions,
    positive_example: fields.positive_example,
    negative_example: fields.negative_example,
    sources: fields.sources.map((source) =>
      source.kind === "mechanism"
        ? {
            kind: "mechanism" as const,
            conclusion_id: source.conclusion_id ?? "",
          }
        : { kind: "author" as const, note: source.note ?? "" },
    ),
    layers: fields.layers,
  };
}

export const transferableMethodClient = {
  list: async (project: string) =>
    (
      await getJson(`${root(project)}/transferable-methods`, (value) => {
        if (!Array.isArray(value)) throw new Error("写作方法数据无法读取。");
        return value.map(parseMethod);
      })
    ).data,
  create: (project: string, input: Partial<MethodInput>) =>
    post(`${root(project)}/transferable-methods`, input, parseMethod),
  draft: (project: string, conclusionId: string) =>
    post(
      `${root(project)}/transferable-methods/drafts`,
      { conclusion_id: conclusionId },
      parseMethod,
    ),
  edit: async (
    project: string,
    method: string,
    input: { expected_version: number; fields: MethodInput },
  ) =>
    (
      await putJson(
        `${root(project)}/transferable-methods/${identifier(method)}/draft`,
        input,
        parseMethod,
        await headers(),
      )
    ).data,
  confirm: (project: string, method: string, expectedVersion: number) =>
    post(
      `${root(project)}/transferable-methods/${identifier(method)}/confirm`,
      { expected_version: expectedVersion, confirmed: true },
      parseMethod,
    ),
  setEnabled: (
    project: string,
    method: string,
    expectedVersion: number,
    enabled: boolean,
  ) =>
    post(
      `${root(project)}/transferable-methods/${identifier(method)}/${enabled ? "enable" : "disable"}`,
      { expected_version: expectedVersion },
      parseMethod,
    ),
  match: (
    project: string,
    input: { layer: MethodLayer; features: readonly string[] },
  ) => post(`${root(project)}/transferable-methods/match`, input, parseMatch),
  apply: (
    project: string,
    input: {
      layer: MethodLayer;
      chapter_id: string | null;
      features: readonly string[];
      method_ids: readonly string[];
    },
  ) => post(`${root(project)}/method-applications`, input, parseApplication),
};
export type TransferableMethodClient = typeof transferableMethodClient;
