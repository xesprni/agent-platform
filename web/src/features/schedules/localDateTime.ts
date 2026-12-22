/** 兼容既有补跑入口；保留其秒级输入格式，严格日历校验复用共享层。 */
import {
  LocalDateTimeFormat as SharedFormat,
  localDateTimeToUtc as sharedToUtc,
} from "../../components/date-time/localDateTime";
export class LocalDateTimeFormat {
  static readonly example = SharedFormat.example;
  static readonly pattern =
    /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?$/;
}
/** 旧计划仍只接受分钟或秒；新增小数秒能力仅在共享选择控件使用。 */
export function localDateTimeToUtc(
  value: string,
  label: string,
): string | undefined {
  if (value.trim() && !LocalDateTimeFormat.pattern.test(value.trim()))
    throw new Error(
      `${label}请使用 YYYY-MM-DD HH:mm，例如 ${LocalDateTimeFormat.example}。`,
    );
  return sharedToUtc(value, label);
}
