import {
  parseSceneTarget,
  type SceneGoalSelection,
  type SceneTarget,
} from "./scene-goal";
import { getJson, postJson } from "../../../api/client";
import {
  parseSelectionManifest,
  type SelectionManifest,
} from "./material-selection";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { parseEstimate, type SendEstimate } from "../../usage/api/budget";

/**
 * 章节候选稿（F05 扩展，`chapter_draft`）。作者为一章确认请求数与总字数额度后，
 * 准备只冻结当前已保存版本与写作上下文，不调用模型；每段都是一次单独计量的请求（200–300 字），
 * 失败即停止、不自动重试。前面未采用的段落只作为“本次候选稿”传给下一段，
 * 不会成为事实，也不进入其他任务。采用时核对基线版本，正文手改过则拒绝并保留候选稿。
 * 采用前作者可逐段编辑（保留模型原文，之后的“本次候选稿”与采用都用编辑后的文本）、
 * 丢弃单段（不再发送、不能采用）或恢复已丢弃段；这些操作不调用模型、不写正文、不退还额度。
 */
export type DraftStatus = "ready" | "running" | "failed" | "exhausted";
export type SegmentStatus = "pending" | "adopted" | "discarded" | "merged";
export type SegmentAction =
  | "edit"
  | "discard"
  | "restore"
  | "move_up"
  | "move_down"
  | "split"
  | "merge_next"
  | "reviewed"
  | "rewrite"
  | "cancel_rewrite"
  | "use_suggestion"
  | "dismiss_suggestion";
/** 作者编辑单段时的上限（与服务端一致）。 */
export const MAX_SEGMENT_EDIT_CHARACTERS = 3000;

export interface DraftSegment {
  readonly index: number;
  readonly attempt: number;
  readonly text: string;
  readonly characters: number;
  readonly model: string;
  readonly status: SegmentStatus;
  readonly adopted_revision_id: string | null;
  /** 作者编辑后的文本；`text` 始终是模型原文。 */
  readonly edited_text: string | null;
  readonly edited_characters: number | null;
  readonly needs_review: boolean;
  readonly split_from: number | null;
  readonly suggestion: string | null;
}
/** 作者当前认可的文本：有编辑时用编辑后的文本。 */
export function segmentText(segment: DraftSegment): string {
  return segment.edited_text ?? segment.text;
}
export interface DraftFailure {
  readonly attempt: number;
  readonly error: string;
  readonly evidence: string | null;
  readonly evidence_truncated: boolean;
}
export interface DraftConfirmation {
  readonly idempotency_key: string;
  readonly project_id: string;
  readonly chapter_id: string;
  readonly draft_id: string;
  readonly expected_revision_id: string;
  readonly expected_version: number;
  readonly segment_indexes: readonly number[];
  readonly segment_hashes: readonly string[];
}
export interface DraftReceipt {
  readonly confirmation: DraftConfirmation | null;
  readonly idempotency_key: string;
  readonly segment_indexes: readonly number[];
  readonly revision_id: string;
}
export interface ChapterDraft {
  readonly id: string;
  readonly chapter_id: string;
  readonly project_id: string;
  readonly segment_hashes: readonly string[];
  readonly segment_order: readonly number[];
  readonly source_warning: string | null;
  readonly rewrite_index: number | null;
  readonly rewrite_instruction: string;
  readonly requests: readonly {
    attempt: number;
    preview: string;
    reply: string | null;
  }[];
  readonly version: number;
  readonly status: DraftStatus;
  readonly model_name: string;
  readonly model_kind: "local" | "cloud";
  readonly instruction: string;
  readonly max_segments: number;
  readonly max_output_characters: number;
  readonly attempts: number;
  readonly generated_characters: number;
  readonly remaining_requests: number;
  readonly remaining_characters: number;
  readonly can_send: boolean;
  readonly base_revision_id: string;
  readonly current_revision_id: string;
  readonly included_sources: readonly string[];
  readonly omitted_sources: readonly string[];
  readonly method_notes?: readonly string[];
  readonly segments: readonly DraftSegment[];
  readonly failures: readonly DraftFailure[];
  readonly receipts: readonly DraftReceipt[];
  readonly last_error: string | null;
  readonly writing_job_id: string | null;
  readonly next_request_preview: string;
  /** P1-04：准备时冻结的选材清单；旧稿为 null（未记录）。 */
  readonly selection?: SelectionManifest | null;
  /** P1-03：准备时冻结的本步目标；旧稿为 null。 */
  readonly scene_target?: SceneTarget | null;
}
export interface DraftSummary {
  readonly id: string;
  readonly status: DraftStatus;
  readonly segments: number;
  readonly adopted: number;
  readonly discarded: number;
  readonly edited: number;
}
export interface DraftPreparation {
  readonly profileId: string;
  readonly instruction: string;
  readonly maxSegments: number;
  readonly maxOutputCharacters: number;
  readonly writingJobId?: string;
  readonly sceneGoal?: SceneGoalSelection | null;
}

export class ChapterDraftError extends Error {
  public readonly code: string;
  public constructor(message: string, code = "NETWORK") {
    super(message);
    this.name = "ChapterDraftError";
    this.code = code;
  }
}

function invalid(): never {
  throw new ChapterDraftError(
    "章节候选稿数据无法安全读取，请刷新。",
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
function hash(value: unknown): string {
  const result = str(value);
  if (!/^[a-f0-9]{64}$/u.test(result)) invalid();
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
function oneOf<T extends string>(options: readonly T[]) {
  return (value: unknown): T => {
    const result = str(value);
    if (!options.includes(result as T)) invalid();
    return result as T;
  };
}
const status = oneOf<DraftStatus>(["ready", "running", "failed", "exhausted"]);
const segmentStatus = oneOf<SegmentStatus>([
  "pending",
  "adopted",
  "discarded",
  "merged",
]);
const kind = oneOf<"local" | "cloud">(["local", "cloud"]);

export function parseDraft(value: unknown, chapterId: string): ChapterDraft {
  const item = obj(value);
  if (item.chapter_id !== chapterId) invalid();
  const model = obj(item.model);
  const segments = list(item.segments, (raw): DraftSegment => {
    const segment = obj(raw);
    return {
      index: int(segment.index),
      attempt: int(segment.attempt),
      text: str(segment.text),
      characters: int(segment.characters),
      model: str(segment.model),
      status: segmentStatus(segment.status),
      adopted_revision_id: nullable(segment.adopted_revision_id, id),
      edited_text: nullable(segment.edited_text, str),
      edited_characters: nullable(segment.edited_characters, int),
      needs_review: bool(segment.needs_review),
      split_from: nullable(segment.split_from, int),
      suggestion: nullable(segment.suggestion, str),
    };
  });
  // Segment indexes are positions; anything else could adopt the wrong text.
  if (segments.some((segment, index) => segment.index !== index)) invalid();
  const hashes = list(item.segment_hashes, hash);
  const order = list(item.segment_order, int);
  if (
    hashes.length !== segments.length ||
    order.length !== segments.length ||
    new Set(order).size !== order.length ||
    order.some((i) => i >= segments.length)
  )
    invalid();
  const context = str(item.request_context);
  const pendingRewrite = nullable(item.rewrite_index, int);
  if (pendingRewrite !== null && segments[pendingRewrite]?.status !== "pending")
    invalid();
  return {
    id: id(item.id),
    chapter_id: id(item.chapter_id),
    project_id: id(item.project_id),
    segment_hashes: hashes,
    segment_order: order,
    source_warning: nullable(item.source_warning ?? null, str),
    rewrite_index: pendingRewrite,
    rewrite_instruction: str(item.rewrite_instruction),
    requests: list(item.requests, (raw) => {
      const request = obj(raw);
      return {
        attempt: int(request.attempt),
        reply: nullable(request.reply, str),
        preview: list(request.messages, (entry) => {
          const message = obj(entry);
          return (
            "[" +
            str(message.role) +
            "]\n" +
            (message.content === null ? context : str(message.content))
          );
        }).join("\n\n"),
      };
    }),
    version: int(item.version),
    status: status(item.status),
    model_name: str(model.name),
    model_kind: kind(model.kind),
    instruction: str(item.instruction),
    max_segments: int(item.max_segments),
    max_output_characters: int(item.max_output_characters),
    attempts: int(item.attempts),
    generated_characters: int(item.generated_characters),
    remaining_requests: int(item.remaining_requests),
    remaining_characters: int(item.remaining_characters),
    can_send: bool(item.can_send),
    base_revision_id: id(item.base_revision_id),
    current_revision_id: id(item.current_revision_id),
    included_sources: list(item.included_sources, str),
    omitted_sources: list(item.omitted_sources, str),
    ...(item.selection == null
      ? {}
      : { selection: parseSelectionManifest(item.selection) }),
    ...(item.method_notes === undefined
      ? {}
      : { method_notes: list(item.method_notes, str) }),
    segments,
    failures: list(item.failures, (raw): DraftFailure => {
      const failure = obj(raw);
      return {
        attempt: int(failure.attempt),
        error: str(failure.error),
        evidence: nullable(failure.evidence, str),
        evidence_truncated: bool(failure.evidence_truncated),
      };
    }),
    receipts: list(item.receipts, (raw): DraftReceipt => {
      const receipt = obj(raw);
      return {
        idempotency_key: str(receipt.idempotency_key),
        segment_indexes: list(receipt.segment_indexes, int),
        revision_id: id(receipt.revision_id),
        confirmation: nullable(receipt.confirmation, (raw) => {
          const c = obj(raw);
          return {
            idempotency_key: id(c.idempotency_key),
            project_id: id(c.project_id),
            chapter_id: id(c.chapter_id),
            draft_id: id(c.draft_id),
            expected_revision_id: id(c.expected_revision_id),
            expected_version: int(c.expected_version),
            segment_indexes: list(c.segment_indexes, int),
            segment_hashes: list(c.segment_hashes, hash),
          };
        }),
      };
    }),
    last_error: nullable(item.last_error, str),
    writing_job_id: nullable(item.writing_job_id, id),
    next_request_preview: str(item.next_request_preview),
    ...(item.scene_target === undefined
      ? {}
      : { scene_target: parseSceneTarget(item.scene_target, invalid) }),
  };
}

const MESSAGES: Record<string, string> = {
  CSRF_TOKEN_INVALID:
    "浏览器会话已变化，本次请求已拒绝。请核对最新候选稿，再次确认操作。",
  AI_WORKFLOW_SCHEMA_REQUIRED:
    "需要先“备份并启用 AI 协作”（数据库升级）后才能使用章节候选稿；写作不受影响。",
  AI_SERVICE_UNAVAILABLE: "章节候选稿暂不可用；写作不受影响。",
  CHAPTER_DRAFT_STALE:
    "正文、前文或引用事实发生变化，或旧稿来源无法核实。候选稿已保留供比较，请重新准备。",
  CHAPTER_DRAFT_CONFLICT: "候选稿已变化，请对照最新内容，重新选择或编辑。",
  CHAPTER_DRAFT_QUOTA_EXHAUSTED: "本候选稿的请求次数或字数额度已用完。",
  CHAPTER_DRAFT_INVALID:
    "请核对段落顺序、拆分位置和长度。每段最多 3000 字，拆分后两段都要有内容。",
  CHAPTER_DRAFT_NOT_FOUND: "该候选稿已不存在，请刷新。",
  CHAPTER_DRAFT_CONSENT_REQUIRED:
    "这是云端模型：请先勾选同意发送本章上下文与候选稿。",
  AI_WORKFLOW_CONFLICT:
    "跨章任务额度已用完或任务状态不允许发送；没有发出请求。",
  AI_REQUIRED_METHODS_OVERFLOW:
    "必用方法无法完整放入上下文，尚未发送。请在章节规划中减少必用项，保存后重新准备。",
  AI_CONTEXT_CHANGED: "准备期间正文发生变化，请保存后重新准备。",
  AI_SCENE_GOAL_CHANGED:
    "本步目标场景已修改或删除。请重新读取规划，核对新目标后再准备。",
  AI_BUDGET_REFUSED:
    "按你设定的严格预算，本次没有发送，也没有记录用量。可调整预算后重新预估。",
  MODEL_PROFILE_NOT_FOUND: "该模型配置已不存在，请重新选择模型。",
  AI_SELECTION_BUDGET_CONFLICT:
    "本场必需或固定的选材放不进上下文预算，尚未发送。请把本场拆为两个场景分别准备，或取消部分固定、排除不需要的资料。",
  AI_SELECTION_SECRET_LEAK:
    "有尚未向读者披露、本场人物也不知道的秘密会经由其他资料进入请求，已拒绝准备。请排除该来源或改用不含秘密的片段。",
  AI_SELECTION_BLOCKED:
    "本章固定的选材不能用于这次请求（例如在本场时点之后或已撤销），请取消固定后重新准备。",
  AI_SELECTION_CHANGED:
    "准备之后，选材所依据的记录已修改，尚未发送。请重新准备候选稿。",
};

export function chapterDraftError(error: unknown): ChapterDraftError {
  if (error instanceof ChapterDraftError) return error;
  if (error instanceof ApiError) {
    if (error.status === 401 || error.code === "CSRF_TOKEN_INVALID")
      securitySession.clear();
    return new ChapterDraftError(
      MESSAGES[error.code] ??
        (error.status >= 500
          ? "模型服务暂不可用，本段已记为失败并停止；正文未改变，可在额度内手动重试。"
          : "候选稿请求失败；正文未改变。"),
      error.code,
    );
  }
  return new ChapterDraftError(
    "连接中断，操作结果尚未确认。请核对候选稿和正文后再操作。",
  );
}

async function request<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    throw chapterDraftError(error);
  }
}
async function csrf(): Promise<{ headers: Record<string, string> }> {
  const session = await securitySession.getValidSession();
  return { headers: { "X-CSRF-Token": session.csrfToken } };
}
function base(chapterId: string): string {
  return `chapters/${id(chapterId)}/ai/drafts`;
}

export function confirmSegments(
  draft: ChapterDraft,
  key: string,
  selected: readonly number[],
): DraftConfirmation {
  const indexes = draft.segment_order.filter(
    (i) => selected.includes(i) && draft.segments[i].status === "pending",
  );
  if (!indexes.length || indexes.length !== selected.length) invalid();
  return {
    idempotency_key: key,
    project_id: draft.project_id,
    chapter_id: draft.chapter_id,
    draft_id: draft.id,
    expected_revision_id: draft.current_revision_id,
    expected_version: draft.version,
    segment_indexes: indexes,
    segment_hashes: indexes.map((i) => draft.segment_hashes[i]),
  };
}

export const chapterDraftClient = {
  list: (chapterId: string) =>
    request(() =>
      getJson(base(chapterId), (value) =>
        list(obj(value).items, (raw): DraftSummary => {
          const item = obj(raw);
          return {
            id: id(item.id),
            status: status(item.status),
            segments: int(item.segments),
            adopted: int(item.adopted),
            discarded: int(item.discarded ?? 0),
            edited: int(item.edited ?? 0),
          };
        }),
      ),
    ),
  get: (chapterId: string, draftId: string) =>
    request(() =>
      getJson(`${base(chapterId)}/${id(draftId)}`, (value) =>
        parseDraft(value, chapterId),
      ),
    ),
  prepare: (chapterId: string, input: DraftPreparation) =>
    request(async () =>
      postJson(
        base(chapterId),
        {
          profile_id: id(input.profileId),
          instruction: input.instruction,
          max_segments: input.maxSegments,
          max_output_characters: input.maxOutputCharacters,
          ...(input.writingJobId ? { writing_job_id: input.writingJobId } : {}),
          ...(input.sceneGoal ? input.sceneGoal : {}),
        },
        (value) => parseDraft(value, chapterId),
        await csrf(),
      ),
    ),
  estimate: (chapterId: string, draftId: string): Promise<SendEstimate> =>
    request(() =>
      getJson(`${base(chapterId)}/${id(draftId)}/estimate`, parseEstimate),
    ),
  send: (
    chapterId: string,
    draft: ChapterDraft,
    segments: number,
    cloudConsent: boolean,
  ) =>
    request(async () =>
      postJson(
        `${base(chapterId)}/${id(draft.id)}/send`,
        {
          expected_version: draft.version,
          cloud_consent: cloudConsent,
          segments,
        },
        (value) => parseDraft(value, chapterId),
        await csrf(),
      ),
    ),
  adopt: (chapterId: string, confirmation: DraftConfirmation) =>
    request(async () =>
      postJson(
        `${base(chapterId)}/${id(confirmation.draft_id)}/adopt`,
        confirmation,
        (value) => parseDraft(value, chapterId),
        await csrf(),
      ),
    ),
  /** 编辑、丢弃或恢复单段：不调用模型，不写正文。 */
  changeSegment: (
    chapterId: string,
    draft: ChapterDraft,
    index: number,
    action: SegmentAction,
    text?: string,
    splitAt?: number,
  ) =>
    request(async () =>
      postJson(
        `${base(chapterId)}/${id(draft.id)}/segments/${int(index)}`,
        { expected_version: draft.version, action, text, split_at: splitAt },
        (value) => parseDraft(value, chapterId),
        await csrf(),
      ),
    ),
};
export type ChapterDraftClient = typeof chapterDraftClient;
