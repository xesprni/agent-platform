/** 连接表单与站内生命周期确认的可观察契约；不冒充真实驱动集成验证。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api } from "../../api/client";
import { ConnectionConfigForm } from "./ConnectionConfigForm";
import { ConnectionCreateForm } from "./ConnectionCreateForm";
import { ConnectionStateToggle } from "./ConnectionStateToggle";
import { ConnectionOperations } from "./ConnectionOperations";
import { ConnectionDefaults, type ConnectionDetail } from "./types";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "connection-tester", tenant_id: "isolated-test" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
const connection: ConnectionDetail = {
  id: "source",
  name: "只读接口",
  kind: "http",
  revision: 2,
  credential_generation: 2,
  credential_revisions: [2],
  enabled: true,
  config: { ...ConnectionDefaults.config, base_url: "https://source.example" },
};
it("新建类型切换使用 Doris/MySQL 默认端口，HTTP 往返仍选择对应默认值", async () => {
  const user = userEvent.setup();
  render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
  expect(screen.getByLabelText("端口")).toHaveValue(9030);
  await user.click(screen.getByRole("combobox", { name: "类型" }));
  await user.click(screen.getByRole("option", { name: "MySQL" }));
  expect(screen.getByLabelText("端口")).toHaveValue(3306);
  await user.click(screen.getByRole("combobox", { name: "类型" }));
  await user.click(screen.getByRole("option", { name: "HTTP API" }));
  expect(screen.queryByLabelText("端口")).not.toBeInTheDocument();
  await user.click(screen.getByRole("combobox", { name: "类型" }));
  await user.click(screen.getByRole("option", { name: "Doris 4" }));
  expect(screen.getByLabelText("端口")).toHaveValue(9030);
});
it.each(["19030", "9030"])(
  "显式输入端口 %s 后切换类型仍保留该输入",
  async (port) => {
    const user = userEvent.setup();
    render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
    await user.clear(screen.getByLabelText("端口"));
    await user.type(screen.getByLabelText("端口"), port);
    await user.click(screen.getByRole("combobox", { name: "类型" }));
    await user.click(screen.getByRole("option", { name: "MySQL" }));
    expect(screen.getByLabelText("端口")).toHaveValue(Number(port));
  },
);
it("JSON 显式应用与默认值相同的端口后，切换 MySQL 仍保留该端口", async () => {
  const user = userEvent.setup();
  render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
  await user.click(screen.getByText("高级公开配置"));
  fireEvent.change(screen.getByRole("textbox", { name: "连接配置 JSON" }), {
    target: { value: '{"port":9030}' },
  });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  await user.click(screen.getByRole("combobox", { name: "类型" }));
  await user.click(screen.getByRole("option", { name: "MySQL" }));
  expect(screen.getByLabelText("端口")).toHaveValue(9030);
});
it("已有 SQL 配置保留保存的 Doris 同值端口，缺省时才显示 MySQL 默认值", () => {
  const view = render(
    <ConnectionConfigForm
      kind="sql"
      value={{ port: 9030 }}
      disabled={false}
      onChange={vi.fn()}
    />,
  );
  expect(screen.getByLabelText("端口")).toHaveValue(9030);
  view.rerender(
    <ConnectionConfigForm
      kind="sql"
      value={{}}
      disabled={false}
      onChange={vi.fn()}
    />,
  );
  expect(screen.getByLabelText("端口")).toHaveValue(3306);
});
it("HTTP 完整超时与保活字段实际更新公开配置，未知字段不丢失", async () => {
  const onChange = vi.fn();
  render(
    <ConnectionConfigForm
      kind="http"
      value={{ ...connection.config, extension: { preserve: true } }}
      disabled={false}
      onChange={onChange}
    />,
  );
  await userEvent.click(
    screen.getByRole("button", { name: "连接池与高级参数" }),
  );
  for (const label of [
    "HTTP 最大连接数（空值继承基础+额外）",
    "HTTP 空闲保活连接数（空值继承基础）",
    "HTTP 保活有效期（秒）",
    "HTTP 写入超时（秒，空值继承读取）",
    "来源总连接上限（每进程）",
    "来源请求并发（每进程）",
    "旧池排空期限（秒）",
  ])
    expect(screen.getByRole("spinbutton", { name: label })).toBeEnabled();
  await userEvent.type(
    screen.getByRole("spinbutton", {
      name: "HTTP 写入超时（秒，空值继承读取）",
    }),
    "7",
  );
  expect(onChange).toHaveBeenLastCalledWith(
    expect.objectContaining({
      write_timeout_seconds: 7,
      extension: { preserve: true },
    }),
  );
  expect(
    screen.queryByRole("checkbox", { name: "借用前检测连接（pre-ping）" }),
  ).not.toBeInTheDocument();
});
it("SQL pre-ping 可配置且只读表单不可更改", async () => {
  render(
    <ConnectionConfigForm
      kind="sql"
      value={ConnectionDefaults.config}
      disabled
      onChange={vi.fn()}
    />,
  );
  await userEvent.click(
    screen.getByRole("button", { name: "连接池与高级参数" }),
  );
  expect(
    screen.getByRole("checkbox", { name: "借用前检测连接（pre-ping）" }),
  ).toBeDisabled();
  expect(
    screen.getByRole("spinbutton", { name: "SQL 连接回收周期（秒）" }),
  ).toBeDisabled();
});
it("高级连接字段折叠时保持挂载和本地草稿，再次展开恢复同一输入", async () => {
  const user = userEvent.setup();
  render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
  const toggle = screen.getByRole("button", { name: "连接池与高级参数" });
  const timeout = screen.getByLabelText("读取超时（秒）");
  expect(timeout).toBeInTheDocument();
  expect(timeout).not.toBeVisible();
  await user.click(toggle);
  await user.clear(timeout);
  await user.type(timeout, "17");
  await user.click(toggle);
  expect(timeout).not.toBeVisible();
  expect(timeout).toHaveValue(17);
  await user.click(toggle);
  expect(screen.getByRole("spinbutton", { name: "读取超时（秒）" })).toBe(
    timeout,
  );
  expect(timeout).toHaveValue(17);
});
it("软删除必须填写原因且保留上下文", async () => {
  const request = vi
    .spyOn(api, "request")
    .mockResolvedValue({ items: [], total: 0 });
  const user = userEvent.setup();
  render(
    <ConnectionOperations connection={connection} canManage reload={vi.fn()} />,
  );
  await user.click(screen.getByRole("button", { name: "删除连接 只读接口" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("r2");
  expect(screen.getByRole("button", { name: "确认删除" })).toBeDisabled();
  await user.type(screen.getByLabelText("删除原因"), "太短");
  expect(screen.getByText("请填写至少5个字的删除原因。")).toBeVisible();
  expect(request.mock.calls.every((call) => !call[2]?.method)).toBe(true);
});
it("轮换发送明确修订范围；提交成功刷新失败后仅重读不重复轮换", async () => {
  const request = vi
    .spyOn(api, "request")
    .mockImplementation(async (path, _schema, options) =>
      options?.method
        ? connection
        : path.includes("revisions")
          ? {
              items: [
                {
                  id: "source",
                  kind: "http",
                  revision: 1,
                  config: {},
                  credential_verified: false,
                },
                {
                  id: "source",
                  kind: "http",
                  revision: 2,
                  config: {},
                  credential_verified: true,
                },
              ],
              total: 2,
            }
          : connection,
    );
  const reload = vi
    .fn()
    .mockRejectedValueOnce(new Error("网络故障"))
    .mockResolvedValue(undefined);
  const user = userEvent.setup();
  render(
    <ConnectionOperations connection={connection} canManage reload={reload} />,
  );
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "轮换凭据" }));
  await user.click(
    await screen.findByRole("checkbox", {
      name: "轮换验证 r1 · 当前凭据未验证",
    }),
  );
  await user.type(screen.getByLabelText("Bearer token"), "new-secret");
  await user.click(screen.getByRole("button", { name: "验证并轮换凭据" }));
  await user.click(
    within(screen.getByRole("alertdialog")).getByRole("button", {
      name: "验证并轮换凭据",
    }),
  );
  expect(await screen.findByText(/操作已提交，但状态刷新失败/)).toBeVisible();
  await user.click(
    within(screen.getByRole("alertdialog")).getByRole("button", {
      name: "验证并轮换凭据",
    }),
  );
  const writes = request.mock.calls.filter((call) => call[2]?.method);
  expect(writes).toHaveLength(1);
  expect(writes[0][2]?.body).toEqual({
    expected_generation: 2,
    compatible_revisions: [2, 1],
    credential: { headers: { Authorization: "Bearer new-secret" } },
  });
  expect(reload).toHaveBeenCalledTimes(2);
});
it("轮换弹窗同时保护秘密与兼容选择，确认放弃后清除秘密且零写入", async () => {
  const request = vi.spyOn(api, "request").mockResolvedValue({
    items: [
      {
        id: "source",
        kind: "http",
        revision: 1,
        config: {},
        credential_verified: false,
      },
    ],
    total: 1,
  });
  const user = userEvent.setup();
  render(
    <ConnectionOperations connection={connection} canManage reload={vi.fn()} />,
  );
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "轮换凭据" }));
  await user.click(
    await screen.findByRole("checkbox", { name: /轮换验证 r1/ }),
  );
  await user.type(screen.getByLabelText("Bearer token"), "local-secret");
  await user.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "取消" }),
  );
  await user.click(
    within(screen.getByRole("alertdialog")).getByRole("button", {
      name: "继续编辑",
    }),
  );
  expect(screen.getByLabelText("Bearer token")).toHaveValue("local-secret");
  expect(screen.getByRole("checkbox", { name: /轮换验证 r1/ })).toBeChecked();
  await user.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "关闭弹窗",
    }),
  );
  await user.click(screen.getByRole("button", { name: "放弃修改并关闭" }));
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "轮换凭据" }));
  expect(screen.getByLabelText("Bearer token")).toHaveValue("");
  expect(
    await screen.findByRole("checkbox", { name: /轮换验证 r1/ }),
  ).not.toBeChecked();
  expect(request.mock.calls.every((call) => !call[2]?.method)).toBe(true);
});
it("历史单独懒加载且不挂载兼容选择或凭据字段", async () => {
  const request = vi.spyOn(api, "request").mockResolvedValue({
    items: [
      {
        id: "source",
        kind: "http",
        revision: 1,
        config: {},
        credential_verified: null,
      },
    ],
    total: 1,
  });
  const user = userEvent.setup();
  render(
    <ConnectionOperations
      connection={{ ...connection, credential_revisions: null }}
      canManage
      reload={vi.fn()}
    />,
  );
  expect(request).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "历史修订" }));
  await screen.findByText("查看 r1 公开配置");
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Bearer token")).not.toBeInTheDocument();
  expect(request.mock.calls[0][0]).toBe(
    "/connections/source/revisions?offset=0&limit=25",
  );
});
it("连接 Toggle 沿用无修订参数的 PATCH，刷新失败只重读", async () => {
  const request = vi.spyOn(api, "request").mockResolvedValue(connection);
  const reload = vi
    .fn()
    .mockRejectedValueOnce(new Error("故障"))
    .mockResolvedValue(undefined);
  const user = userEvent.setup();
  render(
    <ConnectionStateToggle connection={connection} canManage reload={reload} />,
  );
  await user.click(screen.getByRole("switch", { hidden: true }));
  await user.click(screen.getByRole("button", { name: "确认停止" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  expect(screen.getByRole("switch", { hidden: true })).toBeChecked();
  expect(screen.getByRole("switch", { hidden: true })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(screen.getByRole("button", { name: "重新读取状态" }));
  expect(request).toHaveBeenCalledTimes(1);
  expect(request.mock.calls[0][2]?.body).toEqual({ enabled: false });
  expect(reload).toHaveBeenCalledTimes(2);
});

it("对象变化卸载旧轮换会话，迟到完成不关闭新对象抽屉", async () => {
  let finish: ((value: unknown) => void) | undefined;
  vi.spyOn(api, "request").mockImplementation(
    async (_path, _schema, options) =>
      options?.method
        ? new Promise((resolve) => {
            finish = resolve;
          })
        : { items: [], total: 0 },
  );
  const user = userEvent.setup();
  const reload = vi.fn();
  const view = render(
    <ConnectionOperations
      key="old"
      connection={connection}
      canManage
      reload={reload}
    />,
  );
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "轮换凭据" }));
  await user.type(screen.getByLabelText("Bearer token"), "old-secret");
  await user.click(screen.getByRole("button", { name: "验证并轮换凭据" }));
  await user.click(
    within(screen.getByRole("alertdialog")).getByRole("button", {
      name: "验证并轮换凭据",
    }),
  );
  view.rerender(
    <ConnectionOperations
      key="new"
      connection={{ ...connection, id: "new", name: "新对象" }}
      canManage
      reload={reload}
    />,
  );
  await user.click(screen.getByRole("button", { name: "更多操作" }));
  await user.click(screen.getByRole("menuitem", { name: "轮换凭据" }));
  await act(async () => finish?.(connection));
  expect(screen.getByRole("dialog")).toHaveTextContent("新对象 · 轮换凭据");
  expect(screen.getByLabelText("Bearer token")).toHaveValue("");
  expect(reload).not.toHaveBeenCalled();
});

it.each(["软删除连接", "轮换凭据"] as const)(
  "%s 结果未知保留输入，显式核验仅重读且不再次写入",
  async (operation) => {
    let fail = true;
    const request = vi
      .spyOn(api, "request")
      .mockImplementation(async (path, _schema, options) => {
        if (!options?.method)
          return path === "/connections/source"
            ? { ...connection, deleted_at: "2026-10-27T11:00:00Z" }
            : { items: [], total: 0 };
        if (fail) throw new TypeError("网络断开");
        return connection;
      });
    const reload = vi.fn().mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(
      <ConnectionOperations
        connection={connection}
        canManage
        reload={reload}
      />,
    );
    if (operation === "软删除连接") {
      await user.click(
        screen.getByRole("button", { name: "删除连接 只读接口" }),
      );
      await user.type(screen.getByLabelText("删除原因"), "已核实不再使用");
    } else {
      await user.click(screen.getByRole("button", { name: "更多操作" }));
      await user.click(screen.getByRole("menuitem", { name: operation }));
    }
    if (operation === "轮换凭据") {
      await user.type(screen.getByLabelText("Bearer token"), "local-secret");
      await user.click(screen.getByRole("button", { name: "验证并轮换凭据" }));
    }
    const confirmLabel =
      operation === "轮换凭据" ? "验证并轮换凭据" : "确认删除";
    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: confirmLabel,
      }),
    );
    expect(
      await screen.findByText(
        operation === "轮换凭据"
          ? /本次写入结果尚未确认；重试前请先核对目录/
          : /删除结果尚未确认；本次不会再次发送删除/,
      ),
    ).toBeVisible();
    expect(request.mock.calls.filter((call) => call[2]?.method)).toHaveLength(
      1,
    );
    expect(reload).not.toHaveBeenCalled();
    if (operation === "软删除连接")
      expect(screen.getByLabelText("删除原因")).toHaveValue("已核实不再使用");
    if (operation === "轮换凭据")
      expect(screen.getByLabelText("Bearer token")).toHaveValue("local-secret");
    fail = false;
    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: operation === "轮换凭据" ? "核验轮换结果" : "核验删除状态",
      }),
    );
    expect(request.mock.calls.filter((call) => call[2]?.method)).toHaveLength(
      1,
    );
    expect(reload).toHaveBeenCalledTimes(1);
  },
);

it("连接 Toggle 在途同步防重且显示权威旧状态，读取者没有写入口", async () => {
  let finish: ((value: ConnectionDetail) => void) | undefined;
  const request = vi.spyOn(api, "request").mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const reload = vi.fn().mockResolvedValue(undefined);
  const user = userEvent.setup();
  const view = render(
    <ConnectionStateToggle connection={connection} canManage reload={reload} />,
  );
  await user.dblClick(screen.getByRole("switch", { hidden: true }));
  await user.dblClick(screen.getByRole("button", { name: "确认停止" }));
  expect(request).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("switch", { hidden: true })).toBeChecked();
  expect(screen.getByRole("switch", { hidden: true })).toHaveAttribute(
    "aria-busy",
    "true",
  );
  await act(async () => finish?.({ ...connection, enabled: false }));
  expect(reload).toHaveBeenCalledTimes(1);
  view.rerender(
    <ConnectionStateToggle
      key="reader"
      connection={{ ...connection, enabled: false }}
      canManage={false}
      reload={reload}
    />,
  );
  expect(screen.getByRole("switch", { hidden: true })).not.toBeChecked();
  expect(screen.getByRole("switch", { hidden: true })).toBeDisabled();
  await user.click(screen.getByRole("switch", { hidden: true }));
  expect(request).toHaveBeenCalledTimes(1);
});
