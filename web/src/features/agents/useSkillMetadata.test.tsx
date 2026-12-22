/** 元数据补查有界且可取消；缓存只保留当前绑定，不保留目录携带的正文。 */
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useSkillMetadata } from "./useSkillMetadata";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function metadata(id: string) {
  return {
    id,
    name: `资源 ${id}`,
    description: "说明",
    revision: 5,
    enabled: true,
  };
}

it("本页绑定直接复用窄字段，移除后清缓存且不保留大正文", async () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const directory = [{ ...metadata("a"), content: "大正文" }];
  const view = renderHook(
    ({ ids }) => useSkillMetadata({ ids, directory, directoryLoading: false }),
    { initialProps: { ids: ["a"] } },
  );
  await waitFor(() =>
    expect(view.result.current.entries.get("a")).toEqual({
      status: "ready",
      value: metadata("a"),
    }),
  );
  expect(fetcher).not.toHaveBeenCalled();
  view.rerender({ ids: [] });
  expect(view.result.current.entries.size).toBe(0);
});

it("离页补查最多两个并发，全部使用不带正文的metadata投影", async () => {
  const pending: Array<{ id: string; complete: () => void }> = [];
  const paths: string[] = [];
  let active = 0;
  let maximum = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: string) => {
      paths.push(String(input));
      const url = new URL(String(input), "http://localhost");
      const id = url.pathname.split("/").at(-1) ?? "";
      active++;
      maximum = Math.max(maximum, active);
      return new Promise<Response>((resolve) =>
        pending.push({
          id,
          complete: () => {
            active--;
            resolve(Response.json(metadata(id)));
          },
        }),
      );
    }),
  );
  const ids = ["a", "b", "c", "d"];
  const view = renderHook(() =>
    useSkillMetadata({ ids, directory: undefined, directoryLoading: false }),
  );
  expect(paths).toHaveLength(2);
  await act(async () => pending[0].complete());
  expect(paths).toHaveLength(3);
  await act(async () => pending[1].complete());
  expect(paths).toHaveLength(4);
  await act(async () => {
    pending[2].complete();
    pending[3].complete();
  });
  expect(view.result.current.entries.size).toBe(4);
  expect(maximum).toBe(2);
  expect(paths.every((path) => path.endsWith("?metadata_only=true"))).toBe(
    true,
  );
});

it("绑定替换后中止旧查询，忽略迟到旧资源，失败只在显式重试后重读", async () => {
  let oldComplete: (value: Response) => void = () => undefined;
  let oldSignal: AbortSignal | undefined;
  let currentCalls = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options: RequestInit) => {
      if (String(input).includes("/old?")) {
        oldSignal = options.signal ?? undefined;
        return new Promise<Response>((resolve) => {
          oldComplete = resolve;
        });
      }
      currentCalls++;
      if (currentCalls === 1)
        return Response.json(
          { error: { code: "ASSET_NOT_FOUND", message: "资源不存在" } },
          { status: 404 },
        );
      return Response.json(metadata("new"));
    }),
  );
  const view = renderHook(
    ({ ids }) =>
      useSkillMetadata({ ids, directory: undefined, directoryLoading: false }),
    { initialProps: { ids: ["old"] } },
  );
  view.rerender({ ids: ["new"] });
  await waitFor(() =>
    expect(view.result.current.entries.get("new")?.status).toBe("error"),
  );
  expect(oldSignal?.aborted).toBe(true);
  await act(async () => oldComplete(Response.json(metadata("old"))));
  expect(view.result.current.entries.has("old")).toBe(false);
  expect(currentCalls).toBe(1);
  act(() => view.result.current.retry("new"));
  await waitFor(() =>
    expect(view.result.current.entries.get("new")?.status).toBe("ready"),
  );
  expect(currentCalls).toBe(2);
});
