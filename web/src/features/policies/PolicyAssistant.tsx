/** 策略内协作保留当前会话；选择辅助层不卸载聊天，换 Agent 前保护未发送输入。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useEffect, useState } from "react";
import { z } from "zod";
import "./PolicyAssistant.css";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Button,
  Select,
  ConfirmationDialog,
  Field,
  Loading,
  Pagination,
  OverlayActivityScope,
  EmptyState,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { useRequest } from "../../hooks/useRequest";
import { AgentChat } from "../agents/AgentChat";
import { agentSummarySchema, type AgentPolicyContext } from "../agents/types";
import { usePolicyAssistantSelection } from "./usePolicyAssistantSelection";
type Profile = z.infer<typeof agentSummarySchema>;
interface PolicyAssistantProps {
  active?: boolean;
  context: AgentPolicyContext;
  dirty: boolean;
  onSettled: () => void;
  onDirtyChange?: (dirty: boolean) => void;
}
export function PolicyAssistant({
  active = true,
  context,
  dirty,
  onSettled,
  onDirtyChange,
}: PolicyAssistantProps) {
  const {
    selected,
    select,
    query: restoredSelection,
    unavailable,
  } = usePolicyAssistantSelection(context.policy_id);
  const [open, setOpen] = useState(false);
  const [chatDirty, setChatDirty] = useState(false);
  const [selectionDirty, setSelectionDirty] = useState(false);
  const [nextProfile, setNextProfile] = useState<Profile>();
  useEffect(() => {
    onDirtyChange?.(chatDirty || selectionDirty);
  }, [chatDirty, selectionDirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange]);
  const apply = (profile: Profile) => {
    if (profile.id !== selected?.id && chatDirty) {
      setNextProfile(profile);
      return;
    }
    select(profile);
    setOpen(false);
  };
  return (
    <OverlayActivityScope active={active}>
      <div className="policy-assistant">
        <div className="policy-assistant__context">
          <p className="muted">
            会话绑定当前策略与候选。Agent
            修改后重新读取服务端；本地未保存编辑会保留，并提示处理冲突。
          </p>
          <div className="toolbar">
            <span>{selected?.name ?? "尚未选择协作 Agent"}</span>
            <Button onClick={() => setOpen(true)}>选择协作 Agent</Button>
          </div>
          <Loading {...restoredSelection} retry={restoredSelection.reload} />
          {unavailable && (
            <p role="status">上次选择的协作 Agent 已不可用，请重新选择。</p>
          )}
          <OverlayPresence>
            {open && (
              <AssistantPicker
                key={context.policy_id}
                policyId={context.policy_id}
                selected={selected}
                onApply={apply}
                onClose={() => setOpen(false)}
                onDirtyChange={setSelectionDirty}
              />
            )}
          </OverlayPresence>
          <ConfirmationDialog
            open={Boolean(nextProfile)}
            contextKey={`${context.policy_id}:${context.change_id}:${selected?.id}:${nextProfile?.id}`}
            title="切换协作 Agent？"
            description="当前 Agent 的未发送输入会丢弃；已保存会话与运行仍保留。"
            confirmLabel="放弃输入并切换 Agent"
            cancelLabel="继续当前对话"
            tone="danger"
            onClose={() => setNextProfile(undefined)}
            onConfirm={async () => {
              setChatDirty(false);
              if (nextProfile) select(nextProfile);
              setOpen(false);
            }}
          />
        </div>
        {selected ? (
          <AgentChat
            active={active}
            key={`${context.policy_id}:${context.change_id}:${selected.id}`}
            profileId={selected.id}
            revision={selected.revision}
            publishedRevision={selected.active_revision}
            policyContext={context}
            disabled={dirty}
            onSettled={onSettled}
            onDirtyChange={setChatDirty}
          />
        ) : (
          <p className="empty">
            选择已发布且获当前策略授权的 Agent，开始协作。
          </p>
        )}
      </div>
    </OverlayActivityScope>
  );
}
function AssistantPicker({
  policyId,
  selected,
  onApply,
  onClose,
  onDirtyChange,
}: {
  policyId: string;
  selected?: Profile;
  onApply: (profile: Profile) => void;
  onClose: () => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  // 每次打开重新从当前候选中选择，不把已停用或撤权的旧选项当作可用。
  const [draft, setDraft] = useState<Profile>();
  const dirty = Boolean(draft && draft.id !== selected?.id);
  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agents?offset=${page * pageSize}&limit=${pageSize}&policy_id=${encodeURIComponent(policyId)}`,
          listSchema(agentSummarySchema),
          { signal },
        ),
      [page, pageSize, policyId],
    ),
  );
  const profiles = query.data?.items;
  return (
    <FormDialog
      open
      title="选择协作 Agent"
      contextKey={policyId}
      dirty={dirty}
      onClose={onClose}
      description="仅列出已发布、启用且授权当前策略的 Agent。"
      footer={
        <Button
          disabled={!draft || query.loading || Boolean(query.error)}
          onClick={() => {
            if (draft && !query.loading && !query.error) onApply(draft);
          }}
        >
          使用所选 Agent
        </Button>
      }
    >
      <Loading {...query} retry={query.reload} />
      {!query.loading && !query.error && query.data?.total === 0 && (
        <EmptyState
          title="暂无可用的协作 Agent"
          description="请在 Agent 配置中启用 Agent，将当前策略加入授权范围，并发布包含该授权的新修订。只保存草稿不会改变生效授权。"
        />
      )}
      {Boolean(profiles?.length) && (
        <Field label="协作 Agent">
          <Select
            value={draft?.id ?? ""}
            onChange={(event) =>
              setDraft(
                profiles?.find((profile) => profile.id === event.target.value),
              )
            }
          >
            <option value="">选择已发布且启用的 Agent</option>
            {draft && !profiles?.some((profile) => profile.id === draft.id) && (
              <option value={draft.id}>{draft.name}（已选）</option>
            )}
            {profiles?.map((profile) => (
              <option value={profile.id} key={profile.id}>
                {profile.name}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {query.data && query.data.total > 0 && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </FormDialog>
  );
}
