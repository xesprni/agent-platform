/** 每次显式测试先撤掉旧结果，防止失败后沿用上次工具列表。卸载时取消本次 HTTP 等待。 */
import { useEffect, useRef, useState } from "react";
import { useMutation } from "../../hooks/useRequest";

export function useConnectionTest<T>(
  request: (signal: AbortSignal) => Promise<T>,
) {
  const mutation = useMutation();
  const [result, setResult] = useState<T>();
  const controller = useRef<AbortController>();
  useEffect(() => () => controller.current?.abort(), []);

  const start = () =>
    void mutation.run(async () => {
      const current = new AbortController();
      controller.current = current;
      setResult(undefined);
      const receipt = await request(current.signal);
      if (!current.signal.aborted) setResult(receipt);
    }, "服务端测试已返回。");

  return { ...mutation, result, start };
}
