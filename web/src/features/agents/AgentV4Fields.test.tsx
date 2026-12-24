import { chooseSelect, findSelectOption } from "../../test-support/select";
/** v4表单针对真实用户动作验证边界；替身目录不作为远端执行或数据库证据。 */
import { useState } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { AgentMemoryFields } from "./AgentMemoryFields";
import { AgentExecutionFields } from "./AgentExecutionFields";
import { AgentToolFields } from "./AgentToolFields";
import { AgentRuntimePreview } from "./AgentRuntimePreview";
import { AgentPreviewDrawer } from "./AgentPreviewDrawer";
import { MCPBindings } from "./MCPBindings";
import { DorisBindings } from "./DorisBindings";
import { AgentBasicFields } from "./AgentBasicFields";
import { AgentModelFields } from "./AgentModelFields";
import {
  agentConfigSchema,
  defaultConfig,
  type AgentConfig,
  type AgentConfigFieldsProps,
} from "./types";
import type { RuntimePreview } from "./toolContracts";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const changed = vi.fn();
function Harness({
  component: Component,
  initial = defaultConfig(),
  disabled = false,
}: {
  component: React.ComponentType<AgentConfigFieldsProps>;
  initial?: AgentConfig;
  disabled?: boolean;
}) {
  const [config, setConfig] = useState(initial);
  return (
    <fieldset disabled={disabled}>
      <Component
        config={config}
        onChange={(value) => {
          changed(value);
          setConfig(value);
        }}
      />
    </fieldset>
  );
}
function preview(): RuntimePreview {
  return {
    profile_id: "profile",
    revision: 3,
    schema_version: 4,
    skills: [],
    skill_budget: {
      file_count: 3,
      state_bytes: 2048,
      state_limit_bytes: 1048576,
      remaining_initial_state_bytes: 1046528,
    },
    mcp_connections: [],
    issues: [],
    workspace: { mode: "thread_draft" },
    memory: {
      context_scope: "thread",
      cross_thread: false,
      experience_namespace: "v4",
      imports_legacy_experience: false,
      retention_days: 30,
    },
    interrupts: {
      forced_builtin: [],
      all_mcp_forced: true,
      additional_builtin: [],
    },
    notice: "预览不会发布",
  };
}
const tools = {
  items: ["rules.list", "rules.publish"].map((name) => ({
    name,
    wire_name: name.replace(".", "_"),
    description: `${name}说明`,
    input_schema: {},
    required_permissions: ["policy.read"],
    available: true,
    forced_interrupt: name === "rules.publish",
    analysis_allowed: name !== "rules.publish",
    side_effect: name === "rules.publish",
    family: "rules",
  })),
};
it("最新配置完整保留固定依赖，缺标记和旧结构明确拒绝", () => {
  const fresh = defaultConfig();
  fresh.skills = [{ skill_id: "fixed", revision: 2, enabled: true }];
  expect(agentConfigSchema.parse(fresh)).toEqual(fresh);
  for (const schema_version of [undefined, 1, 2, 3])
    expect(
      agentConfigSchema.safeParse({ ...fresh, schema_version }).success,
    ).toBe(false);
  expect(
    agentConfigSchema.safeParse({ ...fresh, workspace: undefined }).success,
  ).toBe(false);
  expect(
    agentConfigSchema.safeParse({
      ...fresh,
      tools: {
        builtin: [],
        mcp_connection_ids: ["mcp"],
        doris_connections: [],
      },
    }).success,
  ).toBe(false);
});
it("会话复用关闭同时收紧v4经验，工作区只读保留其他配置；禁用表单无写入", async () => {
  changed.mockClear();
  const initial = defaultConfig();
  initial.memory.cross_thread = true;
  render(<Harness component={AgentMemoryFields} initial={initial} />);
  await userEvent.click(screen.getByLabelText("复用同会话上下文和工作区"));
  expect(screen.getByLabelText("读取并记录同身份跨会话经验")).toBeDisabled();
  expect(screen.getByLabelText("读取并记录同身份跨会话经验")).not.toBeChecked();
  await chooseSelect(screen.getByLabelText("工作区模式"), /^只读/);
  expect(changed.mock.lastCall?.[0]).toMatchObject({
    schema_version: 4,
    workspace: { mode: "read_only" },
    memory: { enabled: false, cross_thread: false },
  });
  cleanup();
  changed.mockClear();
  render(<Harness component={AgentMemoryFields} disabled />);
  await userEvent.click(screen.getByLabelText("复用同会话上下文和工作区"));
  expect(changed).not.toHaveBeenCalled();
});
it("强制发布中断不可取消，可选中断只来自所选工具；资源分页保留页外授权", async () => {
  changed.mockClear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("agent-tools")
          ? tools
          : {
              items: [
                {
                  id: url.includes("offset=25") ? "next" : "first",
                  name: "目录资源",
                },
              ],
              total: 26,
            },
      ),
    ),
  );
  const config = defaultConfig();
  config.tools.builtin = ["rules.list", "rules.publish"];
  config.permissions.connection_ids = ["off-page"];
  render(<Harness component={AgentExecutionFields} initial={config} />);
  expect(await screen.findByLabelText("rules.publish（强制）")).toBeDisabled();
  expect(screen.getByLabelText("rules.publish（强制）")).toBeChecked();
  await userEvent.click(screen.getByLabelText("rules.list（可选）"));
  expect(changed.mock.lastCall?.[0].execution.interrupt_tools).toEqual([
    "rules.list",
  ]);
  const connectionRegion = within(
    screen.getByRole("region", { name: "连接权限" }),
  );
  await userEvent.click(
    connectionRegion.getByRole("button", { name: "下一页" }),
  );
  await waitFor(() =>
    expect(connectionRegion.getByLabelText(/off-page/)).toBeChecked(),
  );
  expect(changed.mock.lastCall?.[0].permissions.connection_ids).toEqual([
    "off-page",
  ]);
});
it("移除内置工具时需确认一并移除中断；取消保留两者", async () => {
  changed.mockClear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("agent-tools") ? tools : { items: [], total: 0 },
      ),
    ),
  );
  const initial = defaultConfig();
  initial.tools.builtin = ["rules.list"];
  initial.execution.interrupt_tools = ["rules.list"];
  render(<Harness component={AgentToolFields} initial={initial} />);
  await userEvent.click(
    await screen.findByRole("checkbox", { name: "rules.list" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.getByRole("checkbox", { name: "rules.list" })).toBeChecked();
  await userEvent.click(screen.getByRole("checkbox", { name: "rules.list" }));
  await userEvent.click(
    screen.getByRole("button", { name: "移除工具与中断设置" }),
  );
  expect(changed.mock.lastCall?.[0].tools.builtin).toEqual([]);
  expect(changed.mock.lastCall?.[0].execution.interrupt_tools).toEqual([]);
});
it("MCP登记目录分页保留选中子集、空白名单不授权且超时有结构字段", async () => {
  changed.mockClear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("/catalog")
          ? {
              asset_id: "mcp",
              revision: 2,
              digest: "fixed",
              transport: "streamable_http",
              enabled: true,
              has_credential: true,
              schema_discovery: "runtime",
              items: [
                {
                  name: url.includes("offset=25")
                    ? "second_tool"
                    : "first_tool",
                },
              ],
              total: 26,
            }
          : {
              default_mcp: "grafana-mcp",
              items: [
                { id: "mcp", name: "知识库", revision: 2, enabled: true },
              ],
              total: 1,
            },
      ),
    ),
  );
  render(<Harness component={MCPBindings} />);
  await findSelectOption("选择已登记 MCP 连接", "知识库");
  expect(screen.getByText("grafana-mcp")).toBeVisible();
  expect(changed).not.toHaveBeenCalled();
  await chooseSelect(
    screen.getByLabelText("选择已登记 MCP 连接"),
    /^(知识库|已登记服务)$/,
  );
  await userEvent.click(screen.getByRole("button", { name: "添加 MCP 连接" }));
  await screen.findByText("未选工具，此绑定不授予任何 MCP 能力。");
  await userEvent.click(await screen.findByLabelText("first_tool"));
  const binding = within(screen.getByRole("region", { name: "MCP mcp" }));
  await userEvent.click(binding.getByRole("button", { name: "下一页" }));
  await screen.findByLabelText("second_tool");
  expect(screen.getByLabelText(/first_tool（已选择/)).toBeChecked();
  fireEvent.change(screen.getByLabelText("MCP 单次工具超时（秒）"), {
    target: { value: "45" },
  });
  expect(changed.mock.lastCall?.[0].tools.mcp_connections).toEqual([
    {
      connection_id: "mcp",
      allowed_tools: ["first_tool"],
      timeout_seconds: 45,
    },
  ]);
});
it("Doris固定修订显式切换重选库表，列只展示且统一加入连接权限", async () => {
  changed.mockClear();
  const requested: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      requested.push(url);
      return Response.json(
        url.includes("/revisions")
          ? { items: [{ revision: 2 }, { revision: 1 }], total: 2 }
          : {
              items: [
                {
                  connection_id: "doris",
                  name: "风险分析库",
                  revision: url.includes("revision=1") ? 1 : 2,
                  enabled: true,
                  deleted: false,
                  catalog: "internal",
                  database: url.includes("revision=1") ? "old_db" : "review",
                  tables: { orders: ["id", "amount"] },
                  can_analyze: true,
                },
              ],
              total: 1,
            },
      );
    }),
  );
  render(<Harness component={DorisBindings} />);
  await findSelectOption(
    "选择已授权 Doris 连接",
    "风险分析库 · Doris（版本未声明） · review · r2",
  );
  await chooseSelect(
    screen.getByLabelText("选择已授权 Doris 连接"),
    "风险分析库 · Doris（版本未声明） · review · r2",
  );
  await userEvent.click(
    screen.getByRole("button", { name: "添加 Doris 绑定" }),
  );
  await userEvent.click(await screen.findByLabelText("orders"));
  expect(changed.mock.lastCall?.[0].permissions.connection_ids).toEqual([
    "doris",
  ]);
  expect(screen.getByText("授权列：id、amount")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "更换连接修订" }));
  await findSelectOption("Doris 固定连接修订", "r1");
  await chooseSelect(
    screen.getByLabelText("Doris 固定连接修订"),
    /^r1(?: ·|（|$)/,
  );
  await findSelectOption("Doris 数据库", "old_db");
  expect(changed.mock.lastCall?.[0].tools.doris_connections[0]).toMatchObject({
    revision: 1,
    database: "",
    tables: [],
  });
  expect(
    requested.some((url) => url.includes("connection_id=doris&revision=1")),
  ).toBe(true);
});
it("运行预览绑定CAS和配置指纹，迟到响应不展示或批准新配置", async () => {
  let resolve: (response: Response) => void = () => undefined;
  const fetcher = vi.fn((url: string, options: RequestInit) => {
    void url;
    void options;
    return new Promise<Response>((done) => {
      resolve = done;
    });
  });
  vi.stubGlobal("fetch", fetcher);
  const validated = vi.fn();
  const initial = defaultConfig();
  const { rerender } = render(
    <AgentRuntimePreview
      profileId="profile"
      revision={3}
      config={initial}
      onValidated={validated}
    />,
  );
  await waitFor(() => expect(fetcher).toHaveBeenCalledOnce());
  expect(
    JSON.parse(String(fetcher.mock.calls[0]?.[1]?.body ?? "{}")),
  ).toMatchObject({
    expected_revision: 3,
  });
  rerender(
    <AgentRuntimePreview
      profileId="profile"
      revision={4}
      config={initial}
      onValidated={validated}
    />,
  );
  await act(async () => resolve(Response.json(preview())));
  expect(screen.queryByText("预览不会发布")).not.toBeInTheDocument();
  expect(validated.mock.calls.filter(([value]) => value)).toHaveLength(0);
});
it("打开抽屉立即读取预览，关闭重新打开会重新读取", async () => {
  const fetcher = vi.fn(async () => Response.json(preview()));
  vi.stubGlobal("fetch", fetcher);
  render(
    <AgentPreviewDrawer
      kind="runtime"
      profileId="profile"
      revision={3}
      config={defaultConfig()}
    />,
  );
  expect(fetcher).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "运行配置预览" }));
  await screen.findByText(/未发现依赖问题/);
  expect(screen.getByText(/3 个文件 · 初始占用 2 KiB \/ 1 MiB/)).toBeVisible();
  expect(
    screen.getByRole("button", { name: "了解技能文件预算" }),
  ).toBeVisible();
  expect(fetcher).toHaveBeenCalledOnce();
  expect(
    screen.queryByRole("button", { name: "预览运行配置" }),
  ).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "关闭侧栏" }));
  await userEvent.click(screen.getByRole("button", { name: "运行配置预览" }));
  await screen.findByText(/未发现依赖问题/);
  expect(fetcher).toHaveBeenCalledTimes(2);
});
it("预览读取失败保留重试入口，重试只执行预览请求", async () => {
  const fetcher = vi
    .fn()
    .mockRejectedValueOnce(new Error("读取失败"))
    .mockResolvedValue(Response.json(preview()));
  vi.stubGlobal("fetch", fetcher);
  render(
    <AgentRuntimePreview
      profileId="profile"
      revision={3}
      config={defaultConfig()}
    />,
  );
  await screen.findByText("读取失败");
  await userEvent.click(screen.getByRole("button", { name: "重试" }));
  await screen.findByText(/未发现依赖问题/);
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(
    fetcher.mock.calls.every(([url]) =>
      String(url).endsWith("/runtime-preview"),
    ),
  ).toBe(true);
});
it.each([{ profile_id: "other" }, { revision: 4 }])(
  "运行预览拒绝别的对象或修订响应 %j",
  async (wrong) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ ...preview(), ...wrong })),
    );
    const validated = vi.fn();
    render(
      <AgentRuntimePreview
        profileId="profile"
        revision={3}
        config={defaultConfig()}
        onValidated={validated}
      />,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "服务端响应与接口契约不一致",
    );
    expect(screen.queryByText(/未发现依赖问题/)).not.toBeInTheDocument();
    expect(validated.mock.calls.filter(([value]) => value)).toHaveLength(0);
  },
);
it("v4基本编辑不降级，请求预算继续可编辑", async () => {
  const onChange = vi.fn();
  render(
    <AgentBasicFields
      config={defaultConfig()}
      disabled={false}
      visibility="tenant"
      onChange={onChange}
      onVisibilityChange={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("业务分类"), {
    target: { value: "v4.scene" },
  });
  expect(onChange.mock.lastCall?.[0].schema_version).toBe(4);
  cleanup();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ items: [], total: 0 })),
  );
  render(<AgentModelFields config={defaultConfig()} onChange={vi.fn()} />);
  expect(screen.getByText("不设单次时限，仍受整轮运行预算和主动取消控制。")).toBeInTheDocument();
});
it("运行预览依赖问题明确展示，禁用后撤销当前验证许可", async () => {
  const response = preview();
  response.default_mcp = "grafana-mcp";
  response.issues = [
    { resource_id: "mcp", code: "ASSET_DISABLED", message: "绑定连接已经停用" },
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(response)),
  );
  const validated = vi.fn();
  const view = render(
    <AgentRuntimePreview
      profileId="profile"
      revision={3}
      config={defaultConfig()}
      onValidated={validated}
    />,
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "绑定连接已经停用",
  );
  expect(screen.getByText("grafana-mcp")).toBeVisible();
  expect(validated.mock.calls.filter(([value]) => value)).toHaveLength(0);
  view.rerender(
    <AgentRuntimePreview
      profileId="profile"
      revision={3}
      config={defaultConfig()}
      disabled
      onValidated={validated}
    />,
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
it("MCP目录迟到页不会覆盖当前页，也不自动清空已绑定子集", async () => {
  let resolve: (response: Response) => void = () => undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      if (!url.includes("/catalog"))
        return Promise.resolve(Response.json({ items: [], total: 0 }));
      if (url.includes("offset=0"))
        return Promise.resolve(
          Response.json({
            asset_id: "mcp",
            revision: 2,
            digest: "fixed",
            transport: "sse",
            enabled: true,
            has_credential: false,
            schema_discovery: "runtime",
            items: [{ name: "first" }],
            total: 26,
          }),
        );
      return new Promise<Response>((done) => {
        resolve = done;
      });
    }),
  );
  const initial = defaultConfig();
  initial.tools = {
    builtin: [],
    doris_connections: [],
    mcp_connections: [
      {
        connection_id: "mcp",
        allowed_tools: ["retained"],
        timeout_seconds: 30,
      },
    ],
  };
  render(<Harness component={MCPBindings} initial={initial} />);
  const binding = within(screen.getByRole("region", { name: "MCP mcp" }));
  await binding.findByLabelText("first");
  await userEvent.click(binding.getByRole("button", { name: "下一页" }));
  cleanup();
  await act(async () => resolve(Response.json({ unexpected: "late" })));
  // 卸载取消查询；迟到且不匹配契约的响应也不能修改父级草稿。
  expect(screen.queryByText("late")).not.toBeInTheDocument();
});

it("MCP目录不能把另一连接的工具混入当前绑定，停用时仍可显式收权", async () => {
  changed.mockClear();
  const initial = defaultConfig();
  initial.tools = {
    builtin: [],
    doris_connections: [],
    mcp_connections: [
      {
        connection_id: "mcp",
        allowed_tools: ["retained"],
        timeout_seconds: 30,
      },
    ],
  };
  let identity = "other";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("/catalog")
          ? {
              asset_id: identity,
              revision: 2,
              digest: "fixed",
              transport: "sse",
              enabled: false,
              has_credential: false,
              schema_discovery: "runtime",
              items: [{ name: "retained" }, { name: "new_tool" }],
              total: 2,
            }
          : { items: [], total: 0 },
      ),
    ),
  );
  render(<Harness component={MCPBindings} initial={initial} />);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "服务端响应与接口契约不一致",
  );
  expect(screen.queryByLabelText("new_tool")).not.toBeInTheDocument();
  expect(screen.getByLabelText(/retained（已选择/)).toBeChecked();
  identity = "mcp";
  await userEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(await screen.findByLabelText("new_tool")).toBeDisabled();
  expect(screen.getByLabelText("retained")).not.toBeDisabled();
  await userEvent.click(screen.getByLabelText("retained"));
  expect(
    changed.mock.lastCall?.[0].tools.mcp_connections[0].allowed_tools,
  ).toEqual([]);
});

it.each([{ connection_id: "other" }, { revision: 3 }])(
  "Doris拒绝不同连接或修订的授权投影 %j",
  async (wrong) => {
    changed.mockClear();
    const initial = defaultConfig();
    initial.permissions.connection_ids = ["doris"];
    initial.tools.doris_connections = [
      {
        connection_id: "doris",
        revision: 2,
        catalog: "internal",
        database: "review",
        tables: ["retained"],
        max_rows: 100,
        timeout_ms: 10000,
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        Response.json({
          items: url.includes("connection_id=")
            ? [
                {
                  connection_id: "doris",
                  name: "错误投影",
                  revision: 2,
                  enabled: true,
                  deleted: false,
                  catalog: "internal",
                  database: "other_db",
                  tables: { unexpected: ["id"] },
                  can_analyze: true,
                  ...wrong,
                },
              ]
            : [],
          total: url.includes("connection_id=") ? 1 : 0,
        }),
      ),
    );
    render(<Harness component={DorisBindings} initial={initial} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "服务端响应与接口契约不一致",
    );
    expect(screen.queryByLabelText("unexpected")).not.toBeInTheDocument();
    expect(screen.getByLabelText(/retained（已绑定/)).toBeChecked();
    expect(changed).not.toHaveBeenCalled();
  },
);

it("新建不设模型或运行时限，旧单次时限需明确取消，总时限可留空", async () => {
  changed.mockClear();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ items: [], total: 0 })));
  const initial = defaultConfig();
  expect(initial.model.request_timeout_seconds).toBeNull();
  expect(initial.execution.timeout_seconds).toBeNull();
  initial.model.request_timeout_seconds = 30;
  render(<Harness component={AgentModelFields} initial={initial} />);
  await userEvent.click(screen.getByRole("button", { name: "请求时限与重试" }));
  expect(screen.getByText("当前修订保留每次 30 秒的时限。")).toBeInTheDocument();
  expect(changed).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "取消单次时限" }));
  expect(changed.mock.lastCall?.[0].model.request_timeout_seconds).toBeNull();
  expect(screen.queryByRole("button", { name: "取消单次时限" })).not.toBeInTheDocument();
  cleanup();
  render(<Harness component={AgentExecutionFields} />);
  const total = screen.getByLabelText("单次运行总时限（秒）");
  expect(total).toHaveValue(null);
  fireEvent.change(total, { target: { value: "90" } });
  expect(changed.mock.lastCall?.[0].execution.timeout_seconds).toBe(90);
  fireEvent.change(total, { target: { value: "" } });
  expect(changed.mock.lastCall?.[0].execution.timeout_seconds).toBeNull();
  expect(agentConfigSchema.parse(changed.mock.lastCall?.[0]).execution.timeout_seconds).toBeNull();
});
