/** 来源或 Topic 草稿变化后读取现有订阅，取消旧请求，不让迟到结果覆盖当前选择。 */
import { useCallback, useEffect, useState } from "react";
import { useRequest } from "../../hooks/useRequest";
import { triggerApi } from "./api";

class SubscriptionLookupTiming {
  static readonly debounceMs = 300;
}
export function useTriggerSubscription(connectionId: string, topic: string) {
  const key = JSON.stringify([connectionId, topic.trim()]);
  const [settled, setSettled] = useState(key);
  useEffect(() => {
    const timer = window.setTimeout(
      () => setSettled(key),
      SubscriptionLookupTiming.debounceMs,
    );
    return () => window.clearTimeout(timer);
  }, [key]);
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (!connectionId || !topic.trim() || settled !== key) return null;
        const response = await triggerApi.subscriptions(
          new URLSearchParams({
            connection_id: connectionId,
            topic: topic.trim(),
            limit: "1",
            offset: "0",
          }),
          signal,
        );
        const item = response.items[0];
        if (
          item &&
          (item.connection_id !== connectionId || item.topic !== topic.trim())
        )
          throw new Error("订阅与当前来源或 Topic 不一致。");
        return item ?? null;
      },
      [connectionId, topic, settled, key],
    ),
  );
  return { ...query, settling: key !== settled };
}
