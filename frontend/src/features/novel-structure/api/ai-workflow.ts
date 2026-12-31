import { parseSceneTarget, type SceneTarget } from "./scene-goal";
import { getJson, postJson, putJson } from "../../../api/client";
import {
  parseSelectionManifest,
  type SelectionManifest,
} from "./material-selection";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { isManuscript } from "./content";
import { AIWritingError, type AIOperation } from "./ai-writing";

export interface ModelProfile {
  readonly id: string;
  readonly name: string;
  readonly kind: "local" | "cloud";
  readonly base_url: string;
  readonly model: string;
  readonly max_output_tokens: number;
  readonly has_key: boolean;
  /** C-4：嵌入模型只用于作者确认的语义索引；省略即对话/生成模型。 */
  readonly purpose?: "embedding";
}
export interface ModelInput {
  readonly name: string;
  readonly kind: "local" | "cloud";
  readonly base_url: string;
  readonly model: string;
  readonly max_output_tokens: number;
  readonly api_key?: string;
  readonly clear_key?: boolean;
  readonly purpose?: "chat" | "embedding";
}
/** 作者对候选的不可变修改版本；原始模型候选保持不变。 */
export interface CandidateEdit {
  readonly edit_id: string;
  readonly candidate_id: string;
  readonly sequence: number;
  readonly parent_edit_id: string | null;
  readonly text: string;
  readonly character_count: number;
  /** 保存这次修改时服务器上的正文版本；采用时正文必须仍是该版本。 */
  readonly base_revision_id: string;
  readonly base_version: number;
  readonly created_at: string;
  readonly source: "author";
}
export interface WorkflowCandidate {
  readonly candidate_id: string;
  readonly sequence: number;
  readonly text: string;
  readonly model: string;
  readonly character_count: number;
  readonly status: "pending" | "adopted" | "discarded";
  readonly adopted_revision_id: string | null;
  readonly adopted_version: number | null;
  readonly latest_edit: CandidateEdit | null;
  readonly edit_count: number;
  readonly adopted_edit_id: string | null;
}
export interface WorkflowContextSource {
  readonly source: string;
  readonly references: readonly (readonly [string, string])[];
  readonly text: string;
  readonly reason: string;
  readonly omitted_reason: string | null;
  readonly truncated: boolean;
}
export const rewriteModes = {
  polish: "等长润色",
  expand: "扩写细节",
  compress: "压缩选区",
  directed: "按要求修订",
} as const;
export type RewriteMode = keyof typeof rewriteModes;
export interface RewriteSettings {
  readonly rewrite_mode?: RewriteMode | null;
  readonly protected_text?: string;
}
export interface WorkflowRun extends RewriteSettings {
  readonly model_snapshot: ModelProfile | null;
  readonly run_id: string;
  readonly chapter_id: string;
  readonly operation: AIOperation;
  readonly status:
    "ready" | "generating" | "paused" | "interrupted" | "completed";
  readonly base_revision_id: string;
  readonly base_version: number;
  readonly current_revision_id: string;
  readonly current_version: number;
  readonly instruction: string;
  readonly selected_text: string;
  readonly profile_id: string | null;
  readonly max_steps: number;
  readonly max_output_characters: number;
  readonly generated_steps: number;
  readonly generated_characters: number;
  readonly context: {
    readonly text: string;
    readonly sha256: string;
    readonly manifest: {
      readonly included_sources: readonly string[];
      readonly omitted_sources: readonly string[];
      readonly truncated: boolean;
      readonly character_count: number;
      readonly sources: readonly WorkflowContextSource[];
      /** P1-04：冻结的选材清单；旧任务为 null（未记录）。 */
      readonly selection?: SelectionManifest | null;
    };
  };
  readonly candidates: readonly WorkflowCandidate[];
  readonly last_error: string | null;
  /** P1-03：本任务冻结的本步目标；旧任务为 null。 */
  readonly scene_target?: SceneTarget | null;
}
export interface RunInput extends RewriteSettings {
  readonly operation: AIOperation;
  readonly instruction: string;
  readonly profile_id: string;
  readonly selected_text: string;
  readonly selection_start: number | null;
  readonly selection_end: number | null;
  readonly max_steps: number;
  readonly max_output_characters: number;
  readonly scene_id?: string;
  readonly scene_version?: string;
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function integer(value: unknown, minimum = 0): value is number {
  return (
    typeof value === "number" && Number.isSafeInteger(value) && value >= minimum
  );
}
function identifier(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9_-]{1,80}$/u.test(value);
}
function strings(value: unknown): value is string[] {
  return (
    Array.isArray(value) &&
    value.every((item: unknown) => typeof item === "string")
  );
}
function invalid(): never {
  throw new AIWritingError("AI协作数据无法安全读取，请刷新后重试。");
}
export function parseModelProfile(value: unknown): ModelProfile {
  if (
    !record(value) ||
    !identifier(value.id) ||
    typeof value.name !== "string" ||
    !["local", "cloud"].includes(String(value.kind)) ||
    typeof value.base_url !== "string" ||
    typeof value.model !== "string" ||
    !integer(value.max_output_tokens, 1) ||
    typeof value.has_key !== "boolean" ||
    Object.hasOwn(value, "api_key") ||
    (value.purpose !== undefined &&
      value.purpose !== "chat" &&
      value.purpose !== "embedding")
  )
    invalid();
  return {
    ...(value.purpose === "embedding" ? { purpose: "embedding" as const } : {}),
    id: value.id,
    name: value.name,
    kind: value.kind as ModelProfile["kind"],
    base_url: value.base_url,
    model: value.model,
    max_output_tokens: value.max_output_tokens,
    has_key: value.has_key,
  };
}
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/u;
function parseEdit(value: unknown, candidateId: string): CandidateEdit {
  if (
    !record(value) ||
    typeof value.edit_id !== "string" ||
    !UUID.test(value.edit_id) ||
    value.candidate_id !== candidateId ||
    !integer(value.sequence, 1) ||
    value.sequence > 50 ||
    !(
      value.parent_edit_id === null ||
      (typeof value.parent_edit_id === "string" &&
        UUID.test(value.parent_edit_id))
    ) ||
    !isManuscript(value.text) ||
    !value.text.trim() ||
    !integer(value.character_count, 1) ||
    !identifier(value.base_revision_id) ||
    !integer(value.base_version, 1) ||
    typeof value.created_at !== "string" ||
    value.source !== "author"
  )
    invalid();
  return {
    edit_id: value.edit_id,
    candidate_id: candidateId,
    sequence: value.sequence,
    parent_edit_id: value.parent_edit_id,
    text: value.text,
    character_count: value.character_count,
    base_revision_id: value.base_revision_id,
    base_version: value.base_version,
    created_at: value.created_at,
    source: "author",
  };
}
function parseCandidate(
  value: unknown,
  rewrite: boolean,
  limit: number,
): WorkflowCandidate {
  if (
    !record(value) ||
    !identifier(value.candidate_id) ||
    !integer(value.sequence, 1) ||
    !isManuscript(value.text) ||
    !value.text.trim() ||
    typeof value.model !== "string" ||
    !integer(value.character_count, rewrite ? 1 : 200) ||
    value.character_count > (rewrite ? limit : 300) ||
    !["pending", "adopted", "discarded"].includes(String(value.status)) ||
    !(
      value.adopted_revision_id === null ||
      identifier(value.adopted_revision_id)
    ) ||
    !(value.adopted_version === null || integer(value.adopted_version, 1)) ||
    !integer(value.edit_count ?? 0) ||
    !(
      value.adopted_edit_id === null ||
      value.adopted_edit_id === undefined ||
      (typeof value.adopted_edit_id === "string" &&
        UUID.test(value.adopted_edit_id))
    )
  )
    invalid();
  const latestEdit =
    value.latest_edit === null || value.latest_edit === undefined
      ? null
      : parseEdit(value.latest_edit, value.candidate_id);
  return {
    candidate_id: value.candidate_id,
    sequence: value.sequence,
    text: value.text,
    model: value.model,
    character_count: value.character_count,
    status: value.status as WorkflowCandidate["status"],
    adopted_revision_id: value.adopted_revision_id,
    adopted_version: value.adopted_version,
    latest_edit: latestEdit,
    edit_count: (value.edit_count as number | undefined) ?? 0,
    adopted_edit_id: value.adopted_edit_id ?? null,
  };
}
function parseContextSource(value: unknown): WorkflowContextSource {
  if (
    !record(value) ||
    typeof value.source !== "string" ||
    !Array.isArray(value.references) ||
    typeof value.text !== "string" ||
    typeof value.reason !== "string" ||
    !(
      value.omitted_reason === null || typeof value.omitted_reason === "string"
    ) ||
    typeof value.truncated !== "boolean"
  )
    invalid();
  const references = value.references.map(
    (reference: unknown): readonly [string, string] => {
      if (
        !Array.isArray(reference) ||
        reference.length !== 2 ||
        !identifier(reference[0]) ||
        !identifier(reference[1])
      )
        invalid();
      return [reference[0], reference[1]];
    },
  );
  return {
    source: value.source,
    references,
    text: value.text,
    reason: value.reason,
    omitted_reason: value.omitted_reason,
    truncated: value.truncated,
  };
}
export function parseWorkflowRun(
  value: unknown,
  chapterId: string,
): WorkflowRun {
  if (
    !record(value) ||
    !identifier(value.run_id) ||
    value.chapter_id !== chapterId ||
    !["continue", "rewrite"].includes(String(value.operation)) ||
    !["ready", "generating", "paused", "interrupted", "completed"].includes(
      String(value.status),
    ) ||
    !identifier(value.base_revision_id) ||
    !integer(value.base_version, 1) ||
    !identifier(value.current_revision_id) ||
    !integer(value.current_version, 1) ||
    typeof value.instruction !== "string" ||
    !isManuscript(value.selected_text) ||
    (value.operation === "rewrite" && !value.selected_text.trim()) ||
    !(value.profile_id === null || identifier(value.profile_id)) ||
    !integer(value.max_steps, 1) ||
    value.max_steps > 10 ||
    (value.rewrite_mode != null &&
      (typeof value.rewrite_mode !== "string" ||
        !Object.hasOwn(rewriteModes, value.rewrite_mode))) ||
    (value.protected_text !== undefined &&
      typeof value.protected_text !== "string") ||
    !integer(
      value.max_output_characters,
      value.operation === "rewrite" ? 1 : 200,
    ) ||
    value.max_output_characters > 3000 ||
    !integer(value.generated_steps) ||
    !integer(value.generated_characters) ||
    !record(value.context) ||
    typeof value.context.text !== "string" ||
    typeof value.context.sha256 !== "string" ||
    !/^[a-f0-9]{64}$/u.test(value.context.sha256) ||
    !record(value.context.manifest) ||
    !strings(value.context.manifest.included_sources) ||
    !strings(value.context.manifest.omitted_sources) ||
    typeof value.context.manifest.truncated !== "boolean" ||
    !integer(value.context.manifest.character_count) ||
    !Array.isArray(value.context.manifest.sources) ||
    !Array.isArray(value.candidates) ||
    !(value.last_error === null || typeof value.last_error === "string")
  )
    invalid();
  return {
    model_snapshot:
      value.model_snapshot === null || value.model_snapshot === undefined
        ? null
        : parseModelProfile(
            record(value.model_snapshot)
              ? { ...value.model_snapshot, has_key: false }
              : null,
          ),
    run_id: value.run_id,
    chapter_id: chapterId,
    operation: value.operation as AIOperation,
    status: value.status as WorkflowRun["status"],
    base_revision_id: value.base_revision_id,
    base_version: value.base_version,
    current_revision_id: value.current_revision_id,
    current_version: value.current_version,
    instruction: value.instruction,
    selected_text: value.selected_text,
    profile_id: value.profile_id,
    max_steps: value.max_steps,
    max_output_characters: value.max_output_characters,
    generated_steps: value.generated_steps,
    generated_characters: value.generated_characters,
    context: {
      text: value.context.text,
      sha256: value.context.sha256,
      manifest: {
        included_sources: value.context.manifest.included_sources,
        omitted_sources: value.context.manifest.omitted_sources,
        truncated: value.context.manifest.truncated,
        character_count: value.context.manifest.character_count,
        sources: value.context.manifest.sources.map(parseContextSource),
        ...(value.context.manifest.selection == null
          ? {}
          : {
              selection: parseSelectionManifest(
                value.context.manifest.selection,
              ),
            }),
      },
    },
    ...(value.rewrite_mode
      ? { rewrite_mode: value.rewrite_mode as RewriteMode }
      : {}),
    ...(value.protected_text ? { protected_text: value.protected_text } : {}),
    candidates: value.candidates.map((item) =>
      parseCandidate(
        item,
        value.operation === "rewrite",
        value.max_output_characters as number,
      ),
    ),
    last_error: value.last_error,
    ...(value.scene_target === undefined
      ? {}
      : { scene_target: parseSceneTarget(value.scene_target, invalid) }),
  };
}
const WORKFLOW_ERRORS: Record<string, string> = {
  AI_PROVIDER_NOT_CONFIGURED: "模型尚未配置，请添加模型后重新准备任务。",
  AI_PROVIDER_CONFIG_INVALID:
    "模型配置无效，请检查服务地址和模型名称，修改后重新准备任务。",
  AI_PROVIDER_AUTH_FAILED:
    "模型服务拒绝了 API Key，请编辑模型并重新保存有效密钥后手动恢复任务。",
  AI_PROVIDER_ACCESS_DENIED:
    "当前 API Key 没有访问该模型的权限，请检查服务商的模型权限。",
  AI_PROVIDER_PAYMENT_REQUIRED:
    "模型账户余额不足，请在服务商处检查余额后手动恢复任务。",
  AI_PROVIDER_RATE_LIMITED:
    "模型服务提示请求过于频繁，请稍后手动恢复任务；应用不会自动重发请求。",
  AI_PROVIDER_ENDPOINT_INVALID:
    "模型服务地址或模型名称不可用，请检查配置，修改后重新准备任务。",
  AI_PROVIDER_REQUEST_REJECTED:
    "模型服务拒绝了请求参数，请检查模型名称和输出 Token 上限，修改后重新准备任务。",
  AI_PROVIDER_UNAVAILABLE:
    "未能连接模型服务，或服务暂时不可用，请检查网络和服务地址后手动恢复任务。",
  AI_PROVIDER_INVALID_RESPONSE:
    "模型返回了无法读取的候选，请检查模型是否支持文本输出后手动恢复任务。",
  AI_PROVIDER_TIMEOUT:
    "等待模型回复超时，任务已保留；请确认服务商请求状态后手动恢复，避免重复费用。",
  AI_REWRITE_INVALID:
    "改写超出本次字数上限，或保护片段被改动。请缩小选区、调整要求或检查修改稿。",
  AI_OUTPUT_LENGTH_INVALID:
    "模型已返回内容，但未满足本段 200–300 字要求。请调整创作要求后重新准备任务。",
  MODEL_CREDENTIAL_UNAVAILABLE:
    "无法读取本机保存的 API Key，请使用启动应用的 Windows 账户编辑模型并重新保存密钥。",
  MODEL_CONFIGURATION_UNAVAILABLE:
    "无法读取本机模型配置，请检查应用启动窗口后重试。",
  AI_WORKFLOW_CONFLICT:
    "任务状态或模型配置已变化，请刷新确认；修改模型配置后需要重新准备任务。",
  AI_REQUIRED_METHODS_OVERFLOW:
    "必用方法无法完整放入上下文，尚未发送。请在章节规划中减少必用项，保存后重新准备。",
  AI_CONTEXT_CHANGED: "正文或上下文已变化，请为最新正文重新准备任务。",
  AI_SCENE_GOAL_CHANGED:
    "本步目标场景已修改或删除。请重新读取规划，核对新目标后再准备。",
  AI_BUDGET_REFUSED:
    "按保守预估，本次发送可能超出你设定的严格预算，已拒绝发送，未调用模型、未计费。可调整预算或价格后再确认发送。",
  AI_RECALL_PINS_INVALID:
    "本章召回设置里有固定事实已失效（来源正文修改、未确认或不在本章之前）或超出召回预算。请在“准备”中调整依据后再准备任务；未调用模型。",
  AI_SELECTION_BUDGET_CONFLICT:
    "本场必需或固定的选材放不进上下文预算，尚未发送。请把本场拆为两个场景分别准备，或取消部分固定、排除不需要的资料。",
  AI_SELECTION_SECRET_LEAK:
    "有尚未向读者披露、本场人物也不知道的秘密会经由其他资料（如设定或章节摘要）进入请求，已拒绝准备。请在选材清单中排除该来源或改用不含秘密的片段。",
  AI_SELECTION_BLOCKED:
    "本章固定的选材不能用于这次请求（例如在本场时点之后或已撤销），请取消固定后重新准备。",
  AI_SELECTION_CHANGED:
    "准备之后，选材所依据的人物认知、处境、事件或伏笔已修改，尚未发送。请重新准备任务。",
  AI_CANDIDATE_EDIT_INVALID:
    "修改未保存：修改后的文本须有改动，且为 1–3000 个非空白字符；每个候选最多保存 50 版。",
};
const PERSISTED_FAILURES: Record<string, string> = {
  AIProviderNotConfigured: "AI_PROVIDER_NOT_CONFIGURED",
  AIProviderConfigurationInvalid: "AI_PROVIDER_CONFIG_INVALID",
  AIProviderAuthFailed: "AI_PROVIDER_AUTH_FAILED",
  AIProviderAccessDenied: "AI_PROVIDER_ACCESS_DENIED",
  AIProviderPaymentRequired: "AI_PROVIDER_PAYMENT_REQUIRED",
  AIProviderRateLimited: "AI_PROVIDER_RATE_LIMITED",
  AIProviderEndpointInvalid: "AI_PROVIDER_ENDPOINT_INVALID",
  AIProviderRequestRejected: "AI_PROVIDER_REQUEST_REJECTED",
  AIProviderUnavailable: "AI_PROVIDER_UNAVAILABLE",
  AIProviderInvalidResponse: "AI_PROVIDER_INVALID_RESPONSE",
  AIProviderTimeout: "AI_PROVIDER_TIMEOUT",
  WorkflowOutputInvalid: "AI_OUTPUT_LENGTH_INVALID",
  RewriteOutputInvalid: "AI_REWRITE_INVALID",
  ModelCredentialUnavailable: "MODEL_CREDENTIAL_UNAVAILABLE",
  ModelConfigurationUnavailable: "MODEL_CONFIGURATION_UNAVAILABLE",
  BudgetRefused: "AI_BUDGET_REFUSED",
};
export function workflowFailureMessage(code: string): string {
  return (
    WORKFLOW_ERRORS[PERSISTED_FAILURES[code] ?? code] ??
    "上次生成未完成，请检查模型设置并手动恢复任务；不会自动重新调用模型。"
  );
}

async function request<T>(
  action: () => Promise<{ data: T }>,
  context: "workflow" | "model" = "workflow",
): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    if (error instanceof ApiError) {
      if ([401, 403].includes(error.status)) securitySession.clear();
      if (error.code === "INVALID_RESPONSE") invalid();
      if (error.code === "AI_WORKFLOW_SCHEMA_REQUIRED")
        throw new AIWritingError(
          "当前数据库需要升级后才能使用 AI 协作。请点击“备份并启用 AI 协作”；手动写作仍可使用。",
          error.code,
        );
      if (error.code === "AI_WORKFLOW_UPGRADE_FAILED")
        throw new AIWritingError(
          "AI 协作启用未完成，请保留本机数据和备份，点击“备份并启用 AI 协作”重试；若仍失败，请联系维护者。手动写作仍可使用。",
          error.code,
        );
      if (error.code === "AI_WORKFLOW_UPGRADE_UNSUPPORTED")
        throw new AIWritingError(
          "当前数据库状态不支持自动启用，请保留数据并联系维护者；手动写作仍可使用。",
          error.code,
        );
      if (error.code === "AI_WORKFLOW_UPGRADE_BUSY")
        throw new AIWritingError(
          "数据库正在处理其他写入或启用请求，请等待完成后点击“备份并启用 AI 协作”重试；手动写作仍可使用。",
          error.code,
        );
      if (context === "model") {
        const modelErrors: Record<string, string> = {
          MODEL_CREDENTIAL_UNAVAILABLE:
            "Windows 密钥保护失败，未能保存模型密钥。请确认使用启动应用的同一个 Windows 账户后重试。",
          MODEL_CONFIGURATION_UNAVAILABLE:
            "本机模型配置无法读写，请检查应用启动窗口的错误提示后重试。",
          INVALID_MODEL_PROFILE:
            "模型配置无效，请检查服务位置、完整服务地址、模型名称和输出上限。",
        };
        if (modelErrors[error.code])
          throw new AIWritingError(modelErrors[error.code], error.code);
        if ([401, 403].includes(error.status))
          throw new AIWritingError(
            "页面会话已失效，请刷新页面后重新保存模型配置。",
            error.code,
          );
      }
      if (WORKFLOW_ERRORS[error.code])
        throw new AIWritingError(
          WORKFLOW_ERRORS[error.code] +
            ((error.code.startsWith("AI_SELECTION_") ||
              error.code === "AI_RECALL_PINS_INVALID") &&
            error.suggestedAction
              ? `（${error.suggestedAction}）`
              : ""),
          error.code,
        );
      const messages: Record<number, string> = {
        401: "页面会话已失效，请刷新页面后重新确认发送。",
        403: "当前页面无法发送请求，请刷新应用页面后重新确认发送。",
        404: "任务、模型或章节已不存在，请刷新。",
        409: "任务状态或正文已变化，请重新加载；旧候选不会覆盖正文。",
        412: "正文版本已变化，请重新生成候选。",
        422: "请检查模型地址、选区与生成预算。",
        502: "模型未返回合格的候选，请检查服务或调整要求后手动重试。",
        503: "模型尚未配置或暂时不可用，请检查模型设置。",
        504: "模型请求超时，任务已保留，请手动恢复。",
      };
      throw new AIWritingError(
        messages[error.status] ?? "操作未完成，已保存内容不会被覆盖，请重试。",
        error.code,
      );
    }
    throw error instanceof AIWritingError
      ? error
      : new AIWritingError(
          context === "model"
            ? "无法连接本机服务，未能确认模型配置是否保存。请重新运行“启动 AI 网文助手.cmd”，保持启动窗口开启，再刷新页面确认保存结果。"
            : "连接中断，任务仍保存在本地；请刷新确认状态。",
          "NETWORK_ERROR",
        );
  }
}
async function mutate<T>(
  path: string,
  body: unknown,
  decode: (value: unknown) => T,
  method: "POST" | "PUT" = "POST",
  headers?: Record<string, string>,
  context: "workflow" | "model" = "workflow",
) {
  return request(async () => {
    const proof = await securitySession.getValidSession();
    const call = method === "POST" ? postJson : putJson;
    return call(path, body, decode, {
      headers: { "X-CSRF-Token": proof.csrfToken, ...headers },
    });
  }, context);
}
function runPath(chapterId: string, runId?: string) {
  if (!identifier(chapterId) || (runId !== undefined && !identifier(runId)))
    invalid();
  return `chapters/${chapterId}/ai/runs${runId === undefined ? "" : `/${runId}`}`;
}
export const aiWorkflowClient = {
  upgrade: () =>
    mutate("ai/workflow-setup/upgrade", { confirm_backup: true }, (value) => {
      if (!record(value) || value.status !== "ready") invalid();
    }),
  models: () =>
    request(
      () =>
        getJson("ai/models", (value) => {
          if (!record(value) || !Array.isArray(value.items)) invalid();
          return value.items.map(parseModelProfile);
        }),
      "model",
    ),
  saveModel: (input: ModelInput, id?: string) => {
    if (id !== undefined && !identifier(id)) invalid();
    return mutate(
      id ? `ai/models/${id}` : "ai/models",
      input,
      parseModelProfile,
      id ? "PUT" : "POST",
      undefined,
      "model",
    );
  },
  list: (chapterId: string) =>
    request(() =>
      getJson(runPath(chapterId), (value) => {
        if (!Array.isArray(value)) invalid();
        return value.map((item: unknown) => parseWorkflowRun(item, chapterId));
      }),
    ),
  create: (chapterId: string, input: RunInput) =>
    mutate(runPath(chapterId), input, (value) =>
      parseWorkflowRun(value, chapterId),
    ),
  action: (
    chapterId: string,
    runId: string,
    action: "generate" | "pause" | "resume",
  ) =>
    mutate(`${runPath(chapterId, runId)}/${action}`, {}, (value) =>
      parseWorkflowRun(value, chapterId),
    ),
  candidate: (
    chapterId: string,
    candidateId: string,
    action: "adopt" | "discard",
    key?: string,
    version?: number,
    editId?: string | null,
  ) => {
    if (!identifier(chapterId) || !identifier(candidateId)) invalid();
    return mutate(
      `chapters/${chapterId}/ai/candidates/${candidateId}/${action}`,
      action !== "adopt"
        ? {}
        : editId
          ? { idempotency_key: key, edit_id: editId }
          : { idempotency_key: key },
      (value) => parseWorkflowRun(value, chapterId),
      "POST",
      version === undefined ? undefined : { "If-Match": `"${version}"` },
    );
  },
  /** 保存作者修改为新的不可变版本；不改正文，不调用模型。 */
  saveEdit: (
    chapterId: string,
    candidateId: string,
    text: string,
    parentEditId: string | null,
  ) => {
    if (!identifier(chapterId) || !identifier(candidateId)) invalid();
    return mutate(
      `chapters/${chapterId}/ai/candidates/${candidateId}/edits`,
      { text, parent_edit_id: parentEditId },
      (value) => parseWorkflowRun(value, chapterId),
    );
  },
};
export type AIWorkflowClient = typeof aiWorkflowClient;
