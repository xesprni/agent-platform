/** 管理台真实组件与协议解析，网络响应使用合成回执，不发起供应商调用。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  renderHook,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "../../components/ui";
import { ApiError, ResponseContractError } from "../../api/client";
import CliPage from "./CliPage";
import { DeviceSteps } from "./DeviceSteps";
import { useDeviceLogin } from "./useDeviceLogin";
import {
  cliApi,
  presetSchema,
  type Connection,
  type Preset,
  type Receipt,
} from "./api";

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
  region: "国际",
  supported_versions: [],
  verification_url: "https://auth.openai.com/codex/device",
  device_model: null,
  auth_modes: ["api_key", "device_code"],
  device_available: true,
  login_hint: "请使用本人的官方账号",
  connectable: true,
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
  device_available: true,
  auth_mode: "api_key",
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
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("无权账号不探测安装或读取连接", () => {
  identity.permissions = ["read"];
  load();
  expect(
    screen.getByRole("heading", { level: 1, name: "Agent CLI 接入" }),
  ).toBeVisible();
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
  await user.click(dialog.getByRole("button", { name: "关闭" }));
  expect(await screen.findByRole("button", { name: "停用" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "重新检测" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "停用" })).toBeEnabled(),
  );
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

function streamAction(response: Response, onProgress = vi.fn()) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  return cliApi.upgrade({
    item: saved,
    target: result.connection.version,
    signal: new AbortController().signal,
    onProgress,
  });
}

it("进度跳过空行，消费无换行尾行并释放流锁", async () => {
  const response = new Response(
    ' \n\r\n{"message":"检查通过"}\n  \n' +
      JSON.stringify({ message: "完成", receipt: result }),
  );
  const progress = vi.fn();
  await expect(streamAction(response, progress)).resolves.toEqual(result);
  expect(progress.mock.calls).toEqual([["检查通过"]]);
  expect(response.body?.locked).toBe(false);
});

it("HTTP 拒绝保留错误码和追踪标识，流内拒绝使用实际状态", async () => {
  await expect(
    streamAction(
      Response.json(
        {
          error: { code: "CLI_TARGET_CHANGED", message: "目标已变更" },
          trace_id: "trace",
        },
        { status: 409 },
      ),
    ),
  ).rejects.toMatchObject({
    status: 409,
    code: "CLI_TARGET_CHANGED",
    message: "目标已变更",
    traceId: "trace",
  });
  await expect(
    streamAction(
      new Response(
        '{"message":"未提交","error_code":"CLI_UPDATE_FAILED","status":422}',
      ),
    ),
  ).rejects.toMatchObject({
    status: 422,
    code: "CLI_UPDATE_FAILED",
    message: "未提交",
  });
});

it.each([
  ["非法 JSON", "{bad json}\n"],
  ["非法事件", '{"message":12}\n'],
  ["32 KiB 以上", " ".repeat(32769)],
  ["无效 UTF-8 尾部", new Uint8Array([0xe4, 0xb8])],
] as const)("升级响应拒绝%s 并释放锁", async (_, body) => {
  const response = new Response(body);
  await expect(streamAction(response)).rejects.toBeInstanceOf(
    ResponseContractError,
  );
  expect(response.body?.locked).toBe(false);
});

it("确认更新在 409 时只展示一处错误，打开停用不残留日志和旧错误", async () => {
  vi.spyOn(cliApi, "check").mockResolvedValue(check);
  vi.spyOn(cliApi, "upgrade").mockImplementation(async ({ onProgress }) => {
    onProgress("已完成前置步骤");
    throw new ApiError(409, "REVISION_CONFLICT", "修订冲突");
  });
  const user = load();
  await user.click(await screen.findByRole("button", { name: "检查更新" }));
  await user.click(
    await screen.findByRole("button", { name: "更新至 1.10.0" }),
  );
  await user.click(screen.getByRole("button", { name: "确认更新" }));
  expect(await screen.findAllByText(/修订冲突/)).toHaveLength(1);
  expect(screen.getByText("已完成前置步骤")).toBeVisible();
  expect(screen.queryByText(/提交结果未知/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "取消" }));
  await user.click(await screen.findByRole("button", { name: "停用" }));
  const dialog = within(await screen.findByRole("alertdialog"));
  expect(dialog.queryByText(/修订冲突|已完成前置步骤/)).toBeNull();
});

it("停用和启用等待新修订，刷新期间禁重复操作并显示明确反馈", async () => {
  const disabled = { ...saved, enabled: false, revision: 2 };
  const enabled = { ...saved, revision: 3 };
  const toggle = vi.spyOn(cliApi, "toggle").mockResolvedValueOnce(disabled);
  const rotate = vi.spyOn(cliApi, "rotate").mockResolvedValueOnce({
    ...result,
    connection: enabled,
    guidance: "分析 已启用",
  });
  const user = load();
  await user.click(await screen.findByRole("button", { name: "停用" }));
  expect(
    screen.getByRole("alertdialog").querySelector(".danger-icon"),
  ).toBeTruthy();
  let finish = () => {};
  vi.mocked(cliApi.connections)
    .mockReturnValueOnce(
      new Promise((resolve) => {
        finish = () => resolve({ items: [disabled], total: 1 });
      }),
    )
    .mockResolvedValueOnce({ items: [enabled], total: 1 });
  await user.click(screen.getByRole("button", { name: "确认停用" }));
  expect(await screen.findByText("分析 已停用")).toBeInTheDocument();
  expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "取消" })).toBeDisabled();
  finish();
  await user.click(await screen.findByRole("button", { name: "启用" }));
  expect(
    screen.getByRole("alertdialog").querySelector(".danger-icon"),
  ).toBeNull();
  await user.click(screen.getByRole("button", { name: "确认启用" }));
  await user.type(await screen.findByLabelText("API Key"), "replacement");
  await user.click(screen.getByRole("button", { name: "验证并保存" }));
  expect(await screen.findByText(/v1.9.1 · r3/)).toBeVisible();
  expect(screen.getAllByText("分析 已启用").length).toBeGreaterThan(0);
  expect(toggle).toHaveBeenCalledOnce();
  expect(rotate).toHaveBeenCalledOnce();
  expect(
    [...toggle.mock.calls, ...rotate.mock.calls].map(([item]) => item.revision),
  ).toEqual([1, 2]);
});

it("升级已提交但刷新失败时保留旧表，重试只读取列表并恢复提示", async () => {
  vi.spyOn(cliApi, "check").mockResolvedValue(check);
  const upgrade = vi.spyOn(cliApi, "upgrade").mockResolvedValue(result);
  const user = load();
  await user.click(await screen.findByRole("button", { name: "检查更新" }));
  await user.click(
    await screen.findByRole("button", { name: "更新至 1.10.0" }),
  );
  vi.mocked(cliApi.connections)
    .mockRejectedValueOnce(new Error("暂时离线"))
    .mockResolvedValueOnce({ items: [result.connection], total: 1 });
  await user.click(screen.getByRole("button", { name: "确认更新" }));
  expect(await screen.findByText(/连接列表刷新失败/)).toBeVisible();
  expect(screen.getByText(/v1.9.1 · r1/)).toBeVisible();
  expect(screen.getByRole("button", { name: "停用" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "重试读取" }));
  const row = await screen.findByText(/v1.10.0 · r2/);
  expect(row.closest("article")).toHaveTextContent("已升级");
  expect(upgrade).toHaveBeenCalledTimes(1);
});

it.each([
  ["missing", "未安装"],
  ["unknown", "未知"],
  ["error", "异常"],
  ["installed", "可用"],
] as const)("检查返回 %s 时同步健康徽章", async (state, label) => {
  vi.spyOn(cliApi, "verify").mockResolvedValue({
    state: "available",
    guidance: "连接正常",
  });
  vi.spyOn(cliApi, "check").mockResolvedValue({
    ...check,
    state,
    guidance: "检查结束",
  });
  const user = load();
  await user.click(await screen.findByRole("button", { name: "验证连接" }));
  expect(await screen.findByText("可用")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "检查更新" }));
  const hint = await screen.findByText("检查结束");
  expect(hint.closest("article")).toHaveTextContent(label);
});

it("缺编辑权限显示说明，接入能力由预设控制", async () => {
  identity.permissions = ["read", "connections.manage"];
  vi.mocked(cliApi.presets).mockResolvedValue([
    preset,
    { ...preset, cli: "aider", name: "Aider", connectable: false },
  ]);
  load();
  expect(await screen.findByText(/还需要编辑权限/)).toBeVisible();
  expect(await screen.findByText("仅检测")).toBeVisible();
  expect(screen.getByRole("button", { name: "快速接入" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "验证连接" })).toBeEnabled();
});

it("接入表单按预设显示提示，提交与字段关联的表单，结果未知只能关闭", async () => {
  vi.mocked(cliApi.presets).mockResolvedValue([
    { ...preset, model_hint: "指定模型范围" },
  ]);
  const connect = vi
    .spyOn(cliApi, "connect")
    .mockRejectedValue(new TypeError("fetch failed"));
  const user = load();
  await user.click(await screen.findByRole("button", { name: "快速接入" }));
  expect(screen.getByText("指定模型范围")).toBeInTheDocument();
  expect(screen.getByLabelText("模型 ID")).toHaveAttribute("maxlength", "96");
  expect(screen.getByText(/不含空格的可打印 ASCII/)).toBeInTheDocument();
  const input = screen.getByLabelText("API Key");
  await user.type(input, "demo-key");
  const submit = screen.getByRole<HTMLButtonElement>("button", {
    name: "验证并保存",
  });
  expect(submit.type).toBe("submit");
  expect(submit.form).toBe(input.closest("form"));
  await user.click(submit);
  expect(await screen.findByText(/提交结果未知/)).toBeInTheDocument();
  expect(input).toBeDisabled();
  expect(screen.getByLabelText("连接与 Agent 名称")).toBeDisabled();
  expect(screen.getByLabelText("模型 ID")).toBeDisabled();
  expect(screen.getByRole("button", { name: "验证并保存" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "关闭" }));
  expect(connect).toHaveBeenCalledTimes(1);
});

it("卸载取消在途升级且不自动重发", async () => {
  vi.spyOn(cliApi, "check").mockResolvedValue(check);
  const upgrade = vi.spyOn(cliApi, "upgrade").mockImplementation(
    ({ signal }) =>
      new Promise((_, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason));
      }),
  );
  const user = load();
  await user.click(await screen.findByRole("button", { name: "检查更新" }));
  await user.click(
    await screen.findByRole("button", { name: "更新至 1.10.0" }),
  );
  await user.click(screen.getByRole("button", { name: "确认更新" }));
  cleanup();
  expect(upgrade.mock.calls[0][0].signal.aborted).toBe(true);
  expect(upgrade).toHaveBeenCalledTimes(1);
});

const waiting = {
  phase: "waiting",
  login_id: "a".repeat(32),
  remaining_seconds: 480,
  user_code: "DEMO-ONLY",
  verification_url: "https://auth.openai.com/codex/device",
  guidance: "请在官方页面授权",
} as const;

async function openDevice() {
  const user = load();
  await user.click(await screen.findByRole("button", { name: "快速接入" }));
  await user.click(screen.getByLabelText("认证方式"));
  await user.click(
    await screen.findByRole("option", { name: "官方账号 · 设备码" }),
  );
  expect(screen.queryByLabelText("API Key")).toBeNull();
  await user.click(screen.getByRole("button", { name: "发起登录" }));
  return user;
}

it("只接受契约中的官方地址、用户码和状态字段", async () => {
  const { loginView } = await import("./api");
  expect(loginView.safeParse(waiting).success).toBe(true);
  for (const fields of [
    { verification_url: waiting.verification_url + "?next=other" },
    {
      verification_url:
        "https://www.kimi.com/code/authorize_device?user_code=DEMO-ONLY",
    },
    { verification_url: "https://www.kimi.com.example/code/authorize_device" },
    {
      verification_url:
        "https://auth.openai.com@malicious.example/codex/device",
    },
    { phase: "verifying" },
    { user_code: "other" },
    { session: "private" },
  ])
    expect(loginView.safeParse({ ...waiting, ...fields }).success).toBe(false);
});

it("在新窗口打开官方地址，复制后取消并回收登录", async () => {
  vi.spyOn(cliApi, "begin").mockResolvedValue(waiting);
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  const user = await openDevice();
  const link = await screen.findByRole("link", { name: "打开官方授权页" });
  expect(link).toHaveAttribute("target", "_blank");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  expect(link).toHaveAttribute("href", waiting.verification_url);
  await user.click(screen.getByRole("button", { name: "复制设备码" }));
  expect(await navigator.clipboard.readText()).toBe(waiting.user_code);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(cancel).toHaveBeenCalledWith(waiting.login_id));
});

it("轮询通过后只提交一次并打开私有草稿", async () => {
  vi.spyOn(cliApi, "begin").mockResolvedValue(waiting);
  const poll = vi.spyOn(cliApi, "poll").mockResolvedValue({
    ...waiting,
    phase: "ready",
    user_code: null,
    verification_url: null,
  });
  const finish = vi
    .spyOn(cliApi, "finish")
    .mockResolvedValue({ ...result, profile_id: "new-agent" });
  await openDevice();
  expect(
    await screen.findByRole(
      "link",
      { name: "打开 Agent 草稿" },
      { timeout: 3500 },
    ),
  ).toHaveAttribute("href", "/agents/new-agent/edit");
  expect(poll).toHaveBeenCalledOnce();
  expect(finish).toHaveBeenCalledOnce();
});

it("续登绑定已有修订，超时后重试不会提交旧结果", async () => {
  vi.mocked(cliApi.connections).mockResolvedValue({
    items: [{ ...saved, auth_mode: "device_code" }],
    total: 1,
  });
  const begin = vi
    .spyOn(cliApi, "begin")
    .mockResolvedValueOnce({ ...waiting, remaining_seconds: 0 })
    .mockResolvedValue(waiting);
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  const user = load();
  await user.click(await screen.findByRole("button", { name: "续登或切换" }));
  await user.click(screen.getByRole("button", { name: "发起登录" }));
  await user.click(await screen.findByRole("button", { name: "重新登录" }));
  expect(begin).toHaveBeenCalledWith({
    connection_id: saved.id,
    expected_revision: saved.revision,
  });
  expect(begin).toHaveBeenCalledTimes(2);
  expect(await screen.findByText(waiting.user_code)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "取消登录" }));
  await waitFor(() => expect(cancel).toHaveBeenCalledTimes(2));
});

it("卸载后收到发起回执也会回收，不再轮询", async () => {
  let complete: (value: typeof waiting) => void = () => {};
  vi.spyOn(cliApi, "begin").mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve;
      }),
  );
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  const poll = vi.spyOn(cliApi, "poll");
  await openDevice();
  cleanup();
  complete(waiting);
  await waitFor(() => expect(cancel).toHaveBeenCalledOnce());
  expect(poll).not.toHaveBeenCalled();
});

it("安全管理员需单独确认官方账号应急吊销", async () => {
  identity.permissions.push("security.manage");
  vi.mocked(cliApi.connections).mockResolvedValue({
    items: [{ ...saved, auth_mode: "device_code" }],
    total: 1,
  });
  const revoke = vi
    .spyOn(cliApi, "revoke")
    .mockResolvedValue({ ...saved, enabled: false });
  const user = load();
  const toggle = await screen.findByRole("button", { name: "停用" });
  await user.click(await screen.findByRole("button", { name: "应急吊销" }));
  expect(toggle).toHaveTextContent("停用");
  expect(screen.getByRole("alertdialog")).toHaveTextContent(
    "应急吊销 分析 · r1",
  );
  expect(revoke).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "确认应急吊销" }));
  await waitFor(() => expect(revoke).toHaveBeenCalledOnce());
});

const ready = {
  ...waiting,
  phase: "ready",
  user_code: null,
  verification_url: null,
} as const;
const loginCommand = { connection_id: saved.id, expected_revision: 1 };

function delayedCancel() {
  let release = () => {};
  const cancelled = new Promise<null>((resolve) => {
    release = () => resolve(null);
  });
  const cancel = vi.spyOn(cliApi, "cancel").mockReturnValue(cancelled);
  return { cancel, release };
}

it.each(["failed", "expired"])(
  "%s 必须等旧名额释放后才能重新登录",
  async (phase) => {
    const begin = vi
      .spyOn(cliApi, "begin")
      .mockResolvedValueOnce(
        phase === "failed"
          ? { ...ready, phase, guidance: "登录验证失败" }
          : { ...waiting, remaining_seconds: 0 },
      )
      .mockResolvedValue(waiting);
    const { cancel, release } = delayedCancel();
    const user = await openDevice();
    await waitFor(() => expect(cancel).toHaveBeenCalledWith(waiting.login_id));
    const pending = screen.getByRole("button", { name: "等待验证…" });
    expect(pending).toBeDisabled();
    await user.click(pending);
    expect(begin).toHaveBeenCalledOnce();
    release();
    await user.click(await screen.findByRole("button", { name: "重新登录" }));
    expect(begin).toHaveBeenCalledTimes(2);
    expect(await screen.findByText(waiting.user_code)).toBeVisible();
  },
);

it("主动取消等到清理完成才关闭，重复点击只发送一次", async () => {
  vi.spyOn(cliApi, "begin").mockResolvedValue(waiting);
  const { cancel, release } = delayedCancel();
  const user = await openDevice();
  const button = await screen.findByRole("button", { name: "取消登录" });
  await user.click(button);
  await user.click(button);
  expect(cancel).toHaveBeenCalledOnce();
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  release();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("切换认证方式清除旧错误，创建失败不自动重发", async () => {
  const begin = vi
    .spyOn(cliApi, "begin")
    .mockRejectedValue(new ApiError(503, "UNAVAILABLE", "暂不可用"));
  const user = await openDevice();
  expect(await screen.findByText(/暂不可用/)).toBeVisible();
  for (const name of ["API Key", "官方账号 · 设备码"]) {
    await user.click(screen.getByLabelText("认证方式"));
    await user.click(await screen.findByRole("option", { name }));
    expect(screen.queryByText(/暂不可用/)).toBeNull();
  }
  expect(screen.getByRole("button", { name: "发起登录" })).toBeEnabled();
  expect(begin).toHaveBeenCalledOnce();
});

it("保存结果未知时锁定所有可见字段，不重发也不删除可能已消费的登录", async () => {
  vi.spyOn(cliApi, "begin").mockResolvedValue(ready);
  const finish = vi
    .spyOn(cliApi, "finish")
    .mockRejectedValue(new TypeError("fetch failed"));
  const cancel = vi.spyOn(cliApi, "cancel");
  await openDevice();
  expect(await screen.findByText(/保存结果未知/)).toBeVisible();
  for (const field of ["认证方式", "连接与 Agent 名称", "模型 ID"]) {
    expect(screen.getByLabelText(field)).toBeDisabled();
  }
  expect(finish).toHaveBeenCalledOnce();
  expect(cancel).not.toHaveBeenCalled();
});

async function polling(remaining_seconds = 480) {
  vi.useFakeTimers();
  vi.spyOn(cliApi, "begin").mockResolvedValue({
    ...waiting,
    remaining_seconds,
  });
  const poll = vi.spyOn(cliApi, "poll");
  const saved = vi.fn();
  const hook = renderHook((callback) => useDeviceLogin(callback, preset.cli), {
    initialProps: saved,
  });
  await act(async () => {
    void hook.result.current.start(loginCommand);
  });
  return { hook, poll, saved };
}

it.each([403, 404, 409])(
  "轮询 %i 立即退出，回收结束前不接受新提交",
  async (status) => {
    const { cancel, release } = delayedCancel();
    const { hook, poll } = await polling();
    poll.mockRejectedValue(
      new ApiError(status, "CLI_LOGIN_GONE", "登录不可用"),
    );
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(poll).toHaveBeenCalledOnce();
    expect(cancel).toHaveBeenCalledOnce();
    expect(hook.result.current.busy).toBe(true);
    expect(hook.result.current.error).toContain("CLI_LOGIN_GONE");
    await act(async () => {
      release();
    });
    expect(hook.result.current.busy).toBe(false);
  },
);

it("只读轮询遇到断网与 5xx 退避两次，恢复后使用最新回调保存一次", async () => {
  const { hook, poll, saved } = await polling();
  const latest = vi.fn();
  hook.rerender(latest);
  const finish = vi.spyOn(cliApi, "finish").mockResolvedValue(result);
  poll
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(new ApiError(503, "NETWORK", "网络瞬断"))
    .mockResolvedValue(ready);
  await act(() => vi.advanceTimersByTimeAsync(1599));
  expect(poll).toHaveBeenCalledOnce();
  await act(() => vi.advanceTimersByTimeAsync(800));
  expect(poll).toHaveBeenCalledTimes(2);
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(poll).toHaveBeenCalledTimes(3);
  expect(finish).toHaveBeenCalledOnce();
  expect(saved).not.toHaveBeenCalled();
  expect(latest).toHaveBeenCalledWith(result);
});

it.each([
  [480, 3],
  [2, 2],
  [1, 0],
])("轮询剩余 %i 秒时同时限制退避次数与总时间", async (seconds, count) => {
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  const { hook, poll } = await polling(seconds);
  poll.mockRejectedValue(new ApiError(502, "TEMPORARY", "上游暂不可用"));
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(poll).toHaveBeenCalledTimes(count);
  expect(cancel).toHaveBeenCalledOnce();
  expect(hook.result.current.busy).toBe(false);
  expect(hook.result.current.error).toContain(
    seconds < 3 ? "超时" : "TEMPORARY",
  );
});

it("轮询回执标识不符时报契约错误，只回收原始登录", async () => {
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  const { hook, poll } = await polling();
  poll.mockResolvedValue({ ...ready, login_id: "b".repeat(32) });
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(poll).toHaveBeenCalledOnce();
  expect(cancel).toHaveBeenCalledWith(waiting.login_id);
  expect(hook.result.current.error).toEqual(
    new ResponseContractError().message,
  );
});

it("卸载后迟到的轮询成功不能提交或修改页面", async () => {
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  const finish = vi.spyOn(cliApi, "finish");
  const { hook, poll, saved } = await polling();
  let reply = () => {};
  poll.mockReturnValue(
    new Promise((resolve) => {
      reply = () => resolve(ready);
    }),
  );
  await act(() => vi.advanceTimersByTimeAsync(1200));
  hook.unmount();
  await act(async () => {
    reply();
  });
  expect(cancel).toHaveBeenCalledOnce();
  expect(finish).not.toHaveBeenCalled();
  expect(saved).not.toHaveBeenCalled();
});

it("阶段单独播报，倒计时静默，复制反馈只跟随当前登录和设备码", async () => {
  const user = userEvent.setup();
  const { rerender } = render(<DeviceSteps cli={preset.cli} view={waiting} />);
  const guidance = screen.getByText(waiting.guidance);
  expect(guidance).toHaveAttribute("role", "status");
  const counter = screen.getByText(/剩余 480 秒/);
  expect(counter).toHaveAttribute("aria-live", "off");
  expect(counter.closest('[role="status"]')).toBeNull();
  expect(counter.previousElementSibling).toBe(guidance);
  await user.click(screen.getByRole("button", { name: "复制设备码" }));
  rerender(
    <DeviceSteps
      cli={preset.cli}
      view={{ ...waiting, remaining_seconds: 479 }}
    />,
  );
  expect(await screen.findByText("设备码已复制")).toHaveAttribute(
    "role",
    "status",
  );
  const next = { ...waiting, login_id: "b".repeat(32) };
  rerender(<DeviceSteps cli={preset.cli} view={next} />);
  expect(screen.queryByText("设备码已复制")).toBeNull();
  await user.click(screen.getByRole("button", { name: "复制设备码" }));
  expect(await screen.findByText("设备码已复制")).toBeVisible();
  rerender(
    <DeviceSteps cli={preset.cli} view={{ ...next, user_code: "NEXT-CODE" }} />,
  );
  expect(screen.queryByText("设备码已复制")).toBeNull();
  // 模拟绕过网络契约的运行时对象，视图仍不能展示未经批准的地址。
  const invalid = Object.assign({}, waiting, {
    verification_url: "https://example.invalid/",
  });
  rerender(<DeviceSteps cli={preset.cli} view={invalid} />);
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByText(waiting.user_code)).toBeNull();
});

const kimi: Preset = {
  ...preset,
  cli: "kimi",
  region: "中国大陆",
  name: "Kimi Code CLI",
  version: "2.11.0",
  supported_versions: ["2.11.0"],
  device_model: "kimi-k3",
  model_id: "kimi-k3",
  executable: "/usr/local/bin/kimi",
  credential: "KIMI_MODEL_API_KEY",
  login_hint: "仅本人授权",
  verification_url: "https://www.kimi.com/code/authorize_device",
};

it("按地区展示五款大陆 CLI 并只给可接入项提供密钥表单", async () => {
  const keyOnly: Preset = {
    ...kimi,
    device_available: false,
    auth_modes: ["api_key"],
    verification_url: null,
    device_model: null,
  };
  vi.mocked(cliApi.presets).mockResolvedValue([
    preset,
    kimi,
    {
      ...keyOnly,
      cli: "qwen",
      name: "Qwen Code",
      model_id: "qwen3-coder-plus",
      version: "0.31.0",
      credential: "OPENAI_API_KEY",
    },
    { ...keyOnly, cli: "codebuddy", name: "腾讯 CodeBuddy Code" },
    {
      ...keyOnly,
      cli: "trae",
      name: "TRAE CLI",
      auth_modes: [],
      connectable: false,
    },
    {
      ...keyOnly,
      cli: "iflow",
      name: "心流 iFlow CLI",
      auth_modes: [],
      connectable: false,
    },
  ]);
  const connect = vi.spyOn(cliApi, "connect").mockResolvedValue(result);
  const user = load();
  const group = within(await screen.findByRole("region", { name: "中国大陆" }));
  expect(group.getAllByRole("article")).toHaveLength(5);
  expect(group.getAllByText("仅检测")).toHaveLength(2);
  for (const name of ["TRAE CLI", "心流 iFlow CLI"]) {
    const card = within(group.getByRole("article", { name }));
    expect(card.queryByRole("button", { name: "快速接入" })).toBeNull();
    expect(card.getByText("已安装")).toBeVisible();
  }
  expect(
    within(screen.getByRole("region", { name: "国际" })).getByText("Codex"),
  ).toBeVisible();
  await user.click(
    within(group.getByRole("article", { name: "Qwen Code" })).getByRole(
      "button",
    ),
  );
  expect(screen.queryByLabelText("认证方式")).toBeNull();
  await user.type(screen.getByLabelText("API Key"), "sample");
  await user.click(screen.getByRole("button", { name: "验证并保存" }));
  expect(connect).toHaveBeenCalledWith(
    expect.objectContaining({
      cli: "qwen",
      model_id: "qwen3-coder-plus",
      api_key: "sample",
    }),
    expect.any(AbortSignal),
  );
});

it("Kimi 只展示匹配预设的大陆授权页，错误域名或跨厂商地址立即回收", async () => {
  vi.mocked(cliApi.presets).mockResolvedValue([kimi]);
  const begin = vi
    .spyOn(cliApi, "begin")
    .mockResolvedValueOnce(waiting)
    .mockResolvedValue({ ...waiting, verification_url: kimi.verification_url });
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  const user = await openDevice();
  await waitFor(() => expect(cancel).toHaveBeenCalledOnce());
  expect(screen.queryByRole("link", { name: "打开官方授权页" })).toBeNull();
  expect(begin).toHaveBeenCalledWith({
    create: {
      cli: "kimi",
      version: "2.11.0",
      name: kimi.name,
      model_id: kimi.device_model,
    },
  });
  await user.click(await screen.findByRole("button", { name: "重新登录" }));
  expect(
    await screen.findByRole("link", { name: "打开官方授权页" }),
  ).toHaveAttribute("href", kimi.verification_url);
  await user.click(screen.getByRole("button", { name: "取消登录" }));
  await waitFor(() => expect(cancel).toHaveBeenCalledTimes(2));
});

it("Kimi 续登弹窗允许切换到密钥且保持连接修订", async () => {
  vi.mocked(cliApi.presets).mockResolvedValue([kimi]);
  const item: Connection = {
    ...saved,
    cli: "kimi",
    model_id: "kimi-k3",
    auth_mode: "device_code",
  };
  vi.mocked(cliApi.connections).mockResolvedValue({ items: [item], total: 1 });
  const rotate = vi.spyOn(cliApi, "rotate").mockResolvedValue(result);
  const user = load();
  await user.click(await screen.findByRole("button", { name: "续登或切换" }));
  await user.click(screen.getByLabelText("认证方式"));
  await user.click(await screen.findByRole("option", { name: "API Key" }));
  await user.type(screen.getByLabelText("API Key"), "sample");
  await user.click(screen.getByRole("button", { name: "验证并保存" }));
  expect(rotate).toHaveBeenCalledWith(item, "sample", expect.any(AbortSignal));
});

it.each([
  [preset, kimi],
  [kimi, preset],
])("预设与登录状态均拒绝跨厂商地址（%s）", (current, other) => {
  expect(presetSchema.safeParse(current).success).toBe(true);
  expect(
    presetSchema.safeParse({
      ...current,
      verification_url: other.verification_url,
    }).success,
  ).toBe(false);
  expect(
    presetSchema.safeParse({ ...current, verification_url: null }).success,
  ).toBe(false);
  const { rerender } = render(
    <DeviceSteps
      cli={current.cli}
      view={{ ...waiting, verification_url: other.verification_url }}
    />,
  );
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByText(waiting.user_code)).toBeNull();
  const malformed = Object.assign({}, waiting, { verification_url: "invalid" });
  rerender(<DeviceSteps cli={current.cli} view={malformed} />);
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByText(waiting.user_code)).toBeNull();
});

it.each([
  [preset, kimi],
  [kimi, preset],
])("轮询返回其他厂商的地址时停止并回收（%s）", async (current, other) => {
  vi.mocked(cliApi.presets).mockResolvedValue([current]);
  vi.spyOn(cliApi, "begin").mockResolvedValue({
    ...waiting,
    phase: "starting",
    verification_url: null,
    user_code: null,
  });
  vi.spyOn(cliApi, "poll").mockResolvedValue({
    ...waiting,
    verification_url: other.verification_url,
  });
  const cancel = vi.spyOn(cliApi, "cancel").mockResolvedValue(null);
  await openDevice();
  await waitFor(() => expect(cancel).toHaveBeenCalledOnce(), { timeout: 3500 });
  expect(screen.queryByRole("link", { name: "打开官方授权页" })).toBeNull();
  expect(screen.queryByText(waiting.user_code)).toBeNull();
});

it("切换预设不继承名称、模型和设备码选择，非订阅模型禁止设备登录", async () => {
  vi.mocked(cliApi.presets).mockResolvedValue([preset, kimi]);
  const begin = vi.spyOn(cliApi, "begin");
  const user = load();
  const open = async (name: string) =>
    user.click(
      within(await screen.findByRole("article", { name })).getByRole("button", {
        name: "快速接入",
      }),
    );
  await open(kimi.name);
  await user.type(screen.getByLabelText("连接与 Agent 名称"), "临时名称");
  await user.type(screen.getByLabelText("模型 ID"), "-other");
  await user.click(screen.getByLabelText("认证方式"));
  await user.click(
    await screen.findByRole("option", { name: "官方账号 · 设备码" }),
  );
  expect(screen.getByRole("button", { name: "发起登录" })).toBeDisabled();
  expect(screen.getByText("官方登录仅支持 kimi-k3")).toBeVisible();
  expect(begin).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "取消" }));
  await open(preset.name);
  expect(screen.getByLabelText("连接与 Agent 名称")).toHaveValue(preset.name);
  expect(screen.getByLabelText("模型 ID")).toHaveValue(preset.model_id);
  expect(screen.getByLabelText("API Key")).toHaveValue("");
  expect(screen.queryByText(/www.kimi.com/)).toBeNull();
});

it("已有非订阅模型即使错误标记可用也不得发起 Kimi 设备码", async () => {
  vi.mocked(cliApi.presets).mockResolvedValue([kimi]);
  vi.mocked(cliApi.connections).mockResolvedValue({
    items: [{ ...saved, cli: kimi.cli, model_id: "another" }],
    total: 1,
  });
  const user = load();
  await user.click(await screen.findByRole("button", { name: "更换认证" }));
  expect(screen.queryByLabelText("认证方式")).toBeNull();
  expect(screen.queryByRole("button", { name: "发起登录" })).toBeNull();
  expect(screen.getByLabelText("API Key")).toHaveValue("");
});

it("无设备码协议的预设仅允许空授权地址，其余输入均拒绝", () => {
  const plain = {
    ...preset,
    cli: "qwen",
    auth_modes: ["api_key"],
    device_available: false,
    verification_url: null,
  };
  expect(presetSchema.safeParse(plain).success).toBe(true);
  for (const url of [
    preset.verification_url,
    kimi.verification_url,
    "invalid",
  ]) {
    expect(
      presetSchema.safeParse({ ...plain, verification_url: url }).success,
    ).toBe(false);
  }
});
