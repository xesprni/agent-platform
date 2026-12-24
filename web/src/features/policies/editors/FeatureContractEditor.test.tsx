import { chooseSelect } from "../../../test-support/select";
/** 可观察表单行为和纯更新契约；浏览器与真实源证据另外验收。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import {
  FeatureContractEditor,
  newFeatureDefinition,
} from "./FeatureContractEditor";
import { FeatureEvidence } from "../../runs/FeatureEvidence";
import { reconcileFeatureNames } from "./featureContractDraft";
import type { FeatureDefinition } from "../../../api/featureContracts";
afterEach(cleanup);
it("表单直接写回单位、null政策、窗口偏移与独立可用时间路径", async () => {
  let current: Record<string, FeatureDefinition> = {
    score: newFeatureDefinition(true, []),
  };
  function Harness() {
    const [value, setValue] = useState(current);
    return (
      <FeatureContractEditor
        names={["score"]}
        value={value}
        source
        bindings={[]}
        disabled={false}
        onChange={(next) => {
          current = next;
          setValue(next);
        }}
      />
    );
  }
  render(<Harness />);
  await chooseSelect("score 特征类型", "integer");
  fireEvent.change(screen.getByLabelText("score 单位"), {
    target: { value: "count" },
  });
  await chooseSelect("score 缺失策略", "缺失传 null，保留缺失证据");
  await chooseSelect("score 统计窗口", "UTC 滚动窗口");
  fireEvent.change(screen.getByLabelText("score 窗口结束偏移（秒）"), {
    target: { value: "300" },
  });
  fireEvent.change(screen.getByLabelText("score 来源可用时间路径"), {
    target: { value: "metadata.available_at" },
  });
  expect(current.score).toMatchObject({
    unit: "count",
    missing: "allow_null",
    window: { kind: "rolling", end_offset_seconds: 300 },
    temporal: { available_at_path: "metadata.available_at" },
    value_schema: { type: "integer" },
  });
});
it("输出改名保留高级 schema 与未知注解，不留失联声明", () => {
  const definition = {
    ...newFeatureDefinition(true, []),
    value_schema: { type: "integer", minimum: 5, "x-source-note": "keep" },
  };
  expect(reconcileFeatureNames(["old"], ["new"], { old: definition })).toEqual({
    new: definition,
  });
});
it("只读表单不能修改特征", () => {
  render(
    <FeatureContractEditor
      names={["score"]}
      value={{ score: newFeatureDefinition(true, []) }}
      source
      bindings={[]}
      disabled
      onChange={vi.fn()}
    />,
  );
  expect(screen.getByLabelText("score 单位")).toBeDisabled();
  expect(screen.getByLabelText("score 来源可用时间路径")).toBeDisabled();
});
it("字段证据明确呈现来源版本、缺失与消费性", () => {
  render(
    <FeatureEvidence
      value={{
        score: {
          definition_ref: {
            owner_kind: "operation",
            owner_ref: "original",
            feature_name: "score",
            bundle_digest: "original-digest",
            contract_digest: "contract",
          },
          value_schema_digest: "schema",
          unit: "count",
          status: "MISSING",
          consumable: true,
          degraded: true,
          reason_code: "FEATURE_MISSING",
          as_of_time: "2026-10-23T00:00:00Z",
          captured_at: "2026-10-23T00:00:01Z",
          event_time: null,
          available_at: null,
          source_watermark: null,
          window_start: null,
          window_end: null,
        },
      }}
    />,
  );
  expect(screen.getByText("允许消费 · 保留降级事实")).toBeInTheDocument();
  expect(screen.getByText("FEATURE_MISSING")).toBeInTheDocument();
  expect(screen.getByText("operation:original/score")).toBeInTheDocument();
});
