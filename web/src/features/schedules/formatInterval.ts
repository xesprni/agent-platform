/** 固定间隔用准确中文单位展示，不四舍五入改变实际安排。 */
class IntervalUnits {
  static readonly daySeconds = 86400;
  static readonly hourSeconds = 3600;
  static readonly minuteSeconds = 60;
}
export function formatInterval(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "未设置间隔";
  for (const [unit, label] of [
    [IntervalUnits.daySeconds, "天"],
    [IntervalUnits.hourSeconds, "小时"],
    [IntervalUnits.minuteSeconds, "分钟"],
  ] as const) {
    if (seconds >= unit && seconds % unit === 0)
      return `每${seconds / unit}${label}`;
  }
  return `每${seconds}秒`;
}
