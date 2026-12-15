import {
  OPERATION_LABELS,
  STATUS_LABELS,
  type UsageAttempt,
  type BlindCost,
  type UsageClient,
} from "./usage";

/** Export cap: the ledger API pages 100 rows; more than this is refused, not truncated. */
export const MAX_EXPORT_ROWS = 5000;

const HEADER = [
  "开始时间",
  "结束时间",
  "章节",
  "操作",
  "任务",
  "模型配置",
  "模型类型",
  "模型",
  "状态",
  "错误代码",
  "用量来源",
  "报告输入 token",
  "报告输出 token",
  "报告合计 token",
  "本机输入字符",
  "本机输出字符",
  "耗时毫秒",
  "报告缓存读取 token",
  "报告缓存写入 token",
  "缓存报告状态",
  "冻结价格版本",
  "输入单价每百万 token",
  "输出单价每百万 token",
  "缓存读取单价每百万 token",
  "缓存写入单价每百万 token",
  "币种",
  "逐条金额",
  "金额依据",
] as const;

export class UsageExportTooLarge extends Error {
  public constructor() {
    super(`用量记录超过 ${MAX_EXPORT_ROWS} 条，请按章节筛选后再导出。`);
    this.name = "UsageExportTooLarge";
  }
}

function cell(value: string | number | null): string {
  const text = value === null ? "未知" : String(value);
  // Neutralise spreadsheet formulas and quote every cell.
  const safe = /^[=+\-@\t\r]/u.test(text) ? `'${text}` : text;
  return `"${safe.replaceAll('"', '""')}"`;
}

function row(item: UsageAttempt): string {
  return [
    item.started_at,
    item.finished_at ?? "",
    item.chapter_id ?? "",
    OPERATION_LABELS[item.operation],
    item.task_id,
    item.profile_id,
    item.model_kind === "local" ? "本地" : "云端",
    item.model_name,
    STATUS_LABELS[item.status],
    item.error_code ?? "",
    item.usage_source === "provider_reported" ? "服务商报告" : "未知",
    item.reported_input_tokens,
    item.reported_output_tokens,
    item.reported_total_tokens,
    item.input_characters,
    item.output_characters,
    item.duration_ms,
    item.cached_input_tokens ?? null,
    item.cache_write_tokens ?? null,
    item.cache_details_status === "reported"
      ? "服务商报告"
      : item.cache_details_status === "invalid"
        ? "报告异常"
        : "未报告",
    item.price_version ?? null,
    item.input_per_million ?? "未计价",
    item.output_per_million ?? "未计价",
    item.cached_input_per_million ??
      (item.input_per_million ? "按普通输入单价" : "未计价"),
    item.cache_write_per_million ??
      (item.input_per_million ? "按普通输入单价" : "未计价"),
    item.currency ?? "未计价",
    item.amount ?? (item.amount_basis === "unknown" ? "未知" : "未计价"),
    item.amount_basis === "reported_tokens"
      ? "报告 token 按冻结单价计算"
      : item.amount_basis === "cache_upper"
        ? "缓存明细未报告，金额保守上限"
        : item.amount_basis === "total_tokens_upper"
          ? "仅合计 token 的保守上限"
          : item.amount_basis === "reserved_upper"
            ? "用量待确认，按发送前预留上限"
            : item.amount_basis === "unknown"
              ? "未知"
              : "未计价",
  ]
    .map((value) => (value === "" ? '""' : cell(value)))
    .join(",");
}

/** UTF-8 with BOM so spreadsheet apps read the Chinese headers. No text, keys or URLs. */
export function usageCsv(
  items: readonly UsageAttempt[],
  blind: readonly BlindCost[] = [],
): string {
  const protectedRows = blind.map((cost) => {
    const fields: string[] = Array<string>(HEADER.length).fill("");
    fields[3] = "写作方法对照试写（盲评合计）";
    fields[8] =
      String(cost.attempts) + " 次，其中 " + cost.pending + " 次金额待定";
    fields[25] = cost.currency ?? "未知";
    fields[26] = cost.settled ?? "未知";
    fields[27] =
      "已结算合计，含预留的组合上限 " +
      (cost.upper ?? "未知") +
      "。评分或退出后可查看明细";
    return fields.map(cell).join(",");
  });
  return (
    "\uFEFF" +
    [HEADER.map(cell).join(","), ...items.map(row), ...protectedRows].join(
      "\r\n",
    ) +
    "\r\n"
  );
}

export async function collectUsage(
  client: UsageClient,
  projectId: string,
  chapterId?: string,
  onBlindCosts?: (costs: readonly BlindCost[]) => void,
  taskId?: string,
): Promise<readonly UsageAttempt[]> {
  const items: UsageAttempt[] = [];
  let offset: number | null = 0;
  while (offset !== null) {
    const page = await client.page(projectId, {
      chapterId,
      ...(taskId ? { taskId } : {}),
      offset,
      limit: 100,
    });
    if (page.total > MAX_EXPORT_ROWS) throw new UsageExportTooLarge();
    if (offset === 0) onBlindCosts?.(page.blind_costs ?? []);
    items.push(...page.items);
    offset = page.next_offset;
  }
  return items;
}

export function downloadUsageCsv(text: string): void {
  const url = URL.createObjectURL(
    new Blob([text], { type: "text/csv;charset=utf-8" }),
  );
  const anchor = document.createElement("a");
  try {
    anchor.href = url;
    anchor.download = "模型用量.csv";
    document.body.append(anchor);
    anchor.click();
  } finally {
    anchor.remove();
    URL.revokeObjectURL(url);
  }
}
