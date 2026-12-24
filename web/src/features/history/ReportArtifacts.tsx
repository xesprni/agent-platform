import { Reference } from "../../components/DebugMode";
/** 计划只加载有界报告摘要，显式展开后才读取所选正文。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { useState } from "react";
import type { z } from "zod";
import { Button, DataTable, RowActions } from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { HistoryReportLoader } from "./HistoryReportLoader";
import { historyReportReferenceSchema } from "./types";

interface ReportArtifactsProps {
  items: z.infer<typeof historyReportReferenceSchema>[];
  truncated: boolean;
  schedule?: { scheduleId: string; triggerId: string };
}
export function ReportArtifacts({
  items,
  truncated,
  schedule,
}: ReportArtifactsProps) {
  const [selected, setSelected] = useState<string | null>(null);
  const visibleId = items.some((item) => item.id === selected)
    ? selected
    : null;
  return (
    <section aria-label="本次确定性报告产物">
      <h3>确定性报告</h3>
      {items.length === 0 ? (
        <p>未关联确定性分析报告。下方模型输出不能代替样本统计或已核实标签。</p>
      ) : (
        <>
          <DataTable label="本次生成的确定性报告">
            <thead>
              <tr>
                <th>报告 / 时间</th>
                <th>固定样本</th>
                <th>比较方式</th>
                <th className="row-actions-column">操作</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <th scope="row">
                    <Reference value={item.id} />
                    <small>{item.created_at}</small>
                  </th>
                  <td>
                    {item.sample_count} 个
                    <small>
                      策略 <Reference value={item.policy_id} />
                    </small>
                  </td>
                  <td>
                    {item.comparison_mode === "CANDIDATE"
                      ? "固定候选"
                      : "原版复核"}
                  </td>
                  <td className="row-actions-column">
                    <RowActions>
                      <Button
                        aria-expanded={visibleId === item.id}
                        onClick={() =>
                          setSelected(visibleId === item.id ? null : item.id)
                        }
                      >
                        {visibleId === item.id ? "收起" : "查看"}报告{" "}
                        <Reference value={item.id} />
                      </Button>
                    </RowActions>
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
          <OverlayPresence>
            {visibleId && (
              <FormDialog
                open
                title={`确定性报告 ${visibleId}`}
                contextKey={`${schedule?.scheduleId ?? "personal"}:${schedule?.triggerId ?? ""}:${visibleId}`}
                onClose={() => setSelected(null)}
              >
                <HistoryReportLoader reportId={visibleId} schedule={schedule} />
              </FormDialog>
            )}
          </OverlayPresence>
        </>
      )}
      {truncated && (
        <p role="status">本次报告产物超过展示上限，当前列表不完整。</p>
      )}
    </section>
  );
}
