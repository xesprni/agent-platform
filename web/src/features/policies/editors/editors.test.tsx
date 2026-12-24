import { chooseSelect } from "../../../test-support/select";
/** 表单交互验证领域草稿结果；真实 JDM/ZEN 渲染和服务端编译另行验收。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  bundleSchema,
  nodeConfigSchema,
  operationSchema,
  type PolicyBundle,
} from "../../../api/contracts";
import { api } from "../../../api/client";
import { appendConnectionNode } from "../workflow/resourceNodes";
import { NodeInspector } from "./NodeInspector";
import { SchemaFieldsEditor } from "./SchemaFieldsEditor";
import { MappingEditor } from "./MappingEditor";
import rulesetTemplate from "./ruleset-template.json";
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
function seed(): PolicyBundle {
  return bundleSchema.parse({
    schema_version: 2,
    graph: {
      nodes: [{ id: "data", kind: "data", config: {}, bindings: {} }],
      edges: [],
    },
    operations: {},
    rules: {},
    connections: {},
  });
}
function Editor({
  initial,
  changed,
  disabled = false,
}: {
  initial: PolicyBundle;
  changed: (value: PolicyBundle) => void;
  disabled?: boolean;
}) {
  const [bundle, setBundle] = useState(initial);
  return (
    <NodeInspector
      node={bundle.graph.nodes[0]}
      bundle={bundle}
      disabled={disabled}
      onChange={(value) => {
        setBundle(value);
        changed(value);
      }}
    />
  );
}
it("创建包内操作、固定公开连接修订并编辑 HTTP；快照不混入注册资源字段", async () => {
  const request = vi.spyOn(api, "request").mockResolvedValue({
    items: [
      {
        id: "http-source",
        name: "画像",
        kind: "http",
        revision: 3,
        config: { base_url: "https://example.test" },
        secret_ref: "secret-ref",
        enabled: true,
        has_credential: true,
      },
    ],
    total: 1,
  });
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<Editor initial={seed()} changed={changed} />);
  await user.click(screen.getByRole("tab", { name: "选择输入" }));
  await user.click(screen.getByRole("tab", { name: "执行配置" }));
  await user.type(
    screen.getByRole("textbox", { name: "新数据操作名称" }),
    "profile",
  );
  await user.click(screen.getByRole("button", { name: "创建操作" }));
  expect(request).not.toHaveBeenCalled();
  await user.click(screen.getByText("从登记连接添加固定快照"));
  await waitFor(() => expect(request).toHaveBeenCalled());
  await chooseSelect("登记连接当前修订", "画像 · http r3");
  await user.click(screen.getByRole("button", { name: "应用固定修订" }));
  expect(screen.getByText(/在“选择输入”中配置请求参数/)).toBeVisible();
  await chooseSelect("HTTP 方法", "POST");
  await user.type(
    screen.getByRole("textbox", { name: "HTTP 相对路径" }),
    "/profile",
  );
  const latest: PolicyBundle = changed.mock.lastCall?.[0];
  expect(latest.operations.profile).toMatchObject({
    connection_ref: "http-source@r3",
    method: "POST",
    path: "/profile",
    read_only: true,
  });
  expect(latest.connections["http-source@r3"]).toEqual({
    id: "http-source",
    revision: 3,
    kind: "http",
    config: { base_url: "https://example.test" },
    secret_ref: "secret-ref",
  });
  expect(latest.graph.nodes[0].config.operation_ref).toBe("profile");
});
it("修改 SQL、输出映射和质量时保留高级 schema 与未知操作字段", async () => {
  vi.spyOn(api, "request").mockResolvedValue({ items: [], total: 0 });
  const initial = seed();
  initial.graph.nodes[0].config.operation_ref = "query";
  initial.operations.query = {
    connection_ref: "sql",
    query: "SELECT 1",
    outputs: { total: "rows.0.total" },
    input_schema: {
      type: "object",
      additionalProperties: false,
      properties: { id: { type: "integer", minimum: 10 } },
    },
    future_note: { keep: true },
  };
  initial.connections.sql = {
    id: "sql",
    revision: 2,
    kind: "doris",
    config: { host: "localhost", database: "analytics" },
  };
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<Editor initial={initial} changed={changed} />);
  await user.type(
    screen.getByRole("textbox", { name: "参数化 SQL" }),
    " WHERE id = :id",
  );
  await user.clear(screen.getByRole("textbox", { name: "total · 响应路径" }));
  await user.type(
    screen.getByRole("textbox", { name: "total · 响应路径" }),
    "rows.0.count",
  );
  await user.click(screen.getAllByText("数据质量要求")[0]);
  await chooseSelect(
    screen.getAllByRole("combobox", { name: "节点必需性" })[0],
    "允许缺失：保留质量状态",
  );
  const latest: PolicyBundle = changed.mock.lastCall?.[0];
  expect(latest.operations.query).toMatchObject({
    query: "SELECT 1 WHERE id = :id",
    outputs: { total: "rows.0.count" },
    quality: { required: false },
    future_note: { keep: true },
    input_schema: initial.operations.query.input_schema,
  });
});
it("绑定新增重名不覆盖，编辑值立即汇入同一节点", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  render(
    <MappingEditor
      label="输入绑定"
      value={{ amount: "request.amount" }}
      valueLabel="路径"
      disabled={false}
      onChange={changed}
    />,
  );
  await user.type(
    screen.getByRole("textbox", { name: "输入绑定新字段" }),
    "amount",
  );
  await user.click(screen.getByRole("button", { name: "添加字段" }));
  expect(screen.getByText("此字段已存在，请直接编辑已有行。")).toBeVisible();
  expect(changed).not.toHaveBeenCalled();
});
it("Schema 类型编辑保留 minimum、additionalProperties 和未知关键字", async () => {
  const changed = vi.fn();
  const schema = {
    type: "object",
    properties: { count: { type: "integer", minimum: 1, description: "计数" } },
    additionalProperties: false,
    custom: { nested: true },
  };
  render(
    <SchemaFieldsEditor
      label="参数"
      value={schema}
      onChange={changed}
      disabled={false}
    />,
  );
  await userEvent.click(screen.getByText("参数"));
  await chooseSelect("参数 count 类型", "number");
  expect(changed).toHaveBeenCalledWith({
    ...schema,
    properties: { count: { ...schema.properties.count, type: "number" } },
  });
});
it("只读属性没有可提交控件，输出仅透传绑定而不展示无效表达式", async () => {
  const initial = seed();
  initial.graph.nodes[0].kind = "output";
  render(<Editor initial={initial} disabled changed={vi.fn()} />);
  await userEvent.click(screen.getByRole("tab", { name: "选择输入" }));
  expect(
    screen.queryByRole("region", { name: "输出表达式" }),
  ).not.toBeInTheDocument();
  expect(
    within(screen.getByRole("region", { name: "输入绑定" })).getByRole(
      "button",
      { name: "添加字段" },
    ),
  ).toBeDisabled();
});
it("边界解析拒绝错误类型/超预算/写操作，保留未识别字段用于明确诊断", () => {
  expect(
    operationSchema.safeParse({ connection_ref: "x", timeout_seconds: 301 })
      .success,
  ).toBe(false);
  expect(
    operationSchema.safeParse({ connection_ref: "x", read_only: false })
      .success,
  ).toBe(false);
  expect(
    nodeConfigSchema.safeParse({ expressions: { score: 10 } }).success,
  ).toBe(false);
  expect(
    nodeConfigSchema.parse({
      future: { nested: 1 },
      input_schema: { anyOf: [{ type: "null" }, { type: "string" }] },
    }),
  ).toEqual({
    future: { nested: 1 },
    input_schema: { anyOf: [{ type: "null" }, { type: "string" }] },
  });
});

it("已选数据库直接展示 SQL，折叠连接时保留共享警告和操作设置", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  const { bundle, id } = appendConnectionNode(seed(), {
    id: "analytics",
    kind: "doris",
    revision: 2,
    config: {},
    secret_ref: "test-ref",
  });
  bundle.graph.nodes[0].config.operation_ref = `${id}_query`;
  render(<Editor initial={bundle} changed={changed} />);
  const toggle = screen.getByRole("button", { name: "数据操作与连接" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByText(/2 个节点共用/)).toBeVisible();
  expect(screen.getByRole("textbox", { name: "参数化 SQL" })).toBeVisible();
  await user.click(toggle);
  expect(screen.getByRole("combobox", { name: "数据操作" })).toBeEnabled();
  expect(screen.getByRole("combobox", { name: "包内固定连接" })).toBeEnabled();
  await user.click(toggle);
  expect(screen.getByText(/2 个节点共用/)).toBeVisible();
  expect(changed).not.toHaveBeenCalled();
});

it("创建操作及折叠预算保留未应用绑定名与已编辑SQL，输入绑定先于输出映射", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  render(<Editor initial={seed()} changed={changed} />);
  await user.click(screen.getByRole("tab", { name: "选择输入" }));
  await user.type(
    screen.getByRole("textbox", { name: "输入绑定新字段" }),
    "account_id",
  );
  await user.click(screen.getByRole("tab", { name: "执行配置" }));
  await user.type(
    screen.getByRole("textbox", { name: "新数据操作名称" }),
    "query",
  );
  await user.click(screen.getByRole("button", { name: "创建操作" }));
  await user.click(screen.getByRole("tab", { name: "选择输入" }));
  const input = screen.getByRole("tabpanel", { name: "选择输入" });
  expect(input).toHaveTextContent("request.amount");
  expect(input).toHaveTextContent("nodes.source.score");
  expect(screen.getByRole("textbox", { name: "输入绑定新字段" })).toHaveValue(
    "account_id",
  );
  await user.click(screen.getByRole("tab", { name: "执行配置" }));
  expect(screen.getByText(/在“选择输入”中绑定同名字段/)).toBeVisible();
  await user.type(
    screen.getByRole("textbox", { name: "参数化 SQL" }),
    "SELECT score FROM accounts WHERE id = :account_id",
  );
  expect(
    screen.queryByRole("spinbutton", { name: "取数超时（秒）" }),
  ).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "取数预算与修订" }));
  await user.clear(screen.getByRole("spinbutton", { name: "最大返回行数" }));
  await user.type(
    screen.getByRole("spinbutton", { name: "最大返回行数" }),
    "20",
  );
  await user.click(screen.getByRole("button", { name: "取数预算与修订" }));
  await user.click(screen.getByRole("button", { name: "取数预算与修订" }));
  expect(screen.getByRole("spinbutton", { name: "最大返回行数" })).toHaveValue(
    20,
  );
  expect(screen.getByRole("textbox", { name: "参数化 SQL" })).toHaveValue(
    "SELECT score FROM accounts WHERE id = :account_id",
  );
  expect(
    screen
      .getByRole("region", { name: "输入绑定", hidden: true })
      .compareDocumentPosition(
        screen.getByRole("region", { name: "输出映射" }),
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it.each([
  ["agent", /使用 MCP 时请确认该 Agent 已获工具授权/],
  ["llm", /选择模型连接/],
  ["tool", /在“选择输入”中绑定参数/],
])("%s 直接说明所需配置，查看引导不改草稿", (kind, hint) => {
  vi.spyOn(api, "request").mockResolvedValue({ items: [], total: 0 });
  const initial = seed();
  initial.graph.nodes = [nodeConfigSeed(kind)];
  const changed = vi.fn();
  render(<Editor initial={initial} changed={changed} />);
  expect(within(screen.getByRole("tabpanel")).getByText(hint)).toBeVisible();
  expect(changed).not.toHaveBeenCalled();
});

it("分支汇合直接配置路径映射，省略空白的输入页并保留只读限制", async () => {
  const initial = seed();
  initial.graph.nodes = [nodeConfigSeed("merge")];
  const changed = vi.fn();
  render(<Editor initial={initial} disabled changed={changed} />);
  expect(screen.queryByRole("tab", { name: "选择输入" })).toBeNull();
  expect(screen.getByRole("tab", { name: "路径映射" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByRole("combobox", { name: "对应条件分支" })).toBeDisabled();
  expect(changed).not.toHaveBeenCalled();
});

it.each(["tool", "agent", "policy"])(
  "%s 节点可在真实属性面板配置输入映射",
  async (kind) => {
    vi.spyOn(api, "request").mockResolvedValue({ items: [], total: 0 });
    const initial = seed();
    initial.graph.nodes = [nodeConfigSeed(kind)];
    const changed = vi.fn();
    const user = userEvent.setup();
    render(<Editor initial={initial} changed={changed} />);
    await user.click(screen.getByRole("tab", { name: "选择输入" }));
    const mapping = screen.getByRole("region", { name: "输入绑定" });
    await user.type(
      within(mapping).getByRole("textbox", { name: "输入绑定新字段" }),
      "amount",
    );
    await user.click(within(mapping).getByRole("button", { name: "添加字段" }));
    await user.type(
      within(mapping).getByRole("textbox", { name: "amount · 来源路径" }),
      "request.amount",
    );
    expect(changed.mock.lastCall?.[0].graph.nodes[0].bindings.amount).toBe(
      "request.amount",
    );
  },
);
function nodeConfigSeed(kind: string) {
  return bundleSchema.parse({
    schema_version: 2,
    graph: {
      nodes: [
        {
          id: "step",
          kind,
          config: { output_schema: { type: "object" } },
          bindings: {},
        },
      ],
      edges: [],
    },
    operations: {},
    rules: {},
    connections: {},
  }).graph.nodes[0];
}

it("规则集从多个上游挑选字段，合成对象并保留同名来源", async () => {
  const initial = seed();
  initial.graph.nodes = [
    { id: "review", kind: "ruleset", config: {}, bindings: {} },
    {
      id: "first",
      kind: "context",
      bindings: { score: "request.score" },
      config: {
        output_schema: {
          type: "object",
          properties: { score: { type: "number" } },
        },
      },
    },
    {
      id: "second",
      kind: "context",
      bindings: { score: "request.second" },
      config: {
        output_schema: {
          type: "object",
          properties: { score: { type: "number" } },
        },
      },
    },
    {
      id: "third",
      kind: "context",
      bindings: { user: "request.user" },
      config: {
        output_schema: {
          type: "object",
          properties: {
            user: { type: "object", properties: { id: { type: "string" } } },
          },
        },
      },
    },
  ];
  initial.graph.edges = ["first", "second", "third"].map((source) => ({
    source,
    target: "review",
  }));
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<Editor initial={initial} changed={changed} />);
  await user.click(screen.getByRole("tab", { name: "选择输入" }));
  const composed = screen.getByRole("region", { name: "本节点输入" });
  expect(composed.querySelector("pre")).toHaveTextContent("{}");
  await user.click(
    screen.getByRole("button", { name: "查看 third 的输出格式" }),
  );
  expect(
    screen
      .getByRole("region", { name: "查看 third 的输出格式" })
      .querySelector("pre"),
  ).toHaveTextContent('"id"');
  for (const name of [
    "添加 first 的 score",
    "添加 second 的 score",
    "添加 third 的 user.id",
  ])
    await user.click(screen.getByRole("button", { name }));
  expect(changed.mock.lastCall?.[0].graph.nodes[0].bindings).toEqual({
    score: "nodes.first.score",
    second_score: "nodes.second.score",
    id: "nodes.third.user.id",
  });
  expect(composed.querySelector("pre")).toHaveTextContent(
    "nodes.third.user.id",
  );
  await user.click(
    within(composed).getByRole("button", { name: "调整字段名与来源" }),
  );
  const field = screen.getByRole("textbox", { name: "score · 目标字段" });
  await user.clear(field);
  await user.type(field, "amount{Enter}");
  await user.click(
    screen.getByRole("button", { name: "删除输入绑定 second_score" }),
  );
  expect(changed.mock.lastCall?.[0].graph.nodes[0].bindings).toEqual({
    amount: "nodes.first.score",
    id: "nodes.third.user.id",
  });
});

it("已有整对象继承由用户显式切换为字段合成", async () => {
  const initial = seed();
  initial.graph.nodes = [
    {
      id: "review",
      kind: "ruleset",
      bindings: { retired: "nodes.retired.amount" },
      config: {
        inherit_input_from: "previous",
        input_schema: { required: ["amount"] },
      },
    },
    {
      id: "previous",
      kind: "context",
      config: {},
      bindings: { amount: "request.amount" },
    },
  ];
  initial.graph.edges = [{ source: "previous", target: "review" }];
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<Editor initial={initial} changed={changed} />);
  await user.click(screen.getByRole("tab", { name: "选择输入" }));
  expect(screen.getByText("完整继承 previous 的输出对象")).toBeVisible();
  expect(changed).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "改为字段合成" }));
  await user.click(
    screen.getByRole("button", { name: "添加 previous 的 amount" }),
  );
  expect(changed.mock.lastCall?.[0].graph.nodes[0]).toMatchObject({
    config: {
      inherit_input_from: null,
      input_schema: { type: "object", properties: {} },
    },
    bindings: { amount: "nodes.previous.amount" },
  });
});

it("规则集可选填输出字段，调试模板只填空白样例并保留手动修改", async () => {
  const initial = seed();
  initial.rules["amount.json"] = rulesetTemplate;
  initial.graph.nodes = [
    {
      id: "amount_check",
      kind: "ruleset",
      bindings: { amount: "request.amount" },
      config: {
        rule_ref: "amount.json",
        input_schema: {
          type: "object",
          properties: { amount: { type: "number" } },
        },
      },
    },
  ];
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<Editor initial={initial} changed={changed} />);
  await user.click(screen.getByRole("tab", { name: "输出格式" }));
  await user.click(screen.getByRole("button", { name: "按规则填入字段" }));
  expect(screen.getByLabelText("输出 JSON Schema")).toHaveValue(
    JSON.stringify(
      {
        type: "object",
        properties: { decision: {} },
      },
      null,
      2,
    ),
  );
  expect(screen.queryByRole("button", { name: "按规则填入字段" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "下一步 · 调试与模拟" }));
  const fill = screen.getByRole("button", { name: "填入输入模板" });
  await user.click(fill);
  const sample = screen.getByLabelText("模拟输入 JSON");
  expect(sample).toHaveValue(JSON.stringify({ amount: 0 }, null, 2));
  fireEvent.change(sample, { target: { value: '{"amount":1200}' } });
  await user.click(screen.getByRole("button", { name: "上一步" }));
  await user.click(screen.getByRole("button", { name: "下一步 · 调试与模拟" }));
  expect(fill).toBeDisabled();
  expect(sample).toHaveValue('{"amount":1200}');
  expect(changed).toHaveBeenCalledTimes(1);
});

it("规则集输出自动更新本地草稿，保留无效原文且可格式化", async () => {
  const initial = seed();
  initial.graph.nodes = [nodeConfigSeed("ruleset")];
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<Editor initial={initial} changed={changed} />);
  await user.click(screen.getByRole("tab", { name: "输出格式" }));
  const panel = within(screen.getByRole("tabpanel", { name: "输出格式" }));
  const editor = panel.getByRole("textbox", { name: "输出 JSON Schema" });
  expect(
    panel.queryByRole("button", { name: "应用本地配置" }),
  ).not.toBeInTheDocument();

  fireEvent.change(editor, { target: { value: '{"type":' } });
  expect(editor).toHaveValue('{"type":');
  expect(panel.getByRole("alert")).toHaveTextContent("请输入有效 JSON 对象");
  expect(changed).not.toHaveBeenCalled();

  const valid = { type: "object", required: ["decision"] };
  fireEvent.change(editor, { target: { value: JSON.stringify(valid) } });
  expect(
    changed.mock.lastCall?.[0].graph.nodes[0].config.output_schema,
  ).toEqual(valid);
  expect(editor).toHaveValue(JSON.stringify(valid));
  expect(panel.queryByRole("alert")).not.toBeInTheDocument();
  await user.click(panel.getByRole("button", { name: "格式化" }));
  expect(editor).toHaveValue(JSON.stringify(valid, null, 2));
  expect(changed).toHaveBeenCalledTimes(1);
});
