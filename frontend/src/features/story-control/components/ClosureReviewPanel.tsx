import { useCallback, useEffect, useState, type ReactNode } from "react";

import { OperationSendGuard } from "../../usage/components/SendEstimatePanel";
import {
  CARD_LABELS,
  CATEGORY_LABELS,
  DECISION_LABELS,
  LEVEL_LABELS,
  SOFT_ISSUES,
  adoptable,
  closureReviewClient,
  closureReviewError,
  type Closure,
  type ClosureCard,
  type ClosureReviewClient,
  type ImpactItem,
  type ImpactReport,
  type ReviewDecision,
  type SummaryView,
} from "../api/closureReview";
import { planProposalClient, type ProposalModel } from "../api/planProposal";
import type { ArcPlan, StoryEvent } from "../api/storyControl";

type Models = () => Promise<readonly ProposalModel[]>;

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
    : "未知章节";
}

function cardTitle(card: ClosureCard): string {
  const value = card.card;
  if (typeof value.title === "string") return value.title;
  if (typeof value.text === "string") return value.text;
  return card.key;
}

function cardDetail(card: ClosureCard): string {
  const value = card.card;
  const parts: string[] = [];
  if (typeof value.detail === "string" && value.detail)
    parts.push(value.detail);
  if (typeof value.attitude === "string") parts.push(`立场：${value.attitude}`);
  if (typeof value.role === "string") parts.push(`伏笔作用：${value.role}`);
  if (typeof value.event_ref === "string")
    parts.push(`发生于 ${value.event_ref}`);
  return parts.join("；");
}

// ---------------------------------------------------------------- closure flow

function ClosureCards({
  closure,
  busy,
  onAdopt,
}: {
  readonly closure: Closure;
  readonly busy: boolean;
  readonly onAdopt: (
    cards: readonly string[],
    acknowledge: readonly string[],
    edits: Readonly<Record<string, Readonly<Record<string, unknown>>>>,
  ) => void;
}) {
  const [selected, setSelected] = useState<readonly string[]>([]);
  const [acknowledged, setAcknowledged] = useState<readonly string[]>([]);
  const [texts, setTexts] = useState<Readonly<Record<string, string>>>({});
  const toggle = (
    list: readonly string[],
    key: string,
    on: boolean,
  ): string[] => (on ? [...list, key] : list.filter((item) => item !== key));
  const needsAck = selected.filter((key) =>
    closure.cards
      .find((card) => card.key === key)
      ?.issues.some((issue) => SOFT_ISSUES.has(issue.code)),
  );
  const missingAck = needsAck.some((key) => !acknowledged.includes(key));
  return (
    <div className="closure-review__cards">
      {closure.notes.length ? (
        <ul aria-label="需要作者判断">
          {closure.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : null}
      {closure.cards.map((card) => {
        const summaryCard = card.kind.endsWith("summary");
        const can = adoptable(card);
        const conflict = card.issues.some((issue) =>
          SOFT_ISSUES.has(issue.code),
        );
        return (
          <div key={card.key} className="closure-review__card">
            <label>
              <input
                type="checkbox"
                disabled={!can || busy}
                checked={selected.includes(card.key)}
                onChange={(event) =>
                  setSelected(toggle(selected, card.key, event.target.checked))
                }
              />
              【{CARD_LABELS[card.kind]}】{cardTitle(card)}
            </label>
            {cardDetail(card) ? <p>{cardDetail(card)}</p> : null}
            {card.location ? (
              <p className="story-control__note">
                原文定位：第 {card.location.paragraph} 段（字符{" "}
                {card.location.offset}
                {card.location.occurrences > 1
                  ? `，共出现 ${card.location.occurrences} 次，取第一处`
                  : ""}
                ）：{card.location.excerpt}
              </p>
            ) : null}
            {card.issues.map((issue) => (
              <p key={issue.code} role="note">
                {issue.code === "conflict" ? "冲突：" : "不能采用："}
                {issue.detail}
              </p>
            ))}
            {conflict && selected.includes(card.key) ? (
              <label>
                <input
                  type="checkbox"
                  checked={acknowledged.includes(card.key)}
                  onChange={(event) =>
                    setAcknowledged(
                      toggle(acknowledged, card.key, event.target.checked),
                    )
                  }
                />
                已看到冲突，仍要与现有记录并存
              </label>
            ) : null}
            {summaryCard && can && selected.includes(card.key) ? (
              <Field label={`修改${CARD_LABELS[card.kind]}（可选）`}>
                <textarea
                  value={texts[card.key] ?? cardTitle(card)}
                  maxLength={2000}
                  onChange={(event) =>
                    setTexts({ ...texts, [card.key]: event.target.value })
                  }
                />
              </Field>
            ) : null}
            {card.receipt ? (
              <p className="story-control__note">
                已采用（{card.edited ? "作者修改后" : "原样"}）
              </p>
            ) : null}
          </div>
        );
      })}
      <button
        type="button"
        disabled={busy || selected.length === 0 || missingAck}
        onClick={() => {
          const edits: Record<string, Record<string, unknown>> = {};
          for (const key of selected) {
            const card = closure.cards.find((item) => item.key === key);
            const text = texts[key];
            if (!card || text === undefined || text.trim() === cardTitle(card))
              continue;
            edits[key] =
              card.kind === "scene_summary"
                ? { ...card.card, text: text.trim() }
                : { text: text.trim() };
          }
          onAdopt(selected, needsAck, edits);
          setSelected([]);
          setAcknowledged([]);
        }}
      >
        采用所选
      </button>
      {missingAck ? (
        <p role="note">所选卡片与现有记录冲突，请先确认并存。</p>
      ) : null}
    </div>
  );
}

function ClosureFlow({
  projectId,
  closure,
  client,
  setClosure,
  onAdopted,
}: {
  readonly projectId: string;
  readonly closure: Closure;
  readonly client: ClosureReviewClient;
  readonly setClosure: (next: Closure) => void;
  readonly onAdopted: () => void;
}) {
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const act = async (label: string, action: () => Promise<void>) => {
    setBusy(label);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(closureReviewError(reason).message);
    } finally {
      setBusy("");
    }
  };
  const loadEstimate = useCallback(
    () => client.estimate(projectId, closure.id),
    [client, closure.id, projectId],
  );
  return (
    <div className="closure-review__flow">
      {error ? <p role="alert">{error}</p> : null}
      {busy ? <p role="status">{busy}</p> : null}
      <p className="story-control__note">
        {closure.scope === "chapter"
          ? `${closure.chapter_title}：字符 ${closure.range_start}–${closure.range_end}（共 ${closure.characters_count} 字）`
          : `${closure.target_title}：汇总 ${closure.children.length} 份下一层摘要`}
      </p>
      {closure.gaps.length ? (
        <ul aria-label="未覆盖">
          {closure.gaps.map((item) => (
            <li key={item.target_id}>
              未覆盖：{item.title}（{item.reason}）
            </li>
          ))}
        </ul>
      ) : null}
      {closure.stale ? (
        <p role="alert">
          所依据的正文或摘要已改动：不能发送或采用，请重新准备。
        </p>
      ) : null}
      <details>
        <summary>查看将发送的完整内容</summary>
        <pre className="story-control__preview">{closure.request_preview}</pre>
      </details>
      {closure.status === "ready" && !closure.stale ? (
        <OperationSendGuard
          loadEstimate={loadEstimate}
          refreshKey={`${closure.id}:${closure.version}`}
        >
          {(allowed) => (
            <div>
              {closure.model_kind === "cloud" ? (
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
                  (closure.model_kind === "cloud" && !consent)
                }
                onClick={() =>
                  void act("正在发送一次并等待候选…", async () => {
                    setClosure(await client.send(projectId, closure, consent));
                  })
                }
              >
                发送一次，生成候选
              </button>
            </div>
          )}
        </OperationSendGuard>
      ) : null}
      {closure.status === "failed" ? (
        <div role="alert">
          <p>
            本次失败（{closure.error ?? "未知原因"}
            ），没有自动重试，作品资料未改变。
          </p>
          {closure.evidence ? (
            <details>
              <summary>查看模型原始回复</summary>
              <pre className="story-control__preview">{closure.evidence}</pre>
            </details>
          ) : null}
        </div>
      ) : null}
      {closure.status === "completed" ? (
        <ClosureCards
          closure={closure}
          busy={Boolean(busy) || closure.stale}
          onAdopt={(cards, acknowledge, edits) =>
            void act("正在写入所选卡片…", async () => {
              setClosure(
                await client.adopt(
                  projectId,
                  closure,
                  cards,
                  acknowledge,
                  edits,
                ),
              );
              onAdopted();
            })
          }
        />
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------- summaries

function SummaryList({
  items,
  busy,
  onWithdraw,
}: {
  readonly items: readonly SummaryView[];
  readonly busy: boolean;
  readonly onWithdraw: (view: SummaryView, reason: string) => void;
}) {
  const [reasons, setReasons] = useState<Readonly<Record<string, string>>>({});
  const active = items.filter((item) => item.summary.status === "active");
  if (active.length === 0) return <p>还没有采用任何摘要。</p>;
  return (
    <ul className="closure-review__summaries">
      {active.map((view) => (
        <li key={view.summary.id}>
          <strong>
            {LEVEL_LABELS[view.summary.level]}摘要《{view.summary.title}》
          </strong>
          {view.stale ? "（已过期）" : ""}
          {view.summary.partial ? "（只覆盖部分正文）" : ""}
          <p>{view.summary.text}</p>
          <p className="story-control__note">
            覆盖：
            {view.summary.coverage
              .map((item) =>
                item.range_start !== null && item.range_end !== null
                  ? `${item.title}（字符 ${item.range_start}–${item.range_end}）`
                  : item.title,
              )
              .join("、")}
            ；来源：
            {view.summary.source.kind === "closure"
              ? `模型候选（${view.summary.source.model_name ?? "未知模型"}）${view.summary.source.edited ? "，作者修改" : ""}`
              : "作者"}
          </p>
          {view.summary.gaps.map((item) => (
            <p key={item.target_id} className="story-control__note">
              未覆盖：{item.title}（{item.reason}）
            </p>
          ))}
          {view.stale_sources.map((item) => (
            <p key={`${item.kind}:${item.title}`} role="note">
              需重新生成：{item.title}——{item.reason}
            </p>
          ))}
          <Field label={`撤回理由（${view.summary.title}）`}>
            <input
              value={reasons[view.summary.id] ?? ""}
              maxLength={1000}
              onChange={(event) =>
                setReasons({
                  ...reasons,
                  [view.summary.id]: event.target.value,
                })
              }
            />
          </Field>
          <button
            type="button"
            disabled={busy || !(reasons[view.summary.id] ?? "").trim()}
            onClick={() =>
              onWithdraw(view, (reasons[view.summary.id] ?? "").trim())
            }
          >
            撤回摘要
          </button>
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------- impact

function ImpactEntry({
  item,
  plan,
  busy,
  onReview,
}: {
  readonly item: ImpactItem;
  readonly plan: ArcPlan;
  readonly busy: boolean;
  readonly onReview: (
    item: ImpactItem,
    decision: ReviewDecision,
    note: string,
    setup?: { title: string; content: string; chapter_id: string | null },
  ) => void;
}) {
  const [mode, setMode] = useState<ReviewDecision | "">("");
  const [note, setNote] = useState("");
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [chapter, setChapter] = useState("");
  return (
    <li className="closure-review__impact-item">
      <strong>
        【{CATEGORY_LABELS[item.category]}】{item.title}
      </strong>
      {item.chapter_title ? `（${item.chapter_title}）` : ""}
      <p>{item.reason}</p>
      {item.matched_terms.length ? (
        <p className="story-control__note">
          提到：{item.matched_terms.join("、")}
        </p>
      ) : null}
      {item.locations.map((location) => (
        <p
          key={`${location.chapter_id}:${location.offset}`}
          className="story-control__note"
        >
          第 {location.paragraph} 段：{location.excerpt}
        </p>
      ))}
      {item.decision ? (
        <p className="story-control__note">
          已复核：{DECISION_LABELS[item.decision.decision]}
          {item.decision.note ? `——${item.decision.note}` : ""}
        </p>
      ) : null}
      <div>
        {(Object.keys(DECISION_LABELS) as ReviewDecision[]).map((value) => (
          <button
            key={value}
            type="button"
            disabled={busy}
            aria-pressed={mode === value}
            onClick={() => setMode(value)}
          >
            {DECISION_LABELS[value]}
          </button>
        ))}
      </div>
      {mode ? (
        <div>
          <Field label="说明">
            <input
              value={note}
              maxLength={1000}
              onChange={(event) => setNote(event.target.value)}
            />
          </Field>
          {mode === "setup" ? (
            <>
              <Field label="补铺垫标题">
                <input
                  value={title}
                  maxLength={120}
                  onChange={(event) => setTitle(event.target.value)}
                />
              </Field>
              <Field label="补铺垫内容">
                <textarea
                  value={content}
                  maxLength={1000}
                  onChange={(event) => setContent(event.target.value)}
                />
              </Field>
              <Field label="计划补在哪一章">
                <select
                  value={chapter}
                  onChange={(event) => setChapter(event.target.value)}
                >
                  <option value="">未定</option>
                  {plan.chapters.map((option) => (
                    <option key={option.chapter_id} value={option.chapter_id}>
                      {chapterLabel(plan, option.chapter_id)}
                    </option>
                  ))}
                </select>
              </Field>
            </>
          ) : null}
          {mode === "rewrite" ? (
            <p className="story-control__note">
              这里只记录要改哪里；请到该章选中原文，用“选区精修”生成候选，确认前不会改动正文。
            </p>
          ) : null}
          <button
            type="button"
            disabled={
              busy ||
              (mode === "rewrite" && !note.trim()) ||
              (mode === "setup" && !title.trim())
            }
            onClick={() => {
              onReview(
                item,
                mode,
                note.trim(),
                mode === "setup"
                  ? {
                      title: title.trim(),
                      content: content.trim(),
                      chapter_id: chapter || null,
                    }
                  : undefined,
              );
              setMode("");
            }}
          >
            记录复核
          </button>
        </div>
      ) : null}
    </li>
  );
}

function ImpactBox({
  projectId,
  plan,
  events,
  client,
  onChanged,
}: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly client: ClosureReviewClient;
  readonly onChanged: () => void;
}) {
  const [key, setKey] = useState("");
  const [other, setOther] = useState("");
  const [report, setReport] = useState<ImpactReport | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const target = key === "other" ? other.trim() : key;
  const act = async (label: string, action: () => Promise<void>) => {
    setBusy(label);
    setError("");
    try {
      await action();
    } catch (reason) {
      setError(closureReviewError(reason).message);
    } finally {
      setBusy("");
    }
  };
  const review = (
    item: ImpactItem,
    decision: ReviewDecision,
    note: string,
    setup?: { title: string; content: string; chapter_id: string | null },
  ) =>
    void act("正在记录复核…", async () => {
      if (!report) return;
      setReport(
        await client.review(projectId, report, item, {
          decision,
          note,
          ...(setup ? { setup } : {}),
        }),
      );
      if (setup) onChanged();
    });
  return (
    <div className="closure-review__impact">
      <h5>改动影响与后文复核</h5>
      <p className="story-control__note">
        “明确过期”是引用了旧版本或已删改原文的结果；“可能受影响”是时间窗口内提到相同人物、名物或命题的内容。未涉及的章节不会被锁定；复核只记录决定，不会覆盖后文。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      {busy ? <p role="status">{busy}</p> : null}
      <Field label="改动的内容">
        <select value={key} onChange={(event) => setKey(event.target.value)}>
          <option value="">请选择</option>
          {plan.chapters.map((chapter) => (
            <option
              key={chapter.chapter_id}
              value={`chapter:${chapter.chapter_id}`}
            >
              正文：{chapterLabel(plan, chapter.chapter_id)}
            </option>
          ))}
          {events.map((event) => (
            <option key={event.id} value={`event:${event.id}`}>
              事件：{event.title}
            </option>
          ))}
          <option value="other">其他（输入键，如 stance:…、fact:…）</option>
        </select>
      </Field>
      {key === "other" ? (
        <Field label="改动键">
          <input
            value={other}
            maxLength={80}
            onChange={(event) => setOther(event.target.value)}
          />
        </Field>
      ) : null}
      <button
        type="button"
        disabled={!target || Boolean(busy)}
        onClick={() =>
          void act("正在查找影响（不调用模型）…", async () => {
            setReport(await client.impact(projectId, target));
          })
        }
      >
        查看影响
      </button>
      {report ? (
        <div>
          <p>
            {report.label}：{report.change}
            {report.exists ? "" : "（已不存在）"}；范围：{report.window}；
            {report.unaffected_chapters} 章未受影响。
          </p>
          {report.truncated ? (
            <p role="note">影响项过多，只显示前 300 项。</p>
          ) : null}
          <h6>明确过期（{report.stale.length}）</h6>
          {report.stale.length === 0 ? <p>没有引用旧版本的结果。</p> : null}
          <ul aria-label="明确过期">
            {report.stale.map((item) => (
              <ImpactEntry
                key={item.item_key}
                item={item}
                plan={plan}
                busy={Boolean(busy)}
                onReview={review}
              />
            ))}
          </ul>
          <h6>可能受影响（{report.possible.length}）</h6>
          {report.possible.length === 0 ? (
            <p>没有发现可能受影响的内容。</p>
          ) : null}
          <ul aria-label="可能受影响">
            {report.possible.map((item) => (
              <ImpactEntry
                key={item.item_key}
                item={item}
                plan={plan}
                busy={Boolean(busy)}
                onReview={review}
              />
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------- panel

export function ClosureReviewPanel({
  projectId,
  plan,
  events,
  client = closureReviewClient,
  models = planProposalClient.models,
  onChanged = () => undefined,
}: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly client?: ClosureReviewClient;
  readonly models?: Models;
  readonly onChanged?: () => void;
}) {
  const [profiles, setProfiles] = useState<readonly ProposalModel[]>([]);
  const [profileId, setProfileId] = useState("");
  const [chapterId, setChapterId] = useState("");
  const [rangeStart, setRangeStart] = useState("");
  const [rangeEnd, setRangeEnd] = useState("");
  const [volumeId, setVolumeId] = useState("");
  const [authorRequest, setAuthorRequest] = useState("");
  const [closure, setClosure] = useState<Closure | null>(null);
  const [items, setItems] = useState<readonly SummaryView[] | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    models()
      .then((list) => {
        if (!alive) return;
        setProfiles(list);
        setProfileId((current) => current || (list[0]?.id ?? ""));
      })
      .catch((reason: unknown) => {
        if (alive) setError(closureReviewError(reason).message);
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
      setError(closureReviewError(reason).message);
    } finally {
      setBusy("");
    }
  };
  const loadSummaries = () =>
    act("正在读取摘要…", async () => {
      setItems(await client.summaries(projectId));
    });
  const prepare = (
    input: Omit<
      Parameters<ClosureReviewClient["prepare"]>[1],
      "profile_id" | "author_request"
    >,
  ) =>
    act("正在冻结请求（不调用模型）…", async () => {
      setClosure(
        await client.prepare(projectId, {
          ...input,
          profile_id: profileId,
          author_request: authorRequest.trim(),
        }),
      );
    });
  const range =
    rangeStart.trim() || rangeEnd.trim()
      ? {
          range_start: Number.parseInt(rangeStart, 10),
          range_end: Number.parseInt(rangeEnd, 10),
        }
      : {};
  const rangeValid =
    !("range_start" in range) ||
    (Number.isSafeInteger(range.range_start) &&
      Number.isSafeInteger(range.range_end) &&
      (range.range_start ?? 0) >= 0 &&
      (range.range_end ?? 0) > (range.range_start ?? 0));

  return (
    <div className="closure-review">
      {error ? <p role="alert">{error}</p> : null}
      {busy ? <p role="status">{busy}</p> : null}
      <h5>收场提取（从选定正文提取变化与摘要）</h5>
      <p className="story-control__note">
        准备只冻结所选正文、不调用模型；确认预估后发送一次。提取结果都是候选，会标出原文位置、重复与冲突；只有你勾选采用的才写入时间线、人物处境、认知、伏笔或摘要，正文不会被改动。
      </p>
      <Field label="章节">
        <select
          value={chapterId}
          onChange={(event) => setChapterId(event.target.value)}
        >
          <option value="">请选择</option>
          {plan.chapters.map((chapter) => (
            <option key={chapter.chapter_id} value={chapter.chapter_id}>
              {chapterLabel(plan, chapter.chapter_id)}
            </option>
          ))}
        </select>
      </Field>
      <Field label="起始字符（可空，空为整章）">
        <input
          inputMode="numeric"
          value={rangeStart}
          onChange={(event) => setRangeStart(event.target.value)}
        />
      </Field>
      <Field label="结束字符（不含）">
        <input
          inputMode="numeric"
          value={rangeEnd}
          onChange={(event) => setRangeEnd(event.target.value)}
        />
      </Field>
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
        disabled={!profileId || !chapterId || !rangeValid || Boolean(busy)}
        onClick={() =>
          void prepare({ scope: "chapter", chapter_id: chapterId, ...range })
        }
      >
        准备收场提取
      </button>
      <h5>分层摘要（场景、章、卷、全书）</h5>
      <Field label="汇总哪一卷">
        <select
          value={volumeId}
          onChange={(event) => setVolumeId(event.target.value)}
        >
          <option value="">请选择</option>
          {plan.volumes.map((volume) => (
            <option key={volume.volume_id} value={volume.volume_id}>
              第{volume.position}卷「{volume.title}」
            </option>
          ))}
        </select>
      </Field>
      <button
        type="button"
        disabled={!profileId || !volumeId || Boolean(busy)}
        onClick={() => void prepare({ scope: "volume", volume_id: volumeId })}
      >
        准备卷摘要（汇总本卷章摘要）
      </button>
      <button
        type="button"
        disabled={!profileId || Boolean(busy)}
        onClick={() => void prepare({ scope: "book" })}
      >
        准备全书摘要（汇总各卷摘要）
      </button>
      {closure ? (
        <ClosureFlow
          projectId={projectId}
          closure={closure}
          client={client}
          setClosure={setClosure}
          onAdopted={() => {
            onChanged();
            if (items !== null) void loadSummaries();
          }}
        />
      ) : null}
      <button
        type="button"
        disabled={Boolean(busy)}
        onClick={() => void loadSummaries()}
      >
        {items === null ? "读取已采用的摘要" : "刷新摘要"}
      </button>
      {items !== null ? (
        <SummaryList
          items={items}
          busy={Boolean(busy)}
          onWithdraw={(view, reason) =>
            void act("正在撤回摘要…", async () => {
              await client.withdrawSummary(projectId, view.summary, reason);
              setItems(await client.summaries(projectId));
            })
          }
        />
      ) : null}
      <ImpactBox
        projectId={projectId}
        plan={plan}
        events={events}
        client={client}
        onChanged={onChanged}
      />
    </div>
  );
}

/** Collapsed until the author opens it, so the structure page makes no extra reads. */
export function ClosureReviewSection(props: {
  readonly projectId: string;
  readonly plan: ArcPlan;
  readonly events: readonly StoryEvent[];
  readonly client?: ClosureReviewClient;
  readonly models?: Models;
  readonly onChanged?: () => void;
}) {
  const [opened, setOpened] = useState(false);
  return (
    <details
      className="closure-review-section"
      onToggle={(event) => {
        if (event.currentTarget.open) setOpened(true);
      }}
    >
      <summary>收场、纠错与后文复核（变化提取、分层摘要、改动影响）</summary>
      {opened ? <ClosureReviewPanel {...props} /> : null}
    </details>
  );
}
