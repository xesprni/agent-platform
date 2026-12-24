import { renderWithDiagnostics } from "../../test-support/diagnostics";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { DeliveryReceipt } from "./DeliveryReceipt";

afterEach(cleanup);
it("HTTP 回执分区展示，长正文按需展开且HTML不会执行", () => {
  const body = '<script>alert("test")</script>' + "长响应".repeat(300);
  renderWithDiagnostics(
    <DeliveryReceipt
      attempt={1}
      receipt={{
        http_status: 200,
        event_id: "event-1",
        response_headers: [{ name: "x-trace-id", value: "trace-1" }],
        response_body: body,
        response_body_bytes: 3000,
        response_body_truncated: false,
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "第 1 次回执" }));
  expect(screen.getByText("HTTP 200")).toBeInTheDocument();
  expect(screen.queryByText(body)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "响应头（1）" }));
  expect(screen.getByText("x-trace-id")).toBeInTheDocument();
  expect(screen.getByText("trace-1")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "响应正文" }));
  expect(screen.getByText(body).tagName).toBe("PRE");
  expect(document.querySelector("script")).toBeNull();
});
it("旧回执明确缺失正文，截断与空响应各自说明", () => {
  renderWithDiagnostics(
    <DeliveryReceipt attempt={1} receipt={{ http_status: 204 }} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "第 1 次回执" }));
  expect(screen.getByText("历史记录未采集")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "响应正文" }));
  expect(screen.getByText("此历史回执未采集响应正文。")).toBeInTheDocument();
});
it("采集上限和读取中断均可识别，不误报为完整正文", () => {
  renderWithDiagnostics(
    <DeliveryReceipt
      attempt={2}
      receipt={{
        http_status: 200,
        response_body: "partial",
        response_body_bytes: 65536,
        response_body_truncated: true,
        response_body_read_error: true,
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "第 2 次回执" }));
  expect(screen.getByText(/已截断/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "响应正文" }));
  expect(screen.getByRole("status")).toHaveTextContent("正文读取未完成");
});

it("普通模式只显示回执结果，隐藏状态码、响应头与响应正文", () => {
  render(
    <DeliveryReceipt
      attempt={1}
      receipt={{ http_status: 500, response_body: "HTTP_500" }}
    />,
  );
  expect(screen.getByText(/尚未确认/)).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(/500|响应头|响应正文/);
});
