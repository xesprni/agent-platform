/** 验证用户看到的计划时区、跨日及异常原文，不依赖浏览器默认时区。 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { ScheduleNextRun } from "./ScheduleNextRun";

afterEach(cleanup);

it.each([
  ["2026-10-26T16:30:45.509769+00:00", "UTC", "2026-10-26 16:30:45"],
  ["2026-10-26T16:30:45.509769+00:00", "Asia/Tokyo", "2026-10-27 01:30:45"],
  ["2026-10-27T01:30:45+09:00", "UTC", "2026-10-26 16:30:45"],
  ["2026-10-26T00:00:00Z", "UTC", "2026-10-26 00:00:00"],
])("%s 按 %s 显示精确到秒的时间与明确时区", (value, timeZone, expected) => {
  render(<ScheduleNextRun value={value} timeZone={timeZone} />);
  expect(screen.getByText(expected)).toBeInTheDocument();
  expect(screen.getByText(timeZone)).toBeInTheDocument();
  expect(screen.queryByText(value, { exact: true })).not.toBeInTheDocument();
});

it.each([null, undefined])("缺失游标 %s 保持未安排", (value) => {
  render(<ScheduleNextRun value={value} timeZone="Asia/Tokyo" />);
  expect(screen.getByText("未安排")).toBeInTheDocument();
  expect(screen.queryByText("Asia/Tokyo")).not.toBeInTheDocument();
});

it.each([
  ["not-a-time", "not-a-time（时间无效）"],
  ["2026-02-30T09:30:00Z", "2026-02-30T09:30:00Z（时间无效）"],
  ["2026-10-26T09:30:00", "2026-10-26T09:30:00（时间无效）"],
  ["", "空值（时间无效）"],
])("非法时间 %s 保留原值，不猜测或归一化日期", (value, expected) => {
  render(<ScheduleNextRun value={value} timeZone="UTC" />);
  expect(screen.getByText(expected)).toBeInTheDocument();
  expect(screen.getByText("UTC")).toBeInTheDocument();
});

it("未知时区保留原始时刻和标识，不回退到浏览器时区", () => {
  const value = "2026-10-26T16:30:45.509769+00:00";
  render(<ScheduleNextRun value={value} timeZone="Invalid/Timezone" />);
  expect(screen.getByText(`${value}（时区无法解析）`)).toBeInTheDocument();
  expect(screen.getByText("Invalid/Timezone")).toBeInTheDocument();
});
