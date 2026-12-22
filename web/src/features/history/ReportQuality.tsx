/** 节点和字段分别展示真实分母；缺图/旧字段声明不映射成零缺失。 */
import { DataTable } from "../../components/ui";
import {
  ReportDisplay,
  formatReportRate,
  type ReportStatistics,
} from "./types";

export function ReportQuality({ report }: { report: ReportStatistics }) {
  return (
    <section aria-labelledby="report-quality-title">
      <h3 id="report-quality-title">数据与特征质量</h3>
      <p>
        节点分母来自固定图中的数据与特征节点；字段分母来自固定声明。运行失败率与节点缺失率分别计算。
      </p>
      <DataTable label="固定节点与字段质量">
        <thead>
          <tr>
            <th>状态</th>
            <th>基线节点</th>
            <th>回放节点</th>
            <th>基线字段</th>
            <th>回放字段</th>
          </tr>
        </thead>
        <tbody>
          {ReportDisplay.quality.map(([status, label]) => (
            <tr key={status}>
              <th scope="row">{label}</th>
              <td>{formatReportRate(report.baseline.quality.nodes[status])}</td>
              <td>{formatReportRate(report.replay.quality.nodes[status])}</td>
              <td>
                {formatReportRate(report.baseline.quality.fields[status])}
              </td>
              <td>{formatReportRate(report.replay.quality.fields[status])}</td>
            </tr>
          ))}
        </tbody>
      </DataTable>
      {(
        [
          ["基线", report.baseline],
          ["回放", report.replay],
        ] as const
      ).map(([label, side]) => (
        <p key={label} className="muted">
          {label}：固定图未知 {side.quality.graph_unknown_runs} 个运行；
          字段契约未知 {side.quality.field_contract_unknown_nodes} 个节点；
          轨迹已裁剪 {side.quality.truncated_trace_runs} 个运行。
        </p>
      ))}
    </section>
  );
}
