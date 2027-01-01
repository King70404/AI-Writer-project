import { useCallback, useEffect, useState, type ReactNode } from "react";

import {
  ATTRIBUTE_LABELS,
  HOLDING_LABELS,
  storyControlClient,
  storyControlError,
  type ArcPlan,
  type CharacterState,
  type Holding,
  type StateAttribute,
  type StateDocument,
  type StoryControlClient,
  type StoryEvent,
} from "../api/storyControl";
import {
  TRAIT_FIELDS,
  TRAIT_LABELS,
  characterSituationClient,
  type CharacterSituation,
  type CharacterSituationClient,
  type GrowthNode,
  type SituationEntry,
  type TraitsDocument,
  type TraitsView,
} from "../api/characterSituation";
import { ATTITUDE_LABELS } from "../api/storyKnowledge";

/** P1-02 时点状态可选的种类（原有“身份/知情范围/其他”仍可在时间线中使用）。 */
const SITUATION_KINDS: readonly StateAttribute[] = [
  "relation",
  "status",
  "promise",
  "injury",
  "ability_cost",
  "location",
  "possession",
  "resource",
  "choice",
  "stance",
  "identity",
  "other",
];
const MEASURED: readonly StateAttribute[] = ["relation", "resource"];
const TARGETED: readonly StateAttribute[] = [
  "relation",
  "promise",
  "possession",
  "stance",
];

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

function EventSelect({
  label,
  events,
  value,
  empty,
  onChange,
}: {
  readonly label: string;
  readonly events: readonly StoryEvent[];
  readonly value: string | null;
  readonly empty: string;
  readonly onChange: (value: string | null) => void;
}) {
  return (
    <Field label={label}>
      <select
        value={value ?? ""}
        onChange={(change) => onChange(change.target.value || null)}
      >
        <option value="">{empty}</option>
        {events.map((item) => (
          <option key={item.id} value={item.id}>
            {item.title}
          </option>
        ))}
      </select>
    </Field>
  );
}

const EMPTY_TRAITS: TraitsDocument = {
  desire: "",
  bottom_line: "",
  values_tradeoff: "",
  fear: "",
  habits: "",
  voice: "",
  growth_nodes: [],
  note: "",
};

function traitsDocument(view: TraitsView): TraitsDocument {
  const traits = view.traits;
  if (!traits) return EMPTY_TRAITS;
  return {
    desire: traits.desire,
    bottom_line: traits.bottom_line,
    values_tradeoff: traits.values_tradeoff,
    fear: traits.fear,
    habits: traits.habits,
    voice: traits.voice,
    growth_nodes: traits.growth_nodes,
    note: traits.note,
  };
}

function TraitsForm({
  view,
  events,
  busy,
  onSave,
}: {
  readonly view: TraitsView;
  readonly events: readonly StoryEvent[];
  readonly busy: boolean;
  readonly onSave: (document: TraitsDocument) => void;
}) {
  // The draft survives a failed save (for example a version conflict).
  const [draft, setDraft] = useState<TraitsDocument>(() =>
    traitsDocument(view),
  );
  const [growth, setGrowth] = useState<GrowthNode>({
    event_id: null,
    description: "",
  });
  const eventTitle = (eventId: string | null) =>
    eventId === null
      ? "时点未知"
      : (events.find((item) => item.id === eventId)?.title ?? "事件已不存在");
  return (
    <form
      className="story-control__form"
      aria-label="人物内在档案"
      onSubmit={(submit) => {
        submit.preventDefault();
        onSave(draft);
      }}
    >
      <p className="story-control__note">
        只填关键项即可；空着的项在处境汇总里显示为“未填写”，不会被补造。
      </p>
      {TRAIT_FIELDS.map((field) => (
        <Field key={field} label={TRAIT_LABELS[field]}>
          <textarea
            maxLength={2000}
            value={draft[field]}
            onChange={(change) =>
              setDraft({ ...draft, [field]: change.target.value })
            }
          />
        </Field>
      ))}
      <fieldset>
        <legend>成长节点</legend>
        {draft.growth_nodes.length ? (
          <ul className="story-control__list">
            {draft.growth_nodes.map((node, index) => (
              <li key={`${node.event_id ?? "none"}-${node.description}`}>
                {eventTitle(node.event_id)}：{node.description}
                <button
                  type="button"
                  onClick={() =>
                    setDraft({
                      ...draft,
                      growth_nodes: draft.growth_nodes.filter(
                        (_, other) => other !== index,
                      ),
                    })
                  }
                >
                  移除成长节点「{node.description}」
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p>还没有成长节点。</p>
        )}
        <EventSelect
          label="节点事件（可留空为时点未知）"
          events={events}
          value={growth.event_id}
          empty="时点未知"
          onChange={(value) => setGrowth({ ...growth, event_id: value })}
        />
        <Field label="节点内容">
          <input
            maxLength={1000}
            value={growth.description}
            onChange={(change) =>
              setGrowth({ ...growth, description: change.target.value })
            }
          />
        </Field>
        <button
          type="button"
          disabled={!growth.description.trim()}
          onClick={() => {
            setDraft({
              ...draft,
              growth_nodes: [
                ...draft.growth_nodes,
                { ...growth, description: growth.description.trim() },
              ],
            });
            setGrowth({ event_id: null, description: "" });
          }}
        >
          添加成长节点
        </button>
      </fieldset>
      <button type="submit" disabled={busy}>
        保存内在档案
      </button>
    </form>
  );
}

function StateForm({
  initial,
  plan,
  characterId,
  events,
  onSave,
  onCancel,
}: {
  readonly plan: ArcPlan;
  readonly characterId: string;
  readonly events: readonly StoryEvent[];
  readonly initial: CharacterState | null;
  readonly onSave: (document: StateDocument) => void;
  readonly onCancel: () => void;
}) {
  const others = plan.characters.filter(
    (item) => item.character_id !== characterId,
  );
  const [draft, setDraft] = useState<StateDocument>(() =>
    initial
      ? stateDocument(initial)
      : {
          character_id: characterId,
          attribute: "relation",
          label: "",
          value: "",
          start_event_id: null,
          end_event_id: null,
          fact_ids: [],
          archived: false,
          target_character_id: others[0]?.character_id ?? null,
          measure: null,
          holding: null,
          branch_id: null,
          evidence: [],
          note: "",
          withdraw_reason: "",
        },
  );
  const [evidenceChapter, setEvidenceChapter] = useState("");
  const [quote, setQuote] = useState("");
  const setKind = (attribute: StateAttribute) =>
    setDraft({
      ...draft,
      attribute,
      measure: MEASURED.includes(attribute) ? (draft.measure ?? null) : null,
      holding: attribute === "possession" ? "owns" : null,
      target_character_id: TARGETED.includes(attribute)
        ? (draft.target_character_id ?? others[0]?.character_id ?? null)
        : null,
    });
  const needsTarget =
    draft.attribute === "relation" ||
    draft.holding === "lent_out" ||
    draft.holding === "borrowed";
  return (
    <form
      className="story-control__form"
      aria-label={initial ? "修改时点状态" : "新建时点状态"}
      onSubmit={(submit) => {
        submit.preventDefault();
        const revision = plan.chapters.find(
          (item) => item.chapter_id === evidenceChapter,
        )?.revision_id;
        onSave({
          ...draft,
          evidence:
            evidenceChapter && revision && quote.trim()
              ? [
                  ...(draft.evidence ?? []),
                  {
                    chapter_id: evidenceChapter,
                    chapter_revision_id: revision,
                    quote: quote.trim(),
                  },
                ]
              : draft.evidence,
        });
      }}
    >
      {initial && (
        <p>
          修改「{initial.label}」 · 原版本 {initial.version}
          。保存后保留原版本，原文证据可逐条移除。
        </p>
      )}
      {draft.evidence?.map((e, index) => (
        <blockquote key={e.chapter_id + e.quote}>
          {e.quote}
          <button
            type="button"
            onClick={() =>
              setDraft({
                ...draft,
                evidence: draft.evidence?.filter((_, i) => i !== index) ?? [],
              })
            }
          >
            移除证据 {index + 1}
          </button>
        </blockquote>
      ))}
      <Field label="种类">
        <select
          value={draft.attribute}
          onChange={(change) => setKind(change.target.value as StateAttribute)}
        >
          {SITUATION_KINDS.map((value) => (
            <option key={value} value={value}>
              {ATTRIBUTE_LABELS[value]}
            </option>
          ))}
        </select>
      </Field>
      <Field label="项目（如“信任”“左臂”“青铜剑”）">
        <input
          required
          maxLength={120}
          value={draft.label}
          onChange={(change) =>
            setDraft({ ...draft, label: change.target.value })
          }
        />
      </Field>
      <Field label="内容">
        <input
          required
          maxLength={1000}
          value={draft.value}
          onChange={(change) =>
            setDraft({ ...draft, value: change.target.value })
          }
        />
      </Field>
      {draft.attribute === "possession" ? (
        <Field label="归属">
          <select
            value={draft.holding ?? "owns"}
            onChange={(change) =>
              setDraft({ ...draft, holding: change.target.value as Holding })
            }
          >
            {Object.entries(HOLDING_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      {TARGETED.includes(draft.attribute) ? (
        <Field label={needsTarget ? "对方人物（必填）" : "对方人物（可留空）"}>
          <select
            required={needsTarget}
            value={draft.target_character_id ?? ""}
            onChange={(change) =>
              setDraft({
                ...draft,
                target_character_id: change.target.value || null,
              })
            }
          >
            {needsTarget ? null : <option value="">无</option>}
            {others.map((item) => (
              <option key={item.character_id} value={item.character_id}>
                {item.name}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      {MEASURED.includes(draft.attribute) ? (
        <Field label="度量（作者自定刻度，可留空）">
          <input
            type="number"
            step={1}
            value={draft.measure ?? ""}
            onChange={(change) =>
              setDraft({
                ...draft,
                measure:
                  change.target.value === ""
                    ? null
                    : Math.trunc(Number(change.target.value)),
              })
            }
          />
        </Field>
      ) : null}
      <EventSelect
        label="从哪个故事事件起（可留空为未知）"
        events={events}
        value={draft.start_event_id}
        empty="未知"
        onChange={(value) => setDraft({ ...draft, start_event_id: value })}
      />
      <EventSelect
        label="到哪个故事事件止（可留空）"
        events={events}
        value={draft.end_event_id}
        empty="仍然有效"
        onChange={(value) => setDraft({ ...draft, end_event_id: value })}
      />
      <Field label="分支（留空为主线）">
        <input
          maxLength={60}
          value={draft.branch_id ?? ""}
          onChange={(change) =>
            setDraft({ ...draft, branch_id: change.target.value || null })
          }
        />
      </Field>
      <Field label="证据所在章（可留空）">
        <select
          value={evidenceChapter}
          onChange={(change) => setEvidenceChapter(change.target.value)}
        >
          <option value="">不附证据</option>
          {plan.chapters.map((chapter) => (
            <option key={chapter.chapter_id} value={chapter.chapter_id}>
              第{chapter.volume_position}卷 第{chapter.position}章{" "}
              {chapter.title}
            </option>
          ))}
        </select>
      </Field>
      {evidenceChapter ? (
        <Field label="证据原文（须与当前正文逐字一致）">
          <textarea
            maxLength={2000}
            value={quote}
            onChange={(change) => setQuote(change.target.value)}
          />
        </Field>
      ) : null}
      <Field label="备注">
        <input
          maxLength={2000}
          value={draft.note ?? ""}
          onChange={(change) =>
            setDraft({ ...draft, note: change.target.value })
          }
        />
      </Field>
      <button type="submit">保存时点状态</button>
      <button type="button" onClick={onCancel}>
        取消
      </button>
    </form>
  );
}

function stateDocument(item: CharacterState): StateDocument {
  return {
    character_id: item.character_id,
    attribute: item.attribute,
    label: item.label,
    value: item.value,
    start_event_id: item.start_event_id,
    end_event_id: item.end_event_id,
    fact_ids: item.fact_ids,
    archived: item.archived,
    target_character_id: item.target_character_id ?? null,
    measure: item.measure ?? null,
    holding: item.holding ?? null,
    branch_id: item.branch_id ?? null,
    evidence: item.evidence ?? [],
    note: item.note ?? "",
    withdraw_reason: item.withdraw_reason ?? "",
  };
}

function describe(
  state: CharacterState,
  name: (characterId: string | null | undefined) => string,
): string {
  const parts = [
    `${ATTRIBUTE_LABELS[state.attribute]}「${state.label}」：${state.value}`,
  ];
  if (state.holding)
    parts.push(
      `${HOLDING_LABELS[state.holding]}${
        state.target_character_id ? name(state.target_character_id) : ""
      }`,
    );
  else if (state.target_character_id)
    parts.push(`对${name(state.target_character_id)}`);
  if (state.measure !== undefined && state.measure !== null)
    parts.push(`度量 ${state.measure}`);
  if (state.branch_id) parts.push(`分支「${state.branch_id}」`);
  return parts.join(" · ");
}

function EntryItem({
  entry,
  name,
}: {
  readonly entry: SituationEntry;
  readonly name: (characterId: string | null | undefined) => string;
}) {
  return (
    <li>
      {describe(entry.state, name)} ·{" "}
      {entry.timing === "in_effect"
        ? "此时生效"
        : `未知：${entry.unknown_reason ?? ""}`}
      {entry.latest ? " · 最近选择" : ""}
      {entry.evidence.length ? (
        <ul>
          {entry.evidence.map((item) => (
            <li key={`${item.evidence.chapter_id}-${item.evidence.quote}`}>
              证据（{item.chapter_title ?? "章节已不存在"}）：“
              {item.evidence.quote}”{item.stale ? " · 正文已修改，待复核" : ""}
            </li>
          ))}
        </ul>
      ) : null}
      {entry.problems.length ? (
        <ul>
          {entry.problems.map((problem) => (
            <li key={problem} role="note">
              {problem}
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function SituationResult({
  situation,
  name,
}: {
  readonly situation: CharacterSituation;
  readonly name: (characterId: string | null | undefined) => string;
}) {
  return (
    <div aria-label="处境查询结果">
      <h6>内在档案</h6>
      {situation.traits ? (
        <ul className="story-control__list">
          {TRAIT_FIELDS.filter((field) => situation.traits?.[field].trim()).map(
            (field) => (
              <li key={field}>
                {TRAIT_LABELS[field]}：{situation.traits?.[field]}
              </li>
            ),
          )}
        </ul>
      ) : null}
      {situation.unfilled_traits.length ? (
        <p>
          未填写：
          {situation.unfilled_traits
            .map((field) => TRAIT_LABELS[field])
            .join("、")}
        </p>
      ) : null}
      {situation.growth_nodes.length ? (
        <ul className="story-control__list">
          {situation.growth_nodes.map((item) => (
            <li key={`${item.node.event_id ?? ""}-${item.node.description}`}>
              成长节点「{item.node.description}」 ·{" "}
              {item.timing === "reached"
                ? "已到达"
                : item.timing === "not_yet"
                  ? "尚未到达"
                  : `未知：${item.unknown_reason ?? ""}`}
            </li>
          ))}
        </ul>
      ) : null}
      <h6>此刻处境</h6>
      {situation.entries.length ? (
        <ul className="story-control__list">
          {situation.entries.map((entry) => (
            <EntryItem key={entry.state.id} entry={entry} name={name} />
          ))}
        </ul>
      ) : (
        <p>此时没有已记录的处境。</p>
      )}
      {situation.missing_kinds.length ? (
        <p>
          未记录（显示为未知）：
          {situation.missing_kinds
            .map((kind) => ATTRIBUTE_LABELS[kind])
            .join("、")}
        </p>
      ) : null}
      {situation.about.length ? (
        <>
          <h6>他人对此人物（单向，不必对称）</h6>
          <ul className="story-control__list">
            {situation.about.map((entry) => (
              <EntryItem
                key={entry.state.id}
                entry={{
                  ...entry,
                  state: {
                    ...entry.state,
                    label: `${name(entry.state.character_id)}的${entry.state.label}`,
                  },
                }}
                name={name}
              />
            ))}
          </ul>
        </>
      ) : null}
      <h6>此时知道/相信</h6>
      {situation.knowledge?.entries.length ? (
        <ul className="story-control__list">
          {situation.knowledge.entries.map((entry) => (
            <li key={entry.stance.id}>
              {ATTITUDE_LABELS[entry.stance.attitude]}「{entry.proposition.text}
              」 ·{" "}
              {entry.timing === "in_effect"
                ? "此时有效"
                : `未知：${entry.unknown_reason ?? ""}`}
            </li>
          ))}
        </ul>
      ) : (
        <p>此时没有已记录的认知。</p>
      )}
      <p>
        未计入：尚未开始 {situation.excluded.not_yet} 条 · 已结束{" "}
        {situation.excluded.ended} 条 · 已撤销 {situation.excluded.withdrawn} 条
        · 其他分支 {situation.excluded.other_branch} 条
      </p>
    </div>
  );
}

export function CharacterSituationPanel({
  projectId,
  characterId,
  client = characterSituationClient,
  control = storyControlClient,
}: {
  readonly projectId: string;
  readonly characterId: string;
  readonly client?: CharacterSituationClient;
  readonly control?: StoryControlClient;
}) {
  const [plan, setPlan] = useState<ArcPlan | null>(null);
  const [events, setEvents] = useState<readonly StoryEvent[]>([]);
  const [past, setPast] = useState<readonly CharacterState[] | null>(null);
  const [states, setStates] = useState<readonly CharacterState[]>([]);
  const [traits, setTraits] = useState<TraitsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<CharacterState | null>(null);
  const [withdrawing, setWithdrawing] = useState<CharacterState | null>(null);
  const [reason, setReason] = useState("");
  const [at, setAt] = useState("");
  const [branch, setBranch] = useState("");
  const [situation, setSituation] = useState<CharacterSituation | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const [nextPlan, timeline, nextTraits] = await Promise.all([
          control.arcPlan(projectId, signal),
          control.timeline(projectId, {}, signal),
          client.traits(projectId, characterId, signal),
        ]);
        if (signal?.aborted) return;
        setPlan(nextPlan);
        setEvents(timeline.events.map((view) => view.event));
        setStates(
          timeline.states
            .map((view) => view.state)
            .filter((state) => state.character_id === characterId),
        );
        setTraits(nextTraits);
      } catch (caught) {
        if (!signal?.aborted) setError(storyControlError(caught).message);
      }
    },
    [client, control, projectId, characterId],
  );
  useEffect(() => {
    const controller = new AbortController();
    queueMicrotask(() => {
      if (!controller.signal.aborted) void load(controller.signal);
    });
    return () => controller.abort();
  }, [load]);

  async function run(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(done);
      setAdding(false);
      setPast(null);
      setEditing(null);
      setWithdrawing(null);
      setReason("");
      setSituation(null);
      await load();
    } catch (caught) {
      setError(storyControlError(caught).message);
    } finally {
      setBusy(false);
    }
  }

  async function ask() {
    if (!at) return;
    setError(null);
    try {
      setSituation(
        await client.at(projectId, {
          character_id: characterId,
          at_event_id: at,
          ...(branch.trim() ? { branch_id: branch.trim() } : {}),
        }),
      );
    } catch (caught) {
      setSituation(null);
      setError(storyControlError(caught).message);
    }
  }

  if (!plan || !traits)
    return (
      <div className="character-situation">
        {error ? <p role="alert">{error}</p> : <p role="status">正在读取…</p>}
      </div>
    );

  const name = (id: string | null | undefined) =>
    plan.characters.find((item) => item.character_id === id)?.name ?? "人物";
  const eventTitle = (eventId: string | null) =>
    eventId === null
      ? "未知"
      : (events.find((item) => item.id === eventId)?.title ?? "事件已不存在");

  return (
    <div className="character-situation">
      <p className="story-control__note">
        处境按故事时间汇总（倒叙不带入之后才发生的伤势、借还或立场变化），时序未记录的项显示“未知”。撤销只追加带原因的新版本。查询不调用模型。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}

      <h5>内在档案</h5>
      {traits.unfilled.length ? (
        <p>
          未填写：
          {traits.unfilled.map((field) => TRAIT_LABELS[field]).join("、")}
        </p>
      ) : null}
      <TraitsForm
        key={traits.traits?.version ?? 0}
        view={traits}
        events={events}
        busy={busy}
        onSave={(document) =>
          void run(
            () =>
              client.saveTraits(
                projectId,
                characterId,
                document,
                traits.traits?.version ?? null,
              ),
            "内在档案已保存，历史版本保留。",
          )
        }
      />

      <h5>时点状态</h5>
      <button
        type="button"
        disabled={busy}
        onClick={() =>
          void control
            .stateHistory(projectId, characterId)
            .then((rows) => setPast(rows))
            .catch(() => setError("读取历史版本失败"))
        }
      >
        读取或刷新处境历史
      </button>
      {past?.length === 0 && <p>该人物尚无处境历史。</p>}
      {past && past.length > 0 && (
        <StateComparison
          name={name}
          eventTitle={eventTitle}
          key={characterId}
          rows={past.filter((r) => r.character_id === characterId)}
        />
      )}

      {states.length ? (
        <ul className="story-control__list">
          {states.map((state) => (
            <li key={state.id}>
              {describe(state, name)} · {eventTitle(state.start_event_id)} →{" "}
              {state.end_event_id ? eventTitle(state.end_event_id) : "仍然有效"}
              {state.evidence?.length
                ? ` · 证据 ${state.evidence.length} 条`
                : " · 未附原文证据"}
              <button
                type="button"
                disabled={busy || adding || !!withdrawing}
                onClick={() => {
                  setEditing(state);
                  setAdding(true);
                }}
              >
                修改「{state.label}：{state.value}」
              </button>
              <button
                type="button"
                disabled={busy || adding}
                onClick={() => setWithdrawing(state)}
              >
                撤销「{state.label}：{state.value}」
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p>还没有时点状态。</p>
      )}
      <button
        type="button"
        disabled={busy || adding || !!withdrawing}
        onClick={() => {
          setEditing(null);
          setAdding(true);
        }}
      >
        新建时点状态
      </button>
      {adding ? (
        <StateForm
          initial={editing}
          key={editing?.id ?? "new"}
          plan={plan}
          characterId={characterId}
          events={events}
          onCancel={() => setAdding(false)}
          onSave={(document) =>
            void run(
              () =>
                control.saveState(
                  projectId,
                  editing?.id ?? null,
                  document,
                  editing?.version ?? 0,
                ),
              "时点状态已保存。",
            )
          }
        />
      ) : null}
      {withdrawing ? (
        <form
          className="story-control__form"
          aria-label="撤销时点状态"
          onSubmit={(submit) => {
            submit.preventDefault();
            const target = withdrawing;
            void run(
              () =>
                control.saveState(
                  projectId,
                  target.id,
                  {
                    ...stateDocument(target),
                    archived: true,
                    withdraw_reason: reason,
                  },
                  target.version,
                ),
              "已撤销，历史版本保留。",
            );
          }}
        >
          <Field label="撤销原因（必填，保留在历史中）">
            <input
              required
              maxLength={2000}
              value={reason}
              onChange={(change) => setReason(change.target.value)}
            />
          </Field>
          <button type="submit" disabled={!reason.trim()}>
            确认撤销
          </button>
          <button type="button" onClick={() => setWithdrawing(null)}>
            取消
          </button>
        </form>
      ) : null}

      <h5>按事件查看处境</h5>
      <div className="story-control__filters">
        <EventSelect
          label="在哪个故事事件时"
          events={events}
          value={at || null}
          empty="请选择事件"
          onChange={(value) => setAt(value ?? "")}
        />
        <Field label="分支（留空为主线）">
          <input
            maxLength={60}
            value={branch}
            onChange={(change) => setBranch(change.target.value)}
          />
        </Field>
        <button type="button" disabled={!at} onClick={() => void ask()}>
          查看处境
        </button>
      </div>
      {situation ? <SituationResult situation={situation} name={name} /> : null}
      {busy ? <p role="status">正在保存…</p> : null}
    </div>
  );
}

/** Collapsed until opened, so the character page makes no extra reads. */
export function CharacterSituationSection({
  projectId,
  characterId,
  client,
  control,
}: {
  readonly projectId: string;
  readonly characterId: string;
  readonly client?: CharacterSituationClient;
  readonly control?: StoryControlClient;
}) {
  const [opened, setOpened] = useState(false);
  return (
    <details
      className="character-situation-section"
      onToggle={(event) => {
        if (event.currentTarget.open) setOpened(true);
      }}
    >
      <summary>此刻的处境（内在档案与时点状态）</summary>
      {opened ? (
        <CharacterSituationPanel
          projectId={projectId}
          characterId={characterId}
          client={client}
          control={control}
        />
      ) : null}
    </details>
  );
}

function StateComparison({
  rows,
  name,
  eventTitle,
}: {
  rows: readonly CharacterState[];
  name: (id: string) => string;
  eventTitle: (id: string) => string;
}) {
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  const key = (r: CharacterState) => r.id + "@" + r.version;
  const current = rows.find((r) => key(r) === right) ?? rows[0];
  if (!current) return null;
  const old =
    rows.find((r) => key(r) === left) ??
    rows.find((r) => r.id === current.id && r.version < current.version) ??
    rows[1] ??
    current;
  const fields = {
    updated_at: "记录时间",
    label: "名称",
    attribute: "类别",
    value: "状态",
    start_event_id: "起点",
    end_event_id: "终点",
    target_character_id: "关联人物",
    measure: "程度",
    holding: "持有情况",
    branch_id: "分支",
    fact_ids: "事实",
    note: "备注",
    evidence: "原文证据",
    archived: "已撤销",
    withdraw_reason: "撤销原因",
  };
  function select(
    title: string,
    value: CharacterState,
    change: (v: string) => void,
  ) {
    return (
      <label>
        {title}
        <select value={key(value)} onChange={(e) => change(e.target.value)}>
          {rows.map((r, i) => (
            <option key={key(r)} value={key(r)}>
              第{rows.length - i}次 · {r.label} · v{r.version} ·{" "}
              {r.value.slice(0, 40)}
              {r.archived ? "（已撤销）" : ""}
            </option>
          ))}
        </select>
      </label>
    );
  }
  function show(r: CharacterState, k: keyof typeof fields) {
    if (k === "attribute") return ATTRIBUTE_LABELS[r.attribute];
    if (k === "target_character_id" && r.target_character_id)
      return name(r.target_character_id);
    if ((k === "start_event_id" || k === "end_event_id") && r[k])
      return eventTitle(r[k]);
    if (k === "evidence")
      return (
        r.evidence
          ?.map(
            (e) =>
              e.quote + " · " + e.chapter_id + " / " + e.chapter_revision_id,
          )
          .join("\n") || "无"
      );
    const value = r[k];
    return typeof value === "boolean"
      ? value
        ? "是"
        : "否"
      : Array.isArray(value)
        ? value.join("、") || "无"
        : typeof value === "number" || typeof value === "string"
          ? String(value)
          : "—";
  }
  return (
    <section aria-label="处境版本对照">
      <h6>处境版本对照 · 共{rows.length}条记录</h6>
      {select("较早记录", old, setLeft)}
      {select("对照记录", current, setRight)}
      <table>
        <thead>
          <tr>
            <th>字段</th>
            <th>较早记录</th>
            <th>对照记录</th>
          </tr>
        </thead>
        <tbody>
          {(Object.keys(fields) as (keyof typeof fields)[]).map((k) => {
            const a = show(old, k),
              v = show(current, k);
            return (
              <tr key={k}>
                <th>{fields[k]}</th>
                <td>{a}</td>
                <td>{a === v ? v : <mark>{v}</mark>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
