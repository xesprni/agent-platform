/** 管理台真实组件与协议解析，网络响应使用合成回执，不发起供应商调用。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "../../components/ui";
import CliPage from "./CliPage";
import { cliApi, type Connection, type Preset, type Receipt } from "./api";

const identity = vi.hoisted(() => ({
  permissions: ["read", "edit", "connections.manage"],
}));
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "1", tenant_id: "t", permissions: identity.permissions },
    can: (name: string) => identity.permissions.includes(name),
  }),
}));

const preset: Preset = {
  name: "Codex",
  cli: "codex",
  version: "1.9.1",
  model_id: "gpt",
  credential: "CODEX_API_KEY",
  executable: "/usr/local/bin/codex",
  state: "installed",
  guidance: "需要密钥",
};
const saved: Connection = {
  id: "connection",
  name: "分析",
  cli: "codex",
  model_id: "gpt",
  revision: 1,
  enabled: true,
  version: "1.9.1",
};
const result: Receipt = {
  connection: { ...saved, revision: 2, version: "1.10.0" },
  profile_id: null,
  state: "available",
  guidance: "已升级",
  logs: ["复检完成"],
};
const check = {
  state: "unknown" as const,
  guidance: "有新版本",
  target_version: "1.10.0",
  update_available: true,
};
function load() {
  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <ToastProvider>
        <CliPage />
      </ToastProvider>
    </MemoryRouter>,
  );
  return user;
}
beforeEach(() => {
  identity.permissions = ["read", "edit", "connections.manage"];
  vi.spyOn(cliApi, "presets").mockResolvedValue([preset]);
  vi.spyOn(cliApi, "connections").mockResolvedValue({
    items: [saved],
    total: 1,
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("无权账号不探测安装或读取连接", () => {
  identity.permissions = ["read"];
  load();
  expect(screen.getByText(/没有管理/)).toBeInTheDocument();
  expect(cliApi.presets).not.toHaveBeenCalled();
  expect(cliApi.connections).not.toHaveBeenCalled();
});

it("选择预设后校验输入并仅在成功时打开草稿入口", async () => {
  const connect = vi
    .spyOn(cliApi, "connect")
    .mockResolvedValue({ ...result, profile_id: "agent", connection: saved });
  const user = load();
  await user.click(await screen.findByRole("button", { name: "快速接入" }));
  expect(screen.getByText("已安装")).toBeInTheDocument();
  const model = screen.getByLabelText("模型 ID");
  const submit = screen.getByRole("button", { name: "验证并保存" });
  expect(submit).toBeDisabled();
  await user.type(screen.getByLabelText("API Key"), "demo-key");
  await user.clear(model);
  await user.type(model, "--path");
  expect(submit).toBeDisabled();
  await user.clear(model);
  await user.type(model, "gpt");
  await user.click(submit);
  expect(
    await screen.findByRole("link", { name: "打开 Agent 草稿" }),
  ).toHaveAttribute("href", "/agents/agent/edit");
  expect(connect).toHaveBeenCalledWith(
    {
      api_key: "demo-key",
      cli: "codex",
      model_id: "gpt",
      name: "Codex",
      version: "1.9.1",
    },
    expect.any(AbortSignal),
  );
  expect(document.body).not.toHaveTextContent("demo-key");
});

it("未安装时给出引导并禁止接入，验证连接失败不显示成功", async () => {
  vi.mocked(cliApi.presets).mockResolvedValue([
    { ...preset, version: null, state: "missing", guidance: "请部署镜像" },
  ]);
  vi.spyOn(cliApi, "verify").mockResolvedValue({
    state: "unauthenticated",
    guidance: "凭据失效",
  });
  const user = load();
  expect(await screen.findByText("请部署镜像")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "快速接入" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "验证连接" }));
  expect(await screen.findByText("凭据失效")).toBeInTheDocument();
  expect(screen.queryByText("可用")).not.toBeInTheDocument();
});

it("显式确认才更新，流式跨块中文和回执通过后刷新修订", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const checkRequest = vi.spyOn(cliApi, "check").mockResolvedValue(check);
  const user = load();
  await user.click(await screen.findByRole("button", { name: "检查更新" }));
  expect(checkRequest).toHaveBeenCalledTimes(1);
  await user.click(
    await screen.findByRole("button", { name: "更新至 1.10.0" }),
  );
  expect(fetch).not.toHaveBeenCalled();
  let send: (line: string) => void = (line: string) => {
    throw new Error(line);
  };
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      send = (line: string) => {
        const bytes = new TextEncoder().encode(line + "\n");
        controller.enqueue(bytes.slice(0, 14));
        controller.enqueue(bytes.slice(14));
      };
    },
  });
  fetch.mockResolvedValue(new Response(stream));
  await user.click(screen.getByRole("button", { name: "确认更新" }));
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][1].body).toBe(
    JSON.stringify({ expected_revision: 1, target_version: "1.10.0" }),
  );
  send(JSON.stringify({ message: "预检进行中" }));
  expect(await screen.findByText("预检进行中")).toBeInTheDocument();
  vi.mocked(cliApi.connections).mockResolvedValue({
    items: [result.connection],
    total: 1,
  });
  send(JSON.stringify({ message: "复检结束", receipt: result }));
  expect(await screen.findByText(/v1.10.0 · r2/)).toBeInTheDocument();
  expect(screen.getAllByText("可用")).toHaveLength(2);
  await user.click(screen.getByRole("button", { name: "操作记录" }));
  expect(await screen.findByText("复检完成")).toBeInTheDocument();
});

it("更新断流保留确认窗口，禁止未知提交自动重发", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValue(new Response('{"message":"已提交，正在复检"}\n'));
  vi.stubGlobal("fetch", fetch);
  vi.spyOn(cliApi, "check").mockResolvedValue(check);
  const user = load();
  await user.click(await screen.findByRole("button", { name: "检查更新" }));
  await user.click(
    await screen.findByRole("button", { name: "更新至 1.10.0" }),
  );
  const dialog = within(screen.getByRole("alertdialog"));
  const button = dialog.getByRole("button", { name: "确认更新" });
  await user.click(button);
  expect(await dialog.findByText(/提交结果未知/)).toBeInTheDocument();
  await waitFor(() => expect(button).toBeDisabled());
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("拒绝错误目标回执与失败事件", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          message: "完成",
          receipt: { ...result, connection: saved },
        }) + "\n",
      ),
    )
    .mockResolvedValueOnce(
      new Response('{"message":"修订冲突","error_code":"REVISION_CONFLICT"}\n'),
    );
  vi.stubGlobal("fetch", fetch);
  const action = () =>
    cliApi.upgrade({
      item: saved,
      target: "1.10.0",
      signal: new AbortController().signal,
      onProgress: vi.fn(),
    });
  await expect(action()).rejects.toThrow("响应不完整");
  await expect(action()).rejects.toThrow("修订冲突");
});
