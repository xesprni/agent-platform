import { Reference, DebugOnly } from "../../components/DebugMode";
/** 持久回执事实分组；仅展示已校验的数据，不负责请求或推断源端影响。 */
import { Disclosure, JsonDetails } from "../../components/ui";
import type { DatabaseReceipt } from "./databaseReceiptContracts";
import {
  ReceiptCompletionStatus,
  ReceiptFields,
  ReceiptRecordStatus,
  ReceiptTime,
} from "./databaseReceiptDisplay";
import { DatabaseReceiptResult } from "./DatabaseReceiptResult";

/** 概况优先呈现双状态；低频标识与完整原文按需展开，不改变持久证据。 */
export function DatabaseReceiptFacts({
  receipt,
}: {
  receipt: DatabaseReceipt;
}) {
  const result = receipt.result;
  const platformError = receipt.error_code ?? result?.error_code;
  const sourceError = receipt.source_error_code ?? result?.source_error_code;
  const hasSourceError = sourceError !== null && sourceError !== undefined;
  return (
    <>
      <section aria-label="执行概况" className="database-receipt-overview">
        <ReceiptFields
          items={[
            {
              label: "平台记录状态",
              value: <ReceiptRecordStatus value={receipt.status} />,
            },
            {
              label: "源端完成状态",
              value: (
                <ReceiptCompletionStatus value={receipt.completion_state} />
              ),
            },
          ]}
        />
        <p className="database-receipt-note">
          平台状态表示回执的记录进度，源端状态表示执行是否确认完成。
        </p>
        {receipt.completion_state !== "completed" && (
          <p role="status" className="database-receipt-caution">
            {receipt.completion_state === "accepted"
              ? "源端仅确认受理，不能当作执行完成。"
              : "执行结果尚未确认，可能已经产生副作用。"}
            请依据执行编号与源端查询/任务编号核验；此处只读取，不重新执行 SQL。
          </p>
        )}
      </section>
      <div className="database-receipt-section database-receipt-times">
        <ReceiptFields
          items={[
            {
              label: "记录时间",
              value: <ReceiptTime value={receipt.created_at} />,
            },
            {
              label: "观察时间",
              value:
                receipt.observed_at !== null ? (
                  <ReceiptTime value={receipt.observed_at} />
                ) : (
                  "尚无确认观察"
                ),
            },
          ]}
        />
      </div>
      <section aria-label="执行结果" className="database-receipt-section">
        <h3>执行结果</h3>
        {result ? (
          <DatabaseReceiptResult result={result} />
        ) : (
          <p className="database-receipt-note">
            尚无可展示的结果正文；没有结果正文不表示未执行。
          </p>
        )}
      </section>
      <DebugOnly>
        {(platformError || hasSourceError) && (
          <section
            aria-label="错误信息"
            className="database-receipt-section database-receipt-errors"
          >
            <h3>错误信息</h3>
            <ReceiptFields
              items={[
                ...(platformError
                  ? [
                      {
                        label: "平台错误码",
                        value: <code>{platformError}</code>,
                      },
                    ]
                  : []),
                ...(hasSourceError
                  ? [{ label: "源端错误码", value: <code>{sourceError}</code> }]
                  : []),
              ]}
            />
          </section>
        )}
        <div className="database-receipt-technical">
          <Disclosure
            title="技术信息"
            description="完整执行标识、固定连接与源端追踪证据。"
            keepMounted={false}
          >
            <ReceiptFields
              items={[
                {
                  label: "执行编号",
                  value: (
                    <code>
                      <Reference value={receipt.execution_id} />
                    </code>
                  ),
                },
                {
                  label: "运行编号",
                  value: (
                    <code>
                      <Reference value={receipt.run_id} />
                    </code>
                  ),
                },
                {
                  label: "固定连接",
                  value: (
                    <code>
                      <Reference value={receipt.connection_id} /> · r
                      {receipt.connection_revision}
                    </code>
                  ),
                },
                ...(result
                  ? [
                      {
                        label: "源端查询编号",
                        value: (
                          <code>{result.source_query_id ?? "未提供"}</code>
                        ),
                      },
                      {
                        label: "源端任务编号",
                        value: <code>{result.source_job_id ?? "未提供"}</code>,
                      },
                      {
                        label: "凭据代次",
                        value: (
                          <code>
                            {result.credential_generation ?? "未提供"}
                          </code>
                        ),
                      },
                      {
                        label: "证据引用",
                        value: <code>{result.evidence_ref}</code>,
                      },
                      {
                        label: "采集时间",
                        value: <ReceiptTime value={result.captured_at} />,
                      },
                    ]
                  : []),
              ]}
            />
          </Disclosure>
        </div>
      </DebugOnly>
      <JsonDetails title="完整回执原文" value={receipt} />
    </>
  );
}
