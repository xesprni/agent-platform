/** 记录阅读共用的时间与数量展示；未知值不转为零，无时区原文不猜测时区。 */
import { z } from "zod";

class AgentHistoryDisplay {
  static readonly timestamp = z.string().datetime({ offset: true });
  static readonly timeFormat = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
    timeZoneName: "short",
  });
}

/** 显示浏览器本地时区，完整 ISO 值保留在 time 的标准 datetime 属性。 */
export function AgentHistoryTime({ value }: { value: string }) {
  const timestamp = Date.parse(value);
  if (
    !AgentHistoryDisplay.timestamp.safeParse(value).success ||
    !Number.isFinite(timestamp)
  )
    return value;
  return (
    <time dateTime={value}>
      {AgentHistoryDisplay.timeFormat.format(timestamp)}
    </time>
  );
}

/** 供应商未报告用量时保留未知，不根据预留预算估计实际消耗。 */
export function reportedTokens(value: number | null): string {
  return value === null ? "未知（未报告）" : value.toLocaleString("zh-CN");
}
