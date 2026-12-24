/** 聊天详情仅装配会话，不暴露 Agent 配置、发布或版本管理。 */
import { useCallback, useState } from "react";
import { useLocation, useParams } from "react-router-dom";
import { api } from "../../api/client";
import { Loading, Panel } from "../../components/ui";
import { TaskPage } from "../../components/TaskPage";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useRequest } from "../../hooks/useRequest";
import { useReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { AgentChat } from "./AgentChat";
import { AgentNavigation } from "./agentNavigation";
import { agentSummarySchema } from "./types";
import "./agent-config.css";

export function ChatConversationPage() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const location = useLocation();
  const threadId =
    new URLSearchParams(location.search).get("thread") ?? undefined;
  return (
    <ChatConversation
      key={`${user?.tenant_id}:${user?.id}:${id}:${threadId}`}
      profileId={id}
      threadId={threadId}
    />
  );
}

function ChatConversation({
  profileId,
  threadId,
}: {
  profileId: string;
  threadId?: string;
}) {
  const { can } = useAuth();
  const backTo = useReturnTo("/agents");
  const [dirty, setDirty] = useState(false);
  const allowed = can("read");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed
          ? api.request(
              `/agents/${encodeURIComponent(profileId)}`,
              agentSummarySchema,
              { signal },
            )
          : Promise.resolve(null),
      [profileId, allowed],
    ),
  );
  const agent = query.data;
  return (
    <TaskPage
      title="Agent 对话"
      description={agent?.name}
      backLabel="返回会话列表"
      backTo={backTo}
      layout="workspace"
      scroll="delegated"
    >
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`chat:${profileId}:${threadId ?? ""}`}
        resourceName="聊天输入"
      />
      {!allowed ? (
        <p role="status">当前身份无读取聊天的权限。</p>
      ) : (
        <Loading {...query} retry={query.reload} />
      )}
      {agent && (
        <section className="agent-conversation-workspace" aria-label="聊天会话">
          <Panel title="聊天" className="agent-conversation-panel">
            {AgentNavigation.canConverse(agent, can("execute")) ? (
              <AgentChat
                profileId={profileId}
                initialThreadId={threadId}
                revision={agent.revision}
                publishedRevision={agent.active_revision}
                initialMode="published"
                onDirtyChange={setDirty}
              />
            ) : (
              <p role="status">
                此聊天当前不可用：需要执行权限以及已发布并启用的 Agent。
              </p>
            )}
          </Panel>
        </section>
      )}
    </TaskPage>
  );
}
