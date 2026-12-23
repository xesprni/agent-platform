import { expect, it } from "vitest";
import { displayTime } from "./displayTime";

it.each(["2026-06-13T10:05:09Z", "2026-01-01T00:00:00+08:00", "invalid"])(
  "共享日期格式与原本地时区及浏览器语言一致，输入 %s",
  (value) => {
    const date = new Date(value);
    expect(displayTime(value)).toBe(date.toLocaleString("zh-CN"));
    expect(displayTime(value, "local")).toBe(date.toLocaleString());
  },
);
