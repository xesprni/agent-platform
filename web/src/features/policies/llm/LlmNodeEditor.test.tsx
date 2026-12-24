/** 通过真实控件验证固定版本、能力提示、工具资格和未应用 JSON 的保护。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup,
  fireEvent,
  screen,
  within } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { chooseSelect } from "../../../test-support/select";
import { bundleSchema, type PolicyBundle } from "../../../api/contracts";
import { defaultLlmConfig } from "../../../api/llmContracts";
import { PolicyDraftInputs } from "../PolicyDraftInputs";
import { LlmNodeEditor } from "./LlmNodeEditor";
const digest = "a".repeat(64);
function initialBundle(): PolicyBundle {
  return bundleSchema.parse({
    schema_version: 2,
    graph: {
      nodes: [
        {
          id: "llm",
          kind: "llm",
          config: {
            llm: {
              ...defaultLlmConfig(),
              model_ref: "fixed",
              model_id: "reasoner",
            },
          },
          bindings: { amount: "request.amount" },
        },
      ],
      edges: [],
    },
    rules: {},
    operations: {},
    connections: {},
    model_bindings: {
      fixed: {
        asset_id: "model",
        revision: 2,
        digest,
        config: {
          model_ids: ["reasoner"],
          capabilities: { structured_output: false },
        },
      },
    },
  });
}
function mount(
  initial = initialBundle(),
  disabled = false,
  preferSkill = false,
) {
  let current = initial;
  function Harness() {
    const [bundle, setBundle] = useState(initial);
    current = bundle;
    const node = bundle.graph.nodes[0];
    return (
      <PolicyDraftInputs>
        <LlmNodeEditor
          preferSkill={preferSkill}
          node={node}
          bundle={bundle}
          onChange={setBundle}
          disabled={disabled}
          inputBindings={<p>输入映射</p>}
        />
      </PolicyDraftInputs>
    );
  }
  render(<Harness />);
  return () => current;
}
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("Skill 快捷入口直接选择技能，未绑定前可以取消，未提供资源时说明下一步", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.includes("/versions/"))
        return Response.json({
          asset_id: "s",
          revision: 2,
          digest,
          created_at: "2026-12-17",
          config: { content: "# 订单说明", files: [] },
        });
      if (url.includes("/skills"))
        return Response.json({
          items: [{ id: "s", name: "订单说明", revision: 2, enabled: true }],
          total: 1,
        });
      return Response.json({ items: [], total: 0 });
    }),
  );
  const original = initialBundle();
  original.graph.nodes[0].config.llm = defaultLlmConfig();
  const read = mount(original, false, true);
  expect(
    await screen.findByText(/在“大模型管理”中创建或启用模型连接/),
  ).toBeVisible();
  expect(screen.queryByRole("combobox", { name: "模型 ID" })).toBeNull();
  expect(screen.queryByRole("textbox", { name: "系统提示词" })).toBeNull();
  await chooseSelect("选择 Skill", "订单说明");
  await screen.findByText(/查看待绑定完整快照/);
  expect(read()).toBe(original);
  await userEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(read()).toBe(original);
  await chooseSelect("选择 Skill", "订单说明");
  await screen.findByText(/查看待绑定完整快照/);
  await userEvent.click(
    screen.getByRole("button", { name: "添加 Skill 修订" }),
  );
  expect(read().graph.nodes[0].config.llm?.skills).toEqual(["skill_s_r2"]);
  expect(read().skill_bindings?.skill_s_r2.revision).toBe(2);
});

it("可用真实绑定名替换选中的占位符，保留模板其他部分", async () => {
  const read = mount();
  const template = screen.getByRole("textbox", { name: "任务模板" });
  fireEvent.change(template, { target: { value: "请检查{input}。" } });
  if (!(template instanceof HTMLTextAreaElement))
    throw new Error("缺少模板输入框");
  template.setSelectionRange(3, 10);
  await chooseSelect("插入输入字段", "{amount}");
  expect(read().graph.nodes[0].config.llm?.task_template).toBe(
    "请检查{amount}。",
  );
  expect(template).toHaveFocus();
});

it("输出模式显示能力错误，未应用原文取消切换后保留，已应用 schema 切回仍保留", async () => {
  const read = mount();
  await chooseSelect("输出模式", "JSON Schema");
  expect(screen.getByText(/尚未声明支持 JSON Schema/)).toBeVisible();
  const schema = screen.getByLabelText("LLM 输出 JSON Schema");
  fireEvent.change(schema, {
    target: {
      value: '{"type":"object","properties":{"score":{"type":"number"}}}',
    },
  });
  await chooseSelect("输出模式", "文本");
  await userEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(schema).toHaveValue(
    '{"type":"object","properties":{"score":{"type":"number"}}}',
  );
  await userEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(read().graph.nodes[0].config.output_schema).toMatchObject({
    properties: { score: { type: "number" } },
  });
  await chooseSelect("输出模式", "文本");
  expect(read().graph.nodes[0].config.output_schema).toEqual({});
  await chooseSelect("输出模式", "JSON Schema");
  expect(read().graph.nodes[0].config.output_schema).toMatchObject({
    properties: { score: { type: "number" } },
  });
});
it("工具首次展开才请求，拒绝审批工具，收起保留选择，页外已选仍可移除", async () => {
  const fetch = vi.fn(async () =>
    Response.json({
      default_mcp: "grafana-mcp",
      items: [
        {
          name: "policy.read",
          description: "读取策略",
          permissions: [],
          side_effect: false,
          available: true,
          unavailable_reason: null,
          input_schema: {},
        },
        {
          name: "approval.required",
          description: "需要审批",
          permissions: [],
          side_effect: true,
          available: false,
          unavailable_reason: "此工具强制审批",
          input_schema: {},
        },
      ],
      total: 2,
      offset: 0,
      limit: 25,
    }),
  );
  vi.stubGlobal("fetch", fetch);
  const initial = initialBundle();
  const llm = initial.graph.nodes[0].config.llm;
  if (!llm) throw new Error("缺少测试节点");
  llm.tools.builtin = ["gone.tool"];
  const read = mount(initial);
  expect(fetch).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "工具 · 1 项" }));
  const readTool = await screen.findByRole("checkbox", { name: "policy.read" });
  expect(screen.getByText("grafana-mcp")).toBeVisible();
  expect(
    screen.getByRole("checkbox", { name: "approval.required · 可写入" }),
  ).toBeDisabled();
  expect(screen.getByText("此工具强制审批")).toBeVisible();
  await userEvent.click(readTool);
  expect(read().graph.nodes[0].config.llm?.tools.builtin).toEqual([
    "gone.tool",
    "policy.read",
  ]);
  await userEvent.click(screen.getByRole("button", { name: "工具 · 2 项" }));
  await userEvent.click(screen.getByRole("button", { name: "工具 · 2 项" }));
  expect(screen.getByRole("checkbox", { name: "policy.read" })).toBeChecked();
  await userEvent.click(screen.getByRole("button", { name: "移除 gone.tool" }));
  expect(read().graph.nodes[0].config.llm?.tools.builtin).toEqual([
    "policy.read",
  ]);
});
it("显式固定模型旧修订，模型变化不改原有共享绑定", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.includes("version-options"))
        return Response.json({
          items: [
            { revision: 1, digest, created_at: "2026-11-03" },
            { revision: 3, digest, created_at: "2026-11-03" },
          ],
          total: 2,
        });
      if (url.includes("/versions/")) {
        const revision = Number(url.split("/").at(-1));
        return Response.json({
          asset_id: "new-model",
          revision,
          digest,
          created_at: "2026-11-03",
          config: {
            model_ids: ["stable"],
            capabilities: { structured_output: true },
          },
        });
      }
      return Response.json({
        items: [
          { id: "new-model", name: "审核模型", revision: 3, enabled: true },
        ],
        total: 1,
      });
    }),
  );
  const read = mount();
  await userEvent.click(
    screen.getByRole("button", { name: "更换模型连接或修订" }),
  );
  await chooseSelect("选择模型连接", "审核模型");
  await userEvent.click(
    screen.getByRole("button", { name: "更换模型连接版本" }),
  );
  await chooseSelect("模型连接修订", /r1 ·/);
  await screen.findByText(/固定 r1 · 将使用 stable/);
  await userEvent.click(screen.getByRole("button", { name: "绑定模型修订" }));
  expect(screen.getByRole("combobox", { name: "模型 ID" })).toHaveTextContent(
    "stable",
  );
  expect(read().graph.nodes[0].config.llm).toMatchObject({
    model_ref: "model_new-model_r1",
    model_id: "stable",
  });
  expect(read().model_bindings?.fixed.revision).toBe(2);
  expect(read().model_bindings?.["model_new-model_r1"]).toEqual({
    asset_id: "new-model",
    revision: 1,
    digest,
    config: {
      model_ids: ["stable"],
      capabilities: { structured_output: true },
    },
  });
});
it("固定 Skill 有序且只读预览完整文件包，移除不删除其他节点可共享的快照", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ items: [], total: 0 })),
  );
  const initial = initialBundle();
  const llm = initial.graph.nodes[0].config.llm;
  if (!llm) throw new Error("缺少测试节点");
  llm.skills = ["first", "second"];
  initial.skill_bindings = {
    first: {
      asset_id: "skill-a",
      revision: 1,
      digest,
      config: {
        content: "# 审核步骤",
        files: [{ path: "references/check.md", content: "完整附件" }],
      },
    },
    second: {
      asset_id: "skill-b",
      revision: 2,
      digest,
      config: { content: "# 结论", files: [] },
    },
  };
  const read = mount(initial);
  await userEvent.click(
    screen.getByRole("button", { name: "Skill · 2 个固定修订" }),
  );
  const second = screen.getByRole("region", { name: "Skill second" });
  await userEvent.click(
    within(second).getByRole("button", { name: "上移 Skill" }),
  );
  expect(read().graph.nodes[0].config.llm?.skills).toEqual(["second", "first"]);
  await userEvent.click(
    within(second).getByRole("button", { name: "移除 Skill" }),
  );
  expect(read().skill_bindings?.second.revision).toBe(2);
  expect(read().graph.nodes[0].config.llm?.skills).toEqual(["first"]);
  const first = screen.getByRole("region", { name: "Skill first" });
  await userEvent.click(
    within(first).getByRole("button", { name: "查看 Skill 完整内容" }),
  );
  expect(within(first).getByText("固定修订，只读查阅")).toBeVisible();
  await userEvent.click(
    within(first).getByRole("button", { name: "references/check.md" }),
  );
  expect(within(first).getByText("完整附件")).toBeVisible();
  expect(
    within(first).queryByRole("button", { name: "新建文件" }),
  ).not.toBeInTheDocument();
});
