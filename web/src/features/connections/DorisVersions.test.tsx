/** Doris 主版本由连接修订承载；表单交互和历史读取不推断未声明值。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api } from "../../api/client";
import { chooseSelect, readSelectedValue } from "../../test-support/select";
import { ConnectionCreateForm } from "./ConnectionCreateForm";
import { ConnectionEditor } from "./ConnectionEditor";
import { ConnectionHistory } from "./ConnectionHistory";
import { ConnectionConfigurationSummary } from "./ConnectionConfigurationSummary";
import {
  applicableConnectionConfig,
  mergeConnectionConfigDraft,
} from "./configuration";
import { ConnectionPresentation } from "./presentation";
import type { ConnectionDetail } from "./types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const source: ConnectionDetail = {
  id: "versioned-source",
  name: "版本化连接",
  kind: "doris",
  revision: 1,
  credential_generation: 1,
  enabled: true,
  config: { host: "source.example", tls: false },
};

it.each([2, 4] as const)(
  "新建 Doris %s 仍以统一kind提交明确版本",
  async (version) => {
    const request = vi.spyOn(api, "request").mockResolvedValue({
      ...source,
      config: { ...source.config, doris_version: version },
    });
    render(<ConnectionCreateForm canManage onCreated={vi.fn()} />);
    await chooseSelect("类型", `Doris ${version}`);
    expect(
      screen.queryByRole("combobox", { name: "Doris 版本" }),
    ).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("名称"), {
      target: { value: source.name },
    });
    fireEvent.change(screen.getByLabelText("主机"), {
      target: { value: source.config.host },
    });
    await userEvent.click(screen.getByRole("button", { name: "登记连接" }));
    await waitFor(() =>
      expect(request).toHaveBeenCalledWith(
        "/connections",
        expect.anything(),
        expect.objectContaining({
          method: "POST",
          body: expect.objectContaining({
            kind: "doris",
            config: expect.objectContaining({ doris_version: version }),
          }),
        }),
      ),
    );
  },
);

it("编辑旧连接不补默认版本，显式选择后保存到新修订", async () => {
  const request = vi.spyOn(api, "request").mockResolvedValue({
    ...source,
    revision: 2,
    config: { ...source.config, doris_version: 2 },
  });
  render(<ConnectionEditor connection={source} canManage onSaved={vi.fn()} />);
  expect(readSelectedValue("Doris 版本")).toBe("");
  expect(
    screen.getByRole("combobox", { name: "Doris 版本" }),
  ).toHaveTextContent("版本未声明");
  await chooseSelect("Doris 版本", "Doris 2");
  await userEvent.click(screen.getByRole("button", { name: "保存新修订" }));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      `/connections/${source.id}/revisions`,
      expect.anything(),
      expect.objectContaining({
        body: {
          expected_revision: 1,
          config: { ...source.config, doris_version: 2 },
        },
      }),
    ),
  );
  expect(source.config).not.toHaveProperty("doris_version");
});

it("JSON拒绝非法版本时保留未应用文本及原版本", async () => {
  const request = vi.spyOn(api, "request");
  render(
    <ConnectionEditor
      connection={{ ...source, config: { ...source.config, doris_version: 2 } }}
      canManage
      onSaved={vi.fn()}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: "高级公开配置" }));
  const invalid = JSON.stringify({ host: "changed.example", doris_version: 3 });
  fireEvent.change(screen.getByRole("textbox", { name: "连接配置 JSON" }), {
    target: { value: invalid },
  });
  await userEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(screen.getByRole("textbox", { name: "连接配置 JSON" })).toHaveValue(
    invalid,
  );
  expect(readSelectedValue("Doris 版本")).toBe("2");
  expect(screen.getByRole("button", { name: "保存新修订" })).toBeDisabled();
  expect(request).not.toHaveBeenCalled();
});

it("Doris版本在其他协议JSON应用时保稿，非Doris提交删除版本字段", () => {
  const current = {
    host: "doris.example",
    doris_version: 2 as const,
    base_url: "https://api.example",
  };
  const merged = mergeConnectionConfigDraft("http", current, {
    base_url: "https://changed.example",
  });
  expect(merged.doris_version).toBe(2);
  expect(applicableConnectionConfig("doris", merged)).toMatchObject({
    doris_version: 2,
    host: "doris.example",
  });
  for (const kind of ["sql", "http", "redis", "kafka"] as const)
    expect(applicableConnectionConfig(kind, merged)).not.toHaveProperty(
      "doris_version",
    );
  expect(
    mergeConnectionConfigDraft("doris", current, { host: "new.example" }),
  ).not.toHaveProperty("doris_version");
});

it("只读摘要区分Doris2/4，空版本保持未知而不使用新建默认值", () => {
  const view = render(
    <ConnectionConfigurationSummary
      kind="doris"
      config={{ doris_version: 2 }}
    />,
  );
  expect(screen.getByText("Doris 2 公开参数")).toBeVisible();
  view.rerender(
    <ConnectionConfigurationSummary
      kind="doris"
      config={{ doris_version: 4 }}
    />,
  );
  expect(screen.getByText("Doris 4 公开参数")).toBeVisible();
  view.rerender(<ConnectionConfigurationSummary kind="doris" config={{}} />);
  expect(screen.getByText("Doris（版本未声明） 公开参数")).toBeVisible();
  expect(ConnectionPresentation.kind("doris", null)).toBe(
    "Doris（版本未声明）",
  );
});

it("历史目录按各自固定修订展示版本而不使用当前连接版本", async () => {
  vi.spyOn(api, "request").mockResolvedValue({
    items: [
      { ...source, revision: 1, config: { doris_version: 2 } },
      { ...source, revision: 2, config: { doris_version: 4 } },
      { ...source, revision: 3 },
    ],
    total: 3,
  });
  render(
    <ConnectionHistory
      connectionId={source.id}
      current={3}
      selected={[]}
      onChange={vi.fn()}
      disabled={false}
      readOnly
    />,
  );
  expect(await screen.findByText("Doris 2")).toBeVisible();
  expect(screen.getByText("Doris 4")).toBeVisible();
  expect(screen.getByText("Doris（版本未声明）")).toBeVisible();
  await userEvent.click(
    screen.getByRole("button", { name: "查看 r1 公开配置" }),
  );
  expect(screen.getByText("Doris 2 公开参数")).toBeVisible();
});
