/** 时间类别必须由固定证据明确声明；空时间不等于常量不适用。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { FeatureEvidence } from "./FeatureEvidence";

afterEach(cleanup);
const evidence = {
  definition_ref: {
    owner_kind: "node",
    owner_ref: "fixed",
    feature_name: "amount",
    bundle_digest: "original",
    contract_digest: "contract",
  },
  value_schema_digest: "schema",
  unit: "CNY",
  status: "OK",
  consumable: true,
  as_of_time: "2026-10-23T00:00:00Z",
  captured_at: "2026-10-23T00:00:01Z",
  computed_at: "2026-10-23T00:00:01Z",
  event_time: null,
  available_at: null,
  source_watermark: null,
  window_start: null,
  window_end: null,
};
it("明确常量显示时间不适用并区分记录与计算时刻", () => {
  render(
    <FeatureEvidence
      value={{ amount: { ...evidence, temporal_kind: "constant" } }}
    />,
  );
  expect(screen.getByText("无输入常量")).toBeInTheDocument();
  expect(screen.getAllByText("不适用（常量）")).toHaveLength(4);
  expect(screen.getByText("证据记录时间")).toBeInTheDocument();
  expect(screen.getByText("实际计算时间")).toBeInTheDocument();
  expect(screen.queryByText("实际采集时间")).not.toBeInTheDocument();
});
it("旧证据空时间和计算时刻不能被推断成常量", () => {
  render(<FeatureEvidence value={{ amount: evidence }} />);
  expect(screen.getByText("未知：旧证据未声明")).toBeInTheDocument();
  expect(screen.getAllByText("未知：未保存时间证据")).toHaveLength(3);
  expect(screen.queryByText("无输入常量")).not.toBeInTheDocument();
  expect(screen.queryByText("不适用（常量）")).not.toBeInTheDocument();
});
it("窗口失败同时呈现实际与声明预期边界", () => {
  render(
    <FeatureEvidence
      value={{
        amount: {
          ...evidence,
          temporal_kind: "source",
          status: "ERROR",
          consumable: false,
          definition_ref: {
            ...evidence.definition_ref,
            owner_kind: "operation",
          },
          window_start: "actual-start",
          window_end: "actual-end",
          expected_window_start: "expected-start",
          expected_window_end: "expected-end",
        },
      }}
    />,
  );
  expect(screen.getByText("实际采集时间")).toBeInTheDocument();
  expect(screen.getByText("[actual-start, actual-end)")).toBeInTheDocument();
  expect(
    screen.getByText("[expected-start, expected-end)"),
  ).toBeInTheDocument();
});
