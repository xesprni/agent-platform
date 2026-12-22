/** 展示真实账本和审计证据；预留、已报告、未知、活动时长及人工等待分别表达。 */
import { useCallback } from "react";
import {
  JsonDetails,
  Loading,
  MetadataList,
  Pagination,
  Status,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { usePagination } from "../../hooks/usePagination";
import { useAuth } from "../auth/AuthProvider";
import { agentManagementApi } from "./managementApi";
import type { AgentUsageData } from "./managementContracts";
import { AgentHistoryTime, reportedTokens } from "./agentHistoryDisplay";
import "./agent-management.css";

/** 只有明确 recorded、零秒且无区间，才表示已验证本次没有人工等待。 */
function hasNoWait(usage: AgentUsageData): boolean {
  return (
    usage.human_wait_status === "recorded" &&
    usage.human_wait_seconds === 0 &&
    usage.human_wait_intervals.length === 0
  );
}
function UsageFacts({ usage }: { usage: AgentUsageData }) {
  return (
    <>
      <section className="agent-usage-group" aria-label="用量与预算">
        <h3>用量与预算</h3>
        <MetadataList
          items={[
            { label: "模型请求预留次数", value: usage.model_reservations },
            { label: "工具调用预留次数", value: usage.tool_reservations },
            {
              label: "预算占用 token",
              value: usage.budget_tokens.toLocaleString(),
            },
            {
              label: "已报告输入 token",
              value: reportedTokens(usage.reported_input_tokens),
            },
            {
              label: "已报告输出 token",
              value: reportedTokens(usage.reported_output_tokens),
            },
            {
              label: "已报告总 token",
              value: reportedTokens(usage.reported_total_tokens),
            },
          ]}
        />
      </section>
      <section className="agent-usage-group" aria-label="观测覆盖">
        <h3>观测覆盖</h3>
        <MetadataList
          items={[
            {
              label: "请求账本覆盖",
              value: { unknown: "未知", partial: "部分", complete: "完整" }[
                usage.coverage
              ],
            },
            {
              label: "观测方式",
              value:
                usage.instrumentation === "physical_requests"
                  ? "物理请求账本"
                  : "未接入请求观测",
            },
            {
              label: "已记录 / 已报告 / 用量未知的请求",
              value: `${usage.recorded_attempts} / ${usage.reported_attempts} / ${usage.unknown_usage_attempts}`,
            },
          ]}
        />
      </section>
      <section className="agent-usage-group" aria-label="时间记录">
        <h3>时间记录</h3>
        <MetadataList
          items={[
            {
              label: "已记录活动时间",
              value: `${usage.active_seconds_recorded} 秒`,
            },
            {
              label: "运行墙钟时间",
              value: `${usage.wall_seconds} 秒（${usage.wall_complete ? "已结束" : "尚未结束"}）`,
            },
            {
              label: "人工等待时间",
              value:
                usage.human_wait_status === "recorded" &&
                usage.human_wait_seconds !== null
                  ? hasNoWait(usage)
                    ? "未记录人工等待（0 秒）"
                    : `${usage.human_wait_seconds} 秒（成对暂停 / 恢复审计）`
                  : "未知（无完整唯一审计区间）",
            },
          ]}
        />
      </section>
      <p className="agent-history-note">
        预留次数不证明请求已发送，也不代表已计费。预算占用含预留与已知消耗；已报告
        token
        仅覆盖收到用量的请求。账本覆盖完整不表示每次请求都有用量报告。不估算价格或收益，也不以墙钟减活动时间推算人工等待。
      </p>
    </>
  );
}
export function AgentUsage({ runId }: { runId: string }) {
  const { can, user } = useAuth();
  if (!can("read")) return <p>当前身份无读取运行用量的权限。</p>;
  return (
    <UsageSession
      key={`${user?.tenant_id}:${user?.id}:${runId}`}
      runId={runId}
    />
  );
}
function UsageSession({ runId }: { runId: string }) {
  const { can, user } = useAuth();
  const identity = user ? `${user.tenant_id}:${user.id}` : null;
  const allowed = can("read");
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed && identity
          ? agentManagementApi.usage({ runId, page, pageSize }, signal)
          : Promise.resolve(null),
      [allowed, identity, runId, page, pageSize],
    ),
  );
  if (!allowed) return <p>当前身份无读取运行用量的权限。</p>;
  return (
    <div className="agent-management-section agent-usage-detail">
      <Loading {...query} retry={query.reload} />
      {query.data && !query.error && (
        <>
          <p className="agent-record-notice">{query.data.notice}</p>
          <UsageFacts usage={query.data} />
          <JsonDetails
            title="查看运行固定预算"
            value={query.data.fixed_limits}
          />
          <section className="agent-usage-group">
            <h3>逐次物理请求观测</h3>
            <p className="agent-history-note">
              汇总与固定预算涵盖整次运行，以下明细及原始数据仅展示当前页。
            </p>
            {query.data.attempts.length === 0 ? (
              <p>
                {query.data.attempts_total === 0
                  ? "暂无请求账本，不能据此认定未调用模型。"
                  : "本页暂无请求记录，请返回上一页查看。"}
              </p>
            ) : (
              <ol className="agent-attempt-list" aria-label="物理请求用量">
                {query.data.attempts.map((attempt) => (
                  <li key={attempt.call_index}>
                    <div className="agent-attempt-heading">
                      <strong>第 {attempt.call_index} 次请求</strong>
                      <Status value={attempt.outcome} />
                      <span className="agent-record-secondary">
                        {attempt.settled ? "已结算预算" : "尚未结算预算"}
                      </span>
                    </div>
                    <MetadataList
                      items={[
                        {
                          label: "预留 token",
                          value:
                            attempt.reserved_tokens.toLocaleString("zh-CN"),
                        },
                        {
                          label: "输入 / 输出 / 总 token",
                          value: `${reportedTokens(attempt.reported_input_tokens)} / ${reportedTokens(attempt.reported_output_tokens)} / ${reportedTokens(attempt.reported_total_tokens)}`,
                        },
                        {
                          label: "开始时间",
                          value: (
                            <AgentHistoryTime value={attempt.started_at} />
                          ),
                        },
                        {
                          label: "结束时间",
                          value: attempt.finished_at ? (
                            <AgentHistoryTime value={attempt.finished_at} />
                          ) : (
                            "未结束"
                          ),
                        },
                      ]}
                    />
                  </li>
                ))}
              </ol>
            )}
            <Pagination
              page={page}
              pageSize={pageSize}
              onPageSizeChange={setPageSize}
              total={query.data.attempts_total}
              onChange={setPage}
            />
            <JsonDetails
              title="查看本页观测原始数据"
              value={query.data.attempts}
            />
          </section>
          <section className="agent-usage-group">
            <h3>人工等待审计</h3>
            <p>
              {query.data.human_wait_status === "recorded"
                ? hasNoWait(query.data)
                  ? "本次无等待区间。"
                  : "等待时间仅来自下列完整、唯一的暂停与恢复审计区间。"
                : "没有完整且唯一配对的审计证据，人工等待时长保持未知。"}
            </p>
            {query.data.human_wait_intervals.length > 0 && (
              <JsonDetails
                title="查看暂停与恢复区间"
                value={query.data.human_wait_intervals}
              />
            )}
          </section>
        </>
      )}
    </div>
  );
}
