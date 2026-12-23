/** 设置以独立阅读面呈现，开关不参与消息布局；辅助表单保留同一实例。 */
import { useEffect, useId, useState, type ReactNode } from "react";
import { Settings2 } from "lucide-react";
import { Button, Drawer, IconButton } from "../../components/ui";

interface AgentConversationSettingsProps {
  profileRevision: number | null | undefined;
  /** 已知存在更高的当前已发布版本时提供，仅打开设置，不自动采用。 */
  availableRevision?: number;
  newConversation?: boolean;
  activitySummary: string;
  messageDirty: boolean;
  settingsDirty: boolean;
  contextKey: string;
  children: ReactNode;
}

/** 只负责会话设置的摘要与展示，权限、请求及草稿聚合仍由 AgentChat 管理。 */
export function AgentConversationSettings({
  profileRevision,
  availableRevision,
  newConversation = false,
  activitySummary,
  messageDirty,
  settingsDirty,
  contextKey,
  children,
}: AgentConversationSettingsProps) {
  const [open, setOpen] = useState(false);
  // 首次打开才加载辅助请求。同会话关闭时保留草稿及已读结果，切会话后重新按需挂载。
  // 保留挂载的清理组件通过 useOverlayActivity 暂停进度轮询，迟到的冻结状态仍立即生效。
  const [visited, setVisited] = useState<string>();
  useEffect(
    () =>
      setVisited((previous) =>
        open || previous === contextKey ? contextKey : undefined,
      ),
    [contextKey, open],
  );
  const show = () => {
    setVisited(contextKey);
    setOpen(true);
  };
  const summaryId = useId();
  let revisionSummary = "固定配置未读取";
  if (newConversation) revisionSummary = "新对话";
  else if (profileRevision === null) revisionSummary = "配置待显式绑定";
  else if (profileRevision !== undefined)
    revisionSummary = `固定配置 r${profileRevision}`;
  const draftSummary = [
    messageDirty ? "消息草稿未发送" : "",
    settingsDirty ? "设置草稿未提交" : "",
  ].filter(Boolean);
  const summary = `${revisionSummary} · ${activitySummary}${draftSummary.length ? ` · ${draftSummary.join(" · ")}` : ""}`;

  return (
    <div className="agent-conversation-settings__entry">
      <span className="agent-conversation-settings__revision">
        {revisionSummary}
      </span>
      {availableRevision && (
        <>
          <Button variant="quiet" onClick={show}>
            已发布 r{availableRevision} 可采用
          </Button>
          <span className="muted">
            发布不会自动更新此会话；请在会话设置中采用，保留当前会话记录。
          </span>
        </>
      )}
      {messageDirty && <span className="agent-chat-draft-label">未发送</span>}
      {settingsDirty && (
        <span className="agent-chat-draft-label">设置待提交</span>
      )}
      <span id={summaryId} className="sr-only">
        {summary}
      </span>
      <IconButton
        label="会话与设置"
        variant="quiet"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-describedby={summaryId}
        onClick={show}
      >
        <Settings2 size={16} aria-hidden="true" />
      </IconButton>
      <Drawer
        open={open}
        keepMounted
        title="会话与设置"
        description={summary}
        contextKey={contextKey}
        onClose={() => setOpen(false)}
      >
        <div className="agent-conversation-settings__controls">
          {(open || visited === contextKey) && children}
        </div>
      </Drawer>
    </div>
  );
}
