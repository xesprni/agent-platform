/** 可取消的查询与串行 mutation；组件卸载后不更新状态，禁止重复提交。 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorMessage } from "../api/client";
/** 写入已成功后只重读权威状态；调用方按确认会话记录提交完成，重试不得重复写入。 */
export async function reloadConfirmedState(
  reload: () => void | Promise<void>,
): Promise<void> {
  try {
    await reload();
  } catch (cause) {
    throw new Error(
      `操作已提交，但状态刷新失败。再次确认将仅刷新状态。${errorMessage(cause)}`,
    );
  }
}
interface RequestOptions {
  /** 仅目录翻页启用。等待新页时保留上次结果，载入失败后不冒充当前页。 */
  keepPreviousData?: boolean;
  /** 不含分页参数的查询范围。身份、授权和筛选变化时不得复用旧页。 */
  previousDataKey?: string;
}

export function useRequest<T>(
  load: (signal: AbortSignal) => Promise<T>,
  { keepPreviousData = false, previousDataKey }: RequestOptions = {},
) {
  const request = useMemo(
    () => ({ load, previousDataKey }),
    [load, previousDataKey],
  );
  const [snapshot, setSnapshot] = useState<{
    request: typeof request;
    data: T;
  }>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const controllerRef = useRef<AbortController>();
  const activeLoad = useRef<typeof request>();
  const sameScope = snapshot?.request.previousDataKey === previousDataKey;
  const data =
    snapshot?.request === request || (keepPreviousData && sameScope && !error)
      ? snapshot?.data
      : undefined;
  /** 先等待权威数据重读再完成关键动作；旧请求和卸载结果不得覆盖新页面。 */
  const reloadAsync = useCallback(async (): Promise<void> => {
    // 已结束的动作可能仍持有旧回调，不能因此中止新对象的查询或在卸载后重新发请求。
    if (activeLoad.current !== request)
      throw new DOMException("请求上下文已失效", "AbortError");
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setLoading(true);
    setError("");
    try {
      const value = await request.load(controller.signal);
      if (controller.signal.aborted)
        throw new DOMException("请求已失效", "AbortError");
      setSnapshot({ request, data: value });
    } catch (cause) {
      if (!controller.signal.aborted) setError(errorMessage(cause));
      throw cause;
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [request]);
  const reload = useCallback(() => {
    void reloadAsync().catch(() => undefined);
  }, [reloadAsync]);
  useEffect(() => {
    activeLoad.current = request;
    setSnapshot((previous) =>
      keepPreviousData &&
      previous?.request.previousDataKey === request.previousDataKey
        ? previous
        : undefined,
    );
    reload();
    return () => {
      activeLoad.current = undefined;
      controllerRef.current?.abort();
    };
  }, [request, reload, keepPreviousData]);
  // 翻页后的首帧也标记加载中，避免旧 total 触发新页码收缩或启动旧轮询。
  return {
    data,
    error,
    loading: loading || activeLoad.current !== request,
    reload,
    reloadAsync,
  };
}

export function useMutation() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const busy = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const run = async (
    action: () => Promise<void>,
    success = "服务端已完成操作。",
  ): Promise<void> => {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    setNotice("");
    try {
      await action();
      if (mounted.current) setNotice(success);
    } catch (cause) {
      if (mounted.current) setError(errorMessage(cause));
    } finally {
      busy.current = false;
      if (mounted.current) setPending(false);
    }
  };
  return { pending, error, notice, run };
}
