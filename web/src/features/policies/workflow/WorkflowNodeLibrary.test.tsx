import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { WorkflowNodeLibrary } from "./WorkflowNodeLibrary";
import { nodeCatalog } from "./nodeCatalog";

afterEach(cleanup);

it("按用途列出全部单项能力，每个入口提交对应的节点类型", async () => {
  const add = vi.fn();
  render(
    <WorkflowNodeLibrary open disabled={false} onAdd={add} onClose={vi.fn()} />,
  );
  const groups = screen.getAllByRole("region");
  expect(groups[0]).toHaveAccessibleName("判断与分支");
  const actions = groups.flatMap((group) =>
    within(group).getAllByRole("button"),
  );
  const presets = {
    规则集: "ruleset",
    条件分支: "branch",
    分支汇合: "merge",
    知识库检索: "knowledge",
    数据库查询: "database",
    "HTTP API 请求": "http",
    数据操作: "data",
    工具调用: "tool",
    Agent: "agent",
    "LLM 模型": "llm",
    "Skill 任务": "skill",
    "MCP 协作": "mcp",
    上下文: "context",
    特征: "feature",
    聚合: "aggregate",
    输出: "output",
  } as const;
  expect(actions).toHaveLength(Object.keys(presets).length);
  for (const [name, preset] of Object.entries(presets)) {
    // jsdom 对相邻行内元素不一定插入空格，仍核对完整标题和用途。
    const description = nodeCatalog[preset].description;
    await userEvent.click(
      screen.getByRole("button", {
        name: (label) =>
          label === `${name} ${description}` ||
          label === `${name}${description}`,
      }),
    );
    expect(add).toHaveBeenLastCalledWith(preset);
  }
  expect(add).toHaveBeenCalledTimes(actions.length);
});

it("搜索支持用途、数据库类型及快捷名称，重新打开时恢复全部选项", async () => {
  const props = { disabled: true, onAdd: vi.fn(), onClose: vi.fn() };
  const { rerender } = render(<WorkflowNodeLibrary open {...props} />);
  const search = screen.getByRole("textbox", { name: "搜索节点" });
  expect(search).toHaveFocus();
  for (const term of ["SQL", "doris", "Database 节点", "数据库"]) {
    await userEvent.clear(search);
    await userEvent.type(search, term);
    expect(screen.getByRole("button", { name: /^数据库查询/ })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^HTTP API/ })).toBeNull();
  }
  await userEvent.clear(search);
  await userEvent.type(search, "判断");
  expect(screen.getByRole("button", { name: /^规则集/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: /^条件分支/ })).toBeDisabled();
  await userEvent.type(search, "不存在");
  expect(screen.getByRole("status")).toHaveTextContent("没有匹配的节点");
  rerender(<WorkflowNodeLibrary open={false} {...props} />);
  rerender(<WorkflowNodeLibrary open {...props} />);
  expect(screen.getByRole("textbox", { name: "搜索节点" })).toHaveValue("");
  expect(screen.getAllByRole("region")).toHaveLength(4);
  expect(props.onAdd).not.toHaveBeenCalled();
});
