import { chooseSelect, readSelectedValue } from "../../test-support/select";
/** 新协议表单验证用户可见行为，不把浏览器替身当模型供应商证据。 */
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  act,
} from "@testing-library/react";
import { AgentMessageComposer } from "./AgentMessageComposer";
import { PromptPreview } from "./PromptPreview";
import { AgentPromptFields } from "./AgentPromptFields";
import { agentConfigSchema, defaultConfig, type AgentConfig } from "./types";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("JSON发送校验对象，错误保留草稿并阻止重复点击", async () => {
  const send = vi
    .fn()
    .mockRejectedValueOnce(new Error("保存冲突"))
    .mockResolvedValueOnce(undefined);
  render(<AgentMessageComposer structured disabled={false} onSend={send} />);
  fireEvent.change(screen.getByLabelText("结构化 JSON 输入"), {
    target: { value: "[]" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).not.toBeDisabled(),
  );
  expect(send).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("结构化 JSON 输入"), {
    target: { value: '{"count":2}' },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await screen.findByText("保存冲突");
  expect(screen.getByLabelText("结构化 JSON 输入")).toHaveValue('{"count":2}');
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() =>
    expect(screen.getByLabelText("结构化 JSON 输入")).toHaveValue("{}"),
  );
  expect(send.mock.calls[0][0].idempotency_key).toEqual(
    send.mock.calls[1][0].idempotency_key,
  );
  expect(send.mock.calls[0][0].structured_input).toEqual({ count: 2 });
});
it("旧提示词封装被明确拒绝，解析不会自动升级原数据", () => {
  const original = {
    ...defaultConfig(),
    prompt: { ...defaultConfig().prompt, protocol_version: 1 },
  };
  const before = JSON.stringify(original);
  expect(agentConfigSchema.safeParse(original).success).toBe(false);
  expect(JSON.stringify(original)).toBe(before);
});
it("切换文本输出需站内确认，取消不清空Schema", async () => {
  function Editor() {
    const [config, setConfig] = useState<AgentConfig>({
      ...defaultConfig(),
      prompt: {
        ...defaultConfig().prompt,
        protocol_version: 2,
        input_mode: "text",
        output_mode: "json_schema",
        allowed_variables: ["input"],
        examples: [],
        output_schema: { type: "object" },
      },
    });
    return <AgentPromptFields config={config} onChange={setConfig} />;
  }
  render(<Editor />);
  await chooseSelect(screen.getByLabelText("输出模式"), "文本");
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(readSelectedValue(screen.getByLabelText("输出模式"))).toBe(
    "json_schema",
  );
  await chooseSelect(screen.getByLabelText("输出模式"), "文本");
  fireEvent.click(screen.getByRole("button", { name: "切换并清空 Schema" }));
  await waitFor(() =>
    expect(readSelectedValue(screen.getByLabelText("输出模式"))).toBe("text"),
  );
});
it("预览自动读取，输入变化取消旧请求，迟到结果不复用", async () => {
  let resolve: (value: Response) => void = () => undefined;
  const fetcher = vi.fn(
    () =>
      new Promise<Response>((done) => {
        resolve = done;
      }),
  );
  vi.stubGlobal("fetch", fetcher);
  const { rerender } = render(
    <PromptPreview profileId="p" revision={1} config={defaultConfig()} />,
  );
  fireEvent.change(screen.getByLabelText("预览输入"), {
    target: { value: "first" },
  });
  await waitFor(() => expect(fetcher).toHaveBeenCalledOnce());
  fireEvent.change(screen.getByLabelText("预览输入"), {
    target: { value: "changed" },
  });
  await act(async () =>
    resolve(Response.json({ rendered_task: "old-preview" })),
  );
  expect(screen.queryByText(/old-preview/)).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("预览输入"), {
    target: { value: "first" },
  });
  expect(screen.queryByText(/old-preview/)).not.toBeInTheDocument();
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  await act(async () =>
    resolve(Response.json({ rendered_task: "new-preview" })),
  );
  expect(screen.getByText("new-preview")).toBeVisible();
  rerender(
    <PromptPreview profileId="p" revision={2} config={defaultConfig()} />,
  );
  expect(screen.queryByText("new-preview")).not.toBeInTheDocument();
});

it("预览JSON本地错误关联字段并暂停请求，修正后恢复自动预览", async () => {
  const fetcher = vi.fn(async () =>
    Response.json({ rendered_task: "修正后的预览" }),
  );
  vi.stubGlobal("fetch", fetcher);
  const config = defaultConfig();
  config.prompt.input_mode = "json";
  render(<PromptPreview profileId="p" revision={1} config={config} />);
  const input = screen.getByLabelText("预览 JSON 输入");
  fireEvent.change(input, { target: { value: '{"未完成":' } });
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveAccessibleDescription(/请输入有效的JSON对象/);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await act(async () => new Promise((resolve) => setTimeout(resolve, 350)));
  expect(fetcher).not.toHaveBeenCalled();
  expect(input).toHaveValue('{"未完成":');
  fireEvent.change(input, { target: { value: '{"已修正":true}' } });
  expect(await screen.findByText("修正后的预览")).toBeVisible();
  expect(fetcher).toHaveBeenCalledOnce();
});
