/** 紧凑单月范围编辑面；两个端点共用日历及三列时间，统一确认后才向外回写。 */
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
} from "lucide-react";
import { Button } from "../Button";
import { Field } from "../Field";
import { Input } from "../controls";
import {
  CalendarLimits,
  calendarDay,
  calendarKey,
  calendarWeeks,
  mondayIndex,
  moveCalendarDay,
  moveCalendarMonth,
  sameCalendarDay,
  type CalendarDay,
} from "./calendar";
import { formatLocalDateTime, parseLocalDateTime } from "./localDateTime";
import { TimeScrollColumn } from "./TimeScrollColumn";

export interface DateTimeRangeValue {
  start: string;
  end: string;
}
export type DateTimeRangeValidator = (
  value: DateTimeRangeValue,
) => string | undefined;
type Endpoint = "start" | "end";
interface RangeCalendarPanelProps {
  value: DateTimeRangeValue;
  onConfirm: (value: DateTimeRangeValue) => void;
  onCancel: () => void;
  onClear: () => void;
  validateRange?: DateTimeRangeValidator;
  id: string;
}
class RangeTimeLimits {
  static readonly hours = 24;
  static readonly minutes = 60;
  static readonly seconds = 60;
}
function parsed(value: string): Date | undefined {
  try {
    return parseLocalDateTime(value);
  } catch {
    return undefined;
  }
}
function fraction(value: string): string {
  return /\.(\d+)$/.exec(value)?.[1] ?? "";
}
function rangeError(
  value: DateTimeRangeValue,
  validator?: DateTimeRangeValidator,
): string {
  try {
    const start = parseLocalDateTime(value.start, "开始时间");
    const end = parseLocalDateTime(value.end, "结束时间");
    if (validator) return validator(value) ?? "";
    if (
      start &&
      end &&
      (start.getTime() > end.getTime() ||
        (start.getTime() === end.getTime() &&
          fraction(value.start).padEnd(6, "0") >
            fraction(value.end).padEnd(6, "0")))
    )
      return "开始时间不能晚于结束时间。";
    return "";
  } catch (cause) {
    return cause instanceof Error ? cause.message : "请选择有效的时间范围。";
  }
}

export function RangeCalendarPanel({
  value,
  onConfirm,
  onCancel,
  onClear,
  validateRange,
  id,
}: RangeCalendarPanelProps) {
  const [draft, setDraft] = useState<DateTimeRangeValue>({ ...value });
  const [active, setActive] = useState<Endpoint>("start");
  const [month, setMonth] = useState(() => ({
    ...calendarDay(parsed(value.start) ?? parsed(value.end) ?? new Date()),
    day: 1,
  }));
  const [focused, setFocused] = useState(() =>
    calendarDay(parsed(value.start) ?? parsed(value.end) ?? new Date()),
  );
  const [error, setError] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLInputElement>(null);
  const needsFocus = useRef(false);
  const focusedKey = calendarKey(focused);
  useLayoutEffect(() => {
    first.current?.focus();
  }, []);
  useLayoutEffect(() => {
    if (needsFocus.current) {
      root.current
        ?.querySelector<HTMLButtonElement>(`[data-range-day="${focusedKey}"]`)
        ?.focus();
      needsFocus.current = false;
    }
  }, [focusedKey, month.year, month.month]);
  const visibleMonths = [month];
  const startDate = parsed(draft.start);
  const endDate = parsed(draft.end);
  const startDay = startDate ? calendarDay(startDate) : undefined;
  const endDay = endDate ? calendarDay(endDate) : undefined;
  const pad = (part: number) => String(part).padStart(2, "0");

  function activate(endpoint: Endpoint) {
    setActive(endpoint);
    const date = parsed(draft[endpoint]);
    if (date) {
      const day = calendarDay(date);
      setFocused(day);
      setMonth({ ...day, day: 1 });
    }
  }
  function navigateMonth(amount: number) {
    setMonth(moveCalendarMonth(month, amount));
    setFocused(moveCalendarMonth(focused, amount));
  }
  function update(endpoint: Endpoint, text: string) {
    setDraft((previous) => ({ ...previous, [endpoint]: text }));
    setError("");
  }
  function chooseDay(day: CalendarDay) {
    const current = parsed(draft[active]);
    const clock = current
      ? `${pad(current.getHours())}:${pad(current.getMinutes())}:${pad(current.getSeconds())}${fraction(draft[active]) ? `.${fraction(draft[active])}` : ""}`
      : active === "start"
        ? "00:00:00"
        : "23:59:59";
    update(active, `${calendarKey(day)} ${clock}`);
    setFocused(day);
    if (active === "start") setActive("end");
  }
  function chooseTime(
    endpoint: Endpoint,
    part: "hour" | "minute" | "second",
    next: number,
  ) {
    const original = parsed(draft[endpoint]);
    const date = original ?? new Date();
    const day = calendarDay(date);
    const clock = {
      hour: original?.getHours() ?? (endpoint === "end" ? 23 : 0),
      minute: original?.getMinutes() ?? (endpoint === "end" ? 59 : 0),
      second: original?.getSeconds() ?? (endpoint === "end" ? 59 : 0),
    };
    clock[part] = next;
    update(
      endpoint,
      `${calendarKey(day)} ${pad(clock.hour)}:${pad(clock.minute)}:${pad(clock.second)}${fraction(draft[endpoint]) ? `.${fraction(draft[endpoint])}` : ""}`,
    );
  }
  function dayKey(event: KeyboardEvent<HTMLButtonElement>, day: CalendarDay) {
    let next: CalendarDay | undefined;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight")
      next = moveCalendarDay(day, event.key === "ArrowLeft" ? -1 : 1);
    else if (event.key === "ArrowUp" || event.key === "ArrowDown")
      next = moveCalendarDay(
        day,
        event.key === "ArrowUp"
          ? -CalendarLimits.daysPerWeek
          : CalendarLimits.daysPerWeek,
      );
    else if (event.key === "Home")
      next = moveCalendarDay(day, -mondayIndex(day));
    else if (event.key === "End")
      next = moveCalendarDay(
        day,
        CalendarLimits.daysPerWeek - 1 - mondayIndex(day),
      );
    else if (event.key === "PageUp" || event.key === "PageDown")
      next = moveCalendarMonth(
        day,
        (event.key === "PageUp" ? -1 : 1) *
          (event.shiftKey ? CalendarLimits.monthsPerYear : 1),
      );
    if (next) {
      event.preventDefault();
      needsFocus.current = true;
      setFocused(next);
      const key = calendarKey(next);
      const visibleEnd = moveCalendarMonth(month, 1);
      if (
        key < calendarKey(month) ||
        key >= calendarKey(visibleEnd) ||
        window.matchMedia?.("(max-width: 700px)").matches
      )
        setMonth({ ...next, day: 1 });
    }
  }
  function shortcut(months: number | undefined) {
    const now = new Date();
    now.setMilliseconds(0);
    const today = calendarDay(now);
    const before = months
      ? moveCalendarMonth(today, -months)
      : moveCalendarDay(today, -CalendarLimits.daysPerWeek);
    const start = `${calendarKey(before)} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
    setDraft({ start, end: formatLocalDateTime(now) });
    setMonth({ ...before, day: 1 });
    setFocused(before);
    setError("");
  }
  function textInputKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.altKey && event.key === "ArrowDown") {
      event.preventDefault();
      root.current
        ?.querySelector<HTMLButtonElement>(`[data-range-day="${focusedKey}"]`)
        ?.focus();
    }
  }
  return (
    <div ref={root} className="date-time-range-panel">
      <aside
        className="date-time-range-panel__shortcuts"
        aria-label="快捷时间范围"
      >
        <Button variant="quiet" onClick={() => shortcut(undefined)}>
          最近一周
        </Button>
        <Button variant="quiet" onClick={() => shortcut(1)}>
          最近一个月
        </Button>
        <Button variant="quiet" onClick={() => shortcut(3)}>
          最近三个月
        </Button>
      </aside>
      <div className="date-time-range-panel__content">
        <div className="date-time-range-panel__fields">
          <Field label="开始时间">
            <Input
              ref={first}
              value={draft.start}
              placeholder="YYYY-MM-DD HH:mm:ss"
              onFocus={() => activate("start")}
              onKeyDown={textInputKey}
              onChange={(event) => update("start", event.target.value)}
            />
          </Field>
          <Field label="结束时间">
            <Input
              value={draft.end}
              placeholder="YYYY-MM-DD HH:mm:ss"
              onFocus={() => activate("end")}
              onKeyDown={textInputKey}
              onChange={(event) => update("end", event.target.value)}
            />
          </Field>
        </div>
        <div className="date-time-range-panel__navigation">
          <Button
            title="上一年"
            aria-label="上一年"
            onClick={() => navigateMonth(-CalendarLimits.monthsPerYear)}
          >
            <ChevronsLeft size={15} aria-hidden="true" />
          </Button>
          <Button
            title="上个月"
            aria-label="上个月"
            onClick={() => navigateMonth(-1)}
          >
            <ChevronLeft size={15} aria-hidden="true" />
          </Button>
          <div
            role="group"
            aria-label="正在选择的端点"
            className="date-time-range-panel__endpoints"
          >
            <Button
              variant={active === "start" ? "primary" : "quiet"}
              aria-pressed={active === "start"}
              onClick={() => activate("start")}
            >
              开始
            </Button>
            <Button
              variant={active === "end" ? "primary" : "quiet"}
              aria-pressed={active === "end"}
              onClick={() => activate("end")}
            >
              结束
            </Button>
          </div>
          <Button
            title="下个月"
            aria-label="下个月"
            onClick={() => navigateMonth(1)}
          >
            <ChevronRight size={15} aria-hidden="true" />
          </Button>
          <Button
            title="下一年"
            aria-label="下一年"
            onClick={() => navigateMonth(CalendarLimits.monthsPerYear)}
          >
            <ChevronsRight size={15} aria-hidden="true" />
          </Button>
        </div>
        <div className="date-time-range-panel__editor">
          <div className="date-time-range-panel__months">
            {visibleMonths.map((visibleMonth, monthIndex) => (
              <section
                key={monthIndex}
                className="date-time-range-panel__month"
                aria-label={`${visibleMonth.year}年${visibleMonth.month}月`}
              >
                <h3 id={`${id}-month-${monthIndex}`} aria-live="polite">
                  {visibleMonth.year}年{visibleMonth.month}月
                </h3>
                <div role="grid" aria-labelledby={`${id}-month-${monthIndex}`}>
                  <div role="row" className="date-time-calendar__week">
                    {CalendarLimits.weekdays.map((name) => (
                      <span
                        role="columnheader"
                        key={name}
                        aria-label={`星期${name}`}
                      >
                        {name}
                      </span>
                    ))}
                  </div>
                  {calendarWeeks(visibleMonth).map((week, index) => (
                    <div
                      role="row"
                      className="date-time-calendar__week"
                      key={index}
                    >
                      {week.map((day, column) => {
                        if (!day)
                          return (
                            <span
                              role="gridcell"
                              key={`blank-${column}`}
                              aria-disabled="true"
                            />
                          );
                        const key = calendarKey(day);
                        const endpoint =
                          (startDay && sameCalendarDay(day, startDay)) ||
                          (endDay && sameCalendarDay(day, endDay));
                        const within =
                          startDay &&
                          endDay &&
                          key >= calendarKey(startDay) &&
                          key <= calendarKey(endDay);
                        return (
                          <span
                            role="gridcell"
                            key={key}
                            aria-selected={Boolean(endpoint || within)}
                            className={
                              within
                                ? "date-time-range-panel__within"
                                : undefined
                            }
                          >
                            <Button
                              variant="quiet"
                              className={`date-time-calendar__day${endpoint ? " date-time-calendar__day--selected" : ""}`}
                              data-range-day={key}
                              aria-label={`${day.year}年${day.month}月${day.day}日`}
                              aria-current={
                                sameCalendarDay(day, calendarDay(new Date()))
                                  ? "date"
                                  : undefined
                              }
                              tabIndex={sameCalendarDay(day, focused) ? 0 : -1}
                              onFocus={() => setFocused(day)}
                              onKeyDown={(event) => dayKey(event, day)}
                              onClick={() => chooseDay(day)}
                            >
                              {day.day}
                            </Button>
                          </span>
                        );
                      })}
                    </div>
                  ))}
                </div>
              </section>
            ))}
          </div>
          <div className="date-time-range-panel__clocks">
            {[active].map((endpoint) => {
              const date = parsed(draft[endpoint]);
              const label = endpoint === "start" ? "开始" : "结束";
              return (
                <section
                  key={endpoint}
                  className={`date-time-range-panel__clock${active === endpoint ? " date-time-range-panel__clock--active" : ""}`}
                  aria-label={`${label}时间滚动选择`}
                >
                  <h4>{label}时间</h4>
                  <div className="date-time-range-panel__columns">
                    <TimeScrollColumn
                      label={`${label}小时`}
                      count={RangeTimeLimits.hours}
                      value={date?.getHours() ?? (endpoint === "end" ? 23 : 0)}
                      onChange={(next) => chooseTime(endpoint, "hour", next)}
                    />
                    <TimeScrollColumn
                      label={`${label}分钟`}
                      count={RangeTimeLimits.minutes}
                      value={
                        date?.getMinutes() ?? (endpoint === "end" ? 59 : 0)
                      }
                      onChange={(next) => chooseTime(endpoint, "minute", next)}
                    />
                    <TimeScrollColumn
                      label={`${label}秒`}
                      count={RangeTimeLimits.seconds}
                      value={
                        date?.getSeconds() ?? (endpoint === "end" ? 59 : 0)
                      }
                      onChange={(next) => chooseTime(endpoint, "second", next)}
                    />
                  </div>
                </section>
              );
            })}
          </div>
        </div>
        <p className="date-time-calendar__instructions date-time-range-panel__instructions">
          正在选择{active === "start" ? "开始" : "结束"}
          时间。日期可用方向键，时分秒可滚动或用上下键选择。
        </p>
        {error && (
          <p role="alert" className="field-error">
            {error}
          </p>
        )}
        <div className="date-time-calendar__actions date-time-range-panel__actions">
          <Button variant="quiet" onClick={onClear}>
            清空范围
          </Button>
          <Button onClick={onCancel}>取消</Button>
          <Button
            variant="primary"
            onClick={() => {
              const message = rangeError(draft, validateRange);
              if (message) setError(message);
              else onConfirm(draft);
            }}
          >
            确定范围
          </Button>
        </div>
      </div>
    </div>
  );
}
