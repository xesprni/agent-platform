/** 复用浏览器本地时区的日期时间格式，字段与原 toLocaleString 默认值一致。 */
const fields: Intl.DateTimeFormatOptions = {
  year: "numeric",
  month: "numeric",
  day: "numeric",
  hour: "numeric",
  minute: "numeric",
  second: "numeric",
};
const chineseTime = new Intl.DateTimeFormat("zh-CN", fields);
const localTime = new Intl.DateTimeFormat(undefined, fields);

/** 无效历史时间沿用 Date 原有占位文字，不让 Intl 抛错中断整表。 */
export function displayTime(
  value: string,
  locale: "zh-CN" | "local" = "zh-CN",
): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return date.toString();
  return (locale === "local" ? localTime : chineseTime).format(date);
}
