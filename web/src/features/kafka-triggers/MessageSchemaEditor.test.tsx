/** 消息结构编辑保留嵌套约束，未应用本地配置 不能被普通字段或开关覆盖。 */
import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { JsonObject } from "../../api/contracts";
import { chooseSelect } from "../../test-support/select";
import { MessageSchemaEditor } from "./MessageSchemaEditor";
import { sameMessageSchema } from "./triggerForm";
afterEach(cleanup);
it("选择嵌套对象增加属性，保留原有数值约束", async () => {
  let latest: JsonObject | null = null;
  function Harness() {
    const [schema, setSchema] = useState<JsonObject | null>({
      type: "object",
      properties: {
        order: {
          type: "object",
          properties: { amount: { type: "number", minimum: 0 } },
          required: ["amount"],
        },
      },
    });
    return (
      <MessageSchemaEditor
        value={schema}
        disabled={false}
        onChange={(value) => {
          latest = value;
          setSchema(value);
        }}
        onDirtyChange={() => undefined}
      />
    );
  }
  render(<Harness />);
  await chooseSelect("编辑对象层级", "order");
  fireEvent.change(screen.getByLabelText("新消息字段"), {
    target: { value: "id" },
  });
  fireEvent.click(screen.getByRole("button", { name: "添加字段" }));
  expect(latest).toMatchObject({
    properties: {
      order: {
        properties: {
          amount: { type: "number", minimum: 0 },
          id: { type: "string" },
        },
        required: ["amount"],
      },
    },
  });
  fireEvent.click(screen.getByRole("button", { name: "高级消息 Schema JSON" }));
  fireEvent.change(screen.getByRole("textbox", { name: "消息 Schema JSON" }), {
    target: { value: '{"type":"array"}' },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("textbox", { name: "消息 Schema JSON" })).toHaveValue(
    '{"type":"array"}',
  );
  expect(
    screen.getByRole("switch", { name: "声明消息结构并在执行前校验" }),
  ).toBeDisabled();
  expect(
    screen.getByText(/消息 Schema 根类型必须为 object/),
  ).toBeInTheDocument();
});
it("未知保存结果核验忽略对象键序但识别实际 Schema 差异", () => {
  expect(
    sameMessageSchema(
      {
        type: "object",
        properties: { amount: { type: "number", minimum: 0 } },
      },
      {
        properties: { amount: { minimum: 0, type: "number" } },
        type: "object",
      },
    ),
  ).toBe(true);
  expect(sameMessageSchema({ type: "number" }, { type: "string" })).toBe(false);
});
