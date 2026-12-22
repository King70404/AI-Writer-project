import { useEffect, useRef, useState } from "react";
import {
  EVIDENCE_LABELS,
  TEAM_REVIEW_STATUS_LABELS,
  teamReviewClient,
  teamReviewError,
  type ReviewLocation,
  type TeamReview,
  type TeamReviewClient,
} from "../api/team-review";

const UNCERTAINTY = { low: "低", medium: "中", high: "高" } as const;
const STATS_LABELS: Readonly<Record<string, string>> = {
  repeated_sentence: "重复句",
  repeated_opening: "句首重复",
  frequent_phrase: "高频词组",
  previous_chapter_sentence: "与上章重复的句子",
  explanatory_word: "解释性词语",
};

function where(locations: readonly ReviewLocation[]): string {
  if (!locations.length) return "未定位";
  return locations
    .map(
      (item) =>
        `${item.piece_label}${item.paragraph === null ? "" : ` 第 ${item.paragraph} 段`}（第 ${item.occurrence}/${item.occurrences} 处）`,
    )
    .join("；");
}

/**
 * P2-04/P2-05 一个审阅岗位（含章末/卷末评审）的意见：点击“查看意见”才读取，不发请求。
 * 失败时显示原始回复；意见只是记录，不代表通过或否决。
 */
export function TeamReviewOpinions({
  chapterId,
  reviewRef,
  client = teamReviewClient,
}: {
  readonly chapterId: string;
  readonly reviewRef: string;
  readonly client?: TeamReviewClient;
}) {
  const [review, setReview] = useState<TeamReview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const next = await client.get(chapterId, reviewRef);
      if (alive.current) setReview(next);
    } catch (failure) {
      if (alive.current) setError(teamReviewError(failure).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  return (
    <div>
      <button type="button" disabled={busy} onClick={() => void load()}>
        {review ? "重新读取意见" : "查看意见"}
      </button>
      {error ? <p role="alert">{error}</p> : null}
      {review ? (
        <section aria-label={`${review.label}意见`}>
          <p>
            {review.label}：{TEAM_REVIEW_STATUS_LABELS[review.status]}
            {review.verdict_label ? ` · 结论：${review.verdict_label}` : ""}
            {` · 模型 ${review.model.name} · ${review.model.model}（${review.model.kind === "cloud" ? "云端" : "本地"}）`}
          </p>
          <p>
            审稿对象：{review.target.label} · {review.target.characters} 字 ·{" "}
            {review.target.pieces} 段
            {review.target.stale
              ? `；已不是当前稿：${review.target.stale_note ?? "审稿对象已改变"}`
              : ""}
          </p>
          <p>
            本岗资料：
            {review.material.length
              ? review.material
                  .map(
                    (item) =>
                      `${item.label}（${item.characters} 字，${item.references} 条来源）`,
                  )
                  .join("、")
              : "无"}
          </p>
          <p>{review.independence_note}</p>
          {review.summary ? <p>摘要：{review.summary}</p> : null}
          {review.pacing_label ? (
            <p>
              收尾节奏：{review.pacing_label}
              （安静章节可以合理收束，不要求每章反转）
            </p>
          ) : null}
          {review.opinions.length ? (
            <ol>
              {review.opinions.map((item, index) => (
                <li key={`${index}-${item.quote}`}>
                  <p>
                    原句：“{item.quote}”
                    {item.occurrence === null
                      ? ""
                      : `（第 ${item.occurrence} 处）`}
                  </p>
                  <p>位置：{where(item.locations)}</p>
                  <p>
                    方面：{item.aspect} · 性质：{item.nature_label} · 判断：
                    {item.judgement_label} · 处理意见：{item.disposition_label}
                  </p>
                  {item.downgraded ? <p>{item.downgrade_note}</p> : null}
                  {item.assumption ? (
                    <p>
                      假设：{item.assumption_note || "涉及读者期待或商业效果"}
                    </p>
                  ) : null}
                  {item.notes.map((note) => (
                    <p key={note}>说明：{note}</p>
                  ))}
                  <p>
                    证据：
                    {item.evidence
                      .map(
                        (evidence) =>
                          `${EVIDENCE_LABELS[evidence.kind] ?? evidence.kind}${
                            evidence.quote ? `“${evidence.quote}”` : ""
                          }${evidence.fact_id ? `（事实 ${evidence.fact_id}）` : ""}`,
                      )
                      .join("；")}
                  </p>
                  <p>影响：{item.impact}</p>
                  <p>建议：{item.suggestion}</p>
                  <p>
                    不确定性：
                    {UNCERTAINTY[
                      item.uncertainty as keyof typeof UNCERTAINTY
                    ] ?? item.uncertainty}
                    {item.uncertainty_note
                      ? `（${item.uncertainty_note}）`
                      : ""}
                  </p>
                </li>
              ))}
            </ol>
          ) : review.status === "completed" ? (
            <p>本岗没有提出意见。</p>
          ) : null}
          {review.stats.length ? (
            <details>
              <summary>结构统计（只作线索）</summary>
              {review.stats_note ? <p>{review.stats_note}</p> : null}
              <ul>
                {review.stats.map((line, index) => (
                  <li key={`${line.kind}-${index}`}>
                    {STATS_LABELS[line.kind] ?? line.kind}：“{line.text}” ×
                    {line.count}
                    {line.locations.length
                      ? `；位置：${where(line.locations)}`
                      : ""}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          {review.status === "failed" || review.status === "interrupted" ? (
            <div>
              <p>
                失败原因：{review.error ?? "未知"}
                。未自动重发，可在岗位处人工重试。
              </p>
              {review.raw_reply !== null ? (
                <>
                  <p>
                    原始回复{review.raw_reply_truncated ? "（已截断）" : ""}：
                  </p>
                  <pre>{review.raw_reply}</pre>
                </>
              ) : null}
            </div>
          ) : null}
          <p>{review.note}</p>
        </section>
      ) : null}
    </div>
  );
}
