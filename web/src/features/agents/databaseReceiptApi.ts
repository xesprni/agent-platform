/** 核验仅使用平台回执 GET；按运行发现 execution_id，禁止从消息文本猜测或回源执行。 */
import { api } from "../../api/client";
import {
  databaseReceiptPageSchema,
  databaseReceiptSchema,
} from "./databaseReceiptContracts";
export const databaseReceiptApi = {
  list(
    query: { runId: string; page: number; pageSize: number },
    signal: AbortSignal,
  ) {
    const search = new URLSearchParams({
      run_id: query.runId,
      offset: String(query.page * query.pageSize),
      limit: String(query.pageSize),
    });
    return api.request(
      `/database-executions?${search}`,
      databaseReceiptPageSchema.refine(
        (value) => value.items.every((item) => item.run_id === query.runId),
        "回执目录与当前运行不一致",
      ),
      { signal },
    );
  },
  get(query: { runId: string; executionId: string }, signal: AbortSignal) {
    return api.request(
      `/database-executions/${encodeURIComponent(query.executionId)}`,
      databaseReceiptSchema.refine(
        (value) =>
          value.run_id === query.runId &&
          value.execution_id === query.executionId,
        "回执与所选运行或执行编号不一致",
      ),
      { signal },
    );
  },
};
