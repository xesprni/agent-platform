/** 文本时间转换保持本地语义，拒绝日期归一化与隐式时区。 */
import { expect, it } from "vitest";
import { localDateTimeToUtc } from "./localDateTime";
import { ScheduleTimezones } from "./timezones/catalog";

it.each([
  "0000-01-01 09:30",
  "2026-02-30 09:30",
  "2100-02-29 09:30",
  "2026-13-01 09:30",
  "2026-10-26 24:00",
  "2026-10-26 09:61",
  "2026-10-26T09:30Z",
  "09:30",
])("拒绝无效或带隐式时区输入 %s", (value) => {
  expect(() => localDateTimeToUtc(value, "窗口起点")).toThrow(/窗口起点/);
});
it("可空输入省略窗口，空格及T分隔保留同一本地时间语义", () => {
  expect(localDateTimeToUtc(" ", "窗口起点")).toBeUndefined();
  expect(localDateTimeToUtc("2026-10-26 09:30:15", "窗口起点")).toBe(
    new Date("2026-10-26T09:30:15").toISOString(),
  );
  expect(localDateTimeToUtc("2026-10-26T09:30", "窗口起点")).toBe(
    new Date("2026-10-26T09:30:00").toISOString(),
  );
});
it("生成目录包含完整区域、UTC及兼容别名，排除机器本地配置", () => {
  expect(ScheduleTimezones.identifiers.length).toBeGreaterThan(590);
  expect(new Set(ScheduleTimezones.identifiers).size).toBe(
    ScheduleTimezones.identifiers.length,
  );
  for (const name of [
    "UTC",
    "Etc/UTC",
    "US/Eastern",
    "Asia/Calcutta",
    "Pacific/Chatham",
    "America/Argentina/Ushuaia",
  ])
    expect(ScheduleTimezones.identifiers).toContain(name);
  for (const name of ["localtime", "posixrules"])
    expect(ScheduleTimezones.identifiers).not.toContain(name);
});
