/** 本地/UTC转换拒绝日历归一化，并精确保留旧链接秒与小数秒。 */
import { expect, it } from "vitest";
import { calendarWeeks, moveCalendarDay, moveCalendarMonth } from "./calendar";
import {
  formatUtcDateTime,
  isoToLocalDateTime,
  localDateTimeToUtc,
  parseLocalDateTime,
} from "./localDateTime";

it.each([
  "0000-01-01 09:30",
  "2026-02-30 09:30",
  "2100-02-29 09:30",
  "2026-13-01 09:30",
  "2026-10-27 24:00",
  "2026-10-27 09:61",
  "2026-10-27 09:30:60",
  "2026-10-27T09:30Z",
])("拒绝本地非法文本 %s", (text) => {
  expect(() => parseLocalDateTime(text, "开始时间")).toThrow(/开始时间/);
});
it.each([
  "2026-10-27T01:00:15Z",
  "2026-10-27T09:00:15.123+08:00",
  "2026-10-27T09:00:15.123456+08:00",
])("旧ISO换本地再回UTC保留时刻及精度 %s", (value) => {
  const local = isoToLocalDateTime(value);
  expect(new Date(localDateTimeToUtc(local, "时间") ?? "").getTime()).toBe(
    new Date(value).getTime(),
  );
  const fraction = /\.(\d+)/.exec(value)?.[1];
  if (fraction)
    expect(localDateTimeToUtc(local, "时间")).toContain(`.${fraction}Z`);
});
it.each([
  "2026-02-30T10:30:00Z",
  "2026-10-27T09:30:00+24:00",
  "2026-10-27 09:30",
])("ISO边界拒绝无效时刻或缺时区 %s", (value) => {
  expect(() => isoToLocalDateTime(value)).toThrow();
});
it("空值可省略，已知UTC无offset显示不依赖本机时区误解释", () => {
  expect(parseLocalDateTime(" ")).toBeUndefined();
  expect(localDateTimeToUtc("", "时间")).toBeUndefined();
  expect(isoToLocalDateTime("")).toBe("");
  expect(formatUtcDateTime("2026-10-27T09:30:00")).toBe(
    formatUtcDateTime("2026-10-27T09:30:00Z"),
  );
  expect(formatUtcDateTime("not-a-date")).toBe("not-a-date");
  expect(formatUtcDateTime(null)).toBe("未记录");
});
it("1至99年不被Date数值构造映射到1900年代，短月导航保持合法同日", () => {
  expect(parseLocalDateTime("0001-01-01 09:30")?.getFullYear()).toBe(1);
  expect(moveCalendarMonth({ year: 99, month: 1, day: 31 }, 1)).toEqual({
    year: 99,
    month: 2,
    day: 28,
  });
  expect(moveCalendarMonth({ year: 2000, month: 1, day: 31 }, 1)).toEqual({
    year: 2000,
    month: 2,
    day: 29,
  });
  expect(moveCalendarDay({ year: 1, month: 1, day: 1 }, -1)).toEqual({
    year: 1,
    month: 1,
    day: 1,
  });
  const cells = calendarWeeks({ year: 2026, month: 10, day: 1 })
    .flat()
    .filter((day) => day !== null);
  expect(cells).toHaveLength(31);
});
it.runIf(
  Intl.DateTimeFormat().resolvedOptions().timeZone === "America/New_York",
)("纽约夏令时空隙拒绝，折叠时段保留既有浏览器解析约定", () => {
  expect(() => parseLocalDateTime("2026-03-08 02:30", "起点")).toThrow(
    /夏令时/,
  );
  expect(parseLocalDateTime("2026-11-01 01:30")?.getHours()).toBe(1);
});
it.runIf(Intl.DateTimeFormat().resolvedOptions().timeZone === "Asia/Hong_Kong")(
  "香港本地最小年份换UTC越界时明确拒绝",
  () => {
    expect(() => localDateTimeToUtc("0001-01-01 00:00", "开始时间")).toThrow(
      /UTC年份范围/,
    );
  },
);
it.runIf(
  Intl.DateTimeFormat().resolvedOptions().timeZone === "America/New_York",
)("纽约本地最大年份换UTC越界时明确拒绝", () => {
  expect(() => localDateTimeToUtc("9999-12-31 23:59", "结束时间")).toThrow(
    /UTC年份范围/,
  );
});
