import { getJson, postJson, putJson } from "../../../api/client";
import { securitySession } from "../../../api/security-session";
import { parseEstimate, type SendEstimate } from "../../usage/api/budget";

export const CHUNK_CHARS = 100_000;

export interface MaterialVersion {
  readonly number: number;
  readonly status: "uploading" | "ready";
  readonly chunk_count: number;
  readonly characters: number;
  readonly counts: {
    readonly volumes: number;
    readonly chapters: number;
    readonly scenes: number;
    readonly segments: number;
    readonly paragraphs: number;
    readonly sentences: number;
    readonly characters: number;
  } | null;
  readonly changes: {
    readonly from_material: number;
    readonly unchanged: number;
    readonly new_or_changed: number;
    readonly removed: number;
  } | null;
}
export interface OutlineChapter {
  readonly volume_index: number;
  readonly volume_title: string;
  readonly chapter_index: number;
  readonly chapter_title: string;
  readonly characters: number;
  readonly segments: readonly { readonly id: string }[];
}
export interface ReferenceWork {
  readonly id: string;
  readonly version: number;
  readonly title: string;
  readonly rights: { readonly declared: boolean; readonly basis: string };
  readonly protected_terms: readonly string[];
  readonly suggested_terms: readonly string[];
  readonly current_material: number | null;
  readonly materials: readonly MaterialVersion[];
  readonly upload: {
    readonly material_number: number;
    readonly chunk_count: number;
    readonly received: readonly number[];
  } | null;
  readonly outline: readonly OutlineChapter[] | null;
}
export interface Evidence {
  readonly key: string;
  readonly segment_id: string;
  readonly chapter_index: number;
  readonly paragraph_index: number;
  readonly sentence_index: number;
  readonly text?: string;
}
export interface SummaryItem {
  readonly ref: string;
  readonly chapter_index: number;
  readonly claim: string;
  readonly kind: "observation" | "hypothesis";
  readonly evidence: readonly Evidence[];
}
export interface ChapterSummary {
  readonly volume_index: number;
  readonly chapter_index: number;
  readonly chapter_title: string;
  readonly coverage: string;
  readonly observations: readonly (SummaryItem & {
    readonly aspect: string;
    readonly reused: boolean;
  })[];
}
export interface Study {
  readonly id: string;
  readonly work_id: string;
  readonly version: number;
  readonly question: string;
  readonly material_number: number;
  readonly status: "ready" | "running" | "paused" | "partial" | "complete";
  readonly last_error: string | null;
  readonly model: { readonly name: string; readonly kind: "local" | "cloud" };
  readonly progress: {
    readonly selected: number;
    readonly analyzed: number;
    readonly reused: number;
    readonly failed: number;
    readonly pending: number;
  };
  readonly coverage: {
    readonly book_segments: number;
    readonly analyzed_segments: number;
    readonly not_selected_segments: number;
    readonly whole_book: boolean;
    readonly label: string;
  };
  readonly missed: readonly {
    readonly segment_id: string;
    readonly label: string;
    readonly status: string;
    readonly error: string | null;
  }[];
  readonly cost: {
    readonly currency: string | null;
    readonly attempts: number;
    readonly upper: string;
    readonly unpriced_attempts: number;
    readonly unsettled_attempts: number;
  };
  readonly summary: {
    readonly book: {
      readonly label: string;
      readonly whole_book: boolean;
      readonly aspects: Readonly<
        Record<
          string,
          {
            readonly count: number;
            readonly chapters: readonly number[];
            readonly items: readonly SummaryItem[];
          }
        >
      >;
    };
    readonly chapters: readonly ChapterSummary[];
  };
}
export interface SegmentView {
  readonly id: string;
  readonly label: string;
  readonly material_number: number;
  readonly sentences: readonly (Evidence & { readonly text: string })[];
}
export interface StudyEstimate {
  readonly next: SendEstimate | null;
  readonly remaining_requests: number;
  readonly remaining_input_tokens_upper: number;
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("范文区数据无法读取。");
  return value as Record<string, unknown>;
}
function identifier(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,100}$/u.test(value))
    throw new Error("范文区标识无效。");
  return value;
}
function require(item: Record<string, unknown>, keys: readonly string[]) {
  for (const key of keys)
    if (!(key in item)) throw new Error("范文区数据无法读取。");
}
export function parseWork(value: unknown): ReferenceWork {
  const item = record(value);
  require(item, [
    "id",
    "version",
    "title",
    "rights",
    "protected_terms",
    "materials",
    "current_material",
  ]);
  if (typeof item.id !== "string" || typeof item.version !== "number")
    throw new Error("范文区数据无法读取。");
  return {
    ...(item as unknown as ReferenceWork),
    suggested_terms: Array.isArray(item.suggested_terms)
      ? (item.suggested_terms as string[])
      : [],
    upload: (item.upload ?? null) as ReferenceWork["upload"],
    outline: (item.outline ?? null) as ReferenceWork["outline"],
  };
}
export function parseStudy(value: unknown): Study {
  const item = record(value);
  require(item, [
    "id",
    "version",
    "status",
    "progress",
    "coverage",
    "missed",
    "cost",
    "summary",
  ]);
  const coverage = record(item.coverage);
  if (
    typeof coverage.label !== "string" ||
    typeof coverage.whole_book !== "boolean"
  )
    throw new Error("范文研究覆盖范围无法读取。");
  return item as unknown as Study;
}
function parseSegment(value: unknown): SegmentView {
  const item = record(value);
  require(item, ["id", "label", "sentences"]);
  return item as unknown as SegmentView;
}
function parseStudyEstimate(value: unknown): StudyEstimate {
  const item = record(value);
  return {
    next: item.next === null ? null : parseEstimate(item.next),
    remaining_requests: Number(item.remaining_requests),
    remaining_input_tokens_upper: Number(item.remaining_input_tokens_upper),
  };
}
function list<T>(value: unknown, decode: (item: unknown) => T): T[] {
  if (!Array.isArray(value)) throw new Error("范文区数据无法读取。");
  return value.map(decode);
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

export async function sha256Hex(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

export function splitChunks(text: string, size = CHUNK_CHARS): string[] {
  const chunks: string[] = [];
  for (let index = 0; index < text.length; index += size)
    chunks.push(text.slice(index, index + size));
  return chunks;
}

export const referenceLibraryClient = {
  listWorks: (project: string) =>
    read(`${root(project)}/reference-works`, (value) => list(value, parseWork)),
  getWork: (project: string, work: string) =>
    read(`${root(project)}/reference-works/${identifier(work)}`, parseWork),
  createWork: (
    project: string,
    input: {
      title: string;
      rights_declared: boolean;
      rights_basis: string;
    },
  ) => write("post", `${root(project)}/reference-works`, input, parseWork),
  setTerms: (
    project: string,
    work: string,
    input: { expected_version: number; terms: string[] },
  ) =>
    write(
      "put",
      `${root(project)}/reference-works/${identifier(work)}/protected-terms`,
      input,
      parseWork,
    ),
  startMaterial: (
    project: string,
    work: string,
    input: {
      expected_version: number;
      chunk_count: number;
      sha256: string;
      characters: number;
    },
  ) =>
    write(
      "post",
      `${root(project)}/reference-works/${identifier(work)}/materials`,
      input,
      parseWork,
    ),
  putChunk: (
    project: string,
    work: string,
    material: number,
    ordinal: number,
    text: string,
  ) =>
    write(
      "put",
      `${root(project)}/reference-works/${identifier(work)}/materials/${material}/chunks/${ordinal}`,
      { text },
      (value) => record(value) as { stored: boolean; received: number[] },
    ),
  finalize: (
    project: string,
    work: string,
    material: number,
    expected_version: number,
  ) =>
    write(
      "post",
      `${root(project)}/reference-works/${identifier(work)}/materials/${material}/finalize`,
      { expected_version },
      parseWork,
    ),
  segment: (project: string, work: string, segment: string) =>
    read(
      `${root(project)}/reference-works/${identifier(work)}/segments/${identifier(segment)}`,
      parseSegment,
    ),
  listStudies: (project: string, work: string) =>
    read(
      `${root(project)}/reference-works/${identifier(work)}/studies`,
      (value) => list(value, parseStudy),
    ),
  createStudy: (
    project: string,
    work: string,
    input: {
      question: string;
      profile_id: string;
      chapter_from: number | null;
      chapter_to: number | null;
      keywords: string[];
    },
  ) =>
    write(
      "post",
      `${root(project)}/reference-works/${identifier(work)}/studies`,
      input,
      parseStudy,
    ),
  estimate: (project: string, study: string, retryFailed = false) =>
    read(
      `${root(project)}/reference-studies/${identifier(study)}/estimate?retry_failed=${retryFailed}`,
      parseStudyEstimate,
    ),
  run: (
    project: string,
    study: string,
    input: {
      expected_version: number;
      cloud_consent: boolean;
      max_segments: number;
      retry_failed: boolean;
    },
  ) =>
    write(
      "post",
      `${root(project)}/reference-studies/${identifier(study)}/run`,
      input,
      parseStudy,
    ),
  pause: (project: string, study: string, expected_version: number) =>
    write(
      "post",
      `${root(project)}/reference-studies/${identifier(study)}/pause`,
      { expected_version },
      parseStudy,
    ),
  rebase: (project: string, study: string, expected_version: number) =>
    write(
      "post",
      `${root(project)}/reference-studies/${identifier(study)}/rebase`,
      { expected_version },
      parseStudy,
    ),
};
export type ReferenceLibraryClient = typeof referenceLibraryClient;
