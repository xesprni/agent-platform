import { Reference } from "../../components/DebugMode";
import { usePagination } from "../../hooks/usePagination";
import { RefreshCw } from "lucide-react";
/** 分页读取触发历史；报告权限独立判断，计划后来改目标也可查历史分析报告。 */
import { useCallback, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Loading,
  Pagination,
  Panel,
  Status,
  Button,
  DataTable,
  IconButton,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { ScheduleAnalysisReport } from "./ScheduleAnalysisReport";
const triggerSchema = z.object({
  id: z.string(),
  revision: z.number(),
  status: z.string(),
  run_id: z.string().nullable(),
  window_start: z.string(),
  window_end: z.string(),
});
interface HistoryProps {
  scheduleId: string;
  name: string;
  onClose: () => void;
}
export function ScheduleHistory({ scheduleId, name, onClose }: HistoryProps) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [triggerId, setTriggerId] = useState("");
  const [readingReport, setReadingReport] = useState(false);
  const { can } = useAuth();
  const canReadReport = can("read") && can("edit") && can("data.read");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/schedules/${scheduleId}/triggers?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(triggerSchema),
          { signal },
        ),
      [scheduleId, page, pageSize],
    ),
  );
  return (
    <Panel title={`${name} · 运行历史`}>
      <div hidden={readingReport}>
        <div className="toolbar">
          <IconButton label="刷新历史" onClick={query.reload}>
            <RefreshCw size={16} aria-hidden="true" />
          </IconButton>
          <Button onClick={onClose}>关闭历史</Button>
        </div>
        <Loading
          {...query}
          retry={query.reload}
          empty={!query.data?.items.length}
        />
        <p className="muted">
          分析报告仅适用于 Agent 分析触发，非分析运行由服务端返回不可用。
        </p>
        {query.data && (
          <>
            <DataTable label="计划运行历史">
              <thead>
                <tr>
                  <th>触发 / 修订</th>
                  <th>业务窗口</th>
                  <th>状态</th>
                  <th>报告</th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((trigger) => (
                  <tr key={trigger.id}>
                    <td>
                      <Reference value={trigger.id} />
                      <small>r{trigger.revision}</small>
                    </td>
                    <td>
                      {trigger.window_start}
                      <small>至 {trigger.window_end}</small>
                    </td>
                    <td>
                      <Status value={trigger.status} />
                    </td>
                    <td>
                      {canReadReport && trigger.run_id ? (
                        <Button
                          onClick={() => {
                            setTriggerId(trigger.id);
                            setReadingReport(true);
                          }}
                        >
                          分析报告
                        </Button>
                      ) : (
                        <span>
                          {trigger.run_id ? "需要报告读取权限" : "尚无运行"}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
            <Pagination
              pageSize={pageSize}
              onPageSizeChange={setPageSize}
              page={page}
              total={query.data.total}
              onChange={setPage}
            />
          </>
        )}
      </div>
      {triggerId && canReadReport && (
        <section hidden={!readingReport}>
          <Button
            className="ui-header-action"
            onClick={() => setReadingReport(false)}
          >
            返回计划运行历史
          </Button>
          <ScheduleAnalysisReport
            key={triggerId}
            scheduleId={scheduleId}
            triggerId={triggerId}
          />
        </section>
      )}
    </Panel>
  );
}
