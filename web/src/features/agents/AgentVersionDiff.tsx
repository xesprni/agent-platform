import { DebugOnly } from "../../components/DebugMode";
/** 两个固定修订的服务端有界比较；数组按索引展示，不排序或补全被裁剪内容。 */
import { useCallback, useState } from "react";
import { Disclosure, JsonDetails, Loading, Button } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { AgentRevisionPicker } from "./AgentRevisionPicker";
import { agentManagementApi, type AgentDiffQuery } from "./managementApi";
import type { AgentDiffData, AgentRevision } from "./managementContracts";
import "./agent-management.css";

function DiffValue({
  value,
}: {
  value: AgentDiffData["changes"][number]["before"];
}) {
  if (!value.exists) return <span>不存在</span>;
  return (
    <>
      {value.truncated && <p>值已裁剪，不能据此还原完整内容。</p>}
      {value.truncated ? null : value.value === null ? (
        <code>null（存在）</code>
      ) : (
        <JsonDetails
          business
          value={value.value}
          title="查看值（保留原顺序）"
        />
      )}
      {value.digest && (
        <DebugOnly>
          <code className="agent-management-digest">摘要：{value.digest}</code>
        </DebugOnly>
      )}
    </>
  );
}
export function AgentVersionDiff({ profileId }: { profileId: string }) {
  const { can, user } = useAuth();
  if (!can("read")) return <p>当前身份无读取版本差异的权限。</p>;
  return (
    <VersionDiffSession
      key={`${user?.tenant_id}:${user?.id}:${profileId}`}
      profileId={profileId}
    />
  );
}
/** 身份或目标变化时销毁选择与结果，避免旧摘要在新权限上下文短暂可见。 */
function VersionDiffSession({ profileId }: { profileId: string }) {
  const { can, user } = useAuth();
  const identity = user ? `${user.tenant_id}:${user.id}` : null;
  const allowed = can("read");
  const [from, setFrom] = useState<AgentRevision | null>(null);
  const [to, setTo] = useState<AgentRevision | null>(null);
  const [comparison, setComparison] = useState<AgentDiffQuery | null>(null);
  const current =
    comparison?.fromRevision === from?.revision &&
    comparison?.toRevision === to?.revision &&
    comparison?.profileId === profileId;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed && identity && current && comparison
          ? agentManagementApi.diff(comparison, signal)
          : Promise.resolve(null),
      [allowed, identity, current, comparison],
    ),
  );
  if (!allowed) return <p>当前身份无读取版本差异的权限。</p>;
  const result = query.data;
  return (
    <div className="agent-management-section agent-version-diff">
      <p className="agent-record-context">
        仅比较原始配置与固定依赖；名称、启停和可见性的历史变化请查看审计。数组位置属于配置含义，保留原顺序。
      </p>
      <div className="agent-diff-selectors">
        <AgentRevisionPicker
          profileId={profileId}
          label="比较起点修订"
          value={from}
          onChange={setFrom}
        />
        <AgentRevisionPicker
          profileId={profileId}
          label="比较终点修订"
          value={to}
          onChange={setTo}
        />
      </div>
      <Button
        disabled={!from || !to || (current && query.loading)}
        onClick={() => {
          if (from && to)
            setComparison({
              profileId,
              fromRevision: from.revision,
              toRevision: to.revision,
            });
        }}
      >
        比较所选修订
      </Button>
      {current && comparison && (
        <>
          <Loading {...query} retry={query.reload} />
          {result && !query.error && (
            <section className="agent-diff-result" aria-label="固定修订差异">
              <h3>
                r{result.from_revision} → r{result.to_revision}
              </h3>
              <p className="agent-record-context">{result.notice}</p>
              <p className="agent-diff-summary">
                {result.truncated
                  ? "差异已达到服务端展示上限，仅显示部分结果。未显示的内容不能视为相同。"
                  : `完整比较结果：${result.changes.length} 处差异。`}
              </p>
              <DebugOnly>
                <Disclosure title="查看两侧完整摘要">
                  <code className="agent-management-digest">
                    起点：{result.from_digest}
                  </code>
                  <code className="agent-management-digest">
                    终点：{result.to_digest}
                  </code>
                </Disclosure>
              </DebugOnly>
              {result.changes.length > 0 && (
                <ol className="agent-diff-list" aria-label="配置与固定依赖差异">
                  {result.changes.map((change) => (
                    <li className="agent-diff-item" key={change.path}>
                      <div className="agent-diff-heading">
                        <code className="agent-diff-path">
                          {change.path || "/"}
                        </code>
                        <span
                          className={`agent-diff-operation agent-diff-operation--${change.operation}`}
                        >
                          {
                            { add: "新增", remove: "删除", replace: "替换" }[
                              change.operation
                            ]
                          }
                        </span>
                      </div>
                      <div className="agent-diff-values">
                        <div className="agent-diff-side">
                          <h4>起点 r{result.from_revision}</h4>
                          <DiffValue value={change.before} />
                        </div>
                        <div className="agent-diff-side">
                          <h4>终点 r{result.to_revision}</h4>
                          <DiffValue value={change.after} />
                        </div>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
