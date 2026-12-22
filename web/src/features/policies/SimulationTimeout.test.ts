/** 使用可控计时的 HTTP 替身验证等待预算；超时和取消均不能自动重发模拟写请求。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { z } from "zod";
import { api, ApiRequestLimits, errorMessage } from "../../api/client";
import { policyApi } from "./api";

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(AbortSignal, "timeout").mockImplementation((milliseconds) => {
    const controller = new AbortController();
    setTimeout(
      () => controller.abort(new DOMException("等待超时", "TimeoutError")),
      milliseconds,
    );
    return controller.signal;
  });
});
afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function delayedTransport(milliseconds: number) {
  const transport = vi.fn<typeof fetch>(
    (_url, options) =>
      new Promise<Response>((resolve, reject) => {
        const signal = options?.signal;
        if (signal?.aborted) {
          reject(signal.reason);
          return;
        }
        const timer = setTimeout(
          () => resolve(Response.json({ run_id: "simulation-result" })),
          milliseconds,
        );
        signal?.addEventListener(
          "abort",
          () => {
            clearTimeout(timer);
            reject(signal.reason);
          },
          { once: true },
        );
      }),
  );
  vi.stubGlobal("fetch", transport);
  return transport;
}

it("普通读取与检查/发布仍在30秒停止，40秒模拟响应可完成", async () => {
  const transport = delayedTransport(40000);
  const ordinary = Promise.all(
    [
      api.request("/policies", z.unknown()),
      policyApi.action("candidate", "check", {
        expected_revision: 1,
        fixed_sample_runs: {},
        replay_run_ids: [],
      }),
      policyApi.action("candidate", "publish", {
        idempotency_key: "publish-once",
      }),
    ].map((request) => request.catch((error: unknown) => error)),
  );
  let simulationFinished = false;
  const simulation = policyApi
    .action("candidate", "simulate", {
      expected_revision: 1,
      business_id: "sim-1",
      inputs: {},
    })
    .then((result) => {
      simulationFinished = true;
      return result;
    });
  await vi.advanceTimersByTimeAsync(30000);
  expect(
    (await ordinary).map((error) =>
      error instanceof DOMException ? error.name : "unexpected",
    ),
  ).toEqual(["TimeoutError", "TimeoutError", "TimeoutError"]);
  expect(simulationFinished).toBe(false);
  await vi.advanceTimersByTimeAsync(10000);
  await expect(simulation).resolves.toEqual({ run_id: "simulation-result" });
  expect(transport).toHaveBeenCalledTimes(4);
});

it("模拟总等待150秒后保留未知提交提示且只发送一次", async () => {
  const transport = delayedTransport(200000);
  let finished = false;
  const result = policyApi
    .action("candidate", "simulate", {
      expected_revision: 1,
      business_id: "sim-2",
      inputs: {},
    })
    .catch((error: unknown) => {
      finished = true;
      return error;
    });
  await vi.advanceTimersByTimeAsync(149999);
  expect(finished).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  const error = await result;
  expect(error).toMatchObject({ name: "TimeoutError" });
  expect(errorMessage(error)).toContain("提交类操作请先核对状态");
  expect(transport).toHaveBeenCalledOnce();
});

it("自定义等待保留调用方取消信号，取消写请求不重发", async () => {
  const transport = delayedTransport(40000);
  const controller = new AbortController();
  const pending = api
    .request("/bounded-operation", z.unknown(), {
      method: "POST",
      timeoutMs: ApiRequestLimits.maxTimeoutMs,
      signal: controller.signal,
    })
    .catch((error: unknown) => error);
  const reason = new DOMException("离开当前页面", "AbortError");
  controller.abort(reason);
  expect(await pending).toBe(reason);
  expect(transport).toHaveBeenCalledOnce();
});

it.each([
  0,
  -1,
  1.5,
  Number.NaN,
  Number.POSITIVE_INFINITY,
  ApiRequestLimits.maxTimeoutMs + 1,
])("非法超时预算%s在发送前拒绝", async (timeoutMs) => {
  const transport = delayedTransport(40000);
  await expect(
    api.request("/policies", z.unknown(), { timeoutMs }),
  ).rejects.toBeInstanceOf(RangeError);
  expect(transport).not.toHaveBeenCalled();
});
