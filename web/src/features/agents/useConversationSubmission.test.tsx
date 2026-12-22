/** 同一作用域离开再返回也属于新世代，旧提交不能让新编写器永久占用。 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useConversationSubmission } from "./useConversationSubmission";
import { api } from "../../api/client";

vi.mock("../../api/client", async (loadOriginal) => {
  const original = await loadOriginal<typeof import("../../api/client")>();
  return { ...original, api: { ...original.api, request: vi.fn() } };
});

afterEach(() => {
  vi.clearAllMocks();
});

it("A到B再回A时隔离旧pending和迟到创建回执，新尝试仍可发送", async () => {
  let finishCreate: (value: unknown) => void = () => {};
  const creation = new Promise((resolve) => {
    finishCreate = resolve;
  });
  const request = vi.mocked(api.request);
  request.mockImplementationOnce(() => creation);
  const onCreated = vi.fn();
  const onAccepted = vi.fn();
  const options = {
    profileId: "profile",
    threadId: "",
    profileRevision: undefined,
    debug: true,
    target: { revision: 1, inputMode: "text" as const, memoryEnabled: true },
    canSubmit: true,
    canExecute: true,
    canDebug: true,
    onCreated,
    onAccepted,
    onRejected: vi.fn(),
  };
  const hook = renderHook(
    ({ scopeKey }) => useConversationSubmission({ ...options, scopeKey }),
    { initialProps: { scopeKey: "A" } },
  );
  let oldSend: Promise<void> = Promise.resolve();
  act(() => {
    oldSend = hook.result.current
      .send({ content: "旧消息", idempotency_key: "old" })
      .catch(() => undefined);
  });
  expect(hook.result.current.pending).toBe(true);
  hook.rerender({ scopeKey: "B" });
  hook.rerender({ scopeKey: "A" });
  expect(hook.result.current.pending).toBe(false);
  expect(hook.result.current.locked).toBe(false);
  expect(hook.result.current.retryable).toBe(false);
  await act(async () => {
    finishCreate({ id: "old-thread", profile_revision: 1, input_mode: "text" });
    await oldSend;
  });
  expect(onCreated).not.toHaveBeenCalled();
  expect(onAccepted).not.toHaveBeenCalled();
  expect(request).toHaveBeenCalledTimes(1);
  expect(hook.result.current.pending).toBe(false);
  request.mockResolvedValueOnce({
    id: "new-thread",
    profile_revision: 1,
    input_mode: "text",
  });
  request.mockResolvedValueOnce({ id: "new-run", status: "QUEUED" });
  await act(async () => {
    await hook.result.current.send({
      content: "新消息",
      idempotency_key: "new",
    });
  });
  expect(onCreated).toHaveBeenCalledWith(
    expect.objectContaining({ id: "new-thread" }),
  );
  expect(onAccepted).toHaveBeenCalledWith("new-thread", {
    id: "new-run",
    status: "QUEUED",
  });
  expect(request).toHaveBeenCalledTimes(3);
});
