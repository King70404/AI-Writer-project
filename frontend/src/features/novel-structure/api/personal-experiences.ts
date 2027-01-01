import { getJson, postJson, putJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";
import { authorEditClient } from "./author-edits";
import { transferableMethodClient } from "./transferable-methods";

export type ExperienceScope =
  "once" | "character" | "book" | "genre" | "cross_book";
export type ExperienceStance = "prefer" | "avoid";

export interface ExperienceException {
  readonly kind: "chapter" | "character";
  readonly value: string;
  readonly note: string;
}
export interface ExperienceVersion {
  readonly number: number;
  readonly created_at: string;
  readonly content_sha256: string;
  readonly redacted: boolean;
  readonly scope_label: string | null;
  readonly description: string | null;
}
export interface ExperienceCurrent {
  readonly label: string;
  readonly topic: string;
  readonly stance: ExperienceStance;
  readonly stance_label: string;
  readonly description: string;
  readonly scope_kind: ExperienceScope;
  readonly scope_value: string;
  readonly scope_label: string;
  readonly exceptions: readonly ExperienceException[];
}
export interface PersonalExperience {
  readonly id: string;
  readonly version: number;
  readonly status: "active" | "disabled" | "spent" | "deleted";
  readonly status_label: string;
  readonly carried_in: boolean;
  readonly origin: string;
  readonly current_number: number;
  readonly versions: readonly ExperienceVersion[];
  readonly current: ExperienceCurrent | null;
  readonly uses?: number;
  readonly deleted_at?: string | null;
}
export interface ExperienceProfile {
  readonly version: number;
  readonly genres: readonly string[];
  readonly resolutions: Readonly<Record<string, string>>;
}
export interface ExperienceList {
  readonly items: readonly PersonalExperience[];
  readonly profile: ExperienceProfile;
  readonly scopes: readonly {
    readonly key: ExperienceScope;
    readonly label: string;
  }[];
}
export interface ExperienceDecision {
  readonly id: string;
  readonly number: number;
  readonly label: string;
  readonly stance_label: string;
  readonly scope_label: string;
  readonly notes: readonly string[];
  readonly excluded: string | null;
  readonly carried_in: boolean;
}
export interface ExperienceConflict {
  readonly key: string;
  readonly topic: string;
  readonly level: string;
  readonly message: string;
  readonly items: readonly {
    readonly id: string;
    readonly number: number;
    readonly label: string;
    readonly stance_label: string;
    readonly scope_label: string;
  }[];
}
export interface ApplicablePreview {
  readonly chapter_id: string;
  readonly included: readonly ExperienceDecision[];
  readonly excluded: readonly ExperienceDecision[];
  readonly conflicts: readonly ExperienceConflict[];
  readonly characters: readonly string[];
}
export interface Effect {
  outcome: "unused" | "helpful" | "neutral" | "harmful" | "clear";
  reason: "voice" | "pacing" | "character" | "plot" | "repetition" | "other";
}
export interface ExperienceUse {
  readonly feedback?: Effect | null;
  readonly id: string;
  readonly chapter_id: string;
  readonly experience_id: string;
  readonly version_number: number;
  readonly created_at: string;
  readonly label: string;
  readonly experience_status: string;
}
export interface ExperienceUses {
  readonly profile_version?: number;
  readonly items: readonly ExperienceUse[];
  readonly total: number;
}
export interface HomogeneityHint {
  readonly label?: string;
  readonly phrase?: string;
  readonly message: string;
}
export interface HomogeneityReport {
  readonly chapters: number;
  readonly characters: number;
  readonly hints: Readonly<Record<string, readonly HomogeneityHint[]>>;
  readonly total: number;
  readonly note: string;
}
export interface ExperienceSource {
  readonly kind: "author_edit" | "method";
  readonly id: string;
  readonly label: string;
}
export interface ExperienceExport {
  readonly format: string;
  readonly items: readonly unknown[];
  readonly contains_manuscript_text: boolean;
  readonly note: string;
}
export interface ExperienceChanges {
  scope_kind?: ExperienceScope;
  scope_value?: string;
  stance?: ExperienceStance;
  description?: string;
  exceptions?: ExperienceException[];
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("个人经验数据无法读取。");
  return value as Record<string, unknown>;
}
function needArrays(item: Record<string, unknown>, keys: readonly string[]) {
  for (const key of keys)
    if (!Array.isArray(item[key])) throw new Error("个人经验数据无法读取。");
}
function identifier(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,100}$/u.test(value))
    throw new Error("个人经验标识无效。");
  return value;
}
export function parseExperience(value: unknown): PersonalExperience {
  const item = record(value);
  if (typeof item.id !== "string" || typeof item.version !== "number")
    throw new Error("个人经验数据无法读取。");
  needArrays(item, ["versions"]);
  return item as unknown as PersonalExperience;
}
export function parseExperienceList(value: unknown): ExperienceList {
  const item = record(value);
  needArrays(item, ["items", "scopes"]);
  record(item.profile);
  return {
    ...(item as unknown as ExperienceList),
    items: (item.items as unknown[]).map(parseExperience),
  };
}
function parseProfile(value: unknown): ExperienceProfile {
  const item = record(value);
  if (typeof item.version !== "number") throw new Error("题材设置无法读取。");
  needArrays(item, ["genres"]);
  return item as unknown as ExperienceProfile;
}
function parsePreview(value: unknown): ApplicablePreview {
  const item = record(value);
  needArrays(item, ["included", "excluded", "conflicts", "characters"]);
  return item as unknown as ApplicablePreview;
}
function parseUses(value: unknown): ExperienceUses {
  const item = record(value);
  needArrays(item, ["items"]);
  return item as unknown as ExperienceUses;
}
function parseHomogeneity(value: unknown): HomogeneityReport {
  const item = record(value);
  record(item.hints);
  return item as unknown as HomogeneityReport;
}
function parseExport(value: unknown): ExperienceExport {
  const item = record(value);
  needArrays(item, ["items"]);
  return item as unknown as ExperienceExport;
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
function item(project: string, id: string, action: string): string {
  return `${root(project)}/personal-experiences/${identifier(id)}/${action}`;
}

export const personalExperienceClient = {
  list: (project: string) =>
    read(`${root(project)}/personal-experiences`, parseExperienceList),
  /** 可生效来源：已确认且仍有效的改稿候选偏好、已启用的写作方法。 */
  sources: async (project: string): Promise<ExperienceSource[]> => {
    const [state, methods] = await Promise.all([
      authorEditClient.suggestions(project),
      transferableMethodClient.list(project),
    ]);
    return [
      ...state.candidate_preferences
        .filter((entry) => entry.status === "confirmed" && entry.active)
        .map((entry) => ({
          kind: "author_edit" as const,
          id: entry.id,
          label: `改稿偏好:${entry.label}(${entry.scope_label})`,
        })),
      ...methods
        .filter((entry) => entry.status === "active" && entry.current_number)
        .map((entry) => ({
          kind: "method" as const,
          id: entry.id,
          label: `写作方法:${entry.current?.fields.name ?? entry.draft.name}`,
        })),
    ];
  },
  create: (
    project: string,
    input: ExperienceChanges & {
      source_kind: "author_edit" | "method";
      source_id: string;
      confirmed: true;
    },
  ) =>
    write(
      "post",
      `${root(project)}/personal-experiences`,
      input,
      parseExperience,
    ),
  revise: (
    project: string,
    id: string,
    input: ExperienceChanges & { expected_version: number },
  ) => write("post", item(project, id, "versions"), input, parseExperience),
  rollback: (
    project: string,
    id: string,
    input: { expected_version: number; to_number: number },
  ) => write("post", item(project, id, "rollback"), input, parseExperience),
  setEnabled: (
    project: string,
    id: string,
    expected_version: number,
    enabled: boolean,
  ) =>
    write(
      "post",
      item(project, id, enabled ? "enable" : "disable"),
      { expected_version },
      parseExperience,
    ),
  remove: (project: string, id: string, expected_version: number) =>
    write(
      "post",
      item(project, id, "delete"),
      { expected_version, confirmed: true },
      parseExperience,
    ),
  exportAll: (project: string) =>
    read(`${root(project)}/personal-experiences/export`, parseExport),
  applicable: (project: string, chapter: string) =>
    read(
      `${root(project)}/personal-experiences/applicable?chapter_id=${encodeURIComponent(identifier(chapter))}`,
      parsePreview,
    ),
  feedback: (project: string, id: string, version: number, effect: Effect) =>
    write(
      "put",
      `${root(project)}/personal-experience-uses/${identifier(id)}/feedback`,
      { expected_version: version, ...effect },
      parseUses,
    ),
  uses: (project: string) =>
    read(`${root(project)}/personal-experience-uses`, parseUses),
  saveGenres: (project: string, expected_version: number, genres: string[]) =>
    write(
      "put",
      `${root(project)}/experience-profile`,
      { expected_version, genres },
      parseProfile,
    ),
  resolve: (
    project: string,
    input: {
      expected_version: number;
      chapter_id: string;
      conflict_key: string;
      keep_id: string;
    },
  ) =>
    write(
      "post",
      `${root(project)}/personal-experience-conflicts/resolve`,
      input,
      parseProfile,
    ),
  homogeneity: (project: string) =>
    read(`${root(project)}/homogeneity`, parseHomogeneity),
};
export type PersonalExperienceClient = typeof personalExperienceClient;
