/** 绑定权限由用户明确选择，不扩大不可见的旧授权。 */
import { agentToolLimits } from "../../api/generated/agentToolLimits";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { spaceApi } from "../knowledge";
import { KnowledgeBindings } from "./KnowledgeBindings";
import { defaultConfig } from "./types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it("不默认勾选知识库，保留当前页以外的绑定，禁止新选停用库", async () => {
  const item = {
    id: "kb",
    name: "售后",
    root: "viking://resources/t/kb",
    revision: 1,
    description: "",
    enabled: true,
  };
  vi.spyOn(spaceApi, "spaces").mockResolvedValue({
    items: [item, { ...item, id: "stopped", name: "老库", enabled: false }],
    total: 2,
  });
  const config = defaultConfig();
  config.tools.knowledge_base_ids = ["existing"];
  const onChange = vi.fn();
  render(
    <KnowledgeBindings config={config} onChange={onChange} disabled={false} />,
  );
  const allowed = await screen.findByRole("checkbox", { name: "售后" });
  expect(allowed).not.toBeChecked();
  expect(screen.getByRole("checkbox", { name: /老库/ })).toBeDisabled();
  await userEvent.setup().click(allowed);
  expect(onChange).toHaveBeenCalledWith({
    ...config,
    tools: { ...config.tools, knowledge_base_ids: ["existing", "kb"] },
  });
});

it("加载不误报不可见，达到协议上限解释禁用原因", async () => {
  const config = defaultConfig();
  config.tools.knowledge_base_ids = Array.from(
    { length: agentToolLimits.maxKnowledgeBases },
    (_, index) => String(index),
  );
  vi.spyOn(spaceApi, "spaces").mockResolvedValue({
    items: [
      {
        id: "more",
        name: "新库",
        root: "root",
        revision: 1,
        description: "",
        enabled: true,
      },
    ],
    total: 1,
  });
  render(
    <KnowledgeBindings config={config} onChange={vi.fn()} disabled={false} />,
  );
  expect(screen.queryByText(/当前页不可见/)).toBeNull();
  expect(await screen.findByRole("checkbox", { name: "新库" })).toBeDisabled();
  expect(screen.getByText(/已达绑定上限/)).toBeVisible();
  expect(screen.getByText(/最多绑定/)).toHaveTextContent(
    String(agentToolLimits.maxKnowledgeBases),
  );
});
