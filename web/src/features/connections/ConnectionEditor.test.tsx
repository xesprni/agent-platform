/** 已有连接凭据编辑覆盖请求、保稿及提交后重读；不替代真实源端鉴权验收。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api, ApiError } from "../../api/client";
import { ConnectionEditor } from "./ConnectionEditor";
import type { ConnectionDetail, ConnectionKind } from "./types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function connection(kind: ConnectionKind = "redis"): ConnectionDetail {
  return {
    id: "existing-source",
    name: "已有连接",
    kind,
    revision: 2,
    credential_generation: 1,
    enabled: true,
    config: { host: "source.example", tls: false },
  };
}

it.each(["redis", "sql", "doris"] as const)(
  "%s 编辑可提交新用户名密码，凭据不混入公开配置",
  async (kind) => {
    const source = connection(kind);
    const saved = { ...source, revision: 3, credential_generation: 2 };
    const request = vi.spyOn(api, "request").mockResolvedValue(saved);
    const onSaved = vi.fn();
    const onDirtyChange = vi.fn();
    render(
      <ConnectionEditor
        connection={source}
        canManage
        onSaved={onSaved}
        onDirtyChange={onDirtyChange}
      />,
    );
    expect(screen.getByLabelText("用户名")).toHaveValue("");
    expect(screen.getByLabelText("密码")).toHaveValue("");
    expect(screen.getByLabelText("密码")).toHaveAttribute("type", "password");
    fireEvent.change(screen.getByLabelText("用户名"), {
      target: { value: "new-user" },
    });
    fireEvent.change(screen.getByLabelText("密码"), {
      target: { value: "p@ss:/?#% 中文" },
    });
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    await userEvent.click(screen.getByRole("button", { name: "保存新修订" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(source.id));
    expect(request).toHaveBeenCalledWith(
      `/connections/${source.id}/revisions`,
      expect.anything(),
      expect.objectContaining({
        method: "POST",
        body: {
          expected_revision: 2,
          config: source.config,
          credential: { username: "new-user", password: "p@ss:/?#% 中文" },
        },
      }),
    );
    expect(screen.getByLabelText("密码")).toHaveValue("");
    expect(screen.getByLabelText("用户名")).toHaveValue("");
  },
);

it.each(["redis", "sql", "doris"] as const)(
  "%s 编辑全部留空时不发送凭据，沿用原账号",
  async (kind) => {
    const source = connection(kind);
    const request = vi.spyOn(api, "request").mockResolvedValue(source);
    render(
      <ConnectionEditor connection={source} canManage onSaved={vi.fn()} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "保存新修订" }));
    expect(request).toHaveBeenCalledWith(
      `/connections/${source.id}/revisions`,
      expect.anything(),
      expect.objectContaining({
        method: "POST",
        body: { expected_revision: 2, config: source.config },
      }),
    );
  },
);

it("Redis 仅密码鉴权发送空用户名，源端使用默认账号", async () => {
  const source = connection();
  const request = vi.spyOn(api, "request").mockResolvedValue(source);
  render(<ConnectionEditor connection={source} canManage onSaved={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("密码"), {
    target: { value: "default-account-password" },
  });
  await userEvent.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(request).toHaveBeenCalledWith(
    `/connections/${source.id}/revisions`,
    expect.anything(),
    expect.objectContaining({
      body: expect.objectContaining({
        credential: { username: "", password: "default-account-password" },
      }),
    }),
  );
});

it("业务拒绝保留新凭据，切换章节不会丢失输入", async () => {
  const source = connection();
  const request = vi
    .spyOn(api, "request")
    .mockRejectedValue(new ApiError(400, "CREDENTIAL_INVALID", "凭据验证失败"));
  const editor = (section: "address" | "limits") => (
    <ConnectionEditor
      connection={source}
      section={section}
      canManage
      onSaved={vi.fn()}
    />
  );
  const view = render(editor("address"));
  fireEvent.change(screen.getByLabelText("用户名"), {
    target: { value: "operator" },
  });
  fireEvent.change(screen.getByLabelText("密码"), {
    target: { value: "kept-secret" },
  });
  view.rerender(editor("limits"));
  expect(screen.getByLabelText("密码")).not.toBeVisible();
  view.rerender(editor("address"));
  await userEvent.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("凭据验证失败");
  expect(screen.getByLabelText("用户名")).toHaveValue("operator");
  expect(screen.getByLabelText("密码")).toHaveValue("kept-secret");
  expect(request).toHaveBeenCalledTimes(1);
});

it("修订提交后清除秘密，刷新失败重试只读不重复写入", async () => {
  const source = connection();
  const saved = { ...source, revision: 3, credential_generation: 2 };
  const request = vi
    .spyOn(api, "request")
    .mockResolvedValueOnce(saved)
    .mockRejectedValueOnce(new Error("读取失败"))
    .mockResolvedValueOnce(saved);
  const onSaved = vi.fn();
  render(<ConnectionEditor connection={source} canManage onSaved={onSaved} />);
  fireEvent.change(screen.getByLabelText("用户名"), {
    target: { value: "operator" },
  });
  fireEvent.change(screen.getByLabelText("密码"), {
    target: { value: "submitted-secret" },
  });
  await userEvent.click(screen.getByRole("button", { name: "保存新修订" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "操作已提交，但状态刷新失败",
  );
  expect(screen.getByLabelText("密码")).toHaveValue("");
  expect(screen.getByLabelText("用户名")).toHaveValue("");
  expect(screen.getByLabelText("密码")).toBeDisabled();
  await userEvent.click(
    screen.getByRole("button", { name: "重新读取已保存连接" }),
  );
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(source.id));
  expect(
    request.mock.calls.filter(([, , options]) => options?.method === "POST"),
  ).toHaveLength(1);
  expect(request).toHaveBeenCalledTimes(3);
});
