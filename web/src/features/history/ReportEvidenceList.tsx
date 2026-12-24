import { Reference } from "../../components/DebugMode";
/** 有界证据分页；只有授权报告中的固定引用可链接，原数据仍走原权限入口。 */
import { usePagination } from "../../hooks/usePagination";
import { Link, useLocation } from "react-router-dom";
import { withReturnTo } from "../../hooks/useListLocation";
import {
  DataTable,
  JsonDetails,
  Pagination,
  Status,
} from "../../components/ui";
import { ReportDisplay, formatDuration, type ReportEvidence } from "./types";

function changeLabel(value: boolean | null): string {
  return value === null ? "未知" : value ? "有变化" : "无变化";
}
export function ReportEvidenceList({
  evidence,
  decision,
}: {
  evidence: ReportEvidence[];
  decision: boolean;
}) {
  const location = useLocation();
  const returnTo = `${location.pathname}${location.search}${location.hash}`;
  const { page, setPage, pageSize, setPageSize } = usePagination({
    initialPageSize: ReportDisplay.evidencePageSize,
  });
  const rows = evidence.slice(page * pageSize, (page + 1) * pageSize);
  return (
    <section aria-labelledby="report-evidence-title">
      <h3 id="report-evidence-title">样本与证据</h3>
      <p>
        逐条保留源运行、回放、固定摘要和快照引用。链接的读取权限由服务端单独检查。
      </p>
      <DataTable label="报告样本证据">
        <thead>
          <tr>
            <th>源运行 / 基线</th>
            <th>回放运行</th>
            <th>变化与限制</th>
            <th>固定引用</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((item) => (
            <tr key={item.replay_run_id}>
              <td>
                <Link
                  to={withReturnTo(
                    `/runs/${encodeURIComponent(item.source_run_id)}`,
                    returnTo,
                  )}
                >
                  <Reference value={item.source_run_id} />
                </Link>
                <small>
                  <Status value={item.source_status} /> ·{" "}
                  {formatDuration(item.source_elapsed_ms)}
                </small>
              </td>
              <td>
                <Link
                  to={withReturnTo(
                    `/runs/${encodeURIComponent(item.replay_run_id)}`,
                    returnTo,
                  )}
                >
                  <Reference value={item.replay_run_id} />
                </Link>
                <small>
                  <Status value={item.replay_status} /> ·{" "}
                  {formatDuration(item.replay_elapsed_ms)}
                </small>
              </td>
              <td>
                结果：{changeLabel(item.result_changed)}
                {decision && (
                  <small>决策字段：{changeLabel(item.decision_changed)}</small>
                )}
                {item.excluded_reason && (
                  <small>
                    {ReportDisplay.exclusions[item.excluded_reason] ??
                      item.excluded_reason}
                  </small>
                )}
                {item.snapshot_keys_truncated && (
                  <small>快照引用已裁剪，未展示全部来源。</small>
                )}
              </td>
              <td>
                <JsonDetails
                  title="查看固定版本与快照键"
                  value={{
                    baseline: item.baseline,
                    replay_version: item.replay_version,
                    source_snapshot_keys: item.source_snapshot_keys,
                    replay_snapshot_keys: item.replay_snapshot_keys,
                  }}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </DataTable>
      <Pagination
        pageSize={pageSize}
        onPageSizeChange={setPageSize}
        page={page}
        total={evidence.length}
        onChange={setPage}
      />
    </section>
  );
}
