/** 趋势必须使用本次页面采样，验证实际时间间隔、未知断点、切换和滑窗边界。 */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import { QueueTrend } from "./QueueTrend";
import type { QueueDepth } from "./api";

const baseTime = Date.UTC(2026, 10, 19, 4);
const time = (seconds: number) =>
  new Date(baseTime + seconds * 1000).toISOString();
const counts = (
  rule: number | null,
  agent: number | null = 0,
  control: number | null = 0,
): QueueDepth[] => [
  { name: "rule", pending: rule },
  { name: "agent", pending: agent },
  { name: "control", pending: control },
];

afterEach(cleanup);

it("首次检查仅记录采样，同一时刻重复渲染不生成走势", () => {
  const { rerender } = render(
    <QueueTrend checkedAt={time(0)} queues={counts(0)} />,
  );
  rerender(<QueueTrend checkedAt={time(0)} queues={counts(0)} />);
  expect(screen.getByText(/已记录首次检查/)).toBeVisible();
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.queryByRole("button", { name: /采样明细/ })).toBeNull();
});

it("按真实时间间隔绘制可观测值，合计缺数时断开，分队列仍可单独查看", async () => {
  const user = userEvent.setup();
  const { rerender } = render(
    <QueueTrend checkedAt={time(0)} queues={counts(0)} />,
  );
  rerender(<QueueTrend checkedAt={time(3)} queues={counts(5, 2)} />);
  rerender(<QueueTrend checkedAt={time(6)} queues={counts(9, null)} />);
  rerender(<QueueTrend checkedAt={time(12)} queues={counts(5, 9)} />);
  const plot = screen.getByRole("img", {
    name: /合计待领取任务趋势，3 个有效样本/,
  });
  expect(plot.querySelector("path")).toHaveAttribute(
    "d",
    "M 0 100 L 25 50 M 100 0",
  );

  await user.click(screen.getByRole("button", { name: "采样明细（4 次）" }));
  const table = screen.getByRole("table", { name: "合计待领取消息采样明细" });
  expect(within(table).getByText("未知")).toBeVisible();
  expect(within(table).getByText("0")).toBeVisible();
  expect(within(table).getByText("14")).toBeVisible();
  await user.click(screen.getByRole("tab", { name: "规则" }));
  const rule = screen.getByRole("img", {
    name: /规则待领取任务趋势，4 个有效样本/,
  });
  expect(
    rule.querySelector("path")?.getAttribute("d")?.match(/M/g),
  ).toHaveLength(1);
  expect(
    within(
      screen.getByRole("table", { name: "规则待领取消息采样明细" }),
    ).getByText("9"),
  ).toBeVisible();
});

it("仅保留最近二十四次检查并按服务端时间排序", async () => {
  const user = userEvent.setup();
  const { rerender } = render(
    <QueueTrend checkedAt={time(0)} queues={counts(0)} />,
  );
  for (let index = 1; index <= 24; index++) {
    rerender(<QueueTrend checkedAt={time(index)} queues={counts(index)} />);
  }
  rerender(<QueueTrend checkedAt={time(-2)} queues={counts(100)} />);
  await user.click(screen.getByRole("button", { name: "采样明细（24 次）" }));
  const table = screen.getByRole("table", { name: "合计待领取消息采样明细" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows).toHaveLength(24);
  expect(rows[0].querySelector("time")).toHaveAttribute("dateTime", time(24));
  expect(rows[23].querySelector("time")).toHaveAttribute("dateTime", time(1));
  expect(within(table).queryByText("100")).toBeNull();
});
