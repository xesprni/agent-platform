/** 读取源运行公开编号；取消和卸载交共享查询 Hook，不从消息正文猜测业务关联。 */
import { useCallback } from "react";
import { api } from "../api/client";
import { runSchema } from "../api/contracts";
import { useRequest } from "./useRequest";

export function useSourceBusinessIdentity(runId: string | null) {
  return useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (!runId) return null;
        const run = await api.request(
          `/runs/${encodeURIComponent(runId)}`,
          runSchema,
          { signal },
        );
        if (run.id !== runId) throw new Error("源运行身份不一致，请重新读取。");
        return { businessId: run.business_id };
      },
      [runId],
    ),
  );
}
