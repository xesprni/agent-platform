/** 按状态保留失败样本与时间覆盖，不将回放省去外部I/O解释为生产收益。 */
import { DataTable, Status } from "../../components/ui";
import { formatDuration, type ReportStatistics } from "./types";

export function ReportTiming({ report }: { report: ReportStatistics }) {
  return (
    <section aria-labelledby="report-timing-title">
      <h3 id="report-timing-title">端到端耗时</h3>
      <p>
        {report.timing_note}
        。时间为接受到完成，含排队与执行；缺失或逆序的时间保持未知。
      </p>
      <DataTable label="按运行状态统计的耗时">
        <thead>
          <tr>
            <th>对象</th>
            <th>运行状态</th>
            <th>时间覆盖 / 样本</th>
            <th>总耗时</th>
            <th>平均耗时</th>
          </tr>
        </thead>
        <tbody>
          {(
            [
              ["基线", report.baseline],
              ["回放", report.replay],
            ] as const
          ).flatMap(([label, side]) =>
            side.timing.map((item) => (
              <tr key={`${label}:${item.status}`}>
                <th scope="row">{label}</th>
                <td>
                  <Status value={item.status} />
                </td>
                <td>
                  {item.available} / {item.samples}
                </td>
                <td>{formatDuration(item.total_ms)}</td>
                <td>{formatDuration(item.mean_ms)}</td>
              </tr>
            )),
          )}
        </tbody>
      </DataTable>
    </section>
  );
}
