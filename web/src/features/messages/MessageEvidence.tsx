import { DiagnosticText } from "../../components/DebugMode";
/** 原文和提交/操作记录按访问懒加载，分页不下载全部历史。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback } from "react";
import { Link } from "react-router-dom";
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  CodeBlock,
  DataTable,
  JsonDetails,
  Loading,
  Pagination,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { withReturnTo } from "../../hooks/useListLocation";
import {
  messagePayloadSchema,
  messageOperationSchema,
  messageAttemptSchema,
  MessagePresentation,
  messageTime,
} from "./contracts";
import { MessageStatus } from "./MessageStatus";

export function MessagePayload({ messageId }: { messageId: string }) {
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        const result = await api.request(
          `/kafka/messages/${encodeURIComponent(messageId)}/payload`,
          messagePayloadSchema,
          { signal },
        );
        if (result.message_id !== messageId)
          throw new Error("原文与当前消息不一致。");
        return result;
      },
      [messageId],
    ),
  );
  return (
    <>
      <Loading {...query} retry={query.reload} />
      {query.data && !query.error && (
        <>
          <p>
            {MessagePresentation.storage[query.data.storage_status] ??
              query.data.storage_status}
          </p>
          {query.data.storage_status === "AVAILABLE" &&
            (query.data.value_text !== null ? (
              <CodeBlock text={query.data.value_text} language="text" />
            ) : query.data.value_base64 !== null ? (
              <CodeBlock text={query.data.value_base64} language="base64" />
            ) : (
              <p>消息值为 null（墓碑消息）。</p>
            ))}
          <JsonDetails title="key、headers 与原始字节" value={query.data} />
        </>
      )}
    </>
  );
}

const recordSchema = z.union([messageOperationSchema, messageAttemptSchema]);
export function MessageRecords({
  messageId,
  section,
  source,
  routeId,
}: {
  messageId: string;
  section: "operations" | "attempts";
  source: string;
  routeId?: string;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/kafka/messages/${encodeURIComponent(messageId)}${routeId && section === "attempts" ? `/routes/${encodeURIComponent(routeId)}` : ""}/${section}?limit=${pageSize}&offset=${page * pageSize}${routeId && section === "operations" ? `&route_id=${encodeURIComponent(routeId)}` : ""}`,
          listSchema(recordSchema),
          { signal },
        ),
      [messageId, section, routeId, page, pageSize],
    ),
  );
  return (
    <>
      <Loading
        {...query}
        empty={!query.data?.items.length}
        retry={query.reload}
      />
      {Boolean(query.data?.items.length) && (
        <DataTable
          label={section === "operations" ? "消息操作记录" : "消息提交尝试"}
        >
          <thead>
            <tr>
              <th>操作</th>
              <th>状态 / 错误</th>
              <th>时间</th>
              <th>运行证据</th>
            </tr>
          </thead>
          <tbody>
            {query.data?.items.map((record) => (
              <tr key={record.id}>
                <td>
                  {"action" in record
                    ? (MessagePresentation.actions[record.action] ??
                      record.action)
                    : `第 ${record.attempt} 次提交`}
                </td>
                <td>
                  <MessageStatus
                    value={record.status}
                    operation={section === "operations"}
                  />
                  {"input_evidence" in record && record.input_evidence && (
                    <div>
                      <small className="message-cell-secondary">
                        触发器 r{record.input_evidence.trigger_revision}
                        {record.input_evidence.policy_version !== null &&
                          ` · 策略 v${record.input_evidence.policy_version}`}
                      </small>
                      {record.input_evidence.diagnostics.map(
                        (diagnostic, index) => (
                          <small className="message-cell-secondary" key={index}>
                            <DiagnosticText value={diagnostic.code} />
                            {diagnostic.target_field &&
                              ` · 目标 ${diagnostic.target_field}`}
                            {diagnostic.source_pointer !== null &&
                              ` · 来源 ${diagnostic.source_pointer || "消息根对象"}`}
                            {diagnostic.schema_path &&
                              ` · Schema ${diagnostic.schema_path}`}
                          </small>
                        ),
                      )}
                      <JsonDetails
                        title="消息输入校验证据"
                        value={record.input_evidence}
                      />
                    </div>
                  )}
                  {record.error_code && (
                    <small className="message-cell-secondary">
                      <DiagnosticText value={record.error_code} />
                    </small>
                  )}
                </td>
                <td>{messageTime(record.created_at)}</td>
                <td>
                  {"run_id" in record && record.run_id ? (
                    <Link
                      to={withReturnTo(
                        `/runs/${encodeURIComponent(record.run_id)}`,
                        source,
                      )}
                    >
                      查看运行
                    </Link>
                  ) : (
                    "未产生运行"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </>
  );
}
