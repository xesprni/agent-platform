/** 回归检索预览与 Workflow 实际使用的固定修订及问题绑定。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type { PolicyNode } from "../../api/contracts";
import { bundleSchema } from "../../api/contracts";
import { toEditorGraph, fromEditorGraph } from "../policies/graphAdapter";
import { knowledgeApi } from "./api";
import { KnowledgeNodeFields } from "./KnowledgeNodeFields";
import KnowledgeDirectory from "./KnowledgeDirectory";

const base = {
  id: "base-1",
  name: "客服答疑",
  description: "客服标准问答",
  article_count: 1,
  enabled: true,
  revision: 4,
};
const article = {
  id: "article-1",
  question: "如何联系人工客服？",
  answer: "请选择人工客服入口。",
  aliases: ["联系人工"],
  source: "帮助中心 / 客服",
  enabled: true,
  revision: 2,
};
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it("知识详情按页面上的固定修订检索并显示标准答复和来源", async () => {
  vi.spyOn(knowledgeApi, "base").mockResolvedValue(base);
  vi.spyOn(knowledgeApi, "articles").mockResolvedValue({
    items: [article],
    total: 1,
  });
  const search = vi.spyOn(knowledgeApi, "search").mockResolvedValue({
    matched: true,
    answer: article.answer,
    reason: "MATCH",
    citations: [
      {
        knowledge_base_id: base.id,
        knowledge_base_name: base.name,
        knowledge_base_revision: 4,
        article_id: article.id,
        article_revision: 2,
        question: article.question,
        source: article.source,
      },
    ],
  });
  render(
    <MemoryRouter initialEntries={["/knowledge-bases/base-1"]}>
      <Routes>
        <Route path="/knowledge-bases/:id" element={<KnowledgeDirectory />} />
      </Routes>
    </MemoryRouter>,
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "检索预览" }));
  const drawer = within(screen.getByRole("dialog"));
  await user.type(drawer.getByLabelText("客户问题"), "联系人工");
  await user.click(drawer.getByRole("button", { name: "检索" }));
  expect(await drawer.findByText(article.answer)).toBeVisible();
  expect(drawer.getByText(article.source)).toBeVisible();
  expect(search).toHaveBeenCalledWith(base.id, "联系人工", 4);
});
it("停止知识库先要求确认，取消不调用写接口", async () => {
  vi.spyOn(knowledgeApi, "bases").mockResolvedValue({
    items: [base],
    total: 1,
  });
  const save = vi
    .spyOn(knowledgeApi, "saveBase")
    .mockResolvedValue({ ...base, enabled: false, revision: 5 });
  render(
    <MemoryRouter>
      <KnowledgeDirectory />
    </MemoryRouter>,
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: `停止${base.name}` }),
  );
  await user.click(screen.getByRole("button", { name: "取消" }));
  expect(save).not.toHaveBeenCalled();
  await user.click(
    await screen.findByRole("button", { name: `停止${base.name}` }),
  );
  await user.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() =>
    expect(save).toHaveBeenCalledWith({ enabled: false }, base),
  );
});
it("知识库目录使用统一筛选区、内容区和行操作样式", async () => {
  vi.spyOn(knowledgeApi, "bases").mockResolvedValue({
    items: [base],
    total: 1,
  });
  render(
    <MemoryRouter>
      <KnowledgeDirectory />
    </MemoryRouter>,
  );
  expect(await screen.findByRole("form", { name: "知识库筛选" })).toHaveClass(
    "list-filters",
    "kb-toolbar",
  );
  expect(screen.getByRole("region", { name: "知识库目录" })).toHaveClass(
    "kb-directory",
    "kb-table",
  );
  expect(screen.getByRole("group", { name: "行操作" })).toBeVisible();
  expect(
    screen.getByRole("button", { name: `编辑${base.name}` }),
  ).toBeVisible();
  expect(
    screen.getByRole("button", { name: `停止${base.name}` }),
  ).toBeVisible();
  expect(
    screen.getByRole("button", { name: `删除${base.name}` }),
  ).toBeVisible();
});
it("选择知识库固定其修订并在画布往返中保留问题绑定", async () => {
  const node: PolicyNode = {
    id: "knowledge_1",
    kind: "knowledge",
    bindings: { query: "nodes.question.text" },
    config: {},
  };
  vi.spyOn(knowledgeApi, "bases").mockResolvedValue({
    items: [base],
    total: 1,
  });
  const update = vi.fn();
  render(<KnowledgeNodeFields node={node} disabled={false} update={update} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "选择知识库" }));
  await user.click(await screen.findByRole("button", { name: /客服答疑/ }));
  expect(update).toHaveBeenCalledWith({
    config: { knowledge: { base_id: base.id, revision: 4 } },
  });
  const graph = bundleSchema.shape.graph.parse({
    nodes: [{ ...node, ...update.mock.calls[0][0] }],
    edges: [],
  });
  expect(fromEditorGraph(toEditorGraph(graph), graph).nodes[0]).toMatchObject({
    kind: "knowledge",
    config: { knowledge: { base_id: base.id, revision: 4 } },
    bindings: node.bindings,
  });
});
