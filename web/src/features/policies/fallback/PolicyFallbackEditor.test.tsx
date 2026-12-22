/** 兜底显式应用、关闭删除、只读与未应用文本保护，不代替服务端输出 Schema 验证。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { bundleSchema, type PolicyBundle } from "../../../api/contracts";
import { emptyBundle } from "../api";
import { PolicyDraftInputs, usePolicyDraftInputs } from "../PolicyDraftInputs";
import { PolicyFallbackEditor } from "./PolicyFallbackEditor";
import { OutputEditorDefaults } from "../outputs/constants";

afterEach(cleanup);

function InputState() {
  const { blocking } = usePolicyDraftInputs();
  return <output data-testid="blocking">{String(blocking)}</output>;
}
function Editor({ initial = emptyBundle() }: { initial?: PolicyBundle }) {
  const [bundle, setBundle] = useState(initial);
  return (
    <PolicyDraftInputs>
      <PolicyFallbackEditor
        bundle={bundle}
        disabled={false}
        onChange={setBundle}
      />
      <InputState />
      <output data-testid="bundle">{JSON.stringify(bundle)}</output>
    </PolicyDraftInputs>
  );
}
function currentBundle(): PolicyBundle {
  return bundleSchema.parse(
    JSON.parse(screen.getByTestId("bundle").textContent ?? "{}"),
  );
}
function editResult(text: string) {
  fireEvent.change(screen.getByLabelText("固定兜底字段 JSON"), {
    target: { value: text },
  });
}

it("默认关闭，启用只产生本地输入；显式应用后进入唯一草稿并可重读", async () => {
  render(<Editor />);
  expect(screen.getByRole("switch", { name: "配置执行兜底" })).toHaveAttribute(
    "aria-checked",
    "false",
  );
  expect(currentBundle()).not.toHaveProperty("fallback");
  fireEvent.click(screen.getByRole("switch"));
  expect(currentBundle()).not.toHaveProperty("fallback");
  await waitFor(() =>
    expect(screen.getByTestId("blocking")).toHaveTextContent("true"),
  );
  editResult('{"decision":"REVIEW"}');
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(currentBundle().fallback?.result).toEqual({ decision: "REVIEW" });
  await waitFor(() =>
    expect(screen.getByTestId("blocking")).toHaveTextContent("false"),
  );
});

it("非法 JSON 与非有限数值不应用，原文保留并阻止保存", async () => {
  render(<Editor />);
  fireEvent.click(screen.getByRole("switch"));
  editResult('{"decision":');
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByLabelText("固定兜底字段 JSON")).toHaveValue(
    '{"decision":',
  );
  expect(screen.getByRole("alert")).toHaveTextContent("有效 JSON 对象");
  editResult('{"score":1e400}');
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("alert")).toHaveTextContent("数值必须有限");
  expect(screen.getByLabelText("固定兜底字段 JSON")).toHaveValue(
    '{"score":1e400}',
  );
  expect(currentBundle()).not.toHaveProperty("fallback");
  await waitFor(() =>
    expect(screen.getByTestId("blocking")).toHaveTextContent("true"),
  );
});

it("关闭需显式应用并删除字段，未应用原文在再次启用时仍保留", async () => {
  render(
    <Editor
      initial={{
        ...emptyBundle(),
        fallback: { result: { decision: "REVIEW" } },
      }}
    />,
  );
  editResult('{"local":');
  fireEvent.click(screen.getByRole("switch"));
  expect(currentBundle()).toHaveProperty("fallback");
  fireEvent.click(screen.getByRole("button", { name: "应用关闭兜底" }));
  expect(currentBundle()).not.toHaveProperty("fallback");
  await waitFor(() =>
    expect(screen.getByTestId("blocking")).toHaveTextContent("false"),
  );
  fireEvent.click(screen.getByRole("switch"));
  expect(screen.getByLabelText("固定兜底字段 JSON")).toHaveValue('{"local":');
  await waitFor(() =>
    expect(screen.getByTestId("blocking")).toHaveTextContent("true"),
  );
});

it("只读不能改开关或 JSON，目标过滤提示覆盖仅成功配置", () => {
  const onChange = vi.fn();
  render(
    <PolicyFallbackEditor
      bundle={{
        ...emptyBundle(),
        fallback: { result: {} },
        outputs: [
          {
            ...OutputEditorDefaults.output("mysql"),
            id: "success-only",
            statuses: ["SUCCEEDED"],
          },
        ],
      }}
      disabled
      onChange={onChange}
    />,
  );
  expect(screen.getByRole("switch")).toBeDisabled();
  expect(
    screen.queryByRole("textbox", { name: "固定兜底字段 JSON" }),
  ).toBeNull();
  expect(previewedResult()).toEqual({});
  expect(screen.getByText(/对应终态的兜底不会投递/)).toHaveTextContent(
    "success-only",
  );
  expect(screen.queryByRole("button", { name: "应用本地配置" })).toBeNull();
  expect(onChange).not.toHaveBeenCalled();
});

it("空对象可以显式应用，配置结构不接受 null 或无效对象", () => {
  render(<Editor />);
  fireEvent.click(screen.getByRole("switch"));
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(currentBundle().fallback).toEqual({ result: {} });
  expect(
    bundleSchema.safeParse({ ...emptyBundle(), fallback: null }).success,
  ).toBe(false);
  expect(
    bundleSchema.safeParse({ ...emptyBundle(), fallback: { result: [] } })
      .success,
  ).toBe(false);
});

it("业务编号绑定可以单独应用，修改固定结果时保留绑定", () => {
  render(
    <Editor
      initial={{
        ...emptyBundle(),
        fallback: { result: { decision: "REVIEW" } },
      }}
    />,
  );
  fireEvent.change(screen.getByLabelText("策略内部业务编号字段"), {
    target: { value: "withdraw_order_id" },
  });
  expect(previewedResult()).toEqual({ decision: "REVIEW" });
  expect(screen.getByText(/预览显示已应用的配置/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(currentBundle().fallback).toEqual({
    result: { decision: "REVIEW" },
    business_id_field: "withdraw_order_id",
  });
  editResult('{"decision":"REVIEW","score":60}');
  expect(previewedResult()).toEqual({
    decision: "REVIEW",
    withdraw_order_id: "<本次运行的业务 ID>",
  });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(currentBundle().fallback).toEqual({
    result: { decision: "REVIEW", score: 60 },
    business_id_field: "withdraw_order_id",
  });
  expect(previewedResult()).toEqual({
    ...currentBundle().fallback?.result,
    withdraw_order_id: "<本次运行的业务 ID>",
  });
});

function previewedResult(name = "策略内部兜底结果") {
  const preview = screen.getByRole("region", { name });
  return JSON.parse(preview.querySelector("pre code")?.textContent ?? "");
}

it("只读预览从当前策略读取编号字段和 Kafka 来源路径", () => {
  const onChange = vi.fn();
  const initial = {
    ...emptyBundle(),
    fallback: { result: { decision: "REVIEW" }, business_id_field: "case_ref" },
    kafka_inputs: {
      schema_version: 1 as const,
      entries: [
        {
          trigger_id: "claims",
          source_revision: 1,
          source_schema: {},
          source_schema_digest: "test",
          request: {
            request_id: "/id",
            business_id: "/claim/id",
            subject_id: "/subject",
            event_time: "/time",
          },
          data: {},
        },
      ],
    },
    outputs: [
      { ...OutputEditorDefaults.output("kafka"), topic: "claims-result" },
    ],
  };
  const view = render(
    <PolicyFallbackEditor bundle={initial} disabled onChange={onChange} />,
  );
  expect(screen.getByText("result.case_ref")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "查看策略内部兜底结果" }));
  expect(previewedResult("查看策略内部兜底结果")).toEqual({
    case_ref: "<本次运行的业务 ID>",
    decision: "REVIEW",
  });
  expect(screen.getByText("/claim/id")).toBeVisible();
  expect(screen.getByText(/单笔消息正文见/)).toBeVisible();
  view.rerender(
    <PolicyFallbackEditor
      bundle={{
        ...emptyBundle(),
        fallback: { result: { decision: "REJECT" } },
      }}
      disabled
      onChange={onChange}
    />,
  );
  expect(previewedResult()).toEqual({ decision: "REJECT" });
  expect(screen.queryByText("/claim/id")).toBeNull();
  expect(onChange).not.toHaveBeenCalled();
});
