/** 日期时间的共享转换边界：本地输入严格校验，服务端时刻明确解释为UTC。 */
export class LocalDateTimeFormat {
  static readonly example = "2026-10-26 09:30";
  static readonly pattern =
    /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?$/;
}

class DateTimeLimits {
  static readonly minimumYear = 1;
  static readonly maximumYear = 9999;
  static readonly instantPattern =
    /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(Z|[+-]\d{2}:\d{2})$/i;
}

/** 独立日历校验避免Date把2月30日、24点等归一化成另一天。 */
function validCalendar(parts: readonly number[]): boolean {
  const [year, month, day, hour, minute, second] = parts;
  if (
    year < DateTimeLimits.minimumYear ||
    year > DateTimeLimits.maximumYear ||
    month < 1 ||
    month > 12 ||
    hour < 0 ||
    hour > 23 ||
    minute < 0 ||
    minute > 59 ||
    second < 0 ||
    second > 59
  )
    return false;
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return day >= 1 && day <= days[month - 1];
}

/** 解析可空的本地文本；无效日期、时区后缀和夏令时空隙均抛中文错误。 */
export function parseLocalDateTime(
  value: string,
  label = "日期时间",
): Date | undefined {
  if (!value.trim()) return undefined;
  const parts = LocalDateTimeFormat.pattern.exec(value.trim());
  if (!parts)
    throw new Error(`${label}请使用 YYYY-MM-DD HH:mm，可带秒和小数秒。`);
  const [, year, month, day, hour, minute, second = "00", fraction = ""] =
    parts;
  const expected = [year, month, day, hour, minute, second].map(Number);
  const date = new Date(
    `${year}-${month}-${day}T${hour}:${minute}:${second}${fraction ? `.${fraction}` : ""}`,
  );
  const actual = [
    date.getFullYear(),
    date.getMonth() + 1,
    date.getDate(),
    date.getHours(),
    date.getMinutes(),
    date.getSeconds(),
  ];
  if (
    !validCalendar(expected) ||
    !Number.isFinite(date.getTime()) ||
    actual.some((part, index) => part !== expected[index])
  )
    throw new Error(`${label}不是有效的本地日期时间，请检查日期及夏令时。`);
  return date;
}

/** 转UTC时保留输入小数秒，不让Date的毫秒精度悄悄截断旧筛选链接。 */
export function localDateTimeToUtc(
  value: string,
  label: string,
): string | undefined {
  const date = parseLocalDateTime(value, label);
  if (!date) return undefined;
  if (
    date.getUTCFullYear() < DateTimeLimits.minimumYear ||
    date.getUTCFullYear() > DateTimeLimits.maximumYear
  )
    throw new Error(
      `${label}转换后超出UTC年份范围（1–9999），请调整日期时间。`,
    );
  const fraction = LocalDateTimeFormat.pattern.exec(value.trim())?.[7];
  const iso = date.toISOString();
  return fraction ? iso.replace(/\.\d{3}Z$/, `.${fraction}Z`) : iso;
}

/** 解析有显式时区的时刻，校验发生在时区转换前，防止非法日期被浏览器修正。 */
function parseInstant(
  value: string,
  label: string,
): { date: Date; fraction: string } {
  const parts = DateTimeLimits.instantPattern.exec(value.trim());
  if (!parts) throw new Error(`${label}需要包含 Z 或 +08:00 等时区。`);
  const [
    ,
    year,
    month,
    day,
    hour,
    minute,
    second = "00",
    fraction = "",
    offset,
  ] = parts;
  if (!validCalendar([year, month, day, hour, minute, second].map(Number)))
    throw new Error(`${label}不是有效日期时间。`);
  if (
    offset.toUpperCase() !== "Z" &&
    (Number(offset.slice(1, 3)) > 23 || Number(offset.slice(4, 6)) > 59)
  )
    throw new Error(`${label}包含无效时区偏移。`);
  const date = new Date(
    `${year}-${month}-${day}T${hour}:${minute}:${second}${fraction ? `.${fraction}` : ""}${offset.toUpperCase()}`,
  );
  if (!Number.isFinite(date.getTime()))
    throw new Error(`${label}不是有效日期时间。`);
  return { date, fraction };
}

/** 将Date格式化为受控本地文本；fraction用于精确保留原值的小数秒。 */
export function formatLocalDateTime(date: Date, fraction?: string): string {
  const year = date.getFullYear();
  if (
    !Number.isFinite(date.getTime()) ||
    year < DateTimeLimits.minimumYear ||
    year > DateTimeLimits.maximumYear
  )
    throw new Error("日期时间超出支持范围。");
  const pad = (value: number) => String(value).padStart(2, "0");
  const decimal =
    fraction ??
    (date.getMilliseconds()
      ? String(date.getMilliseconds()).padStart(3, "0")
      : "");
  return `${String(year).padStart(4, "0")}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}${decimal ? `.${decimal}` : ""}`;
}

/** 旧URL含时区ISO仅换显示，不改所指时刻；失败由业务保留原文本并提示。 */
export function isoToLocalDateTime(value: string, label = "日期时间"): string {
  if (!value.trim()) return "";
  const { date, fraction } = parseInstant(value, label);
  return formatLocalDateTime(date, fraction);
}

/** 仅用于已知平台UTC字段；无offset历史字符串按UTC解释，非法历史值原样展示。 */
export function formatUtcDateTime(value: string | null | undefined): string {
  if (!value) return "未记录";
  try {
    const explicit = /(?:Z|[+-]\d{2}:\d{2})$/i.test(value.trim())
      ? value
      : `${value}Z`;
    return parseInstant(explicit, "服务端时间").date.toLocaleString("zh-CN", {
      timeZoneName: "short",
      hour12: false,
    });
  } catch {
    return value;
  }
}

/** 返回浏览器当前IANA时区，用于筛选说明而非重新解释计划时区。 */
export function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}
