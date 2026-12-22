/** 领域可以细化显示，但不改变旧使用方及未知状态默认中性色。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { Status } from "./status";
afterEach(cleanup);
it("相同协议状态可显示领域标签，原默认标签与未知回退保持", () => {
  const { container } = render(
    <>
      <Status value="PENDING" />
      <Status value="PENDING" label="等待投递" tone="warning" />
      <Status value="RUNNING" />
      <Status value="FUTURE_STATE" />
    </>,
  );
  expect(screen.getByText("等待中")).toHaveClass("status--neutral");
  expect(screen.getByText("等待投递")).toHaveClass("status--warning");
  expect(screen.getByText("运行中")).toHaveClass("status--info");
  expect(
    screen.getByText("运行中").querySelector("svg.ui-spinner"),
  ).not.toBeNull();
  expect(
    screen.getByText("等待中").querySelector("svg.ui-spinner"),
  ).toBeNull();
  expect(screen.getByText("FUTURE_STATE")).toHaveClass("status--neutral");
  expect(container.querySelectorAll("svg.ui-spinner")).toHaveLength(1);
});
