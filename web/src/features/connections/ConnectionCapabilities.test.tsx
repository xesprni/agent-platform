/** 类型联动以可见字段、提交正文与草稿保留验证，不以样式类名代替行为。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api } from "../../api/client";
import { ConnectionConfigForm } from "./ConnectionConfigForm";
import { ConnectionCreateForm } from "./ConnectionCreateForm";
import { ConnectionEditor } from "./ConnectionEditor";
import {
  applicableConnectionConfig,
  mergeConnectionConfigDraft,
} from "./configuration";
import { ConnectionDefaults, type ConnectionKind } from "./types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it.each<{ kind: ConnectionKind; field: string }>([
  { kind: "sql", field: "基础池连接数" },
  { kind: "doris", field: "基础池连接数" },
  { kind: "http", field: "HTTP 最大连接数（空值继承基础+额外）" },
  { kind: "redis", field: "Redis 基础连接额度" },
  { kind: "kafka", field: "Kafka 基础租约额度" },
])("$kind 只显示真实消费的协议高级字段", ({ kind, field }) => {
  render(
    <ConnectionConfigForm
      section="limits"
      kind={kind}
      value={ConnectionDefaults.config}
      disabled={false}
      onChange={vi.fn()}
    />,
  );
  expect(screen.getByRole("spinbutton", { name: field })).toBeVisible();
  expect(
    screen.getByRole("spinbutton", { name: "等待池/并发额度（秒）" }),
  ).toBeVisible();
  const sql = kind === "sql" || kind === "doris";
  expect(
    Boolean(
      screen.queryByRole("spinbutton", { name: "SQL 连接回收周期（秒）" }),
    ),
  ).toBe(sql);
  expect(
    Boolean(
      screen.queryByRole("checkbox", { name: "借用前检测连接（pre-ping）" }),
    ),
  ).toBe(sql);
  expect(
    Boolean(
      screen.queryByRole("spinbutton", { name: "HTTP 保活有效期（秒）" }),
    ),
  ).toBe(kind === "http");
});

it("已知协议字段按类型投影，未知扩展保留且原草稿不被修改", () => {
  const config = {
    ...ConnectionDefaults.config,
    base_url: "https://api.example",
    redis_database: 2,
    kafka_bootstrap_servers: ["broker:9092"],
    extension: { preserve: true },
  };
  const http = applicableConnectionConfig("http", config);
  expect(http).toMatchObject({
    base_url: "https://api.example",
    pool_size: 5,
    extension: { preserve: true },
  });
  expect(http).not.toHaveProperty("host");
  expect(http).not.toHaveProperty("pool_pre_ping");
  expect(http).not.toHaveProperty("redis_database");
  const redis = applicableConnectionConfig("redis", config);
  expect(redis).toHaveProperty("redis_database", 2);
  expect(redis).not.toHaveProperty("pool_recycle_seconds");
  expect(redis).not.toHaveProperty("keepalive_expiry_seconds");
  const kafka = applicableConnectionConfig("kafka", config);
  expect(kafka).toHaveProperty("kafka_bootstrap_servers", ["broker:9092"]);
  expect(kafka).not.toHaveProperty("tls");
  expect(kafka).not.toHaveProperty("port");
  expect(config).toHaveProperty("pool_pre_ping", true);
});

it("新连接切换类型保留凭据和未应用 JSON，禁止绕过草稿直接提交", async () => {
  const user = userEvent.setup();
  const request = vi.spyOn(api, "request");
  render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
  await user.type(
    screen.getByRole("textbox", { name: "用户名" }),
    "source_user",
  );
  await user.type(screen.getByLabelText("密码"), "retained-secret");
  await user.click(screen.getByRole("button", { name: "高级公开配置" }));
  fireEvent.change(screen.getByRole("textbox", { name: "连接配置 JSON" }), {
    target: { value: '{"unfinished":' },
  });
  await user.click(screen.getByRole("combobox", { name: "类型" }));
  await user.click(screen.getByRole("option", { name: "HTTP API" }));
  expect(screen.getByRole("textbox", { name: "连接配置 JSON" })).toHaveValue(
    '{"unfinished":',
  );
  await user.click(screen.getByRole("combobox", { name: "类型" }));
  await user.click(screen.getByRole("option", { name: "Doris 4" }));
  expect(screen.getByRole("textbox", { name: "用户名" })).toHaveValue(
    "source_user",
  );
  expect(screen.getByLabelText("密码")).toHaveValue("retained-secret");
  expect(screen.getByRole("button", { name: "登记连接" })).toBeDisabled();
  expect(request).not.toHaveBeenCalled();
});

it("实际HTTP创建请求剔除不适用字段，解析不会重新补入SQL默认值", async () => {
  const saved = {
    id: "http-source",
    name: "接口",
    kind: "http",
    revision: 1,
    credential_generation: 1,
    enabled: true,
    config: { base_url: "https://api.example" },
  };
  const request = vi.spyOn(api, "request").mockResolvedValue(saved);
  const user = userEvent.setup();
  render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
  await user.type(screen.getByRole("textbox", { name: "名称" }), "接口");
  await user.click(screen.getByRole("combobox", { name: "类型" }));
  await user.click(screen.getByRole("option", { name: "HTTP API" }));
  await user.click(screen.getByRole("button", { name: "高级公开配置" }));
  fireEvent.change(screen.getByRole("textbox", { name: "连接配置 JSON" }), {
    target: {
      value: JSON.stringify({
        base_url: "https://api.example",
        host: "old.example",
        pool_pre_ping: true,
        redis_database: 3,
        extension: { retained: true },
      }),
    },
  });
  await user.click(screen.getByRole("button", { name: "应用本地配置" }));
  await user.click(screen.getByRole("button", { name: "登记连接" }));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/connections",
      expect.anything(),
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          config: {
            base_url: "https://api.example",
            extension: { retained: true },
          },
        }),
      }),
    ),
  );
});

it.each(["http", "sql"] as const)(
  "切换至 %s 后不提交其他协议保留的凭据",
  async (kind) => {
    const saved = {
      id: "source",
      name: "来源",
      kind,
      revision: 1,
      credential_generation: 1,
      enabled: true,
      config: {},
    };
    const request = vi.spyOn(api, "request").mockResolvedValue(saved);
    const user = userEvent.setup();
    render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
    await user.type(screen.getByRole("textbox", { name: "名称" }), "来源");
    if (kind === "http") {
      await user.type(screen.getByRole("textbox", { name: "用户名" }), "kept");
      await user.click(screen.getByRole("combobox", { name: "类型" }));
      await user.click(screen.getByRole("option", { name: "HTTP API" }));
      await user.type(
        screen.getByRole("textbox", { name: "Base URL" }),
        "https://api.example",
      );
    } else {
      await user.click(screen.getByRole("combobox", { name: "类型" }));
      await user.click(screen.getByRole("option", { name: "HTTP API" }));
      await user.type(screen.getByLabelText("Bearer token"), "kept-token");
      await user.click(screen.getByRole("combobox", { name: "类型" }));
      await user.click(screen.getByRole("option", { name: "MySQL" }));
      await user.type(
        screen.getByRole("textbox", { name: "主机" }),
        "db.example",
      );
    }
    await user.click(screen.getByRole("button", { name: "登记连接" }));
    await waitFor(() =>
      expect(request).toHaveBeenCalledWith(
        "/connections",
        expect.anything(),
        expect.objectContaining({ method: "POST" }),
      ),
    );
    const createOptions = request.mock.calls.find(
      ([path]) => path === "/connections",
    )?.[2];
    expect(createOptions?.body).not.toHaveProperty("credential");
  },
);

it("未应用 JSON 时编辑提交入口拒绝写入", async () => {
  const request = vi.spyOn(api, "request");
  const user = userEvent.setup();
  render(
    <ConnectionEditor
      connection={{
        id: "source",
        name: "来源",
        kind: "sql",
        revision: 1,
        credential_generation: 1,
        enabled: true,
        config: { host: "db.example" },
      }}
      canManage
      onSaved={vi.fn()}
    />,
  );
  await user.click(screen.getByRole("button", { name: "高级公开配置" }));
  fireEvent.change(screen.getByRole("textbox", { name: "连接配置 JSON" }), {
    target: { value: '{"host":' },
  });
  const save = screen.getByRole("button", { name: "保存新修订" });
  expect(save).toBeDisabled();
  const form = save.closest("form");
  if (!form) throw new Error("缺少连接编辑表单");
  fireEvent.submit(form);
  expect(request).not.toHaveBeenCalled();
});

it.each([
  {
    source: "HTTP API",
    sourceField: "Base URL",
    sourceValue: "https://retained.example",
    target: "MySQL",
    applied: { host: "new-db.example" },
  },
  {
    source: "MySQL",
    sourceField: "主机",
    sourceValue: "retained-db.example",
    target: "HTTP API",
    applied: { base_url: "https://new.example" },
  },
])(
  "$source 草稿在 $target 应用 JSON 后切回仍保留",
  async ({ source, sourceField, sourceValue, target, applied }) => {
    const user = userEvent.setup();
    render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
    await user.click(screen.getByRole("combobox", { name: "类型" }));
    await user.click(screen.getByRole("option", { name: source }));
    await user.type(
      screen.getByRole("textbox", { name: sourceField }),
      sourceValue,
    );
    await user.click(screen.getByRole("combobox", { name: "类型" }));
    await user.click(screen.getByRole("option", { name: target }));
    await user.click(screen.getByRole("button", { name: "高级公开配置" }));
    fireEvent.change(screen.getByRole("textbox", { name: "连接配置 JSON" }), {
      target: { value: JSON.stringify(applied) },
    });
    await user.click(screen.getByRole("button", { name: "应用本地配置" }));
    expect(screen.getByRole("button", { name: "登记连接" })).toBeEnabled();
    await user.click(screen.getByRole("combobox", { name: "类型" }));
    await user.click(screen.getByRole("option", { name: source }));
    expect(screen.getByRole("textbox", { name: sourceField })).toHaveValue(
      sourceValue,
    );
  },
);

it("应用协议 JSON 可删除当前字段与未知扩展，但保留另一协议已知草稿", () => {
  expect(
    mergeConnectionConfigDraft(
      "http",
      {
        base_url: "https://old.example",
        write_timeout_seconds: 12,
        host: "retained-db.example",
        extension: { deleted: true },
      },
      { base_url: "https://new.example" },
    ),
  ).toEqual({
    host: "retained-db.example",
    base_url: "https://new.example",
  });
});
