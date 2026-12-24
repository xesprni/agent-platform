import {
  TraceId,
  DiagnosticText,
  useDebugMode,
  Reference,
} from "../../components/DebugMode";
/** 展示已持久化的有效结果和原始失败事实，不从当前策略推导兜底。 */
import { z } from "zod";
import type { runSchema } from "../../api/contracts";
import { JsonDetails, JsonView, Status } from "../../components/ui";

type ResultEvidence = Pick<
  z.infer<typeof runSchema>,
  "result" | "effective_result" | "fallback_result" | "result_source" | "error"
> & { business_id?: string | null };

export function RunResult({ evidence }: { evidence: ResultEvidence }) {
  const { enabled } = useDebugMode();
  const failure = z
    .object({ message: z.string().optional(), trace_id: z.string().optional() })
    .safeParse(evidence.error).data;
  const fallback = evidence.result_source === "FALLBACK";
  // 老接口没有 effective_result；显式 null 则仍表示尚无可消费结果。
  const effective =
    evidence.effective_result === undefined
      ? evidence.result
      : evidence.effective_result;
  return (
    <>
      <h3>业务结果</h3>
      {fallback && (
        <p role="status">
          <Status value="FALLBACK" label="使用兜底结果" tone="warning" />
          {evidence.business_id && (
            <>
              关联业务 ID{" "}
              <code>
                <Reference value={evidence.business_id} />
              </code>
              。
            </>
          )}
          执行状态为失败或超时。
        </p>
      )}
      {effective != null ? (
        <JsonView value={effective} />
      ) : (
        <p className="muted">服务端尚未返回业务结果。</p>
      )}
      {fallback && (
        <JsonDetails title="原始执行结果" value={evidence.result ?? null} />
      )}
      {evidence.error != null && (
        <div role="alert">
          <h3>运行错误</h3>
          {enabled ? (
            <>
              <TraceId value={failure?.trace_id} />
              <JsonView value={evidence.error} />
            </>
          ) : (
            <p>
              <DiagnosticText
                value={
                  failure?.message ||
                  "请检查任务设置和服务连接，确认运行状态后再试。"
                }
              />
            </p>
          )}
        </div>
      )}
    </>
  );
}
