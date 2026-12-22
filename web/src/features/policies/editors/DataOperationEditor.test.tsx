/** 通过真实输入事件验证辅助配置只写草稿，不访问连接或执行查询。 */
import { useState } from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { PolicyBundle } from "../../../api/contracts";
import { chooseSelect } from "../../../test-support/select";
import { emptyBundle } from "../api";
import { appendConnectionNode } from "../workflow/resourceNodes";
import { DataOperationEditor } from "./DataOperationEditor";
import { PolicyDraftInputs } from "../PolicyDraftInputs";

afterEach(cleanup);

function setup(kind: "doris" | "http" | "clickhouse", disabled = false) {
  const { bundle, id } = appendConnectionNode(emptyBundle(), {
    kind,
    id: "local",
    revision: 1,
    config: {},
    secret_ref: "ref",
  });
  const reference = `${id}_query`;
  bundle.graph.nodes[2].bindings = { account: "request.account" };
  const initial = bundle.operations[reference];
  const changed = vi.fn<(next: PolicyBundle) => void>();
  function Editor() {
    const [value, setValue] = useState(bundle);
    return (
      <PolicyDraftInputs>
        <DataOperationEditor
          node={value.graph.nodes[2]}
          bundle={value}
          disabled={disabled}
          onChange={(next) => {
            setValue(next);
            changed(next);
          }}
        />
      </PolicyDraftInputs>
    );
  }
  render(<Editor />);
  return {
    changed,
    initial,
    latest: () => changed.mock.lastCall?.[0].operations[reference],
    add: within(screen.getByRole("region", { name: "输出映射" })).getByRole(
      "button",
      { name: "添加字段" },
    ),
  };
}

it.each([
  ["doris", ":account"],
  ["clickhouse", "{account:String}"],
] as const)(
  "在 %s 查询光标处插入节点参数，保留查询其余内容",
  async (kind, token) => {
    const { latest, initial } = setup(kind);
    const editor = screen.getByRole<HTMLTextAreaElement>("textbox", {
      name: "参数化 SQL",
    });
    fireEvent.change(editor, {
      target: { value: "SELECT score FROM accounts WHERE id = ? LIMIT 1" },
    });
    const index = editor.value.indexOf("?");
    editor.setSelectionRange(index, index + 1);
    await userEvent.click(
      screen.getByRole("button", { name: `插入 ${token}` }),
    );
    expect(latest()).toEqual({
      ...initial,
      query: `SELECT score FROM accounts WHERE id = ${token} LIMIT 1`,
    });
    expect(editor).toHaveFocus();
  },
);

it("按列名生成首行路径，允许指定其他行与输出别名，重名不覆盖", async () => {
  const { latest, initial, changed, add } = setup("doris");
  const source = screen.getByLabelText("列名或返回路径");
  fireEvent.change(source, { target: { value: "score" } });
  expect(screen.getByText("rows.0.score → score")).toBeVisible();
  await userEvent.click(add);
  expect(latest()?.outputs).toEqual({
    ...initial.outputs,
    score: "rows.0.score",
  });
  expect(latest()?.features?.ready).toEqual(initial.features?.ready);
  expect(screen.getByText(/请补齐 score/)).toBeVisible();
  fireEvent.change(source, { target: { value: "rows.1.score" } });
  await userEvent.click(add);
  expect(changed).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/此输出字段已存在/)).toBeVisible();
  expect(source).toHaveValue("rows.1.score");
  fireEvent.change(screen.getByLabelText("输出字段名"), {
    target: { value: "other" },
  });
  await userEvent.click(add);
  expect(latest()?.outputs?.other).toBe("rows.1.score");
  await userEvent.click(
    screen.getByRole("button", { name: "删除输出映射 ready" }),
  );
  expect(screen.getByText(/为 as_of_time 重选输出字段/)).toBeVisible();
  expect(latest()?.features?.ready).toBeUndefined();
  expect(latest()?.time_parameters).toEqual(initial.time_parameters);
});

it("HTTP 根据请求方法显示参数位置，响应路径原样写入并可直接填写字段声明", async () => {
  const { latest, add } = setup("http");
  expect(screen.getByText("查询参数 · account")).toBeVisible();
  await chooseSelect("HTTP 方法", "POST");
  expect(screen.getByText("请求体字段 · account")).toBeVisible();
  fireEvent.change(screen.getByLabelText("HTTP 相对路径"), {
    target: { value: "https://example.test" },
  });
  expect(screen.getByText(/请使用以单个/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("HTTP 相对路径"), {
    target: { value: "/profile" },
  });
  expect(screen.queryByText(/请使用以单个/)).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("返回 JSON 路径"), {
    target: { value: "data.score" },
  });
  await userEvent.click(add);
  expect(latest()).toMatchObject({
    method: "POST",
    path: "/profile",
    outputs: { score: "data.score" },
  });
  expect(screen.getByLabelText("score 特征类型")).toBeVisible();
  expect(screen.getByLabelText("score 来源可用时间路径")).toHaveValue("");
});

it("只读节点的参数、输出字段与映射操作均不可修改", () => {
  const { changed, add } = setup("doris", true);
  expect(screen.getByRole("button", { name: "插入 :account" })).toBeDisabled();
  expect(screen.getByLabelText("列名或返回路径")).toBeDisabled();
  expect(
    screen.getByRole("button", { name: "删除输出映射 ready" }),
  ).toBeDisabled();
  expect(add).toBeDisabled();
  expect(changed).not.toHaveBeenCalled();
});
