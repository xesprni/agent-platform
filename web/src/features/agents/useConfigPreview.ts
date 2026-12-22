/** 配置计算预览生命周期：首次自动读取，草稿变化合并请求，取消和迟到不污染新上下文。 */
import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../../api/client";

class PreviewDefaults {
  static readonly changeDelayMs = 300;
}
interface PreviewOptions<Value> {
  fingerprint: string;
  enabled?: boolean;
  load: (signal: AbortSignal) => Promise<Value>;
}
interface PreviewState<Value> {
  fingerprint: string;
  value?: Value;
  error: string;
  pending: boolean;
}

/** load放ref避免等价配置的新引用触发重复请求；指纹承担完整业务身份。 */
export function useConfigPreview<Value>({
  fingerprint,
  enabled = true,
  load,
}: PreviewOptions<Value>) {
  const loader = useRef(load);
  loader.current = load;
  const previous = useRef<string>();
  const [retryKey, setRetryKey] = useState(0);
  const [state, setState] = useState<PreviewState<Value>>({
    fingerprint,
    error: "",
    pending: enabled,
  });
  useEffect(() => {
    const controller = new AbortController();
    const delay =
      previous.current && previous.current !== fingerprint
        ? PreviewDefaults.changeDelayMs
        : 0;
    previous.current = fingerprint;
    setState({ fingerprint, error: "", pending: enabled });
    if (!enabled) return () => controller.abort();
    const timer = window.setTimeout(async () => {
      try {
        const value = await loader.current(controller.signal);
        if (!controller.signal.aborted)
          setState({ fingerprint, value, error: "", pending: false });
      } catch (failure) {
        if (!controller.signal.aborted)
          setState({
            fingerprint,
            error: errorMessage(failure),
            pending: false,
          });
      }
    }, delay);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [fingerprint, enabled, retryKey]);
  return {
    // 权限撤销时即刻隐藏旧结果，不能等 effect 清理后才停止展示。
    value:
      enabled && state.fingerprint === fingerprint ? state.value : undefined,
    error: enabled && state.fingerprint === fingerprint ? state.error : "",
    pending: enabled && (state.fingerprint !== fingerprint || state.pending),
    retry: () => setRetryKey((value) => value + 1),
  };
}
