import { getJson, postJson, putJson } from "../../../api/client";
import { ApiError } from "../../../api/errors";
import { securitySession } from "../../../api/security-session";
import { parseEstimate, type SendEstimate } from "../../usage/api/budget";
import type { ArcPlan, Goal, StoryEvent } from "./storyControl";

/**
 * P1-06 全书、分卷与配角行动。主支线拆成阶段（变化、兑现条件、所需场景、依赖）；配角场外
 * 计划、联盟、误判与反应；伏笔的延迟、变形、部分兑现、回收与有理由放弃；长期搁置。
 * 改动一个节点只标出依赖它的阶段和配角为“需复核”，其他节点保持原样。全书构想由模型给出
 * 候选卡，作者逐张采用；结局只能成为备选，场外事实不会被模型擅定。看板与影响预览不调用模型。
 */
export type GoalLine = "main" | "sub" | "unspecified";
export type StageStatus =
  "planned" | "in_progress" | "reached" | "deferred" | "abandoned";
export type ReactionKind =
  "undecided" | "comply" | "refuse" | "negotiate" | "leave";
export type AllianceKind = "ally" | "rival" | "uncertain" | "uses";
export type DispositionKind =
  "delayed" | "transformed" | "partial_payoff" | "paid_off" | "abandoned";
export type CardKind =
  "conflict" | "expectation" | "growth" | "ending" | "line";

export const LINE_LABELS: Record<GoalLine, string> = {
  main: "主线",
  sub: "支线",
  unspecified: "未标注",
};
export const STAGE_LABELS: Record<StageStatus, string> = {
  planned: "计划",
  in_progress: "进行中",
  reached: "已达成",
  deferred: "延后",
  abandoned: "放弃",
};
export const REACTION_LABELS: Record<ReactionKind, string> = {
  undecided: "未定",
  comply: "顺从/配合",
  refuse: "拒绝",
  negotiate: "谈判",
  leave: "离开",
};
export const ALLIANCE_LABELS: Record<AllianceKind, string> = {
  ally: "盟友",
  rival: "对手",
  uncertain: "关系未定",
  uses: "利用",
};
export const DISPOSITION_LABELS: Record<DispositionKind, string> = {
  delayed: "延迟",
  transformed: "变形",
  partial_payoff: "部分兑现",
  paid_off: "回收（兑现）",
  abandoned: "放弃",
};
export const CARD_LABELS: Record<CardKind, string> = {
  conflict: "核心矛盾",
  expectation: "阅读期待",
  growth: "人物成长",
  ending: "结局选项",
  line: "主支线",
};

export interface RequiredScene {
  readonly title: string;
  readonly chapter_id: string | null;
  readonly scene_id: string | null;
  readonly note: string;
}
export interface GoalStage {
  readonly id: string;
  readonly title: string;
  readonly change: string;
  readonly payoff_conditions: readonly string[];
  readonly required_scenes: readonly RequiredScene[];
  readonly depends_on: readonly string[];
  readonly status: StageStatus;
  readonly reason: string;
}
export interface EndingOption {
  readonly id: string;
  readonly title: string;
  readonly text: string;
  readonly source: "author" | "blueprint";
}
export interface ChangedNode {
  readonly key: string;
  readonly title: string;
  readonly change: "changed" | "removed";
}
export interface StageView {
  readonly key: string;
  readonly stage: GoalStage;
  readonly needs_review: boolean;
  readonly changed: readonly ChangedNode[];
  readonly scenes: readonly {
    readonly title: string;
    readonly chapter_title: string | null;
    readonly problem: string | null;
  }[];
}
export interface LineView {
  readonly goal_id: string;
  readonly goal_version: number;
  readonly title: string;
  readonly scope: "book" | "volume";
  readonly line: GoalLine;
  readonly status: "active" | "archived";
  readonly conflict: string;
  readonly ending: "decided" | "undecided" | "not_applicable";
  readonly outcome: string;
  readonly ending_options: readonly EndingOption[];
  readonly stages: readonly StageView[];
}
export interface Reaction {
  readonly kind: ReactionKind;
  readonly text: string;
  readonly reason: string;
}
export interface AgendaDocument {
  readonly character_id: string;
  readonly title: string;
  readonly plan: string;
  readonly goal: string;
  readonly alliances: readonly {
    readonly character_id: string;
    readonly kind: AllianceKind;
    readonly note: string;
  }[];
  readonly misjudgments: readonly {
    readonly about: string;
    readonly belief: string;
    readonly proposition_id: string | null;
  }[];
  readonly depends_on: readonly string[];
  readonly consequences?: readonly string[];
  readonly reaction: Reaction;
  readonly decided: boolean;
  readonly status: "active" | "departed";
  readonly note: string;
  readonly archived: boolean;
  readonly withdraw_reason: string;
}
export interface Agenda extends AgendaDocument {
  readonly id: string;
  readonly version: number;
}
export interface AgendaView {
  readonly agenda: Agenda;
  readonly character_name: string | null;
  readonly ally_names: Readonly<Record<string, string>>;
  readonly needs_review: boolean;
  readonly changed: readonly ChangedNode[];
}
export interface Disposition {
  readonly kind: DispositionKind;
  readonly reason: string;
  readonly at: string;
  readonly previous_title: string;
  readonly previous_content: string;
}
export interface ThreadTurns {
  readonly thread_id: string;
  readonly title: string;
  readonly status: string;
  readonly version: number;
  readonly dispositions: readonly Disposition[];
}
export interface DormantItem {
  readonly kind: "thread" | "promise" | "character";
  readonly key: string;
  readonly title: string;
  readonly last_chapter_title: string | null;
  readonly gap: number | null;
  readonly reason: string;
}
export interface BookPlanBoard {
  readonly project_id: string;
  readonly lines: readonly LineView[];
  readonly agendas: readonly AgendaView[];
  readonly threads: readonly ThreadTurns[];
  readonly dormant_after: number;
  readonly last_written_chapter_id: string | null;
  readonly dormant: readonly DormantItem[];
  readonly dormant_unknown: readonly DormantItem[];
  readonly open_decisions: readonly string[];
}
export interface ImpactPreview {
  readonly key: string;
  readonly title: string;
  readonly affected: readonly {
    readonly key: string;
    readonly kind: "stage" | "agenda" | "scene" | "result";
    readonly title: string;
    readonly via?: string;
    readonly depth: number;
  }[];
  readonly unaffected_stages: number;
  readonly unaffected_agendas: number;
}
export interface DisposeInput {
  readonly kind: DispositionKind;
  readonly reason: string;
  readonly payoff_chapter_id?: string;
  readonly payoff_volume_id?: string;
  readonly content?: string;
  readonly evidence?: {
    readonly chapter_id: string;
    readonly chapter_revision_id: string;
    readonly quote: string;
  };
}
export interface BlueprintCard {
  readonly key: string;
  readonly kind: CardKind;
  readonly card: Readonly<Record<string, unknown>>;
  readonly edited: boolean;
  readonly issues: readonly {
    readonly code: string;
    readonly detail: string;
  }[];
  readonly receipt: {
    readonly action: "created" | "appended" | "already";
    readonly target_kind: string;
    readonly target_id: string;
  } | null;
}
export interface Blueprint {
  readonly id: string;
  readonly version: number;
  readonly source: "inspiration" | "manuscript";
  readonly status: "ready" | "running" | "completed" | "failed";
  readonly model_name: string;
  readonly model_kind: "local" | "cloud";
  readonly summary: string | null;
  readonly questions: readonly string[];
  readonly cards: readonly BlueprintCard[];
  readonly error: string | null;
  readonly evidence: string | null;
  readonly request_preview: string;
}
export interface PrepareBlueprintInput {
  readonly profile_id: string;
  readonly source: "inspiration" | "manuscript";
  readonly inspiration: string;
  readonly chapter_ids: readonly string[];
  readonly author_request: string;
}

export class BookPlanError extends Error {
  public readonly code: string;
  public constructor(message: string, code = "NETWORK") {
    super(message);
    this.name = "BookPlanError";
    this.code = code;
  }
}

function invalid(): never {
  throw new BookPlanError(
    "全书规划数据无法安全读取，请刷新。",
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
function oneOf<T extends string>(labels: Readonly<Record<T, string>>) {
  return (value: unknown): T => {
    const result = str(value);
    if (!Object.prototype.hasOwnProperty.call(labels, result)) invalid();
    return result as T;
  };
}
const lineOf = oneOf(LINE_LABELS);
const stageStatus = oneOf(STAGE_LABELS);
const reactionKind = oneOf(REACTION_LABELS);
const allianceKind = oneOf(ALLIANCE_LABELS);
const dispositionKind = oneOf(DISPOSITION_LABELS);
const cardKind = oneOf(CARD_LABELS);
const changeKind = oneOf<"changed" | "removed">({ changed: "", removed: "" });

function changed(value: unknown): ChangedNode {
  const item = obj(value);
  return {
    key: str(item.key),
    title: str(item.title),
    change: changeKind(item.change),
  };
}
export function parseStage(value: unknown): GoalStage {
  const item = obj(value);
  return {
    id: id(item.id),
    title: str(item.title),
    change: str(item.change),
    payoff_conditions: list(item.payoff_conditions, str),
    required_scenes: list(item.required_scenes, (raw) => {
      const scene = obj(raw);
      return {
        title: str(scene.title),
        chapter_id: nullable(scene.chapter_id, id),
        scene_id: nullable(scene.scene_id, id),
        note: str(scene.note),
      };
    }),
    depends_on: list(item.depends_on, str),
    status: stageStatus(item.status),
    reason: str(item.reason),
  };
}
function line(value: unknown): LineView {
  const item = obj(value);
  return {
    goal_id: id(item.goal_id),
    goal_version: int(item.goal_version),
    title: str(item.title),
    scope: oneOf<"book" | "volume">({ book: "", volume: "" })(item.scope),
    line: lineOf(item.line),
    status: oneOf<"active" | "archived">({ active: "", archived: "" })(
      item.status,
    ),
    conflict: str(item.conflict),
    ending: oneOf<LineView["ending"]>({
      decided: "",
      undecided: "",
      not_applicable: "",
    })(item.ending),
    outcome: str(item.outcome),
    ending_options: list(item.ending_options, (raw) => {
      const option = obj(raw);
      return {
        id: id(option.id),
        title: str(option.title),
        text: str(option.text),
        source: oneOf<"author" | "blueprint">({ author: "", blueprint: "" })(
          option.source,
        ),
      };
    }),
    stages: list(item.stages, (raw) => {
      const view = obj(raw);
      return {
        key: str(view.key),
        stage: parseStage(view.stage),
        needs_review: bool(view.needs_review),
        changed: list(view.changed, changed),
        scenes: list(view.scenes, (rawScene) => {
          const scene = obj(rawScene);
          return {
            title: str(scene.title),
            chapter_title: nullable(scene.chapter_title, str),
            problem: nullable(scene.problem, str),
          };
        }),
      };
    }),
  };
}
export function parseAgenda(value: unknown): Agenda {
  const item = obj(value);
  const reaction = obj(item.reaction);
  return {
    id: id(item.id),
    version: int(item.version),
    character_id: id(item.character_id),
    title: str(item.title),
    plan: str(item.plan),
    goal: str(item.goal),
    alliances: list(item.alliances, (raw) => {
      const ally = obj(raw);
      return {
        character_id: id(ally.character_id),
        kind: allianceKind(ally.kind),
        note: str(ally.note),
      };
    }),
    misjudgments: list(item.misjudgments, (raw) => {
      const entry = obj(raw);
      return {
        about: str(entry.about),
        belief: str(entry.belief),
        proposition_id: nullable(entry.proposition_id, id),
      };
    }),
    depends_on: list(item.depends_on, str),
    consequences:
      item.consequences === undefined ? [] : list(item.consequences, str),
    reaction: {
      kind: reactionKind(reaction.kind),
      text: str(reaction.text),
      reason: str(reaction.reason),
    },
    decided: bool(item.decided),
    status: oneOf<"active" | "departed">({ active: "", departed: "" })(
      item.status,
    ),
    note: str(item.note),
    archived: bool(item.archived),
    withdraw_reason: str(item.withdraw_reason),
  };
}
function dormant(value: unknown): DormantItem {
  const item = obj(value);
  return {
    kind: oneOf<DormantItem["kind"]>({
      thread: "",
      promise: "",
      character: "",
    })(item.kind),
    key: str(item.key),
    title: str(item.title),
    last_chapter_title: nullable(item.last_chapter_title, str),
    gap: nullable(item.gap, int),
    reason: str(item.reason),
  };
}
export function parseBoard(value: unknown, projectId: string): BookPlanBoard {
  const item = obj(value);
  if (item.project_id !== projectId) invalid();
  return {
    project_id: projectId,
    lines: list(item.lines, line),
    agendas: list(item.agendas, (raw) => {
      const view = obj(raw);
      const names = obj(view.ally_names);
      return {
        agenda: parseAgenda(view.agenda),
        character_name: nullable(view.character_name, str),
        ally_names: Object.fromEntries(
          Object.entries(names).map(([key, name]) => [id(key), str(name)]),
        ),
        needs_review: bool(view.needs_review),
        changed: list(view.changed, changed),
      };
    }),
    threads: list(item.threads, (raw) => {
      const turns = obj(raw);
      return {
        thread_id: id(turns.thread_id),
        title: str(turns.title),
        status: str(turns.status),
        version: int(turns.version),
        dispositions: list(turns.dispositions, (rawTurn) => {
          const turn = obj(rawTurn);
          return {
            kind: dispositionKind(turn.kind),
            reason: str(turn.reason),
            at: str(turn.at),
            previous_title: str(turn.previous_title),
            previous_content: str(turn.previous_content),
          };
        }),
      };
    }),
    dormant_after: int(item.dormant_after),
    last_written_chapter_id: nullable(item.last_written_chapter_id, id),
    dormant: list(item.dormant, dormant),
    dormant_unknown: list(item.dormant_unknown, dormant),
    open_decisions: list(item.open_decisions, str),
  };
}
export function parseImpact(value: unknown, projectId: string): ImpactPreview {
  const item = obj(value);
  if (item.project_id !== projectId) invalid();
  return {
    key: str(item.key),
    title: str(item.title),
    affected: list(item.affected, (raw) => {
      const entry = obj(raw);
      return {
        key: str(entry.key),
        kind: oneOf<"stage" | "agenda" | "scene" | "result">({
          stage: "",
          agenda: "",
          result: "",
          scene: "",
        })(entry.kind),
        title: str(entry.title),
        via: typeof entry.via === "string" ? entry.via : undefined,
        depth: int(entry.depth),
      };
    }),
    unaffected_stages: int(item.unaffected_stages),
    unaffected_agendas: int(item.unaffected_agendas),
  };
}
export function parseBlueprint(value: unknown, projectId: string): Blueprint {
  const item = obj(value);
  if (item.project_id !== projectId) invalid();
  return {
    id: id(item.id),
    version: int(item.version),
    source: oneOf<Blueprint["source"]>({ inspiration: "", manuscript: "" })(
      item.source,
    ),
    status: oneOf<Blueprint["status"]>({
      ready: "",
      running: "",
      completed: "",
      failed: "",
    })(item.status),
    model_name: str(item.model_name),
    model_kind: oneOf<"local" | "cloud">({ local: "", cloud: "" })(
      item.model_kind,
    ),
    summary: nullable(item.summary, str),
    questions: list(item.questions, str),
    cards: list(item.cards, (raw) => {
      const card = obj(raw);
      const receipt = nullable(card.receipt, obj);
      return {
        key: str(card.key),
        kind: cardKind(card.kind),
        card: obj(card.card),
        edited: bool(card.edited),
        issues: list(card.issues, (rawIssue) => {
          const issue = obj(rawIssue);
          return { code: str(issue.code), detail: str(issue.detail) };
        }),
        receipt:
          receipt === null
            ? null
            : {
                action: oneOf<"created" | "appended" | "already">({
                  created: "",
                  appended: "",
                  already: "",
                })(receipt.action),
                target_kind: str(receipt.target_kind),
                target_id: str(receipt.target_id),
              },
      };
    }),
    error: nullable(item.error, str),
    evidence: nullable(item.evidence, str),
    request_preview: str(item.request_preview),
  };
}

/** The original goal fields plus new stages, for a normal goal save. */
export function goalWithStages(
  goal: Goal,
  stages: readonly GoalStage[],
  reconfirm: readonly string[] = [],
  line?: GoalLine,
) {
  return {
    expected_version: goal.version,
    scope: goal.scope,
    volume_id: goal.volume_id,
    parent_goal_ids: goal.parent_goal_ids,
    title: goal.title,
    conflict: goal.conflict,
    desire: goal.desire,
    obstacle: goal.obstacle,
    turn: goal.turn,
    outcome: goal.outcome,
    opening_state: goal.opening_state,
    target_characters: goal.target_characters,
    status: goal.status,
    links: goal.links,
    stages,
    reconfirm_stage_ids: reconfirm,
    ...(line ? { line } : {}),
  };
}

const MESSAGES: Record<string, string> = {
  STORY_CONTROL_CONFLICT: "目标已在其他地方修改，请刷新后再保存。",
  STORY_CONTROL_INVALID:
    "内容或引用无效：可能引用了不存在的节点、阶段依赖了自身目标，或原文在当前正文中找不到。",
  STORY_CONTROL_CYCLE: "阶段依赖会形成循环，没有保存。",
  PLOT_THREAD_VERSION_CONFLICT: "伏笔已在其他地方修改，请刷新后再记录。",
  STORY_AGENDA_INVALID: "场外行动的人物、联盟、误判或依赖节点无效。",
  STORY_AGENDA_VERSION_CONFLICT:
    "场外行动已在其他地方修改，请刷新后再保存；你的输入仍保留。",
  BOOK_BLUEPRINT_CONFLICT:
    "构想状态已变化（可能已发送、失败或已采用），请刷新。",
  BOOK_BLUEPRINT_VERSION_CONFLICT: "构想已在其他窗口修改，请刷新。",
  BOOK_BLUEPRINT_STALE:
    "引用的旧稿在准备后被修改，没有写入。请重新准备全书构想。",
  BOOK_BLUEPRINT_INVALID:
    "构想请求无效：请检查灵感或章节范围（最多 10 章、3 万字，不含空章）。",
  BOOK_BLUEPRINT_CARD_INVALID:
    "所选卡片不能采用：引文找不到、人物不存在，或结局选项没有可挂的全书目标。请修改后再采用。",
  BOOK_BLUEPRINT_CONSENT_REQUIRED: "这是云端模型：请先勾选同意发送。",
  BOOK_BLUEPRINT_OUTPUT_INVALID: "模型回复不是有效的构想结果，已保留原文。",
  AI_BUDGET_REFUSED:
    "按你设定的严格预算，本次没有发送，也没有记录用量。可调整预算后重新预估。",
  PROJECT_NOT_FOUND: "这本小说已不存在或已删除。",
};

export function bookPlanError(error: unknown): BookPlanError {
  if (error instanceof BookPlanError) return error;
  if (error instanceof ApiError) {
    if (error.status === 401) securitySession.clear();
    return new BookPlanError(
      MESSAGES[error.code] ??
        (error.status >= 500
          ? "服务暂不可用；全书规划未改变。"
          : "请求失败，请稍后重试；全书规划未改变。"),
      error.code,
    );
  }
  return new BookPlanError("连接中断，请刷新查看结果；全书规划未改变。");
}

async function request<T>(action: () => Promise<{ data: T }>): Promise<T> {
  try {
    return (await action()).data;
  } catch (error) {
    throw bookPlanError(error);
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
const project = (projectId: string) => `projects/${id(projectId)}`;

export const bookPlanClient = {
  board: (projectId: string, dormantAfter: number) =>
    request(() =>
      getJson(
        `${project(projectId)}/book-plan?dormant_after=${int(dormantAfter)}`,
        (value) => parseBoard(value, projectId),
      ),
    ),
  impact: (projectId: string, key: string) =>
    request(() =>
      getJson(
        `${project(projectId)}/book-plan/impact?key=${encodeURIComponent(key)}`,
        (value) => parseImpact(value, projectId),
      ),
    ),
  saveStages: (
    projectId: string,
    goal: Goal,
    stages: readonly GoalStage[],
    reconfirm: readonly string[] = [],
    line?: GoalLine,
  ) =>
    request(async () =>
      putJson(
        `${project(projectId)}/arc-plans/${id(goal.id)}`,
        goalWithStages(goal, stages, reconfirm, line),
        (value) => obj(value),
        await csrf(),
      ),
    ),
  saveAgenda: (
    projectId: string,
    agenda: Agenda | null,
    document: AgendaDocument,
    reconfirm = false,
  ) =>
    request(async () =>
      agenda === null
        ? postJson(
            `${project(projectId)}/story-agendas`,
            { ...agendaDocument(document), reconfirm },
            parseAgenda,
            await csrf(),
          )
        : putJson(
            `${project(projectId)}/story-agendas/${id(agenda.id)}`,
            { ...agendaDocument(document), reconfirm },
            parseAgenda,
            await csrf(agenda.version),
          ),
    ),
  disposeThread: (
    projectId: string,
    thread: { readonly thread_id: string; readonly version: number },
    input: DisposeInput,
  ) =>
    request(async () =>
      postJson(
        `${project(projectId)}/plot-threads/${id(thread.thread_id)}/dispositions`,
        input,
        (value) => obj(value),
        await csrf(thread.version),
      ),
    ),
  prepareBlueprint: (projectId: string, input: PrepareBlueprintInput) =>
    request(async () =>
      postJson(
        `${project(projectId)}/book-blueprints`,
        input,
        (value) => parseBlueprint(value, projectId),
        await csrf(),
      ),
    ),
  estimateBlueprint: (
    projectId: string,
    blueprintId: string,
  ): Promise<SendEstimate> =>
    request(() =>
      getJson(
        `${project(projectId)}/book-blueprints/${id(blueprintId)}/estimate`,
        parseEstimate,
      ),
    ),
  sendBlueprint: (projectId: string, blueprint: Blueprint, consent: boolean) =>
    request(async () =>
      postJson(
        `${project(projectId)}/book-blueprints/${id(blueprint.id)}/send`,
        { cloud_consent: consent },
        (value) => parseBlueprint(value, projectId),
        await csrf(blueprint.version),
      ),
    ),
  adoptBlueprint: (
    projectId: string,
    blueprint: Blueprint,
    cards: readonly string[],
    edits: Readonly<Record<string, Readonly<Record<string, unknown>>>> = {},
    endingGoalId?: string,
  ) =>
    request(async () =>
      postJson(
        `${project(projectId)}/book-blueprints/${id(blueprint.id)}/adopt`,
        {
          cards,
          edits,
          ...(endingGoalId ? { ending_goal_id: endingGoalId } : {}),
        },
        (value) => parseBlueprint(value, projectId),
        await csrf(blueprint.version),
      ),
    ),
};
export type BookPlanClient = typeof bookPlanClient;

/** Plan nodes an agenda or a stage may depend on, with readable labels. */
export function nodeOptions(
  board: BookPlanBoard,
  plan: ArcPlan,
  events: readonly StoryEvent[],
): { readonly key: string; readonly label: string }[] {
  return [
    ...board.lines.flatMap((line) =>
      line.stages.map((view) => ({
        key: view.key,
        label: `阶段：${line.title} · ${view.stage.title}`,
      })),
    ),
    ...plan.goals.map((view) => ({
      key: `goal:${view.goal.id}`,
      label: `目标：${view.goal.title}`,
    })),
    ...board.threads.map((item) => ({
      key: `thread:${item.thread_id}`,
      label: `伏笔：${item.title}`,
    })),
    ...events.map((event) => ({
      key: `event:${event.id}`,
      label: `事件：${event.title}`,
    })),
  ];
}

/** Only the document fields: ids and versions never travel in the body. */
export function agendaDocument(agenda: AgendaDocument): AgendaDocument {
  return {
    character_id: agenda.character_id,
    title: agenda.title,
    plan: agenda.plan,
    goal: agenda.goal,
    alliances: agenda.alliances,
    misjudgments: agenda.misjudgments,
    depends_on: agenda.depends_on,
    consequences: agenda.consequences,
    reaction: agenda.reaction,
    decided: agenda.decided,
    status: agenda.status,
    note: agenda.note,
    archived: agenda.archived,
    withdraw_reason: agenda.withdraw_reason,
  };
}
