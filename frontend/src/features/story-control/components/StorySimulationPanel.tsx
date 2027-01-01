import { bookPlanClient, type AgendaView } from "../api/bookPlan";
import { useCallback, useEffect, useState } from "react";

import {
  characterApiClient,
  type CharacterApiClient,
} from "../../character/api/client";
import { OperationSendGuard } from "../../usage/components/SendEstimatePanel";
import { planProposalClient, type ProposalModel } from "../api/planProposal";
import {
  MET_LABELS,
  PREREQUISITE_LABELS,
  REACH_LABELS,
  mergeOptions,
  simulationError,
  storySimulationClient,
  type AuthorReview,
  type Choice,
  type Simulation,
  type SimulationMode,
  type SimulationOption,
  type StorySimulationClient,
} from "../api/storySimulation";

type Models = () => Promise<readonly ProposalModel[]>;

function OptionBody({
  option,
  names,
}: {
  readonly option: SimulationOption;
  readonly names: Readonly<Record<string, string>>;
}) {
  const facts: [string, string][] = [
    ["代价", option.cost],
    ["预期", option.expected],
    ["可能反应", option.reactions],
    ["风险", option.risks],
  ];
  return (
    <div>
      <ul>
        {option.actions.map((action, index) => (
          <li key={`${action.character_id}-${index}`}>
            <strong>{names[action.character_id] ?? "人物"}</strong>：
            {action.action}
            {action.motive ? `（动机：${action.motive}）` : ""}
            {action.basis.length ? (
              <span> · 依据 {action.basis.length} 条本人资料</span>
            ) : (
              <span> · 未注明依据</span>
            )}
            {action.prerequisites.length ? (
              <ul>
                {action.prerequisites.map((need, position) => (
                  <li key={position}>
                    前提·{PREREQUISITE_LABELS[need.kind]}：{need.need}（
                    {MET_LABELS[need.met]}）
                    {need.supply ? `，补足：${need.supply}` : ""}
                  </li>
                ))}
              </ul>
            ) : null}
          </li>
        ))}
      </ul>
      {facts
        .filter(([, text]) => text)
        .map(([label, text]) => (
          <p key={label}>
            {label}：{text}
          </p>
        ))}
      {option.infeasible.length ? (
        <p>不可行点：{option.infeasible.join("；")}</p>
      ) : null}
      {REACH_LABELS[option.reaches_outcome] ? (
        <p>结局：{REACH_LABELS[option.reaches_outcome]}</p>
      ) : null}
      {option.missing.length ? <p>还缺：{option.missing.join("；")}</p> : null}
      {option.setups.length ? (
        <p>可补写铺垫：{option.setups.join("；")}</p>
      ) : null}
    </div>
  );
}

function OptionEditor({
  draft,
  names,
  onChange,
}: {
  readonly draft: SimulationOption;
  readonly names: Readonly<Record<string, string>>;
  readonly onChange: (option: SimulationOption) => void;
}) {
  const setAction = (index: number, patch: Record<string, unknown>) =>
    onChange({
      ...draft,
      actions: draft.actions.map((item, position) =>
        position === index ? { ...item, ...patch } : item,
      ),
    });
  return (
    <div>
      <label className="story-control__field">
        <span>方案名（最多 120 字）</span>
        <input
          maxLength={120}
          value={draft.title}
          onChange={(event) =>
            onChange({ ...draft, title: event.target.value })
          }
        />
      </label>
      {draft.actions.map((action, index) => (
        <fieldset key={`${action.character_id}-${index}`}>
          <legend>{names[action.character_id] ?? "人物"}的行动</legend>
          <label className="story-control__field">
            <span>行动</span>
            <textarea
              maxLength={1000}
              value={action.action}
              onChange={(event) =>
                setAction(index, { action: event.target.value })
              }
            />
          </label>
          <label className="story-control__field">
            <span>动机</span>
            <textarea
              maxLength={1000}
              value={action.motive}
              onChange={(event) =>
                setAction(index, { motive: event.target.value })
              }
            />
          </label>
          {action.basis.length ? (
            <label>
              <input
                type="checkbox"
                checked
                onChange={() => setAction(index, { basis: [] })}
              />
              保留依据（{action.basis.length}
              条；取消勾选可去掉越界引用，之后需要写明前提）
            </label>
          ) : null}
          {action.prerequisites.map((need, position) => (
            <label key={position} className="story-control__field">
              <span>
                补足前提“{need.need}”的方式（{MET_LABELS[need.met]}）
              </span>
              <input
                maxLength={300}
                value={need.supply}
                onChange={(event) =>
                  setAction(index, {
                    prerequisites: action.prerequisites.map((item, at) =>
                      at === position
                        ? { ...item, supply: event.target.value }
                        : item,
                    ),
                  })
                }
              />
            </label>
          ))}
        </fieldset>
      ))}
      <label className="story-control__field">
        <span>预期（采用时在本场结束条件为空时写入）</span>
        <textarea
          maxLength={1000}
          value={draft.expected}
          onChange={(event) =>
            onChange({ ...draft, expected: event.target.value })
          }
        />
      </label>
    </div>
  );
}

function review(simulation: Simulation): AuthorReview {
  return simulation.review;
}

/**
 * P1-05 推演关键选择。每个人物只拿自己能接触的资料；准备与预估不调用模型，作者确认后只发送一次。
 * 方案只是候选：可修改、合并、舍弃、指定暂不解释的异常；采用的一条写入所选场景的本场目标，
 * 其余方案只留在推演记录里，不会成为事实。没有冲突的安静场景不必推演，可直接生成。
 */
export function StorySimulationPanel({
  projectId,
  chapterId,
  scene,
  onAdopted,
  client = storySimulationClient,
  models = planProposalClient.models,
  characterClient = characterApiClient,
}: {
  readonly projectId: string;
  readonly chapterId: string;
  /** 写作台“本步目标”所选场景；采用时写入它的本场目标。 */
  readonly scene: {
    readonly scene_id: string;
    readonly scene_version: string;
  } | null;
  readonly onAdopted?: () => void;
  readonly client?: StorySimulationClient;
  readonly models?: Models;
  readonly characterClient?: Pick<CharacterApiClient, "listCharacters">;
}) {
  const [open, setOpen] = useState(false);
  const [profiles, setProfiles] = useState<readonly ProposalModel[]>([]);
  const [profileId, setProfileId] = useState("");
  const [names, setNames] = useState<Readonly<Record<string, string>>>({});
  const [chosen, setChosen] = useState<readonly string[]>([]);
  const [mode, setMode] = useState<SimulationMode>("situation");
  const [agendas, setAgendas] = useState<readonly AgendaView[] | null>(null);
  const [selectedPlans, setSelectedPlans] = useState<Record<string, string>>(
    {},
  );
  const picked = (agendas ?? []).filter(
    ({ agenda }) =>
      chosen.includes(agenda.character_id) &&
      selectedPlans[agenda.character_id] === agenda.id,
  );
  const [situation, setSituation] = useState("");
  const [outcome, setOutcome] = useState("");
  const [authorRequest, setAuthorRequest] = useState("");
  const [simulation, setSimulation] = useState<Simulation | null>(null);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<SimulationOption | null>(null);
  const [merging, setMerging] = useState<readonly number[]>([]);
  const [mergeTitle, setMergeTitle] = useState("");
  const [anomalies, setAnomalies] = useState("");

  useEffect(() => {
    if (!open) return;
    let alive = true;
    Promise.all([
      models(),
      characterClient.listCharacters({ projectId, limit: 100 }),
    ])
      .then(([items, page]) => {
        if (!alive) return;
        setProfiles(items);
        setProfileId((current) => current || (items[0]?.id ?? ""));
        setNames(
          Object.fromEntries(
            page.items.map((item) => [item.character_id, item.name]),
          ),
        );
      })
      .catch((reason: unknown) => {
        if (alive) setError(simulationError(reason).message);
      });
    return () => {
      alive = false;
    };
  }, [open, models, characterClient, projectId]);

  const show = (next: Simulation) => {
    setSimulation(next);
    setAnomalies(next.review.anomalies.join("\n"));
  };

  const act = async (label: string, action: () => Promise<void>) => {
    setBusy(label);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(simulationError(reason).message);
    } finally {
      setBusy("");
    }
  };

  const prepare = () =>
    act(
      "正在为每位人物选取其可接触的资料并冻结请求（不调用模型）…",
      async () => {
        const next = await client.prepare(projectId, {
          chapter_id: chapterId,
          profile_id: profileId,
          mode,
          character_ids: chosen,
          ...(picked.length
            ? {
                agenda_versions: Object.fromEntries(
                  picked.map(({ agenda }) => [agenda.id, agenda.version]),
                ),
              }
            : {}),
          situation: situation.trim(),
          outcome: mode === "outcome" ? outcome.trim() : "",
          author_request: authorRequest.trim(),
          ...(scene ?? {}),
        });
        show(next);
        setConsent(false);
      },
    );

  const loadEstimate = useCallback(
    () =>
      simulation
        ? client.estimate(projectId, simulation.id)
        : Promise.reject(new Error("no simulation")),
    [client, projectId, simulation],
  );

  const send = () =>
    act("正在发送一次并等待推演方案…", async () => {
      if (!simulation) return;
      show(await client.send(projectId, simulation, consent));
    });

  const saveReview = (changes: Partial<AuthorReview>, label: string) =>
    act(label, async () => {
      if (!simulation) return;
      const current = review(simulation);
      show(
        await client.review(projectId, simulation, {
          ...current,
          anomalies: anomalies
            .split("\n")
            .map((item) => item.trim())
            .filter(Boolean)
            .filter((item, index, all) => all.indexOf(item) === index),
          ...changes,
        }),
      );
      setEditing(null);
      setDraft(null);
    });

  const saveEdit = (choice: Choice, option: SimulationOption | null) => {
    if (!simulation) return;
    const current = review(simulation);
    const [kind, raw] = choice.choice.split(":");
    const index = Number(raw);
    if (kind === "merged") {
      void saveReview(
        {
          merged:
            option === null
              ? current.merged.filter((_, at) => at !== index)
              : current.merged.map((item, at) =>
                  at === index ? { ...item, option } : item,
                ),
        },
        option ? "正在保存修改（不写入故事）…" : "正在删除合并方案…",
      );
      return;
    }
    const edits = { ...current.edits };
    if (option === null) delete edits[raw];
    else edits[raw] = option;
    void saveReview(
      { edits },
      option ? "正在保存修改（不写入故事）…" : "正在恢复模型原方案…",
    );
  };

  const toggleDiscard = (index: number) => {
    if (!simulation) return;
    const current = review(simulation).discarded;
    void saveReview(
      {
        discarded: current.includes(index)
          ? current.filter((item) => item !== index)
          : [...current, index],
      },
      "正在保存取舍（不写入故事）…",
    );
  };

  const merge = () => {
    if (!simulation) return;
    const options = merging.map(
      (index) =>
        simulation.choices.find((item) => item.choice === `option:${index}`)!
          .option,
    );
    void saveReview(
      {
        merged: [
          ...review(simulation).merged,
          {
            merged_from: merging,
            option: mergeOptions(mergeTitle || "合并方案", options),
          },
        ],
      },
      "正在保存合并方案（不写入故事）…",
    );
    setMerging([]);
    setMergeTitle("");
  };

  const adopt = (choice: Choice) =>
    act("正在把所选方案写入本场目标…", async () => {
      if (!simulation || !scene) return;
      show(await client.adopt(projectId, simulation, choice.choice, scene));
      onAdopted?.();
    });

  const frozenNames = Object.fromEntries(
    simulation?.characters.map((item) => [item.character_id, item.name]) ?? [],
  );
  const shown = { ...names, ...frozenNames };
  const locked = Boolean(busy);
  const adopted = simulation?.adoption ?? null;

  return (
    <details
      className="story-control__simulation"
      onToggle={(event) => {
        // 展开前不读取模型和人物列表。
        if (event.currentTarget.open) setOpen(true);
      }}
    >
      <summary>推演关键选择（可选）</summary>
      {!open ? null : (
        <section aria-label="推演关键选择">
          <p>
            每位人物只按自己能接触的资料（本人认知、处境、内在档案、亲历事件）推演；
            正文、设定、作者计划和其他人物的秘密不交给他。方案只是候选，采用的一条写入所选场景的本场目标。
            没有冲突的安静场景不必推演，可直接生成。
          </p>
          {error ? <p role="alert">{error}</p> : null}
          {busy ? <p role="status">{busy}</p> : null}

          {simulation === null ? (
            <div>
              <fieldset>
                <legend>入口</legend>
                <label>
                  <input
                    type="radio"
                    name="simulation-mode"
                    checked={mode === "situation"}
                    onChange={() => setMode("situation")}
                  />
                  给定局面，推演行动
                </label>
                <label>
                  <input
                    type="radio"
                    name="simulation-mode"
                    checked={mode === "outcome"}
                    onChange={() => setMode("outcome")}
                  />
                  给定结局，逆推缺失的动机与条件
                </label>
              </fieldset>
              <fieldset>
                <legend>参与推演的人物（最多 4 位）</legend>
                {Object.entries(names).length === 0 ? (
                  <p>本书还没有人物。</p>
                ) : null}
                {Object.entries(names).map(([characterId, name]) => (
                  <label key={characterId}>
                    <input
                      type="checkbox"
                      checked={chosen.includes(characterId)}
                      disabled={
                        !chosen.includes(characterId) && chosen.length >= 4
                      }
                      onChange={() =>
                        setChosen((current) =>
                          current.includes(characterId)
                            ? current.filter((item) => item !== characterId)
                            : [...current, characterId],
                        )
                      }
                    />
                    {name}
                  </label>
                ))}
                {chosen.length > 0 && (
                  <div>
                    <button
                      type="button"
                      disabled={!!busy}
                      onClick={() =>
                        void act("读取场外计划", async () => {
                          const board = await bookPlanClient.board(
                            projectId,
                            10,
                          );
                          setAgendas(board.agendas);
                          setSelectedPlans({});
                        })
                      }
                    >
                      {agendas ? "刷新场外计划" : "选择配角场外计划"}
                    </button>
                    {agendas && (
                      <>
                        <p>
                          仅勾选本场时点已经成立的计划。每人可带入一条，目标、原计划与可能的误判只交给本人。暂定、离开或需复核的行动不可用。
                        </p>
                        {chosen.map((id) => {
                          const options = agendas.filter(
                            (v) => v.agenda.character_id === id,
                          );
                          return (
                            <label key={id}>
                              {names[id]}的场外计划
                              <select
                                value={selectedPlans[id] ?? ""}
                                onChange={(event) =>
                                  setSelectedPlans({
                                    ...selectedPlans,
                                    [id]: event.target.value,
                                  })
                                }
                              >
                                <option value="">不带入</option>
                                {options.map(({ agenda, needs_review }) => (
                                  <option
                                    key={agenda.id}
                                    value={agenda.id}
                                    disabled={
                                      !agenda.decided ||
                                      needs_review ||
                                      agenda.status !== "active"
                                    }
                                  >
                                    {agenda.title}
                                    {needs_review
                                      ? "（需复核）"
                                      : !agenda.decided
                                        ? "（暂定）"
                                        : agenda.status !== "active"
                                          ? "（已离开）"
                                          : ""}
                                  </option>
                                ))}
                              </select>
                            </label>
                          );
                        })}
                        {picked.map(({ agenda }) => (
                          <p key={agenda.id}>
                            {names[agenda.character_id]} ·{" "}
                            {agenda.goal || "未填目标"} ·{" "}
                            {agenda.plan || "未填计划"} · 误判{" "}
                            {agenda.misjudgments.length} 条
                          </p>
                        ))}
                      </>
                    )}
                  </div>
                )}
              </fieldset>
              <label className="story-control__field">
                <span>
                  给定局面（所有参与人物都可知；留空时用所选场景的开场局面，最多
                  2000 字）
                </span>
                <textarea
                  maxLength={2000}
                  value={situation}
                  onChange={(event) => setSituation(event.target.value)}
                />
              </label>
              {mode === "outcome" ? (
                <label className="story-control__field">
                  <span>
                    要达成的结局（作者计划，人物并不知道；最多 1000 字）
                  </span>
                  <textarea
                    maxLength={1000}
                    value={outcome}
                    onChange={(event) => setOutcome(event.target.value)}
                  />
                </label>
              ) : null}
              <label className="story-control__field">
                <span>推演要求（可选，最多 500 字）</span>
                <textarea
                  maxLength={500}
                  value={authorRequest}
                  onChange={(event) => setAuthorRequest(event.target.value)}
                />
              </label>
              <p>
                {scene
                  ? "将以写作台“本步目标”所选场景准备；采用时写入该场景。"
                  : "未选择本步目标场景：可以推演，但采用前需要先在“本步目标”选择场景。"}
              </p>
              <label className="story-control__field">
                <span>模型</span>
                <select
                  value={profileId}
                  onChange={(event) => setProfileId(event.target.value)}
                >
                  {profiles.length === 0 ? (
                    <option value="">请先在 AI 设置中添加模型</option>
                  ) : null}
                  {profiles.map((model) => (
                    <option key={model.id} value={model.id}>
                      {model.name}（{model.kind === "cloud" ? "云端" : "本机"}）
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                disabled={
                  !profileId ||
                  chosen.length === 0 ||
                  (mode === "outcome" && !outcome.trim()) ||
                  locked
                }
                onClick={() => void prepare()}
              >
                准备推演（冻结请求，不调用模型）
              </button>
            </div>
          ) : (
            <div>
              <p>
                {simulation.mode === "situation" ? "给定局面" : "给定结局"} ·
                模型 {simulation.model_name}
                {simulation.scene ? ` · 场景「${simulation.scene.title}」` : ""}
              </p>
              <details>
                <summary>每位人物实际可接触的资料</summary>
                {simulation.characters.map((item) => (
                  <div key={item.character_id}>
                    <h6>
                      {item.name}：纳入 {item.item_count} 条
                    </h6>
                    <ul>
                      {item.lines.map((line) => (
                        <li key={`${line.decision}-${line.key}`}>
                          {line.decision === "included" ? "纳入" : "未纳入"}：
                          {line.title}——{line.reason}
                        </li>
                      ))}
                    </ul>
                    {item.notes.map((note) => (
                      <p key={note}>{note}</p>
                    ))}
                  </div>
                ))}
              </details>
              <details>
                <summary>查看将发送的完整内容</summary>
                <pre className="story-control__preview">
                  {simulation.request_preview}
                </pre>
              </details>

              {simulation.status === "ready" ? (
                <OperationSendGuard
                  loadEstimate={loadEstimate}
                  refreshKey={`${simulation.id}:${simulation.version}`}
                >
                  {(allowed) => (
                    <div>
                      {simulation.model_kind === "cloud" ? (
                        <label>
                          <input
                            type="checkbox"
                            checked={consent}
                            onChange={(event) =>
                              setConsent(event.target.checked)
                            }
                          />
                          同意把上述冻结内容发送给云端模型
                        </label>
                      ) : null}
                      <button
                        type="button"
                        disabled={
                          !allowed ||
                          locked ||
                          (simulation.model_kind === "cloud" && !consent)
                        }
                        onClick={() => void send()}
                      >
                        发送一次，生成推演方案
                      </button>
                    </div>
                  )}
                </OperationSendGuard>
              ) : null}

              {simulation.status === "failed" ? (
                <div role="alert">
                  <p>
                    本次推演失败（{simulation.error ?? "未知原因"}
                    ），没有自动重试，故事资料未改变。
                  </p>
                  {simulation.evidence ? (
                    <details>
                      <summary>模型原始回复</summary>
                      <pre className="story-control__preview">
                        {simulation.evidence}
                      </pre>
                    </details>
                  ) : null}
                </div>
              ) : null}

              {simulation.status === "completed" ? (
                <div>
                  {simulation.summary ? (
                    <p>思路：{simulation.summary}</p>
                  ) : null}
                  {simulation.quiet ? (
                    <p>模型认为本场没有真正的冲突或选择，可以直接写。</p>
                  ) : null}
                  {adopted ? (
                    <p role="status">
                      已采用「
                      {simulation.choices.find(
                        (item) => item.choice === adopted.choice,
                      )?.title ?? adopted.choice}
                      」，写入本场目标（规划第 {adopted.plan_version}{" "}
                      版）。其余方案只保留在本次推演中，不会成为事实。
                    </p>
                  ) : null}
                  <ol>
                    {simulation.choices.map((choice) => (
                      <li key={choice.choice}>
                        <h6>
                          {choice.choice.startsWith("merged")
                            ? "合并方案"
                            : "方案"}
                          「{choice.title}」
                          {choice.edited && !choice.merged_from.length
                            ? "（已修改）"
                            : ""}
                          {choice.discarded ? "（已舍弃）" : ""}
                          {choice.merged_from.length
                            ? `（由方案 ${choice.merged_from.map((item) => item + 1).join("、")} 合并）`
                            : ""}
                        </h6>
                        {editing === choice.choice && draft ? (
                          <div>
                            <OptionEditor
                              draft={draft}
                              names={shown}
                              onChange={setDraft}
                            />
                            <button
                              type="button"
                              disabled={locked || !draft.title.trim()}
                              onClick={() => saveEdit(choice, draft)}
                            >
                              保存修改
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setEditing(null);
                                setDraft(null);
                              }}
                            >
                              取消
                            </button>
                          </div>
                        ) : (
                          <OptionBody option={choice.option} names={shown} />
                        )}
                        {choice.issues.length ? (
                          <ul role="alert">
                            {choice.issues.map((issue, index) => (
                              <li key={index}>{issue.detail}</li>
                            ))}
                          </ul>
                        ) : null}
                        {!adopted && editing !== choice.choice ? (
                          <div>
                            <button
                              type="button"
                              disabled={locked}
                              onClick={() => {
                                setEditing(choice.choice);
                                setDraft(choice.option);
                              }}
                            >
                              修改
                            </button>
                            {choice.edited ? (
                              <button
                                type="button"
                                disabled={locked}
                                onClick={() => saveEdit(choice, null)}
                              >
                                {choice.merged_from.length
                                  ? "删除合并方案"
                                  : "恢复模型原方案"}
                              </button>
                            ) : null}
                            {choice.choice.startsWith("option") ? (
                              <>
                                <button
                                  type="button"
                                  disabled={locked}
                                  onClick={() =>
                                    toggleDiscard(
                                      Number(choice.choice.split(":")[1]),
                                    )
                                  }
                                >
                                  {choice.discarded ? "恢复" : "舍弃"}
                                </button>
                                <label>
                                  <input
                                    type="checkbox"
                                    checked={merging.includes(
                                      Number(choice.choice.split(":")[1]),
                                    )}
                                    onChange={() => {
                                      const index = Number(
                                        choice.choice.split(":")[1],
                                      );
                                      setMerging((current) =>
                                        current.includes(index)
                                          ? current.filter(
                                              (item) => item !== index,
                                            )
                                          : [...current, index],
                                      );
                                    }}
                                  />
                                  选入合并
                                </label>
                              </>
                            ) : null}
                            <button
                              type="button"
                              disabled={
                                locked ||
                                !scene ||
                                choice.discarded ||
                                choice.issues.length > 0
                              }
                              onClick={() => void adopt(choice)}
                            >
                              采用此方案，写入本场目标
                            </button>
                          </div>
                        ) : null}
                      </li>
                    ))}
                  </ol>
                  {!adopted ? (
                    <div>
                      {merging.length >= 2 ? (
                        <div>
                          <label className="story-control__field">
                            <span>合并方案名</span>
                            <input
                              maxLength={120}
                              value={mergeTitle}
                              onChange={(event) =>
                                setMergeTitle(event.target.value)
                              }
                            />
                          </label>
                          <button
                            type="button"
                            disabled={
                              locked || simulation.review.merged.length >= 3
                            }
                            onClick={merge}
                          >
                            合并所选方案
                          </button>
                        </div>
                      ) : null}
                      <label className="story-control__field">
                        <span>
                          暂不解释的异常（每行一项，最多 10
                          项；采用时写入本场未决问题，提示主笔本场不要解释）
                        </span>
                        <textarea
                          value={anomalies}
                          onChange={(event) => setAnomalies(event.target.value)}
                        />
                      </label>
                      <button
                        type="button"
                        disabled={locked}
                        onClick={() =>
                          void saveReview({}, "正在保存异常说明（不写入故事）…")
                        }
                      >
                        保存异常说明
                      </button>
                      {!scene ? (
                        <p>采用前请先在“本步目标”选择要写入的场景。</p>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}
              <button
                type="button"
                disabled={locked}
                onClick={() => {
                  setSimulation(null);
                  setEditing(null);
                  setDraft(null);
                  setMerging([]);
                  setError("");
                }}
              >
                重新准备推演
              </button>
            </div>
          )}
        </section>
      )}
    </details>
  );
}
