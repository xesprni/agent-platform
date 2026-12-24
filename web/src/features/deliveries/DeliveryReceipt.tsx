import { useDebugMode } from "../../components/DebugMode";
/** HTTP 回执优先呈现响应摘要，长证据按需展开；历史回执不虚构缺失内容。 */
import { z } from "zod";
import { Disclosure, JsonDetails } from "../../components/ui";

const httpReceiptSchema = z.object({
  http_status: z.number(),
  event_id: z.string().optional(),
  response_headers: z
    .array(z.object({ name: z.string(), value: z.string() }))
    .optional(),
  response_body: z.string().optional(),
  response_body_bytes: z.number().optional(),
  response_body_truncated: z.boolean().optional(),
  response_body_read_error: z.boolean().optional(),
});

export function DeliveryReceipt({
  receipt,
  attempt,
}: {
  receipt: Record<string, unknown> | null;
  attempt: number;
}) {
  const { enabled } = useDebugMode();
  const parsed = httpReceiptSchema.safeParse(receipt);
  if (!parsed.success)
    return <JsonDetails title={`第 ${attempt} 次回执`} value={receipt} />;
  const response = parsed.data;
  if (!enabled) {
    const success = response.http_status >= 200 && response.http_status < 300;
    return (
      <p>
        第 {attempt} 次回执 ·{" "}
        {success ? "接收方已确认" : "尚未确认，请核对接收服务后再操作。"}
      </p>
    );
  }
  return (
    <Disclosure title={`第 ${attempt} 次回执`} keepMounted={false}>
      <div className="http-receipt">
        <dl className="http-receipt__summary">
          <dt>响应状态</dt>
          <dd>HTTP {response.http_status}</dd>
          <dt>事件编号</dt>
          <dd>{response.event_id || "—"}</dd>
          <dt>正文采集</dt>
          <dd>
            {response.response_body === undefined
              ? "历史记录未采集"
              : `${response.response_body_bytes ?? 0} 字节${response.response_body_truncated ? "（已截断，最多保存 64 KiB）" : ""}`}
          </dd>
        </dl>
        <Disclosure
          title={`响应头${response.response_headers ? `（${response.response_headers.length}）` : ""}`}
          keepMounted={false}
        >
          {response.response_headers ? (
            <dl className="http-receipt__headers">
              {response.response_headers.map((header, index) => (
                <div key={`${header.name}:${index}`}>
                  <dt>{header.name}</dt>
                  <dd>{header.value}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="delivery-secondary">此历史回执未采集响应头。</p>
          )}
        </Disclosure>
        <Disclosure title="响应正文" keepMounted={false}>
          {response.response_body_read_error && (
            <p role="status">
              正文读取未完成，以下为已采集部分；HTTP 成功状态已确认。
            </p>
          )}
          {response.response_body === undefined ? (
            <p className="delivery-secondary">此历史回执未采集响应正文。</p>
          ) : response.response_body === "" ? (
            <p className="delivery-secondary">响应正文为空。</p>
          ) : (
            <pre className="http-receipt__body">{response.response_body}</pre>
          )}
        </Disclosure>
        <JsonDetails title="原始回执 JSON" value={receipt} />
      </div>
    </Disclosure>
  );
}
