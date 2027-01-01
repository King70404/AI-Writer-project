import { useEffect, useRef, useState } from "react";
import {
  TEAM_REVIEW_STATUS_LABELS,
  chiefRulingClient,
  type ChiefRulingClient,
  type ChiefRulingRecord,
} from "../api/chief-ruling";
import { teamReviewError, type ReviewLocation } from "../api/team-review";

function SourcePassage({
  text,
  quote,
}: {
  readonly text: string;
  readonly quote: string;
}) {
  const [current, setCurrent] = useState(0);
  if (!text || !quote) return null;
  const starts: number[] = [];
  for (let at = text.indexOf(quote); at >= 0; at = text.indexOf(quote, at + 1))
    starts.push(at);
  if (!starts.length)
    return <small>冻结稿中没有找到完全相同的引文，请核对。</small>;
  const index = Math.min(current, starts.length - 1);
  const start = starts[index];
  const before = text.slice(0, start);
  const after = text.slice(start + quote.length);
  return (
    <details>
      <summary>对照送审原稿（{starts.length} 处匹配）</summary>
      <p>
        送审稿第 {before.split("\n").length} 行 · 第 {index + 1} 处
      </p>
      <blockquote style={{ whiteSpace: "pre-wrap" }}>
        {Array.from(before).slice(-100).join("")}
        <mark>{quote}</mark>
        {Array.from(after).slice(0, 100).join("")}
      </blockquote>
      {starts.length > 1 && (
        <>
          <button
            type="button"
            disabled={index === 0}
            onClick={() => setCurrent(index - 1)}
          >
            上一处
          </button>
          <button
            type="button"
            disabled={index + 1 === starts.length}
            onClick={() => setCurrent(index + 1)}
          >
            下一处
          </button>
        </>
      )}
    </details>
  );
}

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
 * P2-05 总编裁决：点击“查看总编裁决”才读取，不发请求。
 * 每条裁决列出对应的岗位意见、证据强弱、类别与理由；只是建议，不是通过结论。
 */
export function ChiefRulingPanel({
  chapterId,
  rulingRef,
  client = chiefRulingClient,
}: {
  readonly chapterId: string;
  readonly rulingRef: string;
  readonly client?: ChiefRulingClient;
}) {
  const [record, setRecord] = useState<ChiefRulingRecord | null>(null);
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
      const next = await client.get(chapterId, rulingRef);
      if (alive.current) setRecord(next);
    } catch (failure) {
      if (alive.current) setError(teamReviewError(failure).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  return (
    <div>
      <button type="button" disabled={busy} onClick={() => void load()}>
        {record ? "重新读取总编裁决" : "查看总编裁决"}
      </button>
      {error ? <p role="alert">{error}</p> : null}
      {record ? (
        <section aria-label="总编裁决">
          <p>
            {record.label}：{TEAM_REVIEW_STATUS_LABELS[record.status]}
            {` · 模型 ${record.model.name} · ${record.model.model}（${record.model.kind === "cloud" ? "云端" : "本地"}）`}
          </p>
          <p>
            审稿对象：{record.target.label}
            {record.target.stale
              ? `；已不是当前稿：${record.target.stale_note ?? "审稿对象已改变"}`
              : ""}
          </p>
          <p>
            依据的岗位意见：
            {record.reviewers
              .map(
                (item) =>
                  `${item.role_label}（${item.verdict_label}，${item.opinions} 条，${item.model.name} · ${item.model.model}）`,
              )
              .join("、")}
          </p>
          <p>{record.model_note}</p>
          {record.summary ? <p>摘要：{record.summary}</p> : null}
          {record.rulings.length ? (
            <ol aria-label="逐条裁决">
              {record.rulings.map((ruling, index) => (
                <li key={`${index}-${ruling.opinions[0]?.id ?? ""}`}>
                  <p>
                    裁决：{ruling.decision_label} · 类别：
                    {ruling.category_label}
                    {ruling.merged
                      ? ` · 合并 ${ruling.opinions.length} 条重复意见（${ruling.roles.join("、")}）`
                      : ""}
                  </p>
                  <p>
                    证据：{ruling.evidenced} 条有证据、{ruling.unsupported}{" "}
                    条无独立证据（按证据而不是票数）
                  </p>
                  <p>理由：{ruling.reason}</p>
                  {ruling.evidence_request ? (
                    <p>需补证：{ruling.evidence_request}</p>
                  ) : null}
                  {ruling.assumption ? (
                    <p>
                      假设：{ruling.assumption_note || "涉及读者期待或商业效果"}
                    </p>
                  ) : null}
                  {ruling.notes.map((note) => (
                    <p key={note}>说明：{note}</p>
                  ))}
                  <ul>
                    {ruling.opinions.map((opinion) => (
                      <li key={opinion.id}>
                        {opinion.id} · {opinion.role_label}：“{opinion.quote}” ·{" "}
                        {opinion.aspect} · {opinion.nature_label} ·{" "}
                        {opinion.judgement_label} · {opinion.strength_label}
                        <SourcePassage
                          text={record.target_text ?? ""}
                          quote={opinion.quote}
                        />
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ol>
          ) : record.status === "completed" ? (
            <p>岗位没有提出意见，总编没有需要裁决的条目。</p>
          ) : null}
          {record.additions.length ? (
            <div>
              <p>总编新增（岗位未提出，只能要求补证）：</p>
              <ul>
                {record.additions.map((item, index) => (
                  <li key={`${index}-${item.quote}`}>
                    <SourcePassage
                      text={record.target_text ?? ""}
                      quote={item.quote}
                    />
                    “{item.quote}” · {where(item.locations)} ·{" "}
                    {item.category_label} · {item.decision_label}：
                    {item.evidence_request}。{item.concern}
                    {item.notes.map((note) => ` ${note}`).join("")}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {record.status === "failed" || record.status === "interrupted" ? (
            <div>
              <p>
                失败原因：{record.error ?? "未知"}
                。未自动重发，可在岗位处人工重试。
              </p>
              {record.raw_reply !== null ? (
                <>
                  <p>
                    原始回复{record.raw_reply_truncated ? "（已截断）" : ""}：
                  </p>
                  <pre>{record.raw_reply}</pre>
                </>
              ) : null}
            </div>
          ) : null}
          <p>{record.note}</p>
        </section>
      ) : null}
    </div>
  );
}
