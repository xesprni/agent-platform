/** 当前会话独立于目录分页读取；精确编号与上下文不匹配时不能回退为其它会话。 */
import { useCallback } from "react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { useRequest } from "../../hooks/useRequest";
import { threadSchema } from "./types";

interface PinnedThreadQuery {
  scopeKey: string;
  threadId: string;
  profileId: string;
  policyId?: string;
  changeId?: string | null;
}

/** 目录变更不重建此查询；权限错误和空结果保留未知，不猜测占用已经释放。 */
export function usePinnedThread({
  scopeKey,
  threadId,
  profileId,
  policyId,
  changeId,
}: PinnedThreadQuery) {
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (!threadId) return { scopeKey, thread: undefined };
        const search = new URLSearchParams({
          profile_id: profileId,
          thread_id: threadId,
          offset: "0",
          limit: "1",
        });
        if (policyId) search.set("policy_id", policyId);
        if (changeId) search.set("change_id", changeId);
        const result = await api.request(
          `/agent-threads?${search}`,
          listSchema(threadSchema),
          { signal },
        );
        const thread = result.items.find(
          (item) =>
            item.id === threadId &&
            item.profile_id === profileId &&
            (!policyId ||
              (item.policy_context?.policy_id === policyId &&
                item.policy_context?.change_id === changeId)),
        );
        return { scopeKey, thread };
      },
      [scopeKey, threadId, profileId, policyId, changeId],
    ),
  );
  const thread =
    !query.error &&
    query.data?.scopeKey === scopeKey &&
    query.data.thread?.id === threadId
      ? query.data.thread
      : undefined;
  return { ...query, thread };
}
