import { getJson, postJson, putJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";

export type EditCategory =
  | "correction"
  | "plot_change"
  | "character_voice"
  | "pacing"
  | "aesthetic"
  | "unspecified";

export interface EditHunk {
  readonly kind: "replace" | "delete" | "insert";
  readonly before: string;
  readonly after: string;
  readonly context_before: string;
  readonly context_after: string;
  readonly truncated: boolean;
}
export interface AuthorEdit {
  readonly mode?: string;
  readonly id: string;
  readonly version: number;
  readonly location: {
    readonly chapter_id: string;
    readonly draft_id: string;
    readonly segment_index: number;
    readonly revision_id: string;
    readonly offset: number;
  };
  readonly scene: { readonly label: string; readonly recorded: boolean };
  readonly character: {
    readonly name: string | null;
    readonly source: "author" | "scene_pov" | null;
  };
  readonly hunks: readonly EditHunk[];
  readonly hunk_count: number;
  readonly features: readonly {
    readonly key: string;
    readonly label: string;
  }[];
  readonly category: EditCategory | null;
  readonly category_label: string;
  readonly explained: boolean;
  readonly proposal: {
    readonly category: string | null;
    readonly label: string;
    readonly reason: string;
  };
  readonly counts_toward_style: boolean;
  readonly style_exclusion: string | null;
}
export interface AuthorEditList {
  readonly items: readonly AuthorEdit[];
  readonly total: number;
  readonly unexplained: number;
  readonly categories: readonly {
    readonly key: EditCategory;
    readonly label: string;
  }[];
}
export interface SuggestionExample {
  readonly record_id: string;
  readonly scene: string;
  readonly character: string | null;
  readonly before: string;
  readonly after: string;
  readonly why?: string;
}
export interface PreferenceSuggestion {
  readonly pattern: string;
  readonly label: string;
  readonly scope_kind: "character" | "book";
  readonly scope_value: string;
  readonly scope_label: string;
  readonly category_label: string;
  readonly reason: string;
  readonly notes: readonly string[];
  readonly support_scenes: number;
  readonly counter_scenes: number;
  readonly support: readonly SuggestionExample[];
  readonly counter: readonly SuggestionExample[];
  readonly exceptions: readonly SuggestionExample[];
  readonly fingerprint: string;
}
export interface PreferenceDecision {
  readonly id: string;
  readonly version: number;
  readonly label: string;
  readonly scope_label: string;
  readonly status: "confirmed" | "dismissed";
  readonly status_label: string;
  readonly active: boolean;
  readonly revoked_at: string | null;
}
export interface SuggestionState {
  readonly min_scenes: number;
  readonly records: number;
  readonly suggestions: readonly PreferenceSuggestion[];
  readonly candidate_preferences: readonly PreferenceDecision[];
  readonly dismissed: readonly PreferenceDecision[];
  readonly revoked: readonly PreferenceDecision[];
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("改稿记录无法读取。");
  return value as Record<string, unknown>;
}
function identifier(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,100}$/u.test(value))
    throw new Error("改稿记录标识无效。");
  return value;
}
function arrays(item: Record<string, unknown>, keys: readonly string[]) {
  for (const key of keys)
    if (!Array.isArray(item[key])) throw new Error("改稿记录无法读取。");
}
export function parseEdit(value: unknown): AuthorEdit {
  const item = record(value);
  if (typeof item.id !== "string" || typeof item.version !== "number")
    throw new Error("改稿记录无法读取。");
  arrays(item, ["hunks", "features"]);
  record(item.location);
  record(item.proposal);
  return item as unknown as AuthorEdit;
}
export function parseEditList(value: unknown): AuthorEditList {
  const item = record(value);
  arrays(item, ["items", "categories"]);
  return {
    ...(item as unknown as AuthorEditList),
    items: (item.items as unknown[]).map(parseEdit),
  };
}
export function parseDecision(value: unknown): PreferenceDecision {
  const item = record(value);
  if (typeof item.id !== "string" || typeof item.version !== "number")
    throw new Error("偏好记录无法读取。");
  return item as unknown as PreferenceDecision;
}
export function parseSuggestions(value: unknown): SuggestionState {
  const item = record(value);
  arrays(item, [
    "suggestions",
    "candidate_preferences",
    "dismissed",
    "revoked",
  ]);
  if (typeof item.min_scenes !== "number")
    throw new Error("偏好建议无法读取。");
  return item as unknown as SuggestionState;
}

function root(project: string): string {
  return `projects/${identifier(project)}/writing`;
}
async function read<T>(path: string, decode: (value: unknown) => T) {
  return (await getJson(path, decode)).data;
}
async function write<T>(
  method: "post" | "put",
  path: string,
  input: unknown,
  decode: (value: unknown) => T,
): Promise<T> {
  const proof = await securitySession.getValidSession();
  const options = { headers: { "X-CSRF-Token": proof.csrfToken } };
  return (
    method === "post"
      ? await postJson(path, input, decode, options)
      : await putJson(path, input, decode, options)
  ).data;
}

export const authorEditClient = {
  list: (project: string) =>
    read(`${root(project)}/author-edits`, parseEditList),
  classify: (
    project: string,
    edit: string,
    input: {
      expected_version: number;
      category: EditCategory;
      character_name?: string | null;
    },
  ) =>
    write(
      "put",
      `${root(project)}/author-edits/${identifier(edit)}/classification`,
      input,
      parseEdit,
    ),
  suggestions: (project: string) =>
    read(`${root(project)}/author-edit-suggestions`, parseSuggestions),
  decide: (
    project: string,
    input: {
      pattern: string;
      scope_kind: "character" | "book";
      scope_value: string;
      decision: "confirm" | "dismiss";
      evidence_fingerprint: string;
      idempotency_key: string;
    },
  ) =>
    write(
      "post",
      `${root(project)}/author-edit-suggestions/decisions`,
      input,
      parseDecision,
    ),
  revoke: (project: string, decision: string, expected_version: number) =>
    write(
      "post",
      `${root(project)}/author-edit-preferences/${identifier(decision)}/revoke`,
      { expected_version },
      parseDecision,
    ),
};
export type AuthorEditClient = typeof authorEditClient;
