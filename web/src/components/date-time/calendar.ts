/** 有界公历运算；使用中午日历值避免跨夏令时以固定毫秒数加一天。 */
export interface CalendarDay {
  year: number;
  month: number;
  day: number;
}

export class CalendarLimits {
  static readonly minimumYear = 1;
  static readonly maximumYear = 9999;
  static readonly daysPerWeek = 7;
  static readonly monthsPerYear = 12;
  static readonly weekdays = [
    "一",
    "二",
    "三",
    "四",
    "五",
    "六",
    "日",
  ] as const;
}

function calendarDate(value: CalendarDay): Date {
  const date = new Date(0);
  date.setHours(12, 0, 0, 0);
  date.setFullYear(value.year, value.month - 1, value.day);
  return date;
}

export function calendarDay(date: Date): CalendarDay {
  return {
    year: date.getFullYear(),
    month: date.getMonth() + 1,
    day: date.getDate(),
  };
}

export function calendarKey(value: CalendarDay): string {
  return `${String(value.year).padStart(4, "0")}-${String(value.month).padStart(2, "0")}-${String(value.day).padStart(2, "0")}`;
}

export function sameCalendarDay(
  left: CalendarDay,
  right: CalendarDay,
): boolean {
  return (
    left.year === right.year &&
    left.month === right.month &&
    left.day === right.day
  );
}

export function daysInMonth(year: number, month: number): number {
  const date = calendarDate({ year, month, day: 1 });
  date.setMonth(date.getMonth() + 1, 0);
  return date.getDate();
}

/** 短月份按最后一天截取同日，不把1月31日跳到3月。 */
export function moveCalendarMonth(
  value: CalendarDay,
  amount: number,
): CalendarDay {
  const targetMonth =
    (value.year - 1) * CalendarLimits.monthsPerYear + value.month - 1 + amount;
  const bounded = Math.min(
    CalendarLimits.maximumYear * CalendarLimits.monthsPerYear - 1,
    Math.max(0, targetMonth),
  );
  const year = Math.floor(bounded / CalendarLimits.monthsPerYear) + 1;
  const month = (bounded % CalendarLimits.monthsPerYear) + 1;
  return { year, month, day: Math.min(value.day, daysInMonth(year, month)) };
}

export function moveCalendarDay(
  value: CalendarDay,
  amount: number,
): CalendarDay {
  const date = calendarDate(value);
  date.setDate(date.getDate() + amount);
  if (
    date.getFullYear() < CalendarLimits.minimumYear ||
    date.getFullYear() > CalendarLimits.maximumYear
  )
    return value;
  return calendarDay(date);
}

export function mondayIndex(value: CalendarDay): number {
  return (
    (calendarDate(value).getDay() + CalendarLimits.daysPerWeek - 1) %
    CalendarLimits.daysPerWeek
  );
}

/** 最多六周，只渲染当前月日期；空位不构造可聚焦的伪日期。 */
export function calendarWeeks(value: CalendarDay): (CalendarDay | null)[][] {
  const first = { ...value, day: 1 };
  const leading = mondayIndex(first);
  const count = daysInMonth(value.year, value.month);
  const weeks: (CalendarDay | null)[][] = [];
  for (
    let offset = 0;
    offset < leading + count;
    offset += CalendarLimits.daysPerWeek
  ) {
    weeks.push(
      Array.from({ length: CalendarLimits.daysPerWeek }, (_, index) => {
        const day = offset + index - leading + 1;
        return day >= 1 && day <= count ? { ...first, day } : null;
      }),
    );
  }
  return weeks;
}
