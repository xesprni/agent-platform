/** 单条持久回执的只读正文；仅在明确选择后挂载，刷新失败不保留旧事实。 */
import { useCallback } from "react";
import { RefreshCw } from "lucide-react";
import { IconButton, Loading } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { databaseReceiptApi } from "./databaseReceiptApi";
import { DatabaseReceiptFacts } from "./DatabaseReceiptFacts";
import "./database-receipts.css";

/** 读取当前run与executionId对应的正文；卸载中止读取，不回源或重发SQL。 */
export function DatabaseExecutionReceiptDetail({
  runId,
  executionId,
}: {
  runId: string;
  executionId: string;
}) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        databaseReceiptApi.get({ runId, executionId }, signal),
      [runId, executionId],
    ),
  );
  return (
    <div className="database-receipt-detail">
      <div className="database-receipt-detail__heading">
        <h3>执行概况</h3>
        <IconButton
          label="刷新此回执"
          disabled={query.loading}
          onClick={query.reload}
        >
          <RefreshCw size={16} aria-hidden="true" />
        </IconButton>
      </div>
      <Loading {...query} retry={query.reload} />
      {query.data && !query.loading && !query.error && (
        <DatabaseReceiptFacts receipt={query.data} />
      )}
    </div>
  );
}
