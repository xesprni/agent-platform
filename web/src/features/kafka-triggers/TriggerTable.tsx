/** Topic 为主列；消费进程观测与启用配置分列，日志沿用触发器精确过滤。 */
import { Link } from "react-router-dom";
import {
  DataTable,
  EllipsisText,
  RowActions,
  Status,
  Tooltip,
  type StatusTone,
} from "../../components/ui";
import { withReturnTo } from "../../hooks/useListLocation";
import { TriggerStateToggle } from "./TriggerStateToggle";
import { TriggerPresentation, type KafkaTrigger } from "./types";

class ConsumerPresentation {
  static readonly states: Readonly<
    Record<string, { label: string; tone: StatusTone }>
  > = {
    STOPPED: { label: "已停止", tone: "neutral" },
    RUNNING: { label: "运行中", tone: "success" },
    ERROR: { label: "消费异常", tone: "danger" },
    UNKNOWN: { label: "未上报", tone: "warning" },
  };
}

export function TriggerTable({
  items,
  source,
  canEdit,
  canExecute,
  reload,
}: {
  items: KafkaTrigger[];
  source: string;
  canEdit: boolean;
  canExecute: boolean;
  reload: () => Promise<void>;
}) {
  return (
    <DataTable
      label="Kafka 消费触发器目录"
      fixedColumns="both"
      className="kafka-trigger-directory-table"
    >
      <colgroup>
        <col style={{ width: "17%" }} />
        <col style={{ width: "15%" }} />
        <col style={{ width: "8%" }} />
        <col style={{ width: "9%" }} />
        <col style={{ width: "9%" }} />
        <col style={{ width: "15%" }} />
        <col style={{ width: "12%" }} />
        <col style={{ width: "15%" }} />
      </colgroup>
      <thead>
        <tr>
          <th>Kafka Topic</th>
          <th>连接信息</th>
          <th>启用状态</th>
          <th>运行状态</th>
          <th>消费消息数</th>
          <th>消费策略</th>
          <th>创建时间</th>
          <th className="kafka-trigger-actions">操作</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => {
          const runtime =
            ConsumerPresentation.states[
              item.enabled ? (item.runtime_status ?? "UNKNOWN") : "STOPPED"
            ];
          return (
            <tr key={item.id}>
              <td>
                <Link
                  to={withReturnTo(
                    `/kafka-triggers/${encodeURIComponent(item.id)}`,
                    source,
                  )}
                >
                  <EllipsisText text={item.topic} />
                </Link>
                <small className="kafka-trigger-secondary">
                  <EllipsisText text={item.name} />
                </small>
              </td>
              <td>
                <EllipsisText text={item.connection_name} />
                <small className="kafka-trigger-secondary">
                  固定修订 r{item.connection_revision}
                </small>
              </td>
              <td>
                <Status
                  value={item.enabled ? "ENABLED" : "DISABLED"}
                  label={item.enabled ? "已启用" : "未启用"}
                  tone={item.enabled ? "success" : "neutral"}
                />
              </td>
              <td>
                <Tooltip content="依据消费进程最近 90 秒心跳；未上报表示没有新鲜观测，不代表已启动。">
                  <span tabIndex={0}>
                    <Status
                      value={item.runtime_status ?? "UNKNOWN"}
                      label={runtime.label}
                      tone={runtime.tone}
                    />
                  </span>
                </Tooltip>
              </td>
              <td>
                <Tooltip content="该触发器实际接收并持久化的消息数，包含接收后校验失败的消息；重试与重新执行不重复计数。">
                  <span tabIndex={0}>
                    {item.consumed_messages?.toLocaleString("zh-CN") ?? "—"}
                  </span>
                </Tooltip>
              </td>
              <td>
                <Link
                  to={withReturnTo(
                    `/policies/${encodeURIComponent(item.policy_id)}`,
                    source,
                  )}
                >
                  <EllipsisText text={item.policy_name} />
                </Link>
                <small className="kafka-trigger-secondary">
                  <EllipsisText
                    text={
                      TriggerPresentation.initialPositions[
                        item.initial_position
                      ]
                    }
                  />
                </small>
              </td>
              <td>
                <EllipsisText
                  text={new Date(item.created_at).toLocaleString("zh-CN")}
                />
              </td>
              <td className="kafka-trigger-actions">
                <RowActions>
                  {canEdit && (
                    <TriggerStateToggle
                      key={`${item.id}:${item.revision}`}
                      trigger={item}
                      canEdit={canEdit}
                      canExecute={canExecute}
                      reload={reload}
                      actionButton
                    />
                  )}
                  <Link
                    to={withReturnTo(
                      `/messages?trigger_id=${encodeURIComponent(item.id)}`,
                      source,
                    )}
                  >
                    消息 Log
                  </Link>
                </RowActions>
              </td>
            </tr>
          );
        })}
      </tbody>
    </DataTable>
  );
}
