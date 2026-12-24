/** 从历史发布版创建新草稿需显式纠正旧目标，取消和重读失败不得修改源版本或重复创建。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { ApiError } from "../../api/client";
import { resultOutputSchema } from "../../api/resultOutputContracts";
import { emptyBundle, policyApi } from "./api";
import { PolicyOperations } from "./PolicyOperations";
vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
it("创建确认默认不纠正，明确选择只改新副本，创建成功后刷新失败仅重读", async () => {
  const change = {
    id: "published",
    policy_id: "policy",
    revision: 1,
    status: "PUBLISHED",
    base_version: null,
    content_digest: "original-digest",
    bundle: {
      ...emptyBundle(),
      outputs: [
        {
          ...resultOutputSchema.parse({
            id: "old-mysql",
            kind: "mysql",
            max_attempts: 7,
          }),
          connection_ref: "external-mysql",
        },
        resultOutputSchema.parse({
          id: "events",
          kind: "kafka",
          connection_ref: "kafka",
          topic: "review",
        }),
      ],
    },
  };
  const original = structuredClone(change);
  const create = vi
    .spyOn(policyApi, "createChange")
    .mockRejectedValueOnce(
      new ApiError(422, "INVALID_BUNDLE", "服务端拒绝本次草稿"),
    )
    .mockResolvedValue({ ...change, id: "new-draft", status: "DRAFT" });
  const reload = vi
    .fn<() => Promise<void>>()
    .mockRejectedValueOnce(new Error("刷新失败"))
    .mockResolvedValue(undefined);
  const onCreated = vi.fn();
  render(
    <PolicyOperations
      policy={{
        id: "policy",
        name: "历史策略",
        scenario: "review",
        active_version: 1,
      }}
      change={change}
      dirty={false}
      refreshing={false}
      reload={reload}
      onCreated={onCreated}
      onDirtyChange={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "创建新草稿" }));
  let dialog = screen.getByRole("alertdialog");
  const label = "将新草稿的历史 MySQL 输出改为应用库";
  expect(
    within(dialog).getByRole("checkbox", { name: label }),
  ).not.toBeChecked();
  expect(dialog).toHaveTextContent("old-mysql");
  expect(dialog).toHaveTextContent("external-mysql");
  fireEvent.click(within(dialog).getByRole("button", { name: "确认创建草稿" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "请明确选择",
  );
  expect(create).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("checkbox", { name: label }));
  fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
  expect(create).not.toHaveBeenCalled();
  expect(change).toEqual(original);
  fireEvent.click(screen.getByRole("button", { name: "创建新草稿" }));
  dialog = screen.getByRole("alertdialog");
  expect(
    within(dialog).getByRole("checkbox", { name: label }),
  ).not.toBeChecked();
  fireEvent.click(within(dialog).getByRole("checkbox", { name: label }));
  fireEvent.click(within(dialog).getByRole("button", { name: "确认创建草稿" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "服务端拒绝本次草稿",
  );
  expect(within(dialog).getByRole("checkbox", { name: label })).toBeChecked();
  expect(
    within(dialog).getByRole("checkbox", { name: label }),
  ).not.toBeDisabled();
  expect(change).toEqual(original);
  expect(reload).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "确认创建草稿" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "操作已提交",
  );
  expect(within(dialog).getByRole("checkbox", { name: label })).toBeDisabled();
  expect(create).toHaveBeenCalledTimes(2);
  const submitted = create.mock.calls[0][1];
  expect(submitted.outputs?.[0]).toEqual(
    resultOutputSchema.parse({
      id: "old-mysql",
      kind: "mysql",
      max_attempts: 7,
    }),
  );
  expect(submitted.outputs?.[1]).toEqual(original.bundle.outputs[1]);
  expect(submitted.connections).toEqual(original.bundle.connections);
  expect(change).toEqual(original);
  fireEvent.click(within(dialog).getByRole("button", { name: "确认创建草稿" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(create).toHaveBeenCalledTimes(2);
  expect(reload).toHaveBeenCalledTimes(2);
  expect(onCreated).toHaveBeenCalledWith("new-draft");
});
