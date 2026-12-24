import { DebugOnly } from "../../components/DebugMode";
import { usePagination } from "../../hooks/usePagination";
import { RefreshCw } from "lucide-react";
/** 发布/回滚审计按策略资源读取，操作者和原因来自服务端持久事实。 */
import { useCallback, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { RolloutShares } from "../../api/policyTraffic";
import { jsonObject, listSchema } from "../../api/contracts";
import {
  IconButton,
  Button,
  EmptyState,
  JsonDetails,
  Loading,
  Pagination,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import "./change-history.css";

const eventSchema = z.object({
  id: z.string(),
  actor_id: z.string(),
  action: z.string(),
  resource_id: z.string(),
  payload: jsonObject,
  created_at: z.string(),
});
class PolicyActivityNames {
  static readonly labels: Readonly<Record<string, string>> = {
    "policy.create": "创建策略",
    "policy.publish": "发布版本",
    "policy.rollback": "回滚版本",
    "policy.rollout.start": "开始灰度",
    "policy.rollout.adjust": "调整灰度比例",
    "policy.rollout.stop": "停止灰度",
    "policy.rollout.promote": "灰度全量发布",
  };
}

/** 展开时才查询，避免画布首次加载同时读取多份审计历史。 */
export function PolicyActivityHistory({ policyId }: { policyId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label="策略操作记录" className="change-history">
      <Button aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "收起操作记录" : "查看发布与回滚记录"}
      </Button>
      {open && <PolicyActivityList key={policyId} policyId={policyId} />}
    </section>
  );
}

function PolicyActivityList({ policyId }: { policyId: string }) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/audits?resource_id=${encodeURIComponent(policyId)}&offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(eventSchema),
          { signal },
        ),
      [policyId, page, pageSize],
    ),
  );
  return (
    <>
      <p className="muted">
        以下为已保存的操作事实。回滚保留历史版本；人工审核记录在对应候选的“审核记录”中查看。
      </p>
      <IconButton
        label="刷新操作记录"
        disabled={query.loading}
        onClick={query.reload}
      >
        <RefreshCw size={16} aria-hidden="true" />
      </IconButton>
      <Loading {...query} retry={query.reload} />
      {query.data && !query.loading && !query.error && (
        <>
          {!query.data.items.length ? (
            <EmptyState
              title="暂无操作记录"
              description="创建、发布或回滚后的审计事件将在这里显示。"
            />
          ) : (
            <ol className="review-timeline">
              {query.data.items.map((item) => (
                <li key={item.id}>
                  <div className="review-timeline-heading">
                    <strong>
                      {PolicyActivityNames.labels[item.action] ?? item.action}
                    </strong>
                    <time dateTime={item.created_at}>
                      {new Date(item.created_at).toLocaleString("zh-CN", {
                        hour12: false,
                        timeZoneName: "short",
                      })}
                    </time>
                  </div>
                  <dl>
                    <DebugOnly>
                      {" "}
                      <div>
                        <dt>操作者</dt>
                        <dd>{item.actor_id}</dd>
                      </div>
                    </DebugOnly>
                    {typeof item.payload.version === "number" && (
                      <div>
                        <dt>发布版本</dt>
                        <dd>{item.payload.version}</dd>
                      </div>
                    )}
                    {typeof item.payload.target_version === "number" && (
                      <div>
                        <dt>回滚目标</dt>
                        <dd>{item.payload.target_version}</dd>
                      </div>
                    )}
                    {typeof item.payload.basis_points === "number" && (
                      <div>
                        <dt>灰度比例</dt>
                        <dd>
                          {RolloutShares.percent(item.payload.basis_points)}%
                        </dd>
                      </div>
                    )}
                    <DebugOnly>
                      {typeof item.payload.digest === "string" && (
                        <div>
                          <dt>内容摘要</dt>
                          <dd>
                            <code>{item.payload.digest}</code>
                          </dd>
                        </div>
                      )}
                    </DebugOnly>
                  </dl>
                  {typeof item.payload.reason === "string" && (
                    <p className="review-reason">
                      操作原因：{item.payload.reason}
                    </p>
                  )}
                  <JsonDetails title="完整操作记录" value={item} />
                </li>
              ))}
            </ol>
          )}
          <Pagination
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            page={page}
            total={query.data.total}
            onChange={setPage}
          />
        </>
      )}
    </>
  );
}
