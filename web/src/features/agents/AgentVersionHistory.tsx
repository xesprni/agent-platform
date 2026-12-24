import { DebugOnly } from "../../components/DebugMode";
/** 分页读取完整配置历史；发布事实与当前生效指针独立表达。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useState } from "react";
import { api } from "../../api/client";
import { useRequest } from "../../hooks/useRequest";
import { z } from "zod";
import {
  Button,
  Drawer,
  EmptyState,
  IconButton,
  JsonView,
  MetadataList,
  Status,
  Tooltip,
  JsonDetails,
  Pagination,
  Loading,
} from "../../components/ui";
import { FileJson2, RefreshCw } from "lucide-react";
import { useAuth } from "../auth/AuthProvider";
import "./agent-management.css";
const historySchema = z.object({
  items: z.array(z.unknown()),
  total: z.number(),
});
const revisionSchema = z.object({
  revision: z.number(),
  digest: z.string(),
  published: z.boolean(),
});
interface AgentVersionHistoryProps {
  profileId: string;
  activeRevision: number | null;
}
export function AgentVersionHistory(props: AgentVersionHistoryProps) {
  const { can, user } = useAuth();
  if (!can("read")) return <p>当前身份无读取版本历史的权限。</p>;
  return (
    <VersionHistorySession
      key={`${user?.tenant_id}:${user?.id}:${props.profileId}`}
      {...props}
    />
  );
}
function VersionHistorySession({
  profileId,
  activeRevision,
}: AgentVersionHistoryProps) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [selected, setSelected] = useState<{
    revision: number;
    value: unknown;
    digest: string;
    published: boolean;
  } | null>(null);
  const { can, user } = useAuth();
  const allowed = can("read");
  const identity = user ? `${user.tenant_id}:${user.id}` : null;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed && identity
          ? api.request(
              `/agents/${profileId}/versions?offset=${page * pageSize}&limit=${pageSize}`,
              historySchema,
              { signal },
            )
          : Promise.resolve(null),
      [profileId, page, pageSize, allowed, identity],
    ),
  );
  if (!allowed) return <p>当前身份无读取版本历史的权限。</p>;
  if (!query.data || query.error)
    return <Loading {...query} retry={query.reload} />;
  const history = query.data;
  return (
    <div className="agent-management-section agent-version-history">
      <div className="agent-history-intro">
        <p>每次保存生成独立修订，发布记录与当前生效状态分别保留。</p>
        <IconButton
          label="刷新版本记录"
          onClick={query.reload}
          disabled={query.loading}
        >
          <RefreshCw size={16} aria-hidden="true" />
        </IconButton>
      </div>
      <div className="agent-history-summary" aria-label="版本摘要">
        <span>共 {history.total} 个修订</span>
        <span>
          {activeRevision === null
            ? "尚未发布配置"
            : `生效修订 r${activeRevision}`}
        </span>
      </div>
      <Loading {...query} retry={query.reload} />
      {history.items.length > 0 && (
        <div
          className="agent-history-directory"
          role="region"
          aria-label="Agent 配置修订历史"
        >
          <div className="agent-version-columns" aria-hidden="true">
            <span>配置修订</span>
            <span>发布状态</span>
            <DebugOnly>
              <span>内容摘要</span>
              <span>原始配置</span>
            </DebugOnly>
          </div>
          <ul className="agent-history-list">
            {history.items.map((item, index) => {
              const parsed = revisionSchema.safeParse(item);
              if (!parsed.success)
                return (
                  <li className="agent-version-unknown" key={index}>
                    <JsonDetails title="未知修订记录" value={item} />
                  </li>
                );
              const revision = parsed.data;
              return (
                <li className="agent-version-row" key={revision.revision}>
                  <div className="agent-version-identity">
                    <FileJson2 size={18} aria-hidden="true" />
                    <strong>r{revision.revision}</strong>
                  </div>
                  <div>
                    <Status
                      value={
                        revision.revision === activeRevision ||
                        revision.published
                          ? "PUBLISHED"
                          : "DRAFT"
                      }
                      tone={
                        revision.revision === activeRevision
                          ? "success"
                          : "neutral"
                      }
                      label={
                        revision.revision === activeRevision
                          ? "当前生效"
                          : revision.published
                            ? "曾发布"
                            : "未发布"
                      }
                    />
                  </div>
                  <DebugOnly>
                    <div className="agent-version-digest">
                      <Tooltip content={revision.digest}>
                        <code
                          tabIndex={0}
                          aria-label={`配置摘要 ${revision.digest}`}
                        >
                          {revision.digest.slice(0, 12)}
                        </code>
                      </Tooltip>
                    </div>
                    <div className="agent-version-actions">
                      <Button
                        onClick={() =>
                          setSelected({
                            revision: revision.revision,
                            digest: revision.digest,
                            published: revision.published,
                            value: item,
                          })
                        }
                      >
                        查看配置
                      </Button>
                    </div>
                  </DebugOnly>
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {!history.items.length && (
        <EmptyState
          title="暂无修订记录"
          description="保存 Agent 配置后，可在这里查看固定修订与发布事实。"
        />
      )}
      <Pagination
        pageSize={pageSize}
        onPageSizeChange={setPageSize}
        page={page}
        total={history.total}
        onChange={(next) => {
          setSelected(null);
          setPage(next);
        }}
      />
      <DebugOnly>
        <OverlayPresence>
          {selected && (
            <Drawer
              open
              title={`修订 ${selected.revision} 原始配置`}
              size="large"
              onClose={() => setSelected(null)}
            >
              <div className="agent-version-detail">
                <MetadataList
                  items={[
                    { label: "配置修订", value: `r${selected.revision}` },
                    {
                      label: "发布事实",
                      value: selected.published ? "曾发布" : "未发布",
                    },
                    {
                      label: "内容摘要",
                      value: (
                        <code className="agent-management-digest">
                          {selected.digest}
                        </code>
                      ),
                    },
                  ]}
                />
                <JsonView value={selected.value} />
              </div>
            </Drawer>
          )}
        </OverlayPresence>
      </DebugOnly>
    </div>
  );
}
