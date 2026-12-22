/** 只格式化目录中的下次执行时间；详情继续提供服务端原文，不参与调度计算。 */
import { z } from "zod";

interface ScheduleNextRunProps {
  value: string | null | undefined;
  timeZone: string;
}

const scheduleInstantSchema = z.string().datetime({ offset: true });

interface ScheduleTimeOptions {
  value: string;
  timeZone: string;
}

/** 无时区或非法日历日期不交给浏览器猜测；无法转换时保留原文及原因。 */
function formatScheduleTime({ value, timeZone }: ScheduleTimeOptions): string {
  if (!scheduleInstantSchema.safeParse(value).success)
    return `${value || "空值"}（时间无效）`;
  const instant = new Date(value);
  if (!Number.isFinite(instant.getTime())) return `${value}（时间无效）`;
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      timeZone,
      calendar: "gregory",
      numberingSystem: "latn",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    })
      .format(instant)
      .replaceAll("/", "-");
  } catch {
    return `${value}（时区无法解析）`;
  }
}

/** 按计划自己的 IANA 时区显示日期、秒和明确时区；空游标保持“未安排”。 */
export function ScheduleNextRun({ value, timeZone }: ScheduleNextRunProps) {
  if (value === null || value === undefined) return <>未安排</>;
  return (
    <>
      {formatScheduleTime({ value, timeZone })}
      <small>{timeZone}</small>
    </>
  );
}
