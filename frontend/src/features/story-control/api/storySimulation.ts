import { getJson, postJson, putJson } from "../../../api/client";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { parseEstimate, type SendEstimate } from "../../usage/api/budget";

/**
 * P1-05 推演关键选择。两种入口：给定局面时按各人物的目标、认知和约束推演行动；给定结局时
 * 逆推缺失的动机、条件和可补写铺垫。每个人物只拿自己能接触的资料（P1-04 选材的人物视角），
 * 准备只冻结请求、不调用模型；作者确认预估后发送一次。模型给出的一至三条方案只是候选：
 * 作者可以修改、合并、舍弃，或指定暂不解释的异常；只有采用的一条写入所选场景的本场目标，
 * 未选路径不会成为事实。
 */
export type SimulationMode = "situation" | "outcome";
export type SimulationStatus = "ready" | "running" | "completed" | "failed";
export type PrerequisiteKind =
  "ability" | "knowledge" | "resource" | "motive" | "opportunity";
export type Reach = "yes" | "partial" | "no" | "not_applicable";

export const PREREQUISITE_LABELS: Record<PrerequisiteKind, string> = {
  ability: "能力",
  knowledge: "信息",
  resource: "资源",
  motive: "动机",
  opportunity: "时机",
};
export const REACH_LABELS: Record<Reach, string> = {
  yes: "能达成结局",
  partial: "部分达成",
  no: "达不成结局",
  not_applicable: "",
};
export const MET_LABELS: Record<Prerequisite["met"], string> = {
  yes: "已具备",
  no: "缺少",
  unknown: "未知",
};

export interface Prerequisite {
  readonly kind: PrerequisiteKind;
  readonly need: string;
  readonly met: "yes" | "no" | "unknown";
  readonly supply: string;
}
export interface CharacterAction {
  readonly character_id: string;
  readonly action: string;
  readonly motive: string;
  readonly basis: readonly string[];
  readonly prerequisites: readonly Prerequisite[];
}
export interface SimulationOption {
  readonly title: string;
  readonly actions: readonly CharacterAction[];
  readonly cost: string;
  readonly expected: string;
  readonly reactions: string;
  readonly risks: string;
  readonly infeasible: readonly string[];
  readonly reaches_outcome: Reach;
  readonly missing: readonly string[];
  readonly setups: readonly string[];
}
export interface OptionIssue {
  readonly code:
    "unreachable_basis" | "unknown_character" | "unsupplied_prerequisite";
  readonly character_id: string;
  readonly detail: string;
}
export interface Choice {
  readonly choice: string;
  readonly title: string;
  readonly option: SimulationOption;
  readonly edited: boolean;
  readonly discarded: boolean;
  readonly merged_from: readonly number[];
  readonly issues: readonly OptionIssue[];
}
export interface MaterialLine {
  readonly key: string;
  readonly title: string;
  readonly reason: string;
  readonly decision: "included" | "omitted";
}
export interface FrozenCharacter {
  readonly character_id: string;
  readonly name: string;
  readonly item_count: number;
  readonly lines: readonly MaterialLine[];
  readonly notes: readonly string[];
}
export interface AuthorReview {
  readonly edits: Readonly<Record<string, SimulationOption>>;
  readonly discarded: readonly number[];
  readonly merged: readonly {
    readonly merged_from: readonly number[];
    readonly option: SimulationOption;
  }[];
  readonly anomalies: readonly string[];
}
export interface Simulation {
  readonly id: string;
  readonly version: number;
  readonly chapter_id: string;
  readonly mode: SimulationMode;
  readonly status: SimulationStatus;
  readonly model_name: string;
  readonly model_kind: "local" | "cloud";
  readonly situation: string;
  readonly outcome: string;
  readonly author_request: string;
  readonly scene: {
    readonly scene_id: string;
    readonly title: string;
    readonly scene_version: string;
  } | null;
  readonly characters: readonly FrozenCharacter[];
  readonly summary: string | null;
  readonly quiet: boolean;
  readonly options: readonly SimulationOption[];
  readonly error: string | null;
  readonly evidence: string | null;
  readonly review: AuthorReview;
  readonly adoption: {
    readonly choice: string;
    readonly scene_id: string;
    readonly plan_version: number;
  } | null;
  readonly request_preview: string;
  readonly choices: readonly Choice[];
}
export interface PrepareInput {
  readonly chapter_id: string;
  readonly profile_id: string;
  readonly mode: SimulationMode;
  readonly character_ids: readonly string[];
  readonly agenda_versions?: Readonly<Record<string, number>>;
  readonly situation: string;
  readonly outcome: string;
  readonly author_request: string;
  readonly scene_id?: string;
  readonly scene_version?: string;
}

export class SimulationError extends Error {
  public readonly code: string;
  public readonly details: Readonly<Record<string, unknown>>;
  public constructor(
    message: string,
    code = "NETWORK",
    details: Readonly<Record<string, unknown>> = {},
  ) {
    super(message);
    this.name = "SimulationError";
    this.code = code;
    this.details = details;
  }
}

function invalid(): never {
  throw new SimulationError(
    "推演数据无法安全读取，请刷新。",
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
function oneOf<T extends string>(options: readonly T[]) {
  return (value: unknown): T => {
    const result = str(value);
    if (!options.includes(result as T)) invalid();
    return result as T;
  };
}
const mode = oneOf<SimulationMode>(["situation", "outcome"]);
const status = oneOf<SimulationStatus>([
  "ready",
  "running",
  "completed",
  "failed",
]);
const kind = oneOf<"local" | "cloud">(["local", "cloud"]);
const prerequisiteKind = oneOf<PrerequisiteKind>([
  "ability",
  "knowledge",
  "resource",
  "motive",
  "opportunity",
]);
const met = oneOf<Prerequisite["met"]>(["yes", "no", "unknown"]);
const reach = oneOf<Reach>(["yes", "partial", "no", "not_applicable"]);
const issueCode = oneOf<OptionIssue["code"]>([
  "unreachable_basis",
  "unknown_character",
  "unsupplied_prerequisite",
]);
const decision = oneOf<MaterialLine["decision"]>(["included", "omitted"]);

export function parseOption(value: unknown): SimulationOption {
  const item = obj(value);
  return {
    title: str(item.title),
    actions: list(item.actions, (raw) => {
      const action = obj(raw);
      return {
        character_id: id(action.character_id),
        action: str(action.action),
        motive: str(action.motive),
        basis: list(action.basis, str),
        prerequisites: list(action.prerequisites, (entry) => {
          const need = obj(entry);
          return {
            kind: prerequisiteKind(need.kind),
            need: str(need.need),
            met: met(need.met),
            supply: str(need.supply),
          };
        }),
      };
    }),
    cost: str(item.cost),
    expected: str(item.expected),
    reactions: str(item.reactions),
    risks: str(item.risks),
    infeasible: list(item.infeasible, str),
    reaches_outcome: reach(item.reaches_outcome),
    missing: list(item.missing, str),
    setups: list(item.setups, str),
  };
}

function frozenCharacter(value: unknown): FrozenCharacter {
  const item = obj(value);
  const manifest = obj(item.manifest);
  return {
    character_id: id(item.character_id),
    name: str(item.name),
    item_count: list(item.items, (raw) => str(obj(raw).key)).length,
    lines: list(manifest.items, (raw) => {
      const line = obj(raw);
      return {
        key: str(line.key),
        title: str(line.title),
        reason: str(line.reason),
        decision: decision(line.decision),
      };
    }),
    notes: list(manifest.notes, str),
  };
}

export function parseSimulation(value: unknown, projectId: string): Simulation {
  const item = obj(value);
  if (item.project_id !== projectId) invalid();
  const model = obj(item.model);
  const review = obj(item.review);
  const edits = obj(review.edits);
  const scene = nullable(item.scene, (raw) => {
    const frozen = obj(raw);
    return {
      scene_id: id(frozen.scene_id),
      title: str(frozen.title),
      scene_version: str(frozen.scene_version),
    };
  });
  return {
    id: id(item.id),
    version: int(item.version),
    chapter_id: id(item.chapter_id),
    mode: mode(item.mode),
    status: status(item.status),
    model_name: str(model.name),
    model_kind: kind(model.kind),
    situation: str(item.situation),
    outcome: str(item.outcome),
    author_request: str(item.author_request),
    scene,
    characters: list(item.characters, frozenCharacter),
    summary: nullable(item.summary, str),
    quiet: bool(item.quiet),
    options: list(item.options, parseOption),
    error: nullable(item.error, str),
    evidence: nullable(item.evidence, str),
    review: {
      edits: Object.fromEntries(
        Object.entries(edits).map(([key, raw]) => {
          if (!/^[0-2]$/u.test(key)) invalid();
          return [key, parseOption(raw)];
        }),
      ),
      discarded: list(review.discarded, int),
      merged: list(review.merged, (raw) => {
        const merged = obj(raw);
        return {
          merged_from: list(merged.merged_from, int),
          option: parseOption(merged.option),
        };
      }),
      anomalies: list(review.anomalies, str),
    },
    adoption: nullable(item.adoption, (raw) => {
      const adoption = obj(raw);
      return {
        choice: str(adoption.choice),
        scene_id: id(adoption.scene_id),
        plan_version: int(adoption.plan_version),
      };
    }),
    request_preview: str(item.request_preview),
    choices: list(item.choices, (raw) => {
      const choice = obj(raw);
      return {
        choice: str(choice.choice),
        title: str(choice.title),
        option: parseOption(choice.option),
        edited: bool(choice.edited),
        discarded: bool(choice.discarded),
        merged_from: list(choice.merged_from, int),
        issues: list(choice.issues, (entry) => {
          const issue = obj(entry);
          return {
            code: issueCode(issue.code),
            character_id: str(issue.character_id),
            detail: str(issue.detail),
          };
        }),
      };
    }),
  };
}

/** 把若干方案合成一条作者方案：人物行动按顺序合并，同一人物只保留第一次出现的行动。 */
export function mergeOptions(
  title: string,
  options: readonly SimulationOption[],
): SimulationOption {
  const seen = new Set<string>();
  const actions = options
    .flatMap((item) => item.actions)
    .filter((action) => {
      if (seen.has(action.character_id)) return false;
      seen.add(action.character_id);
      return true;
    });
  const join = (pick: (item: SimulationOption) => string) =>
    options
      .map(pick)
      .filter((text) => text.trim())
      .join("；")
      .slice(0, 1000);
  const points = (pick: (item: SimulationOption) => readonly string[]) =>
    [...new Set(options.flatMap(pick))].slice(0, 8);
  return {
    title: title.trim().slice(0, 120),
    actions: actions.slice(0, 8),
    cost: join((item) => item.cost),
    expected: join((item) => item.expected),
    reactions: join((item) => item.reactions),
    risks: join((item) => item.risks),
    infeasible: points((item) => item.infeasible),
    reaches_outcome: options[0]?.reaches_outcome ?? "not_applicable",
    missing: points((item) => item.missing),
    setups: points((item) => item.setups),
  };
}

const MESSAGES: Record<string, string> = {
  AI_WORKFLOW_SCHEMA_REQUIRED:
    "需要先“备份并启用 AI 协作”（数据库升级）后才能使用推演；写作不受影响。",
  STORY_CONTROL_UNAVAILABLE: "推演暂不可用；写作不受影响。",
  STORY_SIMULATION_INVALID:
    "推演请求无效：请至少选择一位本书人物，给定局面时填写局面（或选择已填写开场局面的场景），给定结局时填写结局。",
  STORY_SIMULATION_NOT_FOUND: "该推演已不存在，请刷新。",
  STORY_SIMULATION_CONFLICT:
    "推演状态已变化（可能已发送、失败或已采用），请刷新后再操作。",
  STORY_SIMULATION_VERSION_CONFLICT:
    "推演已在其他窗口修改，请刷新后再保存；你的修改仍保留在表单里。",
  STORY_SIMULATION_CONSENT_REQUIRED:
    "这是云端模型：请先勾选同意发送冻结的推演请求。",
  STORY_SIMULATION_OPTION_INVALID:
    "这条方案不能采用或保存：可能已舍弃、引用了人物无从得知的资料、缺少前提却没有补足条件，或写入本场目标后超过 1000 字。请先修改。",
  STORY_SIMULATION_SCENE_CHANGED:
    "所选场景已改动或不存在，没有写入。请重新读取规划后再采用。",
  STORY_SIMULATION_OUTPUT_INVALID: "模型回复不是有效的推演结果，已保留原文。",
  AI_SCENE_GOAL_CHANGED: "所选场景的本场目标已改动，请重新读取规划后再准备。",
  AI_SELECTION_SECRET_LEAK:
    "给定局面或某位人物的资料里出现了该人物不知道的秘密，没有准备推演。请删去秘密，或只让知情的人物参与。",
  AI_SELECTION_CHANGED:
    "准备推演后，人物的认知、处境或内在档案已被修改，没有发送也没有采用。请重新准备推演。",
  AI_SELECTION_BUDGET_CONFLICT:
    "某位人物的必需资料超过选材上限，请拆分场景或减少该人物的资料后重试。",
  AI_SELECTION_BLOCKED: "所选故事时点或分支不可用，请调整后重试。",
  AI_BUDGET_REFUSED:
    "按你设定的严格预算，本次没有发送，也没有记录用量。可调整预算后重新预估。",
  MODEL_PROFILE_NOT_FOUND: "该模型配置已不存在，请重新选择模型。",
  PROJECT_NOT_FOUND: "这本小说已不存在或已删除。",
};

export function simulationError(error: unknown): SimulationError {
  if (error instanceof SimulationError) return error;
  if (error instanceof ApiError) {
    if (error.status === 401) securitySession.clear();
    return new SimulationError(
      MESSAGES[error.code] ??
        (error.status >= 500
          ? "模型服务暂不可用，本次推演已记为失败；故事资料未改变。"
          : "推演请求失败，请稍后重试；故事资料未改变。"),
      error.code,
    );
  }
  return new SimulationError(
    "连接中断，推演未完成；故事资料未改变，可刷新查看结果。",
  );
}

async function request<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    throw simulationError(error);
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
function base(projectId: string): string {
  return `projects/${id(projectId)}/story-simulations`;
}

export const storySimulationClient = {
  list: (projectId: string, chapterId: string) =>
    request(() =>
      getJson(`${base(projectId)}?chapter_id=${id(chapterId)}`, (value) =>
        list(obj(value).items, (raw) => {
          const item = obj(raw);
          return {
            id: id(item.id),
            status: status(item.status),
            mode: mode(item.mode),
            character_names: list(item.character_names, str),
            adopted: bool(item.adopted),
          };
        }),
      ),
    ),
  get: (projectId: string, simulationId: string) =>
    request(() =>
      getJson(`${base(projectId)}/${id(simulationId)}`, (value) =>
        parseSimulation(value, projectId),
      ),
    ),
  prepare: (projectId: string, input: PrepareInput) =>
    request(async () =>
      postJson(
        base(projectId),
        input,
        (value) => parseSimulation(value, projectId),
        await csrf(),
      ),
    ),
  estimate: (projectId: string, simulationId: string): Promise<SendEstimate> =>
    request(() =>
      getJson(`${base(projectId)}/${id(simulationId)}/estimate`, parseEstimate),
    ),
  send: (projectId: string, simulation: Simulation, cloudConsent: boolean) =>
    request(async () =>
      postJson(
        `${base(projectId)}/${id(simulation.id)}/send`,
        { cloud_consent: cloudConsent },
        (value) => parseSimulation(value, projectId),
        await csrf(simulation.version),
      ),
    ),
  review: (projectId: string, simulation: Simulation, review: AuthorReview) =>
    request(async () =>
      putJson(
        `${base(projectId)}/${id(simulation.id)}/review`,
        review,
        (value) => parseSimulation(value, projectId),
        await csrf(simulation.version),
      ),
    ),
  adopt: (
    projectId: string,
    simulation: Simulation,
    choice: string,
    scene: { readonly scene_id: string; readonly scene_version: string },
  ) =>
    request(async () =>
      postJson(
        `${base(projectId)}/${id(simulation.id)}/adopt`,
        { choice, ...scene },
        (value) => parseSimulation(value, projectId),
        await csrf(simulation.version),
      ),
    ),
};
export type StorySimulationClient = typeof storySimulationClient;
