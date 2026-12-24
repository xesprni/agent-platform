/** 兜底不能掩盖真实失败；兼容旧结果并区分空对象与缺失结果。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { RunSummary } from "./RunSummary";

afterEach(cleanup);

it("超时与兜底结果同时展示，原始结果和错误仍可读取", () => {
  render(
    <RunSummary
      includeRaw={false}
      run={{
        id: "timed-out",
        business_id: "WD-1001",
        status: "TIMED_OUT",
        result: null,
        fallback_result: { decision: "REVIEW" },
        effective_result: { decision: "REVIEW" },
        result_source: "FALLBACK",
        error: { code: "EXECUTION_TIMEOUT" },
      }}
    />,
  );
  expect(screen.getByRole("status")).toHaveTextContent("WD-1001");
  expect(screen.getByText("已超时")).toBeInTheDocument();
  expect(screen.getByText("使用兜底结果")).toBeInTheDocument();
  expect(screen.getByText('"REVIEW"')).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("EXECUTION_TIMEOUT");
  fireEvent.click(screen.getByRole("button", { name: "原始执行结果" }));
  expect(screen.getByText("null")).toBeInTheDocument();
  expect(screen.queryByText("成功")).not.toBeInTheDocument();
});

it("兜底空对象不是无结果，原执行成功不标成兜底", () => {
  const { rerender } = render(
    <RunSummary
      includeRaw={false}
      run={{
        id: "empty",
        business_id: null,
        status: "FAILED",
        result: null,
        fallback_result: {},
        effective_result: {},
        result_source: "FALLBACK",
      }}
    />,
  );
  expect(
    screen.queryByText("服务端尚未返回业务结果。"),
  ).not.toBeInTheDocument();
  rerender(
    <RunSummary
      includeRaw={false}
      run={{
        id: "legacy",
        business_id: null,
        status: "SUCCEEDED",
        result: { decision: "PASS" },
      }}
    />,
  );
  expect(screen.getByText('"PASS"')).toBeInTheDocument();
  expect(screen.queryByText("使用兜底结果")).not.toBeInTheDocument();
});
