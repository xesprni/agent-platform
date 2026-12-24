/** 摘要只消费已校验字段，未知记录可展开原文，零毫秒不能误判为缺失。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import { NodeTrace } from "./NodeTrace";
import { RunSummary } from "./RunSummary";
afterEach(cleanup);
it("已知节点提供状态、耗时和证据标识，原始输出按需展开", async () => {
  render(
    <NodeTrace
      value={{
        trace: [
          {
            node_id: "lookup",
            status: "OK",
            elapsed_ms: 0,
            evidence_key: "evidence-a",
            output: { private_result: 42 },
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("lookup")).toBeInTheDocument();
  expect(screen.getByText("0 ms")).toBeInTheDocument();
  expect(screen.getByText("evidence-a")).toBeInTheDocument();
  expect(
    screen.getByText(/此历史数据快照未保存逐字段时间与单位证据/),
  ).toBeInTheDocument();
  expect(screen.queryByText(/private_result/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("输出与引擎证据"));
  const output = await screen.findByRole("button", { name: "展开 output" });
  expect(screen.queryByText(/private_result/)).not.toBeInTheDocument();
  fireEvent.click(output);
  expect(await screen.findByText(/private_result/)).toBeInTheDocument();
  expect(screen.getByText("42")).toBeInTheDocument();
});
it("非数据节点没有字段声明时不误报历史来源证据缺失", () => {
  render(
    <NodeTrace
      value={{ trace: [{ node_id: "rule", status: "OK", field_evidence: {} }] }}
    />,
  );
  expect(screen.queryByText(/此历史数据快照未保存/)).not.toBeInTheDocument();
});
it("未知节点shape不推断成功或耗时，保留原文", async () => {
  render(<NodeTrace value={{ trace: [{ unfamiliar: "source-evidence" }] }} />);
  expect(screen.queryByText("正常")).not.toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("button", { name: "节点记录 1（结构未识别）" }),
  );
  expect(await screen.findByText(/source-evidence/)).toBeInTheDocument();
});
it("公开结果和错误直接可见，运行方式中文展示，技术分类保留在完整记录", () => {
  render(
    <RunSummary
      run={{
        id: "run-a",
        business_id: null,
        status: "FAILED",
        kind: "AGENT",
        mode: "DEBUG",
        scenario: "internal_scenario",
        result: { decision: "REVIEW" },
        error: { code: "UPSTREAM_TIMEOUT" },
      }}
    />,
  );
  expect(screen.getByText("失败")).toBeInTheDocument();
  expect(screen.getByText("Agent 运行")).toBeInTheDocument();
  expect(screen.getByText("草稿调试")).toBeInTheDocument();
  expect(screen.getByText(/REVIEW/)).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("UPSTREAM_TIMEOUT");
  expect(screen.queryByText(/run-a/)).not.toBeInTheDocument();
  expect(screen.queryByText(/internal_scenario/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "完整运行记录" }));
  expect(screen.getByText(/internal_scenario/)).toBeInTheDocument();
});
it("控制选择和路径跳过可读展示，不将不可用分支解释为默认结果", () => {
  const view = render(
    <NodeTrace
      value={{
        trace: [
          {
            node_id: "gate",
            status: "OK",
            control_flow: { branch_id: "gate", selected_case: "blocked" },
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("所选出口")).toBeVisible();
  expect(screen.getByText("blocked")).toBeVisible();
  view.rerender(
    <NodeTrace
      value={{
        trace: [
          {
            node_id: "query",
            status: "SKIPPED",
            control_flow: { branch_id: "gate", reason: "BRANCH_NOT_SELECTED" },
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("未选中此路径，未执行")).toBeVisible();
  view.rerender(
    <NodeTrace
      value={{
        trace: [
          {
            node_id: "query",
            status: "ERROR",
            control_flow: { branch_id: "gate", reason: "BRANCH_UNAVAILABLE" },
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("条件分支不可用，路径未执行")).toBeVisible();
});
