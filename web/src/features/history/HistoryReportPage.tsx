/** 本人报告路由不持有或推测计划管理权限，服务端重新检查父运行边界。 */
import { useParams } from "react-router-dom";
import { Panel } from "../../components/ui";
import { TaskPage } from "../../components/TaskPage";
import { useReturnTo } from "../../hooks/useListLocation";
import { HistoryReportLoader } from "./HistoryReportLoader";

export function HistoryReportPage() {
  const { id = "" } = useParams();
  const backTo = useReturnTo("/runs");
  return (
    <TaskPage
      layout="workspace"
      scroll="delegated"
      title="历史分析证据"
      description="固定样本、版本和统计口径，保留未知与不足。"
      backTo={backTo}
      backLabel="返回来源页面"
    >
      <Panel className="history-report-panel">
        <HistoryReportLoader reportId={id} />
      </Panel>
    </TaskPage>
  );
}
