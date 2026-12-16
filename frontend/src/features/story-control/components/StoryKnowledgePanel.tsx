import { useCallback, useEffect, useState, type ReactNode } from "react";

import {
  storyControlError,
  type ArcPlan,
  type StoryEvent,
} from "../api/storyControl";
import {
  ALIGNMENT_LABELS,
  ATTITUDES_BY_HOLDER,
  ATTITUDE_LABELS,
  CHANNEL_LABELS,
  HOLDER_LABELS,
  TRUTH_LABELS,
  storyKnowledgeClient,
  type Attitude,
  type Channel,
  type HolderKind,
  type KnowledgeBoard,
  type KnowledgeSnapshot,
  type Proposition,
  type PropositionDocument,
  type Stance,
  type StanceDocument,
  type StoryKnowledgeClient,
  type Truth,
} from "../api/storyKnowledge";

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

function chapterLabel(plan: ArcPlan, chapterId: string | null): string {
  const chapter = plan.chapters.find((item) => item.chapter_id === chapterId);
  return chapter
    ? `第${chapter.volume_position}卷第${chapter.position}章「${chapter.title}」`
    : "未知";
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

function ChapterChoice({
  label,
  plan,
  value,
  empty,
  onChange,
}: {
  readonly label: string;
  readonly plan: ArcPlan;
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
        {plan.chapters.map((chapter) => (
          <option key={chapter.chapter_id} value={chapter.chapter_id}>
            第{chapter.volume_position}卷 第{chapter.position}章 {chapter.title}
          </option>
        ))}
      </select>
    </Field>
  );
}

const EMPTY_PROPOSITION: PropositionDocument = {
  text: "",
  fact_id: null,
  truth: "unknown",
  contradicts_ids: [],
  note: "",
  status: "active",
  withdraw_reason: "",
};

function PropositionForm({
  propositions,
  onSave,
  onCancel,
}: {
  readonly propositions: readonly Proposition[];
  readonly onSave: (document: PropositionDocument) => void;
  readonly onCancel: () => void;
}) {
  const [draft, setDraft] = useState<PropositionDocument>(EMPTY_PROPOSITION);
  return (
    <form
      className="story-control__form"
      aria-label="新建命题"
      onSubmit={(submit) => {
        submit.preventDefault();
        onSave(draft);
      }}
    >
      <Field label="命题（一句可真可假的话，如“父亲病故”）">
        <input
          required
          maxLength={1000}
          value={draft.text}
          onChange={(change) =>
            setDraft({ ...draft, text: change.target.value })
          }
        />
      </Field>
      <Field label="客观真相（作者决定）">
        <select
          value={draft.truth}
          onChange={(change) =>
            setDraft({ ...draft, truth: change.target.value as Truth })
          }
        >
          {Object.entries(TRUTH_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      {propositions.length ? (
        <fieldset>
          <legend>与这些命题互相矛盾</legend>
          {propositions.map((item) => (
            <label key={item.id}>
              <input
                type="checkbox"
                checked={draft.contradicts_ids.includes(item.id)}
                onChange={() =>
                  setDraft({
                    ...draft,
                    contradicts_ids: draft.contradicts_ids.includes(item.id)
                      ? draft.contradicts_ids.filter(
                          (other) => other !== item.id,
                        )
                      : [...draft.contradicts_ids, item.id],
                  })
                }
              />
              {item.text}
            </label>
          ))}
        </fieldset>
      ) : null}
      <Field label="备注">
        <input
          maxLength={2000}
          value={draft.note}
          onChange={(change) =>
            setDraft({ ...draft, note: change.target.value })
          }
        />
      </Field>
      <button type="submit">保存命题</button>
      <button type="button" onClick={onCancel}>
        取消
      </button>
    </form>
  );
}

function StanceForm({
  plan,
  events,
  propositions,
  onSave,
  onCancel,
}: {
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly propositions: readonly Proposition[];
  readonly onSave: (document: StanceDocument) => void;
  readonly onCancel: () => void;
}) {
  const [draft, setDraft] = useState<StanceDocument>({
    proposition_id: propositions[0]?.id ?? "",
    holder: "character",
    character_id: plan.characters[0]?.character_id ?? null,
    attitude: "believes",
    channel: "unknown",
    source_character_id: null,
    start_event_id: null,
    end_event_id: null,
    start_chapter_id: null,
    end_chapter_id: null,
    branch_id: null,
    evidence: [],
    note: "",
    status: "active",
    withdraw_reason: "",
  });
  const [evidenceChapter, setEvidenceChapter] = useState<string | null>(null);
  const [quote, setQuote] = useState("");
  const setHolder = (holder: HolderKind) =>
    setDraft({
      ...draft,
      holder,
      character_id:
        holder === "character"
          ? (plan.characters[0]?.character_id ?? null)
          : null,
      attitude: ATTITUDES_BY_HOLDER[holder][0],
      channel: holder === "author" ? "planned" : draft.channel,
      source_character_id: null,
      start_event_id: null,
      end_event_id: null,
      start_chapter_id: null,
      end_chapter_id: null,
    });
  const active = events.filter((item) => !item.archived);
  return (
    <form
      className="story-control__form"
      aria-label="新建认知记录"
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
                  {
                    chapter_id: evidenceChapter,
                    chapter_revision_id: revision,
                    quote: quote.trim(),
                  },
                ]
              : [],
        });
      }}
    >
      <Field label="命题">
        <select
          required
          value={draft.proposition_id}
          onChange={(change) =>
            setDraft({ ...draft, proposition_id: change.target.value })
          }
        >
          {propositions.map((item) => (
            <option key={item.id} value={item.id}>
              {item.text}
            </option>
          ))}
        </select>
      </Field>
      <Field label="谁">
        <select
          value={draft.holder}
          onChange={(change) => setHolder(change.target.value as HolderKind)}
        >
          {Object.entries(HOLDER_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      {draft.holder === "character" ? (
        <Field label="人物">
          <select
            required
            value={draft.character_id ?? ""}
            onChange={(change) =>
              setDraft({ ...draft, character_id: change.target.value || null })
            }
          >
            {plan.characters.map((item) => (
              <option key={item.character_id} value={item.character_id}>
                {item.name}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      <Field label="立场">
        <select
          value={draft.attitude}
          onChange={(change) =>
            setDraft({ ...draft, attitude: change.target.value as Attitude })
          }
        >
          {ATTITUDES_BY_HOLDER[draft.holder].map((value) => (
            <option key={value} value={value}>
              {ATTITUDE_LABELS[value]}
            </option>
          ))}
        </select>
      </Field>
      {draft.holder !== "author" ? (
        <Field label="获知途径">
          <select
            value={draft.channel}
            onChange={(change) =>
              setDraft({ ...draft, channel: change.target.value as Channel })
            }
          >
            {Object.entries(CHANNEL_LABELS)
              .filter(([value]) => value !== "planned")
              .map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
          </select>
        </Field>
      ) : null}
      {draft.holder === "character" ? (
        <>
          <Field label="来源人物（谁说的/谁写的）">
            <select
              value={draft.source_character_id ?? ""}
              onChange={(change) =>
                setDraft({
                  ...draft,
                  source_character_id: change.target.value || null,
                })
              }
            >
              <option value="">未知/无</option>
              {plan.characters
                .filter((item) => item.character_id !== draft.character_id)
                .map((item) => (
                  <option key={item.character_id} value={item.character_id}>
                    {item.name}
                  </option>
                ))}
            </select>
          </Field>
          <EventSelect
            label="从哪个故事事件起"
            events={active}
            value={draft.start_event_id}
            empty="未知"
            onChange={(value) => setDraft({ ...draft, start_event_id: value })}
          />
          <EventSelect
            label="到哪个故事事件止（可留空）"
            events={active}
            value={draft.end_event_id}
            empty="仍然有效"
            onChange={(value) => setDraft({ ...draft, end_event_id: value })}
          />
        </>
      ) : (
        <ChapterChoice
          label={
            draft.holder === "reader"
              ? "读者在哪一章得知"
              : "计划在哪一章（可留空）"
          }
          plan={plan}
          value={draft.start_chapter_id}
          empty="未知"
          onChange={(value) => setDraft({ ...draft, start_chapter_id: value })}
        />
      )}
      {draft.holder === "reader" ? (
        <ChapterChoice
          label="读者在哪一章被纠正（可留空）"
          plan={plan}
          value={draft.end_chapter_id}
          empty="仍然有效"
          onChange={(value) => setDraft({ ...draft, end_chapter_id: value })}
        />
      ) : null}
      <Field label="分支（留空为主线）">
        <input
          maxLength={60}
          value={draft.branch_id ?? ""}
          onChange={(change) =>
            setDraft({ ...draft, branch_id: change.target.value || null })
          }
        />
      </Field>
      <ChapterChoice
        label="证据所在章（可留空）"
        plan={plan}
        value={evidenceChapter}
        empty="不附证据"
        onChange={setEvidenceChapter}
      />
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
          value={draft.note}
          onChange={(change) =>
            setDraft({ ...draft, note: change.target.value })
          }
        />
      </Field>
      <button type="submit">保存认知记录</button>
      <button type="button" onClick={onCancel}>
        取消
      </button>
    </form>
  );
}

type Withdrawing =
  | { readonly kind: "proposition"; readonly item: Proposition }
  | { readonly kind: "stance"; readonly item: Stance }
  | null;

function propositionDocument(item: Proposition): PropositionDocument {
  return {
    text: item.text,
    fact_id: item.fact_id,
    truth: item.truth,
    contradicts_ids: item.contradicts_ids,
    note: item.note,
    status: item.status,
    withdraw_reason: item.withdraw_reason,
  };
}

function stanceDocument(item: Stance): StanceDocument {
  return {
    proposition_id: item.proposition_id,
    holder: item.holder,
    character_id: item.character_id,
    attitude: item.attitude,
    channel: item.channel,
    source_character_id: item.source_character_id,
    start_event_id: item.start_event_id,
    end_event_id: item.end_event_id,
    start_chapter_id: item.start_chapter_id,
    end_chapter_id: item.end_chapter_id,
    branch_id: item.branch_id,
    evidence: item.evidence,
    note: item.note,
    status: item.status,
    withdraw_reason: item.withdraw_reason,
  };
}

export function StoryKnowledgePanel({
  projectId,
  plan,
  events,
  client = storyKnowledgeClient,
}: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly client?: StoryKnowledgeClient;
}) {
  const [board, setBoard] = useState<KnowledgeBoard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState<"proposition" | "stance" | null>(null);
  const [withdrawing, setWithdrawing] = useState<Withdrawing>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState<{
    holder: HolderKind;
    character_id: string;
    at_event_id: string;
    at_chapter_id: string;
  }>({
    holder: "character",
    character_id: plan.characters[0]?.character_id ?? "",
    at_event_id: "",
    at_chapter_id: "",
  });
  const [snapshot, setSnapshot] = useState<KnowledgeSnapshot | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const next = await client.board(projectId, signal);
        if (!signal?.aborted) setBoard(next);
      } catch (caught) {
        if (!signal?.aborted) setError(storyControlError(caught).message);
      }
    },
    [client, projectId],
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
      setEditing(null);
      setWithdrawing(null);
      setReason("");
      await load();
    } catch (caught) {
      setError(storyControlError(caught).message);
    } finally {
      setBusy(false);
    }
  }

  async function ask() {
    setError(null);
    try {
      setSnapshot(
        await client.at(projectId, {
          holder: query.holder,
          ...(query.holder === "character"
            ? { character_id: query.character_id }
            : {}),
          ...(query.holder !== "author" && query.at_event_id
            ? { at_event_id: query.at_event_id }
            : {}),
          ...(query.holder === "reader" &&
          !query.at_event_id &&
          query.at_chapter_id
            ? { at_chapter_id: query.at_chapter_id }
            : {}),
        }),
      );
    } catch (caught) {
      setSnapshot(null);
      setError(storyControlError(caught).message);
    }
  }

  if (!board)
    return (
      <div className="story-knowledge">
        {error ? <p role="alert">{error}</p> : <p role="status">正在读取…</p>}
      </div>
    );

  const propositions = board.propositions.map((view) => view.proposition);
  const text = (propositionId: string) =>
    propositions.find((item) => item.id === propositionId)?.text ?? "命题";
  const characterName = (characterId: string | null) =>
    plan.characters.find((item) => item.character_id === characterId)?.name ??
    "人物";
  const eventTitle = (eventId: string | null) =>
    eventId === null
      ? "未知"
      : (events.find((item) => item.id === eventId)?.title ?? "事件已不存在");
  const holderName = (stance: Stance) =>
    stance.holder === "character"
      ? characterName(stance.character_id)
      : HOLDER_LABELS[stance.holder];
  const active = events.filter((item) => !item.archived);

  return (
    <div className="story-knowledge">
      <p className="story-control__note">
        区分客观真相、各人所知所信、读者已知和作者计划。人物按故事时间查询，倒叙不带入之后才知道的事；读者按叙述顺序。撤销只追加带原因的新版本。查询不调用模型。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}

      <h5>命题与真相</h5>
      {board.propositions.length ? (
        <ul className="story-control__list">
          {board.propositions.map((view) => (
            <li key={view.proposition.id}>
              <strong>{view.proposition.text}</strong>（
              {TRUTH_LABELS[view.proposition.truth]}）
              {view.proposition.contradicts_ids.length
                ? ` · 与${view.proposition.contradicts_ids
                    .map((other) => `「${text(other)}」`)
                    .join("")}矛盾`
                : ""}
              {view.fact_invalid ? " · 关联事实已失效" : ""}
              <span> · {view.stance_count} 条认知</span>
              {view.proposition.status === "withdrawn" ? (
                <span> · 已撤销：{view.proposition.withdraw_reason}</span>
              ) : (
                <button
                  type="button"
                  onClick={() =>
                    setWithdrawing({
                      kind: "proposition",
                      item: view.proposition,
                    })
                  }
                >
                  撤销命题「{view.proposition.text}」
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p>还没有命题。先写下一句可真可假的话，再记录谁知道、谁相信。</p>
      )}
      <button type="button" onClick={() => setEditing("proposition")}>
        新建命题
      </button>
      {editing === "proposition" ? (
        <PropositionForm
          propositions={propositions.filter((item) => item.status === "active")}
          onCancel={() => setEditing(null)}
          onSave={(document) =>
            void run(
              () => client.saveProposition(projectId, null, document, 0),
              "命题已保存。",
            )
          }
        />
      ) : null}

      <h5>谁知道、谁相信</h5>
      {board.stances.length ? (
        <ul className="story-control__list">
          {board.stances.map((view) => {
            const stance = view.stance;
            return (
              <li key={stance.id}>
                {holderName(stance)} · {ATTITUDE_LABELS[stance.attitude]}「
                {text(stance.proposition_id)}」
                <span>
                  {" "}
                  · {CHANNEL_LABELS[stance.channel]}
                  {stance.source_character_id
                    ? `（来自${characterName(stance.source_character_id)}）`
                    : ""}
                  {stance.holder === "character"
                    ? ` · ${eventTitle(stance.start_event_id)} → ${
                        stance.end_event_id
                          ? eventTitle(stance.end_event_id)
                          : "仍然有效"
                      }`
                    : stance.holder === "reader"
                      ? ` · ${chapterLabel(plan, stance.start_chapter_id)}起`
                      : ""}
                  {stance.branch_id ? ` · 分支「${stance.branch_id}」` : ""}
                  {stance.evidence.length
                    ? ` · 证据 ${stance.evidence.length} 条`
                    : ""}
                </span>
                {stance.status === "withdrawn" ? (
                  <span> · 已撤销：{stance.withdraw_reason}</span>
                ) : (
                  <button
                    type="button"
                    onClick={() =>
                      setWithdrawing({ kind: "stance", item: stance })
                    }
                  >
                    撤销此条认知
                  </button>
                )}
                {view.problems.length ? (
                  <ul>
                    {view.problems.map((problem) => (
                      <li key={problem} role="note">
                        {problem}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : (
        <p>还没有认知记录。</p>
      )}
      <button
        type="button"
        disabled={!propositions.some((item) => item.status === "active")}
        onClick={() => setEditing("stance")}
      >
        新建认知记录
      </button>
      {editing === "stance" ? (
        <StanceForm
          plan={plan}
          events={events}
          propositions={propositions.filter((item) => item.status === "active")}
          onCancel={() => setEditing(null)}
          onSave={(document) =>
            void run(
              () => client.saveStance(projectId, null, document, 0),
              "认知记录已保存。",
            )
          }
        />
      ) : null}

      {withdrawing ? (
        <form
          className="story-control__form"
          aria-label="撤销认知"
          onSubmit={(submit) => {
            submit.preventDefault();
            const target = withdrawing;
            void run(
              () =>
                target.kind === "proposition"
                  ? client.saveProposition(
                      projectId,
                      target.item.id,
                      {
                        ...propositionDocument(target.item),
                        status: "withdrawn",
                        withdraw_reason: reason,
                      },
                      target.item.version,
                    )
                  : client.saveStance(
                      projectId,
                      target.item.id,
                      {
                        ...stanceDocument(target.item),
                        status: "withdrawn",
                        withdraw_reason: reason,
                      },
                      target.item.version,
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

      <h5>某一时点知道/相信什么</h5>
      <div className="story-control__filters">
        <Field label="查询对象">
          <select
            value={query.holder}
            onChange={(change) =>
              setQuery({
                ...query,
                holder: change.target.value as HolderKind,
              })
            }
          >
            {Object.entries(HOLDER_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </Field>
        {query.holder === "character" ? (
          <Field label="查询人物">
            <select
              value={query.character_id}
              onChange={(change) =>
                setQuery({ ...query, character_id: change.target.value })
              }
            >
              {plan.characters.map((item) => (
                <option key={item.character_id} value={item.character_id}>
                  {item.name}
                </option>
              ))}
            </select>
          </Field>
        ) : null}
        {query.holder !== "author" ? (
          <EventSelect
            label="在哪个故事事件时"
            events={active}
            value={query.at_event_id || null}
            empty={query.holder === "reader" ? "按章节查询" : "请选择事件"}
            onChange={(value) =>
              setQuery({ ...query, at_event_id: value ?? "" })
            }
          />
        ) : null}
        {query.holder === "reader" && !query.at_event_id ? (
          <ChapterChoice
            label="读完哪一章时"
            plan={plan}
            value={query.at_chapter_id || null}
            empty="请选择章节"
            onChange={(value) =>
              setQuery({ ...query, at_chapter_id: value ?? "" })
            }
          />
        ) : null}
        <button type="button" onClick={() => void ask()}>
          查询认知
        </button>
      </div>
      {snapshot ? (
        <div aria-label="认知查询结果">
          {snapshot.entries.length ? (
            <ul className="story-control__list">
              {snapshot.entries.map((entry) => (
                <li key={entry.stance.id}>
                  {ATTITUDE_LABELS[entry.stance.attitude]}「
                  {entry.proposition.text}」 ·{" "}
                  {entry.timing === "in_effect"
                    ? "此时有效"
                    : `未知：${entry.unknown_reason ?? ""}`}{" "}
                  · {ALIGNMENT_LABELS[entry.alignment]}
                  {entry.contradicted_by.length
                    ? ` · 同时持有矛盾命题${entry.contradicted_by
                        .map((other) => `「${text(other)}」`)
                        .join("")}`
                    : ""}
                  {entry.evidence_stale ? " · 证据待复核" : ""}
                </li>
              ))}
            </ul>
          ) : (
            <p>此时没有已记录的认知。</p>
          )}
          <p>
            未计入：尚未获知 {snapshot.excluded.not_yet} 条 · 已结束{" "}
            {snapshot.excluded.ended} 条 · 已撤销 {snapshot.excluded.withdrawn}{" "}
            条 · 其他分支 {snapshot.excluded.other_branch} 条
          </p>
        </div>
      ) : null}
      {busy ? <p role="status">正在保存…</p> : null}
    </div>
  );
}

/** Collapsed until opened, so the structure page makes no extra reads. */
export function StoryKnowledgeSection({
  projectId,
  plan,
  events,
  client,
}: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly client?: StoryKnowledgeClient;
}) {
  const [opened, setOpened] = useState(false);
  return (
    <details
      className="story-knowledge-section"
      onToggle={(event) => {
        if (event.currentTarget.open) setOpened(true);
      }}
    >
      <summary>信息与认知（谁在何时知道、相信什么）</summary>
      {opened ? (
        <StoryKnowledgePanel
          projectId={projectId}
          plan={plan}
          events={events}
          client={client}
        />
      ) : null}
    </details>
  );
}
