import { Reference, DiagnosticText } from "../../components/DebugMode";
/** 消息与执行分列，重复业务请求不会在前端合并成一条消息。 */
import { Link } from "react-router-dom";
import { DataTable, RowActions } from "../../components/ui";
import { withReturnTo } from "../../hooks/useListLocation";
import { type KafkaMessage, messageTime } from "./contracts";
import { MessageStatus } from "./MessageStatus";

export function MessageTable({
  items,
  source,
}: {
  items: KafkaMessage[];
  source: string;
}) {
  return (
    <DataTable
      label="Kafka 消息目录"
      fixedColumns="both"
      className="message-directory-table"
    >
      <thead>
        <tr>
          <th>消息 / 来源</th>
          <th className="message-directory-policy">策略</th>
          <th className="message-directory-state">处理状态</th>
          <th className="message-directory-time">接收时间</th>
          <th className="message-actions-column">运行证据</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.id}>
            <td>
              <Link
                to={withReturnTo(
                  `/messages/${encodeURIComponent(item.id)}`,
                  source,
                )}
              >
                {item.topic} · {item.partition}:{item.offset}
              </Link>
              <small className="message-cell-secondary">
                <Reference value={item.source_id} />
              </small>
              <MessageMobileSummary message={item} />
            </td>
            <td className="message-directory-policy">
              {item.routing_mode === "TRIGGER" ? (
                <Link
                  to={withReturnTo(
                    `/messages/${encodeURIComponent(item.id)}?view=routes`,
                    source,
                  )}
                >
                  {item.route_count} 个策略处理
                </Link>
              ) : item.policy_id ? (
                <Link
                  to={withReturnTo(
                    `/policies/${encodeURIComponent(item.policy_id)}`,
                    source,
                  )}
                >
                  <Reference value={item.policy_name ?? item.policy_id} />
                </Link>
              ) : (
                "未归类"
              )}
              <small className="message-cell-secondary">
                {item.routing_mode === "TRIGGER"
                  ? "由触发器绑定"
                  : item.scenario}
              </small>
            </td>
            <td className="message-directory-state">
              <MessageStatus value={item.status} />
              {item.routing_mode === "TRIGGER" && (
                <small className="message-cell-secondary">
                  已接受 {item.accepted_routes} · 待提交 {item.pending_routes} ·
                  拒绝 {item.rejected_routes}
                </small>
              )}
              {item.error_code && (
                <small className="message-cell-secondary">
                  <DiagnosticText value={item.error_code} />
                </small>
              )}
            </td>
            <td className="message-time-cell message-directory-time">
              {messageTime(item.created_at)}
            </td>
            <td className="message-actions-column">
              <RowActions>
                {item.routing_mode === "TRIGGER" ? (
                  <Link
                    to={withReturnTo(
                      `/messages/${encodeURIComponent(item.id)}?view=routes`,
                      source,
                    )}
                  >
                    按策略查看证据
                  </Link>
                ) : item.run_id ? (
                  <Link
                    to={withReturnTo(
                      `/runs/${encodeURIComponent(item.run_id)}`,
                      source,
                    )}
                  >
                    查看运行证据
                  </Link>
                ) : (
                  "尚未产生运行"
                )}
              </RowActions>
            </td>
          </tr>
        ))}
      </tbody>
    </DataTable>
  );
}

/** 窄容器把必要事实保留在主列，避免策略和状态各自挤成竖排。 */
function MessageMobileSummary({ message }: { message: KafkaMessage }) {
  return (
    <div className="message-directory-mobile-summary">
      <span>
        {message.routing_mode === "TRIGGER"
          ? `策略处理：${message.route_count} 项`
          : `策略：${message.policy_name ?? message.policy_id ?? "未归类"}`}
      </span>
      <MessageStatus value={message.status} />
      {message.routing_mode === "TRIGGER" && (
        <small>
          已接受 {message.accepted_routes} · 待提交 {message.pending_routes} ·
          拒绝 {message.rejected_routes}
        </small>
      )}
      {message.error_code && (
        <small>
          错误：
          <DiagnosticText value={message.error_code} />
        </small>
      )}
      <small>接收：{messageTime(message.created_at)}</small>
    </div>
  );
}
