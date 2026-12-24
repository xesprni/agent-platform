/** 管理端契约回归。接口替身只返回无凭据的实际管理端投影。 */
import { MemoryRouter } from "react-router-dom";
import { DebugModeProvider } from "../../components/DebugMode";
import { ApiError } from "../../api/client";
import { navigationMatches } from "../../app/navigation";
import { validateDocument } from "./documentValidation";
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
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
  expect(await screen.findByText("连接 OpenViking")).toBeVisible();
  expect(button("新建知识库")).toBeDisabled();
  expect(spaceApi.browse).not.toHaveBeenCalled();
  expect(spaceApi.preview).not.toHaveBeenCalled();
});

it("目录树按需切换摘要概览与全文，确认删除前不修改资源", async () => {
  const user = userEvent.setup();
  const remove = vi.spyOn(spaceApi, "deleteEntry").mockResolvedValue(null);
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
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
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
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
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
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
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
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

it("缺少上游时允许撤权，失败后显示待清理且禁止重新启用", async () => {
  const user = userEvent.setup();
  vi.mocked(spaceApi.health).mockResolvedValue({
    status: "unavailable",
    message: "离线",
  });
  const revoked = {
    ...space,
    enabled: false,
    revision: 3,
    cleanup_state: "failed" as const,
  };
  vi.spyOn(spaceApi, "remove").mockImplementation(async () => {
    vi.mocked(spaceApi.spaces).mockResolvedValue({
      items: [revoked],
      total: 1,
    });
    throw new ApiError(502, "KNOWLEDGE_CLEANUP", "清理未确认");
  });
  const retry = vi.spyOn(spaceApi, "cleanup").mockImplementation(async () => {
    vi.mocked(spaceApi.spaces).mockResolvedValue({ items: [], total: 0 });
    return { ...revoked, cleanup_state: "cleaned" };
  });
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole("button", { name: "删除库" }));
  expect(
    screen.getByRole("alertdialog").querySelector(".danger-icon"),
  ).toBeTruthy();
  await user.click(button("确认删除"));
  expect(await screen.findByText(/知识库已撤权，远端待清理/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "启用" })).toBeNull();
  expect(spaceApi.preview).not.toHaveBeenCalled();
  await user.click(button("重试清理"));
  await user.click(button("确认清理"));
  expect(await screen.findByText("还没有知识库。")).toBeVisible();
  expect(retry).toHaveBeenCalledTimes(1);
});

it("并发冲突关闭旧弹窗并等待权威目录，不保留旧预览", async () => {
  const user = userEvent.setup();
  const change = vi.spyOn(spaceApi, "toggle").mockImplementation(async () => {
    vi.mocked(spaceApi.spaces).mockResolvedValue({
      items: [{ ...space, revision: 2, enabled: false }],
      total: 1,
    });
    throw new ApiError(409, "REVISION_CONFLICT", "版本冲突");
  });
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
  await screen.findByText("内容 L0");
  await user.click(button("停用"));
  await user.click(button("确认更改"));
  expect(await screen.findByText(/已刷新最新修订/)).toBeVisible();
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(screen.queryByText("内容 L0")).not.toBeInTheDocument();
  expect(button("启用")).toBeEnabled();
  expect(change).toHaveBeenCalledTimes(1);
});

it("索引失败保留编辑草稿，本地拒绝覆盖上次请求错误", async () => {
  const user = userEvent.setup();
  const upload = vi
    .spyOn(spaceApi, "upload")
    .mockResolvedValue({ uri, state: "failed" });
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
  await user.click(await screen.findByRole("button", { name: "新建文档" }));
  const form = modal();
  await user.type(form.getByLabelText("文件名"), "指南.md");
  const content = form.getByLabelText("文档正文");
  await user.type(content, "请联系客户");
  await user.click(form.getByRole("button", { name: "新建文档" }));
  expect(await form.findByRole("alert")).toHaveTextContent("索引处理失败");
  expect(content).toHaveValue("请联系客户");
  await user.type(content, "<iframe>");
  await user.click(form.getByRole("button", { name: "新建文档" }));
  expect(await form.findByRole("alert")).toHaveTextContent("内嵌资源");
  expect(form.queryByText(/索引处理失败/)).toBeNull();
  expect(upload).toHaveBeenCalledTimes(1);
});

it("预览面板与页签关联，子目录删除仅发一次根目录请求", async () => {
  const user = userEvent.setup();
  vi.spyOn(spaceApi, "deleteEntry").mockResolvedValue(null);
  render(<KnowledgeWorkspace />, { wrapper: MemoryRouter });
  await user.click(
    await screen.findByRole("button", { name: "进入目录 流程" }),
  );
  await user.click(await screen.findByRole("button", { name: "指南.md" }));
  expect(screen.getByRole("tab", { name: "摘要 L0" })).toHaveAttribute(
    "aria-controls",
    screen.getByRole("tabpanel").id,
  );
  await user.click(button("删除当前资源"));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("流程/指南.md");
  const before = vi.mocked(spaceApi.browse).mock.calls.length;
  await user.click(button("确认删除"));
  await screen.findByText(/资源已删除/);
  expect(spaceApi.browse).toHaveBeenCalledTimes(before + 1);
});

it("本地校验拒绝危险名称、嵌入资源和过长文件名", () => {
  for (const file of [
    "../越界.md",
    "外部.exe",
    " a.md",
    "a..txt",
    "a%2e.md",
    "字".repeat(70) + ".txt",
  ]) {
    expect(() => validateDocument(file, "文本")).toThrow();
  }
  for (const text of [
    "<svg>",
    "<iFrame>",
    "<picture>",
    "<object>",
    "<embed>",
    "data:text/plain,x",
    "![](x)",
    "x\0",
  ]) {
    expect(() => validateDocument("文档.md", text)).toThrow();
  }
  expect(() =>
    validateDocument("订单（中文）.markdown", "本地正文"),
  ).not.toThrow();
  expect(navigationMatches("/knowledge", "/knowledge-bases/id")).toBe(true);
  expect(navigationMatches("/knowledge", "/knowledge-bases-foreign")).toBe(
    false,
  );
});

it.each([false, true])("知识目录与健康探测服从调试模式 %s", async (enabled) => {
  const failure = new ApiError(
    503,
    "KNOWLEDGE_UNAVAILABLE",
    "知识服务不可用",
    "trace-qa",
  );
  vi.mocked(spaceApi.spaces).mockRejectedValue(failure);
  vi.mocked(spaceApi.health).mockRejectedValue(failure);
  render(
    <MemoryRouter>
      <DebugModeProvider initial={enabled}>
        <KnowledgeWorkspace />
      </DebugModeProvider>
    </MemoryRouter>,
  );
  expect(await screen.findAllByText(/知识服务不可用/)).toHaveLength(2);
  expect(document.body.textContent?.includes("KNOWLEDGE_UNAVAILABLE")).toBe(
    enabled,
  );
  expect(document.body.textContent?.includes("trace-qa")).toBe(enabled);
  expect(screen.getByRole("link", { name: "旧版问答" })).toHaveAttribute(
    "href",
    "/knowledge-bases",
  );
  expect(screen.getByRole("link", { name: "技能管理" })).toHaveAttribute(
    "href",
    "/skills",
  );
});
