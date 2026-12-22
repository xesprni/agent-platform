/** 范围比较保留微秒，不让Date毫秒精度放过倒置输入。 */
import { expect, it, vi } from "vitest";
import {
  applyMessageTimeFilter,
  isMessageTimeRangeReversed,
  readMessageTimeFilter,
  resolveMessageTimeRange,
  validateMessageTimeRange,
} from "./messageFilterTime";
it("未修改的显式offset值保留原文本", () => {
  const raw = "2026-10-27T09:30:15.123456+08:00";
  const original = readMessageTimeFilter(raw, "时间");
  expect(applyMessageTimeFilter(original.local, original, "时间")).toBe(raw);
});
it("同毫秒内仍拒绝微秒倒置", () => {
  expect(
    isMessageTimeRangeReversed(
      "2026-10-27T01:30:15.123456Z",
      "2026-10-27T09:30:15.123123+08:00",
    ),
  ).toBe(true);
  expect(
    isMessageTimeRangeReversed(
      "2026-10-27T01:30:15.123Z",
      "2026-10-27T01:30:15.123456Z",
    ),
  ).toBe(false);
});

it("DST回拨重复本地时间仍保留各自的原始offset", () => {
  vi.stubEnv("TZ", "America/New_York");
  try {
    const first = readMessageTimeFilter(
      "2026-11-01T01:30:15.123456-04:00",
      "时间",
    );
    const second = readMessageTimeFilter(
      "2026-11-01T01:30:15.123456-05:00",
      "时间",
    );
    expect(first.local).toBe("2026-11-01 01:30:15.123456");
    expect(second.local).toBe(first.local);
    expect(applyMessageTimeFilter(first.local, first, "时间")).toBe(first.raw);
    expect(applyMessageTimeFilter(second.local, second, "时间")).toBe(
      second.raw,
    );
    expect(Date.parse(first.raw)).not.toBe(Date.parse(second.raw));
  } finally {
    vi.unstubAllEnvs();
  }
});

it("DST回拨合法范围按真实时刻比较而非本地钟面顺序", () => {
  const start = "2026-11-01T01:45:00-04:00";
  const end = "2026-11-01T01:30:00-05:00";
  expect(isMessageTimeRangeReversed(start, end)).toBe(false);
  expect(isMessageTimeRangeReversed(end, start)).toBe(true);
});

it("范围校验复用旧raw，允许回拨区间中的钟面反序", () => {
  vi.stubEnv("TZ", "America/New_York");
  try {
    const start = readMessageTimeFilter("2026-11-01T01:30:00-04:00", "开始");
    const end = readMessageTimeFilter("2026-11-01T01:15:00-05:00", "结束");
    const value = { start: start.local, end: end.local };
    expect(value.start > value.end).toBe(true);
    expect(validateMessageTimeRange(value, { start, end })).toBeUndefined();
    expect(resolveMessageTimeRange(value, { start, end })).toEqual({
      start: start.raw,
      end: end.raw,
    });
  } finally {
    vi.unstubAllEnvs();
  }
});
