import { useState, type ReactNode } from "react";
import {
  FIELD_LABELS,
  LAYER_LABELS,
  METHOD_LAYERS,
  toInput,
  transferableMethodClient,
  type MatchResult,
  type MethodApplication,
  type MethodCondition,
  type MethodFields,
  type MethodLayer,
  type TransferableMethod,
  type TransferableMethodClient,
} from "../api/transferable-methods";

const STATUS_LABELS: Record<TransferableMethod["status"], string> = {
  candidate: "候选（未确认，不能使用）",
  active: "已确认",
  disabled: "已停用",
};

function message(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

function conditionsText(items: readonly MethodCondition[]): string {
  return items
    .map((item) => (item.note ? `${item.key}：${item.note}` : item.key))
    .join("\n");
}

function parseConditions(text: string): MethodCondition[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [key = "", ...rest] = line.split(/[：:]/u);
      return { key: key.trim(), note: rest.join("：").trim() };
    });
}

function splitFeatures(text: string): string[] {
  return text
    .split(/[,，、\n]/u)
    .map((item) => item.trim())
    .filter(Boolean);
}

interface Editing {
  readonly name: string;
  readonly purpose: string;
  readonly preconditions: string;
  readonly operation: string;
  readonly cost: string;
  readonly disable: string;
  readonly positive: string;
  readonly negative: string;
  readonly layers: readonly MethodLayer[];
  readonly authorSource: string;
}

function editingOf(fields: MethodFields): Editing {
  return {
    name: fields.name,
    purpose: fields.purpose,
    preconditions: conditionsText(fields.preconditions),
    operation: fields.operation,
    cost: fields.cost,
    disable: conditionsText(fields.disable_conditions),
    positive: fields.positive_example,
    negative: fields.negative_example,
    layers: fields.layers,
    authorSource:
      fields.sources.find((source) => source.kind === "author")?.note ?? "",
  };
}

/** P3-03: author-confirmed transferable methods, built on the single-method workflow. */
export function TransferableMethods({
  projectId,
  chapterId,
  client = transferableMethodClient,
}: {
  readonly projectId: string;
  readonly chapterId: string;
  readonly client?: TransferableMethodClient;
}) {
  const [open, setOpen] = useState(false);
  const [methods, setMethods] = useState<readonly TransferableMethod[]>([]);
  const [selected, setSelected] = useState<TransferableMethod | null>(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [checked, setChecked] = useState(false);
  const [layer, setLayer] = useState<MethodLayer>("drafting");
  const [features, setFeatures] = useState("");
  const [matched, setMatched] = useState<MatchResult | null>(null);
  const [chosen, setChosen] = useState<readonly string[]>([]);
  const [applied, setApplied] = useState<MethodApplication | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const act = (action: () => Promise<void>): void => {
    setBusy(true);
    setError("");
    void action()
      .catch((failure: unknown) => setError(message(failure)))
      .finally(() => setBusy(false));
  };

  const reload = async (focus?: TransferableMethod) => {
    const items = await client.list(projectId);
    setMethods(items);
    if (focus) {
      setSelected(focus);
      setEditing(editingOf(focus.draft));
      setChecked(false);
    }
  };

  const show = () => {
    setOpen(true);
    act(() => reload());
  };

  const choose = (method: TransferableMethod) => {
    setSelected(method);
    setEditing(editingOf(method.draft));
    setChecked(false);
  };

  const save = (target: TransferableMethod, values: Editing) =>
    act(async () => {
      const base = toInput(target.draft);
      const others = base.sources.filter((source) => source.kind !== "author");
      const sources = values.authorSource.trim()
        ? [
            ...others,
            { kind: "author" as const, note: values.authorSource.trim() },
          ]
        : others;
      const saved = await client.edit(projectId, target.id, {
        expected_version: target.version,
        fields: {
          ...base,
          name: values.name.trim(),
          purpose: values.purpose.trim(),
          preconditions: parseConditions(values.preconditions),
          operation: values.operation.trim(),
          cost: values.cost.trim(),
          disable_conditions: parseConditions(values.disable),
          positive_example: values.positive.trim(),
          negative_example: values.negative.trim(),
          layers: values.layers,
          sources,
        },
      });
      await reload(saved);
    });

  const create = () =>
    act(async () => {
      const made = await client.create(projectId, {});
      await reload(made);
    });

  const confirm = (target: TransferableMethod) =>
    act(async () => {
      if (!checked) throw new Error("请先勾选“我已核对全部字段”。");
      await reload(await client.confirm(projectId, target.id, target.version));
    });

  const toggle = (target: TransferableMethod) =>
    act(async () => {
      await reload(
        await client.setEnabled(
          projectId,
          target.id,
          target.version,
          target.status !== "active",
        ),
      );
    });

  const check = () =>
    act(async () => {
      const result = await client.match(projectId, {
        layer,
        features: splitFeatures(features),
      });
      setMatched(result);
      setChosen([]);
      setApplied(null);
    });

  const apply = () =>
    act(async () => {
      setApplied(
        await client.apply(projectId, {
          layer,
          chapter_id: layer === "planning" ? null : chapterId,
          features: splitFeatures(features),
          method_ids: chosen,
        }),
      );
    });

  if (!open)
    return (
      <section aria-label="可迁移写作方法">
        <button type="button" onClick={show}>
          可迁移写作方法
        </button>
      </section>
    );

  const field = (
    key: keyof Editing,
    label: string,
    multiline = false,
  ): ReactNode => {
    if (!editing) return null;
    const value = editing[key] as string;
    const update = (next: string) => setEditing({ ...editing, [key]: next });
    return (
      <label>
        {label}
        {multiline ? (
          <textarea value={value} onChange={(e) => update(e.target.value)} />
        ) : (
          <input value={value} onChange={(e) => update(e.target.value)} />
        )}
      </label>
    );
  };

  return (
    <section aria-label="可迁移写作方法">
      <h4>可迁移写作方法</h4>
      <p>
        方法须写明目的、前提、操作、代价、禁用条件、正反例、来源与适用层级，作者确认后才入库。
        写作请求只带名称、目的、前提、操作、代价与禁用条件，正反例与来源（含范文原句、人名）只留在方法库。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      <button type="button" onClick={create} disabled={busy}>
        新建候选方法
      </button>
      <ul aria-label="方法列表">
        {methods.map((method) => (
          <li key={method.id}>
            <button type="button" onClick={() => choose(method)}>
              {(method.current?.fields.name ?? method.draft.name) || "(未命名)"}
            </button>{" "}
            {STATUS_LABELS[method.status]}
            {method.current ? ` 第${method.current.number}版` : ""}
          </li>
        ))}
      </ul>
      {selected && editing ? (
        <section aria-label="编辑方法">
          {selected.missing.length ? (
            <p>
              待补全：
              {selected.missing.map((name) => FIELD_LABELS[name]).join("、")}
            </p>
          ) : null}
          {field("name", "名称")}
          {field("purpose", "目的", true)}
          {field("preconditions", "前提（每行一条，关键词：说明）", true)}
          {field(
            "operation",
            "操作（只写可迁移的做法，不写范文句子与人名）",
            true,
          )}
          {field("cost", "代价", true)}
          {field("disable", "禁用条件（每行一条，关键词：说明）", true)}
          {field("positive", "正例（只留在方法库）", true)}
          {field("negative", "反例（只留在方法库）", true)}
          {field("authorSource", "作者补充来源（可选）")}
          <fieldset>
            <legend>适用层级</legend>
            {METHOD_LAYERS.map((item) => (
              <label key={item}>
                <input
                  type="checkbox"
                  checked={editing.layers.includes(item)}
                  onChange={(e) =>
                    setEditing({
                      ...editing,
                      layers: e.target.checked
                        ? METHOD_LAYERS.filter(
                            (x) => x === item || editing.layers.includes(x),
                          )
                        : editing.layers.filter((x) => x !== item),
                    })
                  }
                />
                {LAYER_LABELS[item]}
              </label>
            ))}
          </fieldset>
          <section aria-label="方法来源">
            {selected.draft.sources.map((source, index) => (
              <div key={`${source.kind}-${index}`}>
                {source.kind === "mechanism" ? (
                  source.missing ? (
                    <p>来源结论已不可读取</p>
                  ) : (
                    <>
                      <p>机制分析：{source.question}</p>
                      <p>文本观察：{source.text_observation}</p>
                      <ul aria-label="来源原句">
                        {(source.evidence ?? []).map((item) => (
                          <li
                            key={`${item.chapter_index}-${item.paragraph_index}-${item.sentence_index}`}
                          >
                            第{item.chapter_index}章 第{item.paragraph_index}段
                            第{item.sentence_index}句：<q>{item.text}</q>
                          </li>
                        ))}
                      </ul>
                    </>
                  )
                ) : (
                  <p>作者来源：{source.note}</p>
                )}
              </div>
            ))}
          </section>
          <button
            type="button"
            onClick={() => save(selected, editing)}
            disabled={busy}
          >
            保存草稿
          </button>
          <label>
            <input
              type="checkbox"
              checked={checked}
              onChange={(e) => setChecked(e.target.checked)}
            />
            我已核对全部字段
          </label>
          <button
            type="button"
            onClick={() => confirm(selected)}
            disabled={busy || !checked}
          >
            确认入库（新版本）
          </button>
          {selected.current ? (
            <button
              type="button"
              onClick={() => toggle(selected)}
              disabled={busy}
            >
              {selected.status === "active" ? "停用" : "启用"}
            </button>
          ) : null}
          {selected.versions.length ? (
            <p>
              已确认版本：
              {selected.versions.map((item) => `第${item.number}版`).join("、")}
            </p>
          ) : null}
        </section>
      ) : null}
      <section aria-label="选用方法">
        <label>
          层级
          <select
            value={layer}
            onChange={(e) => setLayer(e.target.value as MethodLayer)}
          >
            {METHOD_LAYERS.map((item) => (
              <option key={item} value={item}>
                {LAYER_LABELS[item]}
              </option>
            ))}
          </select>
        </label>
        <label>
          本次情境（逗号分隔，如 读者知情、角色误信）
          <input
            value={features}
            onChange={(e) => setFeatures(e.target.value)}
          />
        </label>
        <button type="button" onClick={check} disabled={busy}>
          检查匹配
        </button>
        {matched ? (
          <>
            <ul aria-label="匹配的方法">
              {matched.matched.map((item) => (
                <li key={item.method_id}>
                  <label>
                    <input
                      type="checkbox"
                      checked={chosen.includes(item.method_id)}
                      onChange={(e) =>
                        setChosen(
                          e.target.checked
                            ? [...chosen, item.method_id]
                            : chosen.filter((x) => x !== item.method_id),
                        )
                      }
                    />
                    {item.name} 第{item.number}版：{item.reason}
                  </label>
                </li>
              ))}
            </ul>
            {matched.matched.length === 0 ? (
              <p>没有匹配的方法，本次可不使用任何方法。</p>
            ) : null}
            <ul aria-label="不匹配的方法">
              {[...matched.unmatched, ...matched.excluded].map((item) => (
                <li key={item.method_id}>
                  {item.name}：{item.reason}
                </li>
              ))}
            </ul>
            <button type="button" onClick={apply} disabled={busy}>
              {chosen.length
                ? `应用所选 ${chosen.length} 条`
                : "本次不使用方法"}
            </button>
          </>
        ) : null}
        {applied ? (
          <p role="status">
            已记录{LAYER_LABELS[applied.layer]}方法选择：
            {applied.chosen.length
              ? applied.chosen.map((item) => item.name).join("、")
              : "不使用方法"}
          </p>
        ) : null}
      </section>
    </section>
  );
}
