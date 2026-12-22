/** 编辑必须载入权威配置且保留秘密空值，不退回创建流程。 */
import { afterEach, expect, it, vi } from "vitest";
import { useState } from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { ResourceForm, type ResourceFormSection } from "./ResourceForm";
import { Tabs } from "../../components/ui";
import { assetSchema } from "./types";
afterEach(cleanup);

it("模型窗口允许未知、默认值及逐模型覆盖，编辑清空明确传null", () => {
  const save = vi.fn().mockResolvedValue(undefined);
  render(
    <ResourceForm
      kind="model-connections"
      asset={asset}
      pending={false}
      editable
      onSave={save}
      onCancel={() => {}}
    />,
  );
  const window = screen.getByLabelText("上下文窗口（token）");
  expect(window).toHaveValue(null);
  fireEvent.change(window, { target: { value: "96000" } });
  fireEvent.click(screen.getByLabelText(/m1 · 独立能力/));
  const override = screen.getByLabelText("m1 · 上下文窗口（token）");
  expect(override).toHaveValue(96000);
  fireEvent.change(override, { target: { value: "32000" } });
  fireEvent.change(window, { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(save.mock.lastCall?.[0].capabilities.context_window).toBeNull();
  expect(save.mock.lastCall?.[0].model_capabilities.m1.context_window).toBe(
    32000,
  );
});
const asset = assetSchema.parse({
  id: "model-a",
  name: "生产模型",
  revision: 2,
  enabled: true,
  provider: "openai",
  base_url: "https://example.com/v1",
  model_ids: ["m1"],
  has_credential: true,
});
it("详情表单预填已有配置，留空密钥也能保存新修订", () => {
  const save = vi.fn().mockResolvedValue(undefined);
  render(
    <ResourceForm
      kind="model-connections"
      asset={asset}
      pending={false}
      editable
      onSave={save}
      onCancel={() => {}}
    />,
  );
  expect(screen.getByLabelText("名称")).toHaveValue("生产模型");
  expect(screen.getByLabelText("API Base URL")).toHaveValue(
    "https://example.com/v1",
  );
  expect(screen.getByLabelText(/API key/)).toHaveValue("");
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "生产模型更新" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({ name: "生产模型更新", secret: "" }),
  );
});
it("读取者可以查看配置但不能提交或修改", () => {
  render(
    <ResourceForm
      kind="model-connections"
      asset={asset}
      pending={false}
      editable={false}
      onSave={vi.fn()}
      onCancel={() => {}}
    />,
  );
  expect(screen.getByLabelText("名称")).toBeDisabled();
  expect(screen.getByRole("button", { name: "保存新修订" })).toBeDisabled();
});

it("模型独立能力写入同一资源草稿，取消覆盖恢复连接默认", async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  render(
    <ResourceForm
      kind="model-connections"
      pending={false}
      editable
      onSave={save}
      onCancel={() => {}}
    />,
  );
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "模型能力" },
  });
  fireEvent.change(screen.getByLabelText("API Base URL"), {
    target: { value: "http://127.0.0.1:9000/v1" },
  });
  fireEvent.change(screen.getByLabelText("API key"), {
    target: { value: "synthetic" },
  });
  fireEvent.change(screen.getByLabelText("模型 ID（逗号分隔）"), {
    target: { value: "small" },
  });
  const defaults = within(screen.getByRole("group", { name: "默认模型能力" }));
  for (const capability of defaults.getAllByRole("checkbox"))
    expect(capability).not.toBeChecked();
  fireEvent.click(screen.getByLabelText(/small · 独立能力/));
  fireEvent.click(
    within(
      screen.getByRole("group", { name: "按模型设置能力" }),
    ).getByLabelText("流式输出"),
  );
  fireEvent.click(screen.getByRole("button", { name: "创建模型连接" }));
  await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  expect(save.mock.calls[0][0].model_capabilities.small.streaming).toBe(true);
  fireEvent.click(screen.getByLabelText(/small · 独立能力/));
  fireEvent.click(screen.getByRole("button", { name: "创建模型连接" }));
  await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
  expect(save.mock.calls[1][0].model_capabilities).toEqual({});
});

it("地址与秘密在基础同屏，隐藏秘密校验回到基础并保留跨章节草稿", async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  function Editor() {
    const [section, setSection] = useState<ResourceFormSection>("basic");
    return (
      <>
        <Tabs
          label="资源配置章节"
          value={section}
          onChange={(value) =>
            setSection(value === "capabilities" ? "capabilities" : "basic")
          }
          items={[
            { value: "basic", label: "基础信息" },
            { value: "capabilities", label: "模型能力" },
          ]}
        />
        <ResourceForm
          kind="model-connections"
          section={section}
          onSectionChange={setSection}
          pending={false}
          editable
          onSave={save}
          onCancel={() => {}}
        />
      </>
    );
  }
  render(<Editor />);
  expect(screen.getByLabelText("API Base URL")).toBeVisible();
  expect(screen.getByLabelText("API key")).toBeVisible();
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "待核实模型" },
  });
  fireEvent.change(screen.getByLabelText("API Base URL"), {
    target: { value: "https://model.example/v1" },
  });
  fireEvent.change(screen.getByLabelText("模型 ID（逗号分隔）"), {
    target: { value: "model-a" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "模型能力" }));
  expect(screen.getByLabelText("API key")).not.toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "创建模型连接" }));
  await waitFor(() => expect(screen.getByLabelText("API key")).toHaveFocus());
  expect(screen.getByRole("tab", { name: "基础信息" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(save).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("API key"), {
    target: { value: "synthetic-secret" },
  });
  fireEvent.click(screen.getByRole("tab", { name: "模型能力" }));
  fireEvent.click(screen.getByRole("button", { name: "创建模型连接" }));
  await waitFor(() => expect(save).toHaveBeenCalledOnce());
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({
      name: "待核实模型",
      url: "https://model.example/v1",
      secret: "synthetic-secret",
    }),
  );
});

it("编辑已有模型时，切换API版本路径可沿用凭据，切换到其它服务则需新密钥", () => {
  render(
    <ResourceForm
      kind="model-connections"
      asset={asset}
      pending={false}
      editable
      onSave={vi.fn()}
      onCancel={() => {}}
    />,
  );
  const url = screen.getByLabelText("API Base URL");
  const key = screen.getByLabelText("API key");
  fireEvent.change(url, {
    target: { value: "https://example.com/compatible/v1" },
  });
  expect(key).not.toBeRequired();
  fireEvent.change(url, { target: { value: "https://another.example/v1" } });
  expect(key).toBeRequired();
  expect(
    screen.getByText("服务或协议已变更，请填写对应的新密钥。"),
  ).toBeVisible();
});
