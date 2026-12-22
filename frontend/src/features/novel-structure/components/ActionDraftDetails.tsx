import type { ActionRecord, ChapterStatus } from "../api/chapter-draft";

/**
 * P2-03 主笔按行动写作：每个单元的停顿原因、场景是否继续、偏短原因与自检依据，
 * 以及只读章节状态。自检只是记录，不代替独立评审；章节状态从不标为完稿。
 */
export function ActionRecordView({ record }: { record: ActionRecord }) {
  const local = record.local_check;
  return (
    <div aria-label="主笔停顿与自检">
      <p>
        停顿原因：{record.stop_label} ·{" "}
        {record.scene_continues ? "场景继续（下一单元接着写）" : "本场已结束"}
        {record.below_suggested
          ? ` · 低于建议篇幅，主笔说明：${record.short_reason ?? "未说明"}`
          : record.short_reason
            ? ` · 主笔说明：${record.short_reason}`
            : ""}
      </p>
      <details>
        <summary>主笔自检依据（{record.self_check_note}）</summary>
        <ul aria-label="主笔自检">
          {record.self_check.map((item) => (
            <li key={item.kind}>
              {item.label}：{item.verdict_label}
              {item.note ? `，${item.note}` : ""}
              {item.quote ? (
                <>
                  {" "}
                  <q>{item.quote}</q>
                  {item.quote_found === false ? (
                    <strong>（引文在正文中找不到，不可作为依据）</strong>
                  ) : null}
                </>
              ) : null}
            </li>
          ))}
        </ul>
        <p>本地检查：{local.method}</p>
        <ul aria-label="本地检查">
          {local.repeats.length === 0 ? <li>未发现重复句</li> : null}
          {local.repeats.map((hit) => (
            <li key={hit.sentence}>
              重复句 <q>{hit.sentence}</q>（位置 {hit.positions.join("、")}）
            </li>
          ))}
          {local.forbidden_checked === 0 ? (
            <li>没有记录禁露事项，未查</li>
          ) : local.forbidden_hits.length === 0 ? (
            <li>已逐字查 {local.forbidden_checked} 项禁露事项，未命中</li>
          ) : null}
          {local.forbidden_hits.map((hit) => (
            <li key={hit.item}>
              命中禁露事项 <q>{hit.item}</q>（位置 {hit.positions.join("、")}）
            </li>
          ))}
        </ul>
        <p>{local.note}</p>
      </details>
    </div>
  );
}

export function ChapterStatusView({ status }: { status: ChapterStatus }) {
  return (
    <p aria-label="章节状态">
      章节状态：{status.label}
      {status.detail ? `（${status.detail}）` : ""}。{status.note}
    </p>
  );
}
