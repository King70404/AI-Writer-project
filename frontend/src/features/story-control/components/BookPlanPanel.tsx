import { useCallback, useEffect, useState, type ReactNode } from "react";

import { OperationSendGuard } from "../../usage/components/SendEstimatePanel";
import {
  ALLIANCE_LABELS,
  CARD_LABELS,
  DISPOSITION_LABELS,
  LINE_LABELS,
  REACTION_LABELS,
  STAGE_LABELS,
  bookPlanClient,
  bookPlanError,
  agendaDocument,
  nodeOptions,
  type AgendaDocument,
  type AgendaView,
  type Blueprint,
  type BookPlanBoard,
  type BookPlanClient,
  type DispositionKind,
  type GoalLine,
  type GoalStage,
  type ImpactPreview,
  type LineView,
  type ReactionKind,
  type StageStatus,
  type ThreadTurns,
} from "../api/bookPlan";
import { planProposalClient, type ProposalModel } from "../api/planProposal";
import type { ArcPlan, StoryEvent } from "../api/storyControl";

type Models = () => Promise<readonly ProposalModel[]>;
const OPEN_THREADS = new Set(["planned", "planted", "advancing"]);

function Field({
  label,
  children,
}: {
  readonly label: string;
  readonly children: ReactNode;
}) {
  return (
    <label className="story-control__field">
      <span>{label}</span>
      {children}
    </label>
  );
}

function lines(text: string): string[] {
  return text
    .split("\n")
    .map((item) => item.trim())
    .filter(Boolean)
    .filter((item, index, all) => all.indexOf(item) === index);
}

function chapterLabel(plan: ArcPlan, chapterId: string): string {
  const chapter = plan.chapters.find((item) => item.chapter_id === chapterId);
  return chapter
    ? `第${chapter.volume_position}卷第${chapter.position}章「${chapter.title}」`
    : "未知章节";
}

function NodePicker({
  options,
  value,
  onChange,
  label,
}: {
  readonly options: readonly { readonly key: string; readonly label: string }[];
  readonly value: readonly string[];
  readonly onChange: (next: string[]) => void;
  readonly label: string;
}) {
  return (
    <fieldset>
      <legend>{label}</legend>
      {options.length === 0 ? <p>还没有可依赖的节点。</p> : null}
      {options.map((option) => (
        <label key={option.key}>
          <input
            type="checkbox"
            checked={value.includes(option.key)}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...value, option.key]
                  : value.filter((item) => item !== option.key),
              )
            }
          />
          {option.label}
        </label>
      ))}
    </fieldset>
  );
}

// ---------------------------------------------------------------- blueprint

function BlueprintBox({
  projectId,
  plan,
  client,
  models,
  onAdopted,
}: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly client: BookPlanClient;
  readonly models: Models;
  readonly onAdopted: () => void;
}) {
  const [profiles, setProfiles] = useState<readonly ProposalModel[]>([]);
  const [profileId, setProfileId] = useState("");
  const [source, setSource] = useState<"inspiration" | "manuscript">(
    "inspiration",
  );
  const [inspiration, setInspiration] = useState("");
  const [chapters, setChapters] = useState<readonly string[]>([]);
  const [authorRequest, setAuthorRequest] = useState("");
  const [blueprint, setBlueprint] = useState<Blueprint | null>(null);
  const [consent, setConsent] = useState(false);
  const [selected, setSelected] = useState<readonly string[]>([]);
  const [endingGoal, setEndingGoal] = useState("");
  const [growthCharacter, setGrowthCharacter] = useState<
    Readonly<Record<string, string>>
  >({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    models()
      .then((items) => {
        if (!alive) return;
        setProfiles(items);
        setProfileId((current) => current || (items[0]?.id ?? ""));
      })
      .catch((reason: unknown) => {
        if (alive) setError(bookPlanError(reason).message);
      });
    return () => {
      alive = false;
    };
  }, [models]);

  const act = async (label: string, action: () => Promise<void>) => {
    setBusy(label);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(bookPlanError(reason).message);
    } finally {
      setBusy("");
    }
  };
  const loadEstimate = useCallback(
    () =>
      blueprint
        ? client.estimateBlueprint(projectId, blueprint.id)
        : Promise.reject(new Error("no blueprint")),
    [blueprint, client, projectId],
  );
  const bookGoals = plan.goals.filter(
    (view) => view.goal.scope === "book" && view.goal.status === "active",
  );
  const ready =
    profileId &&
    (source === "inspiration" ? inspiration.trim() : chapters.length > 0);

  return (
    <div className="book-plan__blueprint">
      <h5>全书构想候选（从一句灵感或旧稿）</h5>
      <p className="story-control__note">
        准备只冻结请求、不调用模型；确认预估后发送一次。卡片只是候选：只有你勾选采用的才写入规划；结局只会成为备选，不会替你定下。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      {busy ? <p role="status">{busy}</p> : null}
      <fieldset>
        <legend>来源</legend>
        <label>
          <input
            type="radio"
            checked={source === "inspiration"}
            onChange={() => setSource("inspiration")}
          />
          一句灵感
        </label>
        <label>
          <input
            type="radio"
            checked={source === "manuscript"}
            onChange={() => setSource("manuscript")}
          />
          旧稿章节（最多 10 章、3 万字）
        </label>
      </fieldset>
      {source === "inspiration" ? (
        <Field label="灵感">
          <textarea
            value={inspiration}
            maxLength={2000}
            onChange={(event) => setInspiration(event.target.value)}
          />
        </Field>
      ) : (
        <fieldset>
          <legend>选择旧稿章节</legend>
          {plan.chapters.map((chapter) => (
            <label key={chapter.chapter_id}>
              <input
                type="checkbox"
                checked={chapters.includes(chapter.chapter_id)}
                onChange={(event) =>
                  setChapters(
                    event.target.checked
                      ? [...chapters, chapter.chapter_id]
                      : chapters.filter((item) => item !== chapter.chapter_id),
                  )
                }
              />
              {chapterLabel(plan, chapter.chapter_id)}
            </label>
          ))}
        </fieldset>
      )}
      <Field label="额外要求（可选）">
        <input
          value={authorRequest}
          maxLength={500}
          onChange={(event) => setAuthorRequest(event.target.value)}
        />
      </Field>
      <Field label="模型">
        <select
          value={profileId}
          onChange={(event) => setProfileId(event.target.value)}
        >
          {profiles.length === 0 ? (
            <option value="">没有可用模型</option>
          ) : null}
          {profiles.map((model) => (
            <option key={model.id} value={model.id}>
              {model.name}
            </option>
          ))}
        </select>
      </Field>
      <button
        type="button"
        disabled={!ready || Boolean(busy)}
        onClick={() =>
          void act("正在冻结构想请求（不调用模型）…", async () => {
            setBlueprint(
              await client.prepareBlueprint(projectId, {
                profile_id: profileId,
                source,
                inspiration: source === "inspiration" ? inspiration.trim() : "",
                chapter_ids: source === "manuscript" ? chapters : [],
                author_request: authorRequest.trim(),
              }),
            );
            setConsent(false);
            setSelected([]);
          })
        }
      >
        准备全书构想
      </button>
      {blueprint ? (
        <div>
          <details>
            <summary>查看将发送的完整内容</summary>
            <pre className="story-control__preview">
              {blueprint.request_preview}
            </pre>
          </details>
          {blueprint.status === "ready" ? (
            <OperationSendGuard
              loadEstimate={loadEstimate}
              refreshKey={`${blueprint.id}:${blueprint.version}`}
            >
              {(allowed) => (
                <div>
                  {blueprint.model_kind === "cloud" ? (
                    <label>
                      <input
                        type="checkbox"
                        checked={consent}
                        onChange={(event) => setConsent(event.target.checked)}
                      />
                      同意把上述冻结内容发送给云端模型
                    </label>
                  ) : null}
                  <button
                    type="button"
                    disabled={
                      !allowed ||
                      Boolean(busy) ||
                      (blueprint.model_kind === "cloud" && !consent)
                    }
                    onClick={() =>
                      void act("正在发送一次并等待构想候选…", async () => {
                        setBlueprint(
                          await client.sendBlueprint(
                            projectId,
                            blueprint,
                            consent,
                          ),
                        );
                      })
                    }
                  >
                    发送一次，生成构想候选
                  </button>
                </div>
              )}
            </OperationSendGuard>
          ) : null}
          {blueprint.status === "failed" ? (
            <div role="alert">
              <p>
                本次构想失败（{blueprint.error ?? "未知原因"}
                ），没有自动重试，规划未改变。
              </p>
              {blueprint.evidence ? (
                <details>
                  <summary>模型原始回复</summary>
                  <pre className="story-control__preview">
                    {blueprint.evidence}
                  </pre>
                </details>
              ) : null}
            </div>
          ) : null}
          {blueprint.status === "completed" ? (
            <div>
              {blueprint.summary ? <p>{blueprint.summary}</p> : null}
              {blueprint.questions.length ? (
                <div role="note">
                  <h6>需要你决定的问题（模型不替你决定）</h6>
                  <ul>
                    {blueprint.questions.map((question) => (
                      <li key={question}>{question}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <ul className="story-control__list">
                {blueprint.cards.map((card) => {
                  const named = card.card.title ?? card.card.name;
                  const title = typeof named === "string" ? named : card.key;
                  const needsCharacter = card.issues.some(
                    (issue) => issue.code === "needs_character",
                  );
                  const otherIssues = card.issues.filter(
                    (issue) => issue.code !== "needs_character",
                  );
                  const chosen = growthCharacter[card.key];
                  const blocked =
                    otherIssues.length > 0 || (needsCharacter && !chosen);
                  return (
                    <li key={card.key}>
                      <label>
                        <input
                          type="checkbox"
                          disabled={card.receipt !== null || blocked}
                          checked={selected.includes(card.key)}
                          onChange={(event) =>
                            setSelected(
                              event.target.checked
                                ? [...selected, card.key]
                                : selected.filter((item) => item !== card.key),
                            )
                          }
                        />
                        【{CARD_LABELS[card.kind]}】{title}
                      </label>
                      {card.kind === "ending" ? (
                        <span>（备选结局）</span>
                      ) : null}
                      {card.receipt ? (
                        <span>
                          {" "}
                          · 已采用
                          {card.receipt.action === "already"
                            ? "（未重复写入）"
                            : ""}
                        </span>
                      ) : null}
                      {otherIssues.map((issue) => (
                        <p key={issue.code} role="note">
                          不能采用：{issue.detail}
                        </p>
                      ))}
                      {needsCharacter && card.receipt === null ? (
                        <Field label="成长归属的已有人物">
                          <select
                            value={chosen ?? ""}
                            onChange={(event) =>
                              setGrowthCharacter({
                                ...growthCharacter,
                                [card.key]: event.target.value,
                              })
                            }
                          >
                            <option value="">请选择（未选不能采用）</option>
                            {plan.characters.map((item) => (
                              <option
                                key={item.character_id}
                                value={item.character_id}
                              >
                                {item.name}
                              </option>
                            ))}
                          </select>
                        </Field>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
              {selected.some((key) => key.startsWith("ending:")) ? (
                <Field label="结局备选挂到哪个全书目标">
                  <select
                    value={endingGoal}
                    onChange={(event) => setEndingGoal(event.target.value)}
                  >
                    <option value="">本次采用的核心矛盾（仅一条时）</option>
                    {bookGoals.map((view) => (
                      <option key={view.goal.id} value={view.goal.id}>
                        {view.goal.title}
                      </option>
                    ))}
                  </select>
                </Field>
              ) : null}
              <button
                type="button"
                disabled={selected.length === 0 || Boolean(busy)}
                onClick={() =>
                  void act("正在写入所选卡片…", async () => {
                    const edits = Object.fromEntries(
                      selected
                        .filter((key) => growthCharacter[key])
                        .map((key) => {
                          const card = blueprint.cards.find(
                            (item) => item.key === key,
                          );
                          return [
                            key,
                            {
                              ...card?.card,
                              character_id: growthCharacter[key],
                            },
                          ];
                        }),
                    );
                    setBlueprint(
                      await client.adoptBlueprint(
                        projectId,
                        blueprint,
                        selected,
                        edits,
                        endingGoal || undefined,
                      ),
                    );
                    setSelected([]);
                    onAdopted();
                  })
                }
              >
                采用所选
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------- lines and stages

function StageForm({
  options,
  onSave,
  onCancel,
}: {
  readonly options: readonly { readonly key: string; readonly label: string }[];
  readonly onSave: (stage: GoalStage) => void;
  readonly onCancel: () => void;
}) {
  const [title, setTitle] = useState("");
  const [change, setChange] = useState("");
  const [conditions, setConditions] = useState("");
  const [scenes, setScenes] = useState("");
  const [dependsOn, setDependsOn] = useState<string[]>([]);
  return (
    <form
      className="story-control__form"
      onSubmit={(event) => {
        event.preventDefault();
        onSave({
          id: `s${Date.now().toString(36)}`,
          title: title.trim(),
          change: change.trim(),
          payoff_conditions: lines(conditions),
          required_scenes: lines(scenes).map((item) => ({
            title: item,
            chapter_id: null,
            scene_id: null,
            note: "",
          })),
          depends_on: dependsOn,
          status: "planned",
          reason: "",
        });
      }}
    >
      <Field label="阶段名">
        <input
          value={title}
          required
          maxLength={120}
          onChange={(event) => setTitle(event.target.value)}
        />
      </Field>
      <Field label="阶段变化">
        <textarea
          value={change}
          onChange={(event) => setChange(event.target.value)}
        />
      </Field>
      <Field label="兑现条件（每行一条）">
        <textarea
          value={conditions}
          onChange={(event) => setConditions(event.target.value)}
        />
      </Field>
      <Field label="所需场景（每行一个）">
        <textarea
          value={scenes}
          onChange={(event) => setScenes(event.target.value)}
        />
      </Field>
      <NodePicker
        label="依赖（这些节点改动后本阶段需复核）"
        options={options}
        value={dependsOn}
        onChange={setDependsOn}
      />
      <button type="submit" disabled={!title.trim()}>
        保存阶段
      </button>
      <button type="button" onClick={onCancel}>
        取消
      </button>
    </form>
  );
}

function LineBox({
  line,
  plan,
  options,
  onSave,
  onImpact,
}: {
  readonly line: LineView;
  readonly plan: ArcPlan;
  readonly options: readonly { readonly key: string; readonly label: string }[];
  readonly onSave: (
    stages: readonly GoalStage[],
    reconfirm: readonly string[],
    done: string,
    lineKind?: GoalLine,
  ) => void;
  readonly onImpact: (key: string) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [statusOf, setStatusOf] = useState<string | null>(null);
  const [nextStatus, setNextStatus] = useState<StageStatus>("planned");
  const [reason, setReason] = useState("");
  const goal = plan.goals.find((view) => view.goal.id === line.goal_id)?.goal;
  const stages = line.stages.map((view) => view.stage);
  return (
    <li>
      <strong>
        {LINE_LABELS[line.line]}：{line.title}
      </strong>
      {line.status === "archived" ? "（已归档）" : ""}
      {line.conflict ? <p>矛盾：{line.conflict}</p> : null}
      {line.ending === "decided" ? (
        <p>结局（作者已定）：{line.outcome}</p>
      ) : null}
      {line.ending === "undecided" ? (
        <p role="note">
          结局：未决定
          {line.ending_options.length
            ? `（备选：${line.ending_options.map((item) => item.title).join("、")}）`
            : ""}
        </p>
      ) : null}
      {goal ? (
        <Field label="线别">
          <select
            value={line.line}
            onChange={(event) =>
              onSave(stages, [], "线别已保存。", event.target.value as GoalLine)
            }
          >
            {Object.entries(LINE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      <ol>
        {line.stages.map((view) => (
          <li key={view.key}>
            {view.stage.title}（{STAGE_LABELS[view.stage.status]}）
            {view.stage.change ? ` · 变化：${view.stage.change}` : ""}
            {view.stage.payoff_conditions.length
              ? ` · 兑现条件：${view.stage.payoff_conditions.join("；")}`
              : ""}
            {view.scenes.length
              ? ` · 所需场景：${view.scenes
                  .map((scene) =>
                    scene.chapter_title
                      ? `${scene.title}（${scene.chapter_title}）`
                      : scene.title,
                  )
                  .join("、")}`
              : ""}
            {view.stage.reason ? ` · 理由：${view.stage.reason}` : ""}
            {view.needs_review ? (
              <div role="note">
                需复核：所依赖的{" "}
                {view.changed
                  .map(
                    (item) =>
                      `${item.title}${item.change === "removed" ? "（已删除）" : "（已改动）"}`,
                  )
                  .join("、")}
                <button
                  type="button"
                  onClick={() =>
                    onSave(stages, [view.stage.id], "已确认该阶段仍然成立。")
                  }
                >
                  确认仍成立
                </button>
              </div>
            ) : null}
            <button type="button" onClick={() => onImpact(view.key)}>
              查看改动影响
            </button>
            <button
              type="button"
              onClick={() => {
                setStatusOf(view.stage.id);
                setNextStatus(view.stage.status);
                setReason(view.stage.reason);
              }}
            >
              改状态
            </button>
            {statusOf === view.stage.id ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  onSave(
                    stages.map((item) =>
                      item.id === view.stage.id
                        ? { ...item, status: nextStatus, reason: reason.trim() }
                        : item,
                    ),
                    [],
                    "阶段状态已保存。",
                  );
                  setStatusOf(null);
                }}
              >
                <Field label="状态">
                  <select
                    value={nextStatus}
                    onChange={(event) =>
                      setNextStatus(event.target.value as StageStatus)
                    }
                  >
                    {Object.entries(STAGE_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="理由（延后或放弃必填）">
                  <input
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                </Field>
                <button
                  type="submit"
                  disabled={
                    (nextStatus === "deferred" || nextStatus === "abandoned") &&
                    !reason.trim()
                  }
                >
                  保存状态
                </button>
              </form>
            ) : null}
          </li>
        ))}
      </ol>
      {goal ? (
        adding ? (
          <StageForm
            options={options}
            onCancel={() => setAdding(false)}
            onSave={(stage) => {
              onSave([...stages, stage], [], "阶段已添加。");
              setAdding(false);
            }}
          />
        ) : (
          <button type="button" onClick={() => setAdding(true)}>
            添加阶段
          </button>
        )
      ) : null}
    </li>
  );
}

// ---------------------------------------------------------------- agendas

function emptyAgenda(characterId: string): AgendaDocument {
  return {
    character_id: characterId,
    title: "",
    plan: "",
    goal: "",
    alliances: [],
    misjudgments: [],
    depends_on: [],
    reaction: { kind: "undecided", text: "", reason: "" },
    decided: false,
    status: "active",
    note: "",
    archived: false,
    withdraw_reason: "",
  };
}

function AgendaForm({
  plan,
  options,
  initial,
  onSave,
  onCancel,
}: {
  readonly plan: ArcPlan;
  readonly options: readonly { readonly key: string; readonly label: string }[];
  readonly initial: AgendaDocument;
  readonly onSave: (document: AgendaDocument) => void;
  readonly onCancel: () => void;
}) {
  const [draft, setDraft] = useState<AgendaDocument>(initial);
  const [misjudgments, setMisjudgments] = useState(
    initial.misjudgments
      .map((item) => `${item.about}｜${item.belief}`)
      .join("\n"),
  );
  const set = (changes: Partial<AgendaDocument>) =>
    setDraft((current) => ({ ...current, ...changes }));
  const allies = draft.alliances.map((item) => item.character_id);
  return (
    <form
      className="story-control__form"
      onSubmit={(event) => {
        event.preventDefault();
        onSave({
          ...draft,
          title: draft.title.trim(),
          misjudgments: lines(misjudgments)
            .map((line) => line.split("｜"))
            .filter((parts) => parts.length === 2 && parts[0] && parts[1])
            .map(([about, belief]) => ({
              about: about.trim(),
              belief: belief.trim(),
              proposition_id: null,
            })),
        });
      }}
    >
      <Field label="配角">
        <select
          value={draft.character_id}
          onChange={(event) => set({ character_id: event.target.value })}
        >
          <option value="">请选择</option>
          {plan.characters.map((item) => (
            <option key={item.character_id} value={item.character_id}>
              {item.name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="场外行动">
        <input
          value={draft.title}
          required
          maxLength={120}
          onChange={(event) => set({ title: event.target.value })}
        />
      </Field>
      <Field label="计划">
        <textarea
          value={draft.plan}
          onChange={(event) => set({ plan: event.target.value })}
        />
      </Field>
      <Field label="想要什么">
        <input
          value={draft.goal}
          onChange={(event) => set({ goal: event.target.value })}
        />
      </Field>
      <fieldset>
        <legend>联盟</legend>
        {plan.characters
          .filter((item) => item.character_id !== draft.character_id)
          .map((item) => (
            <label key={item.character_id}>
              <input
                type="checkbox"
                checked={allies.includes(item.character_id)}
                onChange={(event) =>
                  set({
                    alliances: event.target.checked
                      ? [
                          ...draft.alliances,
                          {
                            character_id: item.character_id,
                            kind: "ally",
                            note: "",
                          },
                        ]
                      : draft.alliances.filter(
                          (ally) => ally.character_id !== item.character_id,
                        ),
                  })
                }
              />
              {item.name}
            </label>
          ))}
      </fieldset>
      <Field label="误判（每行：关于什么｜误以为什么）">
        <textarea
          value={misjudgments}
          onChange={(event) => setMisjudgments(event.target.value)}
        />
      </Field>
      <NodePicker
        label="依赖的节点（通常是主角的选择）"
        options={options}
        value={draft.depends_on}
        onChange={(depends_on) => set({ depends_on })}
      />
      <label>
        <input
          type="checkbox"
          checked={draft.decided}
          onChange={(event) => set({ decided: event.target.checked })}
        />
        作者已确定为场外事实（不勾选即为暂定）
      </label>
      <button
        type="submit"
        disabled={!draft.character_id || !draft.title.trim()}
      >
        保存场外行动
      </button>
      <button type="button" onClick={onCancel}>
        取消
      </button>
    </form>
  );
}

function ReactionForm({
  options,
  view,
  onSave,
}: {
  readonly options: readonly { key: string; label: string }[];
  readonly view: AgendaView;
  readonly onSave: (document: AgendaDocument, reconfirm: boolean) => void;
}) {
  const [consequences, setConsequences] = useState(
    view.agenda.consequences ?? [],
  );
  const current = view.agenda.reaction;
  const [kind, setKind] = useState<ReactionKind>(current.kind);
  const [text, setText] = useState(current.text);
  const [reason, setReason] = useState(current.reason);
  const document = agendaDocument;
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSave(
          {
            ...document(view.agenda),
            consequences,
            status: kind === "leave" ? "departed" : "active",
            reaction: { kind, text: text.trim(), reason: reason.trim() },
          },
          false,
        );
      }}
    >
      <Field label="反应">
        <select
          value={kind}
          onChange={(event) => setKind(event.target.value as ReactionKind)}
        >
          {Object.entries(REACTION_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      <NodePicker
        label="行动结果影响哪些节点"
        options={options}
        value={consequences}
        onChange={setConsequences}
      />
      <p>登记后可沿目标、伏笔和事件追踪下一步反应，不会改写正文。</p>
      <Field label="具体做法">
        <input value={text} onChange={(event) => setText(event.target.value)} />
      </Field>
      <Field label="理由（未定以外必填）">
        <input
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </Field>
      <button type="submit" disabled={kind !== "undecided" && !reason.trim()}>
        记录反应
      </button>
      {view.needs_review ? (
        <button
          type="button"
          onClick={() => onSave(document(view.agenda), true)}
        >
          原反应仍成立
        </button>
      ) : null}
    </form>
  );
}

// ---------------------------------------------------------------- threads

function DisposeForm({
  thread,
  plan,
  onSave,
}: {
  readonly thread: ThreadTurns;
  readonly plan: ArcPlan;
  readonly onSave: (
    thread: ThreadTurns,
    input: Parameters<BookPlanClient["disposeThread"]>[2],
  ) => void;
}) {
  const [kind, setKind] = useState<DispositionKind>("delayed");
  const [reason, setReason] = useState("");
  const [chapter, setChapter] = useState("");
  const [content, setContent] = useState("");
  const [quote, setQuote] = useState("");
  const needsChapter = kind !== "transformed" && kind !== "abandoned";
  const quoted = kind === "partial_payoff" || kind === "paid_off";
  const ready =
    reason.trim() &&
    (!needsChapter || chapter) &&
    (!quoted || quote.trim()) &&
    (kind !== "transformed" || content.trim());
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const revision = plan.chapters.find(
          (item) => item.chapter_id === chapter,
        )?.revision_id;
        onSave(thread, {
          kind,
          reason: reason.trim(),
          ...(kind === "delayed" ? { payoff_chapter_id: chapter } : {}),
          ...(kind === "transformed" ? { content: content.trim() } : {}),
          ...(quoted && revision
            ? {
                evidence: {
                  chapter_id: chapter,
                  chapter_revision_id: revision,
                  quote: quote.trim(),
                },
              }
            : {}),
        });
      }}
    >
      <Field label="去向">
        <select
          value={kind}
          onChange={(event) => setKind(event.target.value as DispositionKind)}
        >
          {Object.entries(DISPOSITION_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      {needsChapter ? (
        <Field label={kind === "delayed" ? "改到哪一章兑现" : "证据所在章"}>
          <select
            value={chapter}
            onChange={(event) => setChapter(event.target.value)}
          >
            <option value="">请选择</option>
            {plan.chapters.map((item) => (
              <option key={item.chapter_id} value={item.chapter_id}>
                {chapterLabel(plan, item.chapter_id)}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      {kind === "transformed" ? (
        <Field label="变形后的说明">
          <textarea
            value={content}
            onChange={(event) => setContent(event.target.value)}
          />
        </Field>
      ) : null}
      {quoted ? (
        <Field label="原文（须逐字出自该章当前正文）">
          <input
            value={quote}
            onChange={(event) => setQuote(event.target.value)}
          />
        </Field>
      ) : null}
      <Field label="理由（必填）">
        <input
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </Field>
      <button type="submit" disabled={!ready}>
        记录去向
      </button>
    </form>
  );
}

// ---------------------------------------------------------------- panel

export function BookPlanPanel({
  projectId,
  plan,
  events,
  client = bookPlanClient,
  models = planProposalClient.models,
  onChanged,
}: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly client?: BookPlanClient;
  readonly models?: Models;
  readonly onChanged?: () => void;
}) {
  const [board, setBoard] = useState<BookPlanBoard | null>(null);
  const [dormantAfter, setDormantAfter] = useState(10);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [impact, setImpact] = useState<ImpactPreview | null>(null);
  const [agendaForm, setAgendaForm] = useState<AgendaView | "new" | null>(null);
  const [reacting, setReacting] = useState<string | null>(null);
  const [disposing, setDisposing] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setBoard(await client.board(projectId, dormantAfter));
      setError("");
    } catch (reason) {
      setError(bookPlanError(reason).message);
    }
  }, [client, dormantAfter, projectId]);
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);

  const run = async (
    action: () => Promise<unknown>,
    done: string,
    trace?: string,
  ) => {
    setBusy(true);
    setNotice("");
    try {
      await action();
      setNotice(done);
      setError("");
      setAgendaForm(null);
      setReacting(null);
      setImpact(null);
      setDisposing(null);
      await load();
      onChanged?.();
      if (trace) {
        try {
          setImpact(await client.impact(projectId, trace));
        } catch {
          setError("反应已保存，未能刷新影响列表，请重新追踪行动后果。");
        }
      }
    } catch (reason) {
      setError(bookPlanError(reason).message);
    } finally {
      setBusy(false);
    }
  };

  if (board === null)
    return error ? (
      <p role="alert">{error}</p>
    ) : (
      <p role="status">正在读取全书规划…</p>
    );
  const options = nodeOptions(board, plan, events);
  const open = board.threads.filter((item) => OPEN_THREADS.has(item.status));
  const turned = board.threads.filter((item) => item.dispositions.length);

  return (
    <div className="book-plan">
      <p className="story-control__note">
        改动一个节点后，只有依赖它的阶段和配角会标为“需复核”；其余保持原样。查看与预览不调用模型。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}
      {busy ? <p role="status">正在保存…</p> : null}

      {board.open_decisions.length ? (
        <div role="note">
          <h5>等待作者决定（{board.open_decisions.length}）</h5>
          <ul>
            {board.open_decisions.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <BlueprintBox
        projectId={projectId}
        plan={plan}
        client={client}
        models={models}
        onAdopted={() => {
          setNotice("已采用所选构想卡片，规划已更新。");
          void load();
          onChanged?.();
        }}
      />

      <h5>主支线与阶段</h5>
      {board.lines.length ? (
        <ul className="story-control__list">
          {board.lines.map((line) => (
            <LineBox
              key={line.goal_id}
              line={line}
              plan={plan}
              options={options.filter(
                (item) => !item.key.startsWith(`goal:${line.goal_id}`),
              )}
              onImpact={(key) =>
                void (async () => {
                  try {
                    setImpact(await client.impact(projectId, key));
                  } catch (reason) {
                    setError(bookPlanError(reason).message);
                  }
                })()
              }
              onSave={(stages, reconfirm, done, lineKind) => {
                const goal = plan.goals.find(
                  (view) => view.goal.id === line.goal_id,
                )?.goal;
                if (!goal) return;
                void run(
                  () =>
                    client.saveStages(
                      projectId,
                      goal,
                      stages,
                      reconfirm,
                      lineKind,
                    ),
                  done,
                );
              }}
            />
          ))}
        </ul>
      ) : (
        <p>还没有全书或分卷目标。可以在上方目标区新建，或采用全书构想候选。</p>
      )}
      {impact ? (
        <div role="note" className="book-plan__impact">
          <h6>改动“{impact.title}”会影响</h6>
          <p>以下是按已登记关联推演的影响，尚未成为既定事实。</p>
          {impact.affected.length ? (
            <ul>
              {impact.affected.map((item) => (
                <li key={item.key}>
                  第{item.depth}步 ·{" "}
                  {item.via && item.via !== impact.key
                    ? (impact.affected.find((v) => v.key === item.via)?.title ??
                        item.via) + " → "
                    : ""}
                  {item.title}
                  {item.kind === "agenda" && (
                    <button
                      type="button"
                      onClick={() => setReacting(item.key.slice(7))}
                    >
                      复核该人物反应
                    </button>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p>没有依赖它的阶段或配角。</p>
          )}
          <p>
            不受影响：{impact.unaffected_stages} 个阶段、
            {impact.unaffected_agendas} 个配角场外行动（保持原样）。
          </p>
          <button type="button" onClick={() => setImpact(null)}>
            关闭
          </button>
        </div>
      ) : null}

      <h5>配角场外行动</h5>
      {board.agendas.length ? (
        <ul className="story-control__list">
          {board.agendas.map((view) => (
            <li key={view.agenda.id}>
              <strong>
                {view.character_name ?? "未知人物"}：{view.agenda.title}
              </strong>
              {view.agenda.decided
                ? "（作者已定）"
                : "（暂定，不作为场外事实）"}
              {view.agenda.status === "departed" ? "（已离开）" : ""}
              {view.agenda.plan ? <p>计划：{view.agenda.plan}</p> : null}
              {view.agenda.alliances.length ? (
                <p>
                  联盟：
                  {view.agenda.alliances
                    .map(
                      (item) =>
                        `${view.ally_names[item.character_id] ?? "人物"}（${ALLIANCE_LABELS[item.kind]}）`,
                    )
                    .join("、")}
                </p>
              ) : null}
              {view.agenda.misjudgments.length ? (
                <p>
                  误判：
                  {view.agenda.misjudgments
                    .map((item) => `关于${item.about}，误以为${item.belief}`)
                    .join("；")}
                </p>
              ) : null}
              <p>
                反应：{REACTION_LABELS[view.agenda.reaction.kind]}
                {view.agenda.reaction.text
                  ? `，${view.agenda.reaction.text}`
                  : ""}
                {view.agenda.reaction.reason
                  ? `（理由：${view.agenda.reaction.reason}）`
                  : ""}
              </p>
              {view.needs_review ? (
                <p role="note">
                  需复核：{view.changed.map((item) => item.title).join("、")}{" "}
                  已改动，请重新确定反应（可拒绝、谈判或离开）。
                </p>
              ) : null}
              <button
                type="button"
                onClick={() =>
                  void client
                    .impact(projectId, "agenda:" + view.agenda.id)
                    .then(setImpact)
                    .catch((reason: unknown) =>
                      setError(bookPlanError(reason).message),
                    )
                }
              >
                追踪行动后果
              </button>
              <button type="button" onClick={() => setReacting(view.agenda.id)}>
                记录反应
              </button>
              <button type="button" onClick={() => setAgendaForm(view)}>
                修改
              </button>
              {reacting === view.agenda.id ? (
                <ReactionForm
                  options={options}
                  view={view}
                  onSave={(document, reconfirm) =>
                    void run(
                      () =>
                        client.saveAgenda(
                          projectId,
                          view.agenda,
                          document,
                          reconfirm,
                        ),
                      "反应已记录。",
                      document.consequences?.length
                        ? "agenda:" + view.agenda.id
                        : undefined,
                    )
                  }
                />
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p>还没有配角场外行动。</p>
      )}
      {agendaForm ? (
        <AgendaForm
          plan={plan}
          options={options}
          initial={
            agendaForm === "new"
              ? emptyAgenda("")
              : agendaDocument(agendaForm.agenda)
          }
          onCancel={() => setAgendaForm(null)}
          onSave={(document) =>
            void run(
              () =>
                client.saveAgenda(
                  projectId,
                  agendaForm === "new" ? null : agendaForm.agenda,
                  document,
                ),
              "场外行动已保存。",
            )
          }
        />
      ) : (
        <button type="button" onClick={() => setAgendaForm("new")}>
          新建配角场外行动
        </button>
      )}

      <h5>伏笔去向</h5>
      {open.length ? (
        <ul className="story-control__list">
          {open.map((item) => (
            <li key={item.thread_id}>
              {item.title}
              <button
                type="button"
                onClick={() => setDisposing(item.thread_id)}
              >
                记录去向
              </button>
              {disposing === item.thread_id ? (
                <DisposeForm
                  thread={item}
                  plan={plan}
                  onSave={(target, input) =>
                    void run(
                      () => client.disposeThread(projectId, target, input),
                      `伏笔已记录为“${DISPOSITION_LABELS[input.kind]}”。`,
                    )
                  }
                />
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p>没有未完结的伏笔。</p>
      )}
      {turned.length ? (
        <details>
          <summary>伏笔去向记录</summary>
          <ul>
            {turned.map((item) => (
              <li key={item.thread_id}>
                {item.title}：
                {item.dispositions
                  .map(
                    (turn) =>
                      `${DISPOSITION_LABELS[turn.kind]}（${turn.reason}）`,
                  )
                  .join(" → ")}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      <h5>长期搁置</h5>
      <Field label="超过多少章未出现算搁置">
        <input
          type="number"
          min={1}
          max={1000}
          value={dormantAfter}
          onChange={(event) =>
            setDormantAfter(
              Math.max(1, Math.min(1000, Number(event.target.value) || 1)),
            )
          }
        />
      </Field>
      {board.last_written_chapter_id === null ? (
        <p>还没有写下正文，无法判断搁置。</p>
      ) : board.dormant.length ? (
        <ul>
          {board.dormant.map((item) => (
            <li key={item.key}>
              {item.title}：{item.reason}
            </li>
          ))}
        </ul>
      ) : (
        <p>没有超过 {board.dormant_after} 章未出现的承诺、伏笔或人物。</p>
      )}
      {board.dormant_unknown.length ? (
        <details>
          <summary>无法判断（{board.dormant_unknown.length}）</summary>
          <ul>
            {board.dormant_unknown.map((item) => (
              <li key={item.key}>
                {item.title}：{item.reason}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

/** Collapsed until the author opens it, so the structure page makes no extra reads. */
export function BookPlanSection(props: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly client?: BookPlanClient;
  readonly models?: Models;
  readonly onChanged?: () => void;
}) {
  const [opened, setOpened] = useState(false);
  return (
    <details
      className="book-plan-section"
      onToggle={(event) => {
        if (event.currentTarget.open) setOpened(true);
      }}
    >
      <summary>
        全书、分卷与配角行动（主支线阶段、配角场外行动、伏笔去向、长期搁置）
      </summary>
      {opened ? <BookPlanPanel {...props} /> : null}
    </details>
  );
}
