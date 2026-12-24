import { DiagnosticText } from "../../components/DebugMode";
/** 列表展示受权限保护的有界消息预览，完整载荷与固定目标由详情单独读取。 */
import { Link } from "react-router-dom";
import { DataTable, EllipsisText, RowActions } from "../../components/ui";
import { withReturnTo } from "../../hooks/useListLocation";
import { type Delivery } from "./contracts";
import { DeliveryRetry } from "./DeliveryRetry";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";
import { DeliveryStatus } from "./DeliveryStatus";
export function DeliveryTable({
  items,
  source,
  canReadData,
  canExecute,
  reload,
}: {
  items: Delivery[];
  source: string;
  canReadData: boolean;
  canExecute: boolean;
  reload: () => Promise<void>;
}) {
  return (
    <DataTable
      label="结果投递目录"
      fixedColumns="both"
      className="delivery-records-table"
    >
      <colgroup>
        <col />
        <col />
        <col />
        <col />
        <col />
      </colgroup>
      <thead>
        <tr>
          <th>Workflow</th>
          <th>消息内容</th>
          <th>发送时间</th>
          <th>发送状态</th>
          <th className="row-actions-column">操作</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.id}>
            <td>
              <EllipsisText
                text={item.policy_name ?? item.policy_id ?? "历史 Workflow"}
              />
              <small className="delivery-secondary">
                v{item.policy_version ?? "—"}
              </small>
            </td>
            <td>
              <EllipsisText
                text={
                  canReadData
                    ? (item.message_preview ?? "查看详情读取消息内容")
                    : "消息内容需数据读取权限"
                }
              />
            </td>
            <td>
              <EllipsisText
                text={
                  item.send_time
                    ? formatUtcDateTime(item.send_time)
                    : item.sent_at
                      ? formatUtcDateTime(item.sent_at)
                      : "尚未发送"
                }
              />
            </td>
            <td>
              <DeliveryStatus value={item.status} />
              {item.error_code && (
                <small className="delivery-secondary">
                  <DiagnosticText value={item.error_code} />
                </small>
              )}
            </td>
            <td className="row-actions-column">
              <RowActions>
                {canReadData ? (
                  <Link
                    className="ui-button ui-button--secondary ui-button--small delivery-record-action"
                    to={withReturnTo(
                      `/deliveries/${encodeURIComponent(item.id)}`,
                      source,
                    )}
                  >
                    查看详情
                  </Link>
                ) : (
                  <span>明细需数据读取权限</span>
                )}
                <DeliveryRetry
                  delivery={item}
                  reload={reload}
                  canExecute={canExecute}
                  label="重试投递"
                />
              </RowActions>
            </td>
          </tr>
        ))}
      </tbody>
    </DataTable>
  );
}
