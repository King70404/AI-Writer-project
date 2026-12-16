import { useState } from "react";
import {
  SELECTION_SOURCE_LABELS,
  VISIBILITY_LABELS,
  canExclude,
  canPin,
  retrievalLabel,
  type SelectionChange,
  type SelectionItem,
  type SelectionManifest,
} from "../api/material-selection";

/**
 * P1-04 选材清单：本次请求冻结时纳入与省略的每一项及理由。
 * “固定 / 排除 / 恢复”只修改本章选材设置并用于以后的准备，已准备的请求不会改变。
 */
export function MaterialSelectionList({
  selection,
  onChange,
}: {
  readonly selection: SelectionManifest | null;
  /** 缺省时只读（例如评审结果或没有本章写入权限的场景）。 */
  readonly onChange?: (key: string, change: SelectionChange) => Promise<void>;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  if (selection === null)
    return (
      <p>
        选材清单：本请求准备于选材记录之前，未记录（未知），如需核对请重新准备。
      </p>
    );
  const included = selection.items.filter(
    (item) => item.decision === "included",
  );
  const omitted = selection.items.filter((item) => item.decision === "omitted");

  async function act(item: SelectionItem, change: SelectionChange) {
    if (!onChange) return;
    setBusy(item.key);
    setError("");
    setMessage("");
    try {
      await onChange(item.key, change);
      setMessage(
        `${{ pin: "已固定", exclude: "已排除", restore: "已恢复" }[change]}“${item.title}”。将用于下次准备，本次请求不变。`,
      );
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "选材设置未保存。");
    } finally {
      setBusy(null);
    }
  }

  function row(item: SelectionItem) {
    const marks = [
      item.pinned ? "作者固定" : "",
      item.required ? "必需" : "",
      VISIBILITY_LABELS[item.visibility] ?? item.visibility,
    ].filter(Boolean);
    const manual = item.pinned || item.reason === "作者排除";
    return (
      <li key={`${item.decision}-${item.key}`}>
        <p>
          <strong>{item.title}</strong>
          （{SELECTION_SOURCE_LABELS[item.source] ?? item.source}
          {marks.length ? ` · ${marks.join(" · ")}` : ""}）
        </p>
        <p>
          {item.decision === "included" ? "纳入理由" : "省略理由"}：
          {item.reason}
          {item.matched_terms.length
            ? `；命中：${item.matched_terms.join("、")}`
            : ""}
          {item.characters ? `；约 ${item.characters} 字` : ""}
        </p>
        {onChange ? (
          <p>
            {manual ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void act(item, "restore")}
              >
                恢复默认
              </button>
            ) : null}
            {!manual && item.decision === "included" && canPin(item) ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void act(item, "pin")}
              >
                固定
              </button>
            ) : null}
            {!manual && item.decision === "omitted" && canPin(item) ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void act(item, "pin")}
              >
                固定纳入
              </button>
            ) : null}
            {!manual && item.decision === "included" && canExclude(item) ? (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void act(item, "exclude")}
              >
                排除
              </button>
            ) : null}
          </p>
        ) : null}
      </li>
    );
  }

  return (
    <section aria-label="选材清单">
      <h4>选材清单</h4>
      <p>
        用途：{selection.purpose === "writer" ? "主笔" : "评审"}；故事时点：
        {selection.at_event_title ?? "未确定"}
        {selection.time_note ? `（${selection.time_note}）` : ""}；视角：
        {selection.viewpoint_name ?? "未指定"}；分支：
        {selection.branch_id ?? "主线"}。
      </p>
      <p>
        检索方式：{retrievalLabel(selection.retrieval_mode)}
        {selection.retrieval_note ? `；${selection.retrieval_note}` : ""}
        。本章选材设置第 {selection.policy_version} 版。
      </p>
      {selection.checked.length ? (
        <ul aria-label="发送前核查">
          {selection.checked.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : null}
      {selection.notes.length ? (
        <ul aria-label="选材说明">
          {selection.notes.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : null}
      <h5>纳入（{included.length}）</h5>
      {included.length ? (
        <ol aria-label="纳入的选材">{included.map(row)}</ol>
      ) : (
        <p>没有纳入任何选材。</p>
      )}
      <h5>省略（{omitted.length}）</h5>
      {omitted.length ? (
        <ol aria-label="省略的选材">{omitted.map(row)}</ol>
      ) : (
        <p>没有省略的候选。</p>
      )}
      {message ? <p role="status">{message}</p> : null}
      {error ? <p role="alert">{error}</p> : null}
    </section>
  );
}
