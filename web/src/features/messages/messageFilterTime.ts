/** URL是已应用时刻，选择器是本地草稿；未修改的旧值保留原offset与小数精度。 */
import {
  isoToLocalDateTime,
  localDateTimeToUtc,
} from "../../components/date-time/localDateTime";

import type { DateTimeRangeValue } from "../../components/ui";

export interface MessageTimeFilter {
  raw: string;
  local: string;
  error: string;
}
export function readMessageTimeFilter(
  value: string | null,
  label: string,
): MessageTimeFilter {
  const raw = value ?? "";
  if (!raw) return { raw, local: "", error: "" };
  try {
    return { raw, local: isoToLocalDateTime(raw, label), error: "" };
  } catch (error) {
    return {
      raw,
      local: raw,
      error: error instanceof Error ? error.message : `${label}无效。`,
    };
  }
}

export function applyMessageTimeFilter(
  value: string,
  original: MessageTimeFilter,
  label: string,
): string {
  if (value === original.local) {
    if (original.error) throw new Error(original.error);
    return original.raw;
  }
  return localDateTimeToUtc(value, label) ?? "";
}

/** 非法深链不能向服务器反复发送必然拒绝的范围；错误由当前页面就地显示。 */
export function isMessageTimeRangeReversed(from: string, to: string): boolean {
  const fromMilliseconds = Date.parse(from),
    toMilliseconds = Date.parse(to);
  if (fromMilliseconds !== toMilliseconds)
    return fromMilliseconds > toMilliseconds;
  // Date仅保留毫秒；同毫秒内继续比较原小数，避免微秒范围被误判为等值。
  const fraction = (value: string) =>
    (value.match(/\.(\d+)(?:Z|[+-]\d{2}:\d{2})$/i)?.[1] ?? "").padEnd(6, "0");
  return fraction(from) > fraction(to);
}

export function messageTimeQueryError(search: URLSearchParams): string {
  const from = readMessageTimeFilter(
    search.get("created_from"),
    "接收开始时间",
  );
  const to = readMessageTimeFilter(search.get("created_to"), "接收结束时间");
  if (from.error || to.error) return from.error || to.error;
  if (from.raw && to.raw && isMessageTimeRangeReversed(from.raw, to.raw))
    return "开始时间不能晚于结束时间。";
  return "";
}

export interface MessageTimeRangeOrigin {
  start: MessageTimeFilter;
  end: MessageTimeFilter;
}

/** 范围选择器与提交共用真实时刻校验，避免DST回拨时按本地钟面误拒绝旧链接。 */
export function resolveMessageTimeRange(
  value: DateTimeRangeValue,
  original: MessageTimeRangeOrigin,
): DateTimeRangeValue {
  const start = applyMessageTimeFilter(
    value.start,
    original.start,
    "接收开始时间",
  );
  const end = applyMessageTimeFilter(value.end, original.end, "接收结束时间");
  if (start && end && isMessageTimeRangeReversed(start, end))
    throw new Error("开始时间不能晚于结束时间。");
  return { start, end };
}

export function validateMessageTimeRange(
  value: DateTimeRangeValue,
  original: MessageTimeRangeOrigin,
): string | undefined {
  try {
    resolveMessageTimeRange(value, original);
    return undefined;
  } catch (cause) {
    return cause instanceof Error ? cause.message : "接收时间范围无效。";
  }
}
