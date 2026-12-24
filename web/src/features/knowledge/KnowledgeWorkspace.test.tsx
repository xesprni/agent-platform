/** 管理端契约回归。接口替身只返回无凭据的实际管理端投影。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { spaceApi } from "./spaceApi";
import KnowledgeWorkspace from "./KnowledgeWorkspace";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
const space = {
  id: "orders",
  name: "客服",
  description: "售后知识",
  root: "viking://resources/t/orders",
  enabled: true,
  revision: 1,
};
const uri = space.root + "/流程/指南.md";
const button = (name: string) => screen.getByRole("button", { name });
const modal = () => within(screen.getByRole("dialog"));

beforeEach(() => {
  vi.spyOn(spaceApi, "health").mockResolvedValue({
    status: "ready",
    message: "知识服务已连接",
  });
  vi.spyOn(spaceApi, "spaces").mockResolvedValue({ items: [space], total: 1 });
  vi.spyOn(spaceApi, "browse").mockResolvedValue({
    items: [
      { directory: true, uri: space.root + "/流程", abstract: "订单" },
      { directory: false, uri, abstract: "查询进度" },
    ],
    has_more: false,
  });
  vi.spyOn(spaceApi, "preview").mockImplementation(async (_id, body) => ({
    state: "available",
    layer: body.layer,
    text: "内容 " + body.layer,
    uri: body.path,
    source_uri: body.layer === "L1" ? space.root + "/流程" : body.path,
  }));
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("未配置时给出接入引导并禁止请求内容", async () => {
  vi.mocked(spaceApi.health).mockResolvedValue({
    status: "unconfigured",
    message: "请配置服务地址和租户密钥",
  });
  render(<KnowledgeWorkspace />);
  expect(await screen.findByText("连接 OpenViking")).toBeVisible();
  expect(button("新建知识库")).toBeDisabled();
  expect(spaceApi.browse).not.toHaveBeenCalled();
  expect(spaceApi.preview).not.toHaveBeenCalled();
});

it("目录树按需切换摘要概览与全文，确认删除前不修改资源", async () => {
  const user = userEvent.setup();
  const remove = vi.spyOn(spaceApi, "deleteEntry").mockResolvedValue(null);
  render(<KnowledgeWorkspace />);
  await user.click(await screen.findByRole("button", { name: "指南.md" }));
  expect(spaceApi.browse).toHaveBeenCalledWith(
    space.id,
    expect.objectContaining({ tree: true }),
    expect.any(AbortSignal),
  );
  expect(await screen.findByText("内容 L0")).toBeVisible();
  await user.click(screen.getByRole("tab", { name: "概览 L1" }));
  expect(await screen.findByText(/概览来自父目录/)).toBeVisible();
  expect(screen.getByText("内容 L1")).toBeVisible();
  await user.click(screen.getByRole("tab", { name: "全文 L2" }));
  expect(await screen.findByText("内容 L2")).toBeVisible();
  expect(spaceApi.preview).toHaveBeenLastCalledWith(
    space.id,
    { path: uri, layer: "L2" },
    expect.any(AbortSignal),
  );
  await user.click(button("删除当前资源"));
  expect(remove).not.toHaveBeenCalled();
  await user.click(button("确认删除"));
  await waitFor(() => expect(remove).toHaveBeenCalledWith(space.id, uri));
});

it("键盘提交检索，展示匹配度、片段及授权路径", async () => {
  const user = userEvent.setup();
  const search = vi.spyOn(spaceApi, "search").mockResolvedValue([
    {
      uri,
      score: 0.82,
      snippet: "订单详情",
      layer: "L0",
      abstract: "订单",
      overview: "",
    },
  ]);
  render(<KnowledgeWorkspace />);
  await user.type(await screen.findByLabelText("测试问题"), "如何查单{Enter}");
  expect(await screen.findByText("匹配度 82.0%")).toBeVisible();
  expect(search).toHaveBeenCalledWith(
    space.id,
    { mode: "semantic", query: "如何查单" },
    expect.any(AbortSignal),
  );
  await user.click(screen.getByText("订单详情"));
  expect(await screen.findByText(uri)).toBeVisible();
});

it("新建知识库后可新建本地文档，尚未完成的索引不显示成功", async () => {
  const user = userEvent.setup();
  const create = vi.spyOn(spaceApi, "create").mockResolvedValue(space);
  const upload = vi
    .spyOn(spaceApi, "upload")
    .mockResolvedValue({ uri, state: "pending" });
  render(<KnowledgeWorkspace />);
  await screen.findByText("知识服务已连接");
  await user.click(button("新建知识库"));
  await user.type(modal().getByLabelText("知识库名称"), "客服{Enter}");
  await waitFor(() => expect(create).toHaveBeenCalledWith("客服", ""));
  await user.click(await screen.findByRole("button", { name: "新建文档" }));
  await user.type(modal().getByLabelText("文件名"), "指南.md");
  await user.type(modal().getByLabelText("文档正文"), "查询订单");
  await user.click(modal().getByRole("button", { name: "新建文档" }));
  expect(await screen.findByText(/索引尚未确认/)).toBeVisible();
  expect(upload).toHaveBeenCalledWith(space.id, {
    filename: "指南.md",
    content: "查询订单",
    path: space.root,
  });
});

it("上传文本在本地解码，提交纯文本与库内目标", async () => {
  const user = userEvent.setup();
  const upload = vi
    .spyOn(spaceApi, "upload")
    .mockResolvedValue({ uri, state: "indexed" });
  const file = new File(["客服"], "订单.txt", { type: "text/plain" });
  Object.defineProperty(file, "arrayBuffer", {
    value: async () => new TextEncoder().encode("客服").buffer,
  });
  render(<KnowledgeWorkspace />);
  await user.click(await screen.findByRole("button", { name: "上传" }));
  await user.upload(modal().getByLabelText("选择文件"), file);
  await user.click(modal().getByRole("button", { name: "上传文档" }));
  expect(await screen.findByText(/文档已索引/)).toBeVisible();
  expect(upload).toHaveBeenCalledWith(space.id, {
    filename: "订单.txt",
    content: "客服",
    path: space.root,
  });
});
