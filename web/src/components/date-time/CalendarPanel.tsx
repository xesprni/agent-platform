/** 选择器内部草稿：导航不提交，确定时才返回合法的本地日期时间。 */
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "../Button";
import { Field } from "../Field";
import { Input } from "../controls";
import { Select } from "../Select";
import {
  CalendarLimits,
  calendarDay,
  calendarKey,
  calendarWeeks,
  daysInMonth,
  mondayIndex,
  moveCalendarDay,
  moveCalendarMonth,
  sameCalendarDay,
  type CalendarDay,
} from "./calendar";
import { formatLocalDateTime, parseLocalDateTime } from "./localDateTime";

interface CalendarPanelProps {
  value: string;
  onConfirm: (value: string) => void;
  onCancel: () => void;
  titleId: string;
  descriptionId: string;
  /** 范围选择器复用编辑面，草稿变化只交给父范围，不单独确认或取消。 */
  onDraftChange?: (value: string) => void;
  showActions?: boolean;
  autoFocus?: boolean;
}

/** 无效旧文本不被静默改写；打开时只选一份可编辑候选，取消仍保留原文。 */
function initialSelection(value: string): { date: Date; text: string } {
  try {
    const date = parseLocalDateTime(value);
    if (date) return { date, text: value.trim().replace("T", " ") };
  } catch {
    /* 合法候选用于修正原文；错误仍由外层受控输入保留。 */
  }
  const date = new Date();
  date.setSeconds(0, 0);
  return { date, text: formatLocalDateTime(date) };
}

export function CalendarPanel({
  value,
  onConfirm,
  onCancel,
  titleId,
  descriptionId,
  onDraftChange,
  showActions = true,
  autoFocus = true,
}: CalendarPanelProps) {
  const [initial] = useState(() => initialSelection(value));
  const [selected, setSelected] = useState(() => calendarDay(initial.date));
  const [focused, setFocused] = useState(selected);
  const [yearText, setYearText] = useState(String(selected.year));
  const initialTime = initial.text.split(" ")[1].split(":");
  const [hour, setHour] = useState(initialTime[0]);
  const [minute, setMinute] = useState(initialTime[1]);
  const [second, setSecond] = useState(initialTime[2] ?? "00");
  const [error, setError] = useState("");
  const grid = useRef<HTMLDivElement>(null);
  const needsFocus = useRef(autoFocus);
  const today = calendarDay(new Date());
  const focusedKey = calendarKey(focused);

  useLayoutEffect(() => {
    if (needsFocus.current) {
      grid.current
        ?.querySelector<HTMLButtonElement>(
          `[data-calendar-day="${focusedKey}"]`,
        )
        ?.focus();
      needsFocus.current = false;
    }
  }, [focusedKey]);

  function focusDate(next: CalendarDay, focus = true) {
    needsFocus.current = focus;
    setFocused(next);
    setYearText(String(next.year));
    if (focus && sameCalendarDay(next, focused))
      grid.current
        ?.querySelector<HTMLButtonElement>(
          `[data-calendar-day="${calendarKey(next)}"]`,
        )
        ?.focus();
  }

  function dayKey(event: KeyboardEvent<HTMLButtonElement>, day: CalendarDay) {
    const offsets: Readonly<Record<string, number>> = {
      ArrowLeft: -1,
      ArrowRight: 1,
      ArrowUp: -CalendarLimits.daysPerWeek,
      ArrowDown: CalendarLimits.daysPerWeek,
    };
    let next: CalendarDay | undefined;
    if (Object.hasOwn(offsets, event.key))
      next = moveCalendarDay(day, offsets[event.key]);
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
      focusDate(next);
    }
  }

  function draftText(day: CalendarDay, parts: readonly string[]): string {
    return `${calendarKey(day)} ${parts
      .map((part) => {
        if (!part) return "";
        const [whole, fraction] = part.split(".");
        return `${whole.padStart(2, "0")}${fraction !== undefined ? `.${fraction}` : ""}`;
      })
      .join(":")}`;
  }
  function confirm() {
    if (
      !/^\d{1,2}$/.test(hour) ||
      !/^\d{1,2}$/.test(minute) ||
      !/^\d{1,2}(?:\.\d{1,6})?$/.test(second)
    ) {
      setError("请填写有效的时、分、秒，秒可保留小数。");
      return;
    }
    const text = draftText(selected, [hour, minute, second]);
    try {
      parseLocalDateTime(text);
      setError("");
      onConfirm(text);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "请选择有效的日期时间。",
      );
    }
  }

  return (
    <>
      <div className="date-time-calendar__heading">
        <Button
          title="上个月"
          aria-label="上个月"
          disabled={
            focused.year === CalendarLimits.minimumYear && focused.month === 1
          }
          onClick={() => focusDate(moveCalendarMonth(focused, -1), false)}
        >
          <ChevronLeft size={16} aria-hidden="true" />
        </Button>
        <strong id={titleId} aria-live="polite" aria-atomic="true">
          {focused.year}年{focused.month}月
        </strong>
        <Button
          title="下个月"
          aria-label="下个月"
          disabled={
            focused.year === CalendarLimits.maximumYear &&
            focused.month === CalendarLimits.monthsPerYear
          }
          onClick={() => focusDate(moveCalendarMonth(focused, 1), false)}
        >
          <ChevronRight size={16} aria-hidden="true" />
        </Button>
      </div>
      <div className="date-time-calendar__navigation">
        <Field label="年份">
          <Input
            inputMode="numeric"
            value={yearText}
            onChange={(event) => {
              const text = event.target.value;
              setYearText(text);
              const year = Number(text);
              if (
                /^\d{1,4}$/.test(text) &&
                year >= CalendarLimits.minimumYear &&
                year <= CalendarLimits.maximumYear
              ) {
                const day = Math.min(
                  focused.day,
                  daysInMonth(year, focused.month),
                );
                setFocused({ ...focused, year, day });
              }
            }}
            onBlur={() => setYearText(String(focused.year))}
          />
        </Field>
        <Field label="月份">
          <Select
            value={String(focused.month)}
            onChange={(event) => {
              const month = Number(event.target.value);
              focusDate(
                {
                  ...focused,
                  month,
                  day: Math.min(focused.day, daysInMonth(focused.year, month)),
                },
                false,
              );
            }}
          >
            {Array.from(
              { length: CalendarLimits.monthsPerYear },
              (_, index) => (
                <option key={index + 1} value={index + 1}>
                  {index + 1}月
                </option>
              ),
            )}
          </Select>
        </Field>
      </div>
      <p id={descriptionId} className="date-time-calendar__instructions">
        方向键选择日期，Page Up / Down切换月份。
      </p>
      <div
        ref={grid}
        role="grid"
        aria-label="日期"
        aria-labelledby={titleId}
        className="date-time-calendar__grid"
      >
        <div role="row" className="date-time-calendar__week">
          {CalendarLimits.weekdays.map((day) => (
            <span key={day} role="columnheader" aria-label={`星期${day}`}>
              {day}
            </span>
          ))}
        </div>
        {calendarWeeks(focused).map((week, index) => (
          <div role="row" className="date-time-calendar__week" key={index}>
            {week.map((day, column) =>
              day ? (
                <span
                  role="gridcell"
                  key={calendarKey(day)}
                  aria-selected={sameCalendarDay(day, selected)}
                >
                  <Button
                    variant="quiet"
                    className={`date-time-calendar__day${sameCalendarDay(day, selected) ? " date-time-calendar__day--selected" : ""}`}
                    data-calendar-day={calendarKey(day)}
                    aria-label={`${day.year}年${day.month}月${day.day}日`}
                    aria-current={
                      sameCalendarDay(day, today) ? "date" : undefined
                    }
                    tabIndex={sameCalendarDay(day, focused) ? 0 : -1}
                    onFocus={() => {
                      setFocused(day);
                      setYearText(String(day.year));
                    }}
                    onKeyDown={(event) => dayKey(event, day)}
                    onClick={() => {
                      setSelected(day);
                      focusDate(day);
                      setError("");
                      onDraftChange?.(draftText(day, [hour, minute, second]));
                    }}
                  >
                    {day.day}
                  </Button>
                </span>
              ) : (
                <span
                  role="gridcell"
                  aria-disabled="true"
                  key={`blank-${column}`}
                />
              ),
            )}
          </div>
        ))}
      </div>
      <div className="date-time-calendar__time">
        <Field label="时">
          <Input
            inputMode="numeric"
            value={hour}
            onChange={(event) => {
              setHour(event.target.value);
              onDraftChange?.(
                draftText(selected, [event.target.value, minute, second]),
              );
            }}
          />
        </Field>
        <Field label="分">
          <Input
            inputMode="numeric"
            value={minute}
            onChange={(event) => {
              setMinute(event.target.value);
              onDraftChange?.(
                draftText(selected, [hour, event.target.value, second]),
              );
            }}
          />
        </Field>
        <Field label="秒">
          <Input
            inputMode="decimal"
            value={second}
            onChange={(event) => {
              setSecond(event.target.value);
              onDraftChange?.(
                draftText(selected, [hour, minute, event.target.value]),
              );
            }}
          />
        </Field>
      </div>
      <p className="date-time-calendar__selection">
        已选 {calendarKey(selected)}
      </p>
      {error && (
        <p role="alert" className="field-error">
          {error}
        </p>
      )}
      {showActions && (
        <div className="date-time-calendar__actions">
          <Button onClick={onCancel}>取消</Button>
          <Button variant="primary" onClick={confirm}>
            确定
          </Button>
        </div>
      )}
    </>
  );
}
