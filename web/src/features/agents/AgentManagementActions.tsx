/** 复制/启停共用站内确认；成功后刷新失败只重读，未知写入结果禁止同次重发。 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Copy } from "lucide-react";
import { Link } from "react-router-dom";
import type { components } from "../../api/generated/openapi";
import { api, ApiError, errorMessage } from "../../api/client";
import {
  ConfirmationDialog,
  Field,
  MetadataList,
  Input,
  Textarea,
  Toggle,
  useToast,
} from "../../components/ui";
import { ActionMenu, type ActionMenuItem } from "../../components/ActionMenu";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { AgentRevisionPicker } from "./AgentRevisionPicker";
import {
  AgentManagementLimits,
  type AgentRevision,
} from "./managementContracts";
import { agentSummarySchema, type AgentSummary } from "./types";
import "./agent-management.css";
import { AgentNavigation } from "./agentNavigation";
import { ResourceDeleteAction } from "../resource-management/ResourceDeleteAction";

interface AgentManagementActionsProps {
  agent: AgentSummary;
  onReload: () => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
  menuItems?: readonly ActionMenuItem[];
  presentation?: "menu" | "inline";
  renderControls?: (controls: {
    toggle: ReactNode;
    menu: ReactNode;
  }) => ReactNode;
}
export function AgentManagementActions({
  agent,
  onReload,
  onDirtyChange,
  menuItems = [],
  presentation = "menu",
  renderControls,
}: AgentManagementActionsProps) {
  const { can, user } = useAuth();
  const toast = useToast();
  const identity = `${user?.tenant_id}:${user?.id}`;
  const allowed = can("read") && can("edit") && !agent.deleted_at;
  const executable = AgentNavigation.isExecutable(agent);
  const [action, setAction] = useState<"copy" | "enabled" | null>(null);
  const [selection, setSelection] = useState<AgentRevision | null>(null);
  const [name, setName] = useState("");
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [copied, setCopied] = useState<{ id: string; identity: string } | null>(
    null,
  );
  const contextKey = `${agent.id}:${agent.revision}:${agent.enabled}:${executable}:${allowed}:${identity}`;
  const currentContext = useRef(contextKey);
  currentContext.current = contextKey;
  const attempt = useRef({ completed: false, unknown: false });
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  const dirty =
    allowed &&
    action !== null &&
    !attempt.current.completed &&
    !attempt.current.unknown &&
    (action === "copy"
      ? selection !== null ||
        name !== `${agent.name} 副本`.slice(0, AgentManagementLimits.nameLength)
      : reason !== "");
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  const open = (next: "copy" | "enabled") => {
    attempt.current = { completed: false, unknown: false };
    setAction(next);
    setSelection(null);
    setName(`${agent.name} 副本`.slice(0, AgentManagementLimits.nameLength));
    setReason("");
  };
  async function confirm(): Promise<void> {
    const transaction = attempt.current;
    const submittedContext = contextKey;
    if (!allowed || action === null)
      throw new Error("当前身份不能执行管理操作。");
    if (
      !executable &&
      (action === "copy" || (action === "enabled" && !agent.enabled))
    )
      throw new Error("此配置不可执行，不能复制或重新启用。");
    if (transaction.unknown)
      throw new Error(
        "上次写入结果未知，本次不会再次提交。请关闭并刷新列表核对结果。",
      );
    if (!transaction.completed) {
      if (action === "copy" && (!selection || !name.trim()))
        throw new Error("请选择来源修订并填写新名称。");
      if (
        action === "enabled" &&
        reason.trim().length < AgentManagementLimits.reasonMin
      )
        throw new Error("请填写至少5字的启停原因。");
      setPending(true);
      try {
        if (action === "copy" && selection) {
          const copy = await api.request(
            `/agents/${encodeURIComponent(agent.id)}/copies`,
            agentSummarySchema,
            {
              method: "POST",
              body: {
                source_revision: selection.revision,
                expected_source_digest: selection.digest,
                name: name.trim(),
                visibility: "private",
              } satisfies components["schemas"]["CopyAgentCommand"],
            },
          );
          if (currentContext.current === submittedContext)
            setCopied({ id: copy.id, identity });
        } else {
          await api.request(
            `/agents/${encodeURIComponent(agent.id)}/enabled`,
            agentSummarySchema,
            {
              method: "POST",
              body: {
                expected_revision: agent.revision,
                enabled: !agent.enabled,
                reason: reason.trim(),
              } satisfies components["schemas"]["SetAgentEnabledCommand"],
            },
          );
        }
        transaction.completed = true;
      } catch (cause) {
        if (!(cause instanceof ApiError) || cause.status >= 500) {
          transaction.unknown = true;
          throw new Error(
            `请求结果未知，请关闭并刷新列表核对；本次确认不会再次写入。${errorMessage(cause)}`,
          );
        }
        throw cause;
      } finally {
        setPending(false);
      }
    }
    if (currentContext.current !== submittedContext) return;
    await reloadConfirmedState(onReload);
    if (currentContext.current === submittedContext)
      toast.notify(action === "copy" ? "Agent已复制" : "启用状态已更新");
  }
  const toggle = (
    <Toggle
      checked={agent.enabled}
      label={`${agent.name}启用状态`}
      hideLabel
      disabled={!allowed || action !== null || (!agent.enabled && !executable)}
      pending={pending}
      onCheckedChange={() => open("enabled")}
    />
  );
  const menu = (
    <>
      {(allowed || menuItems.length > 0) && (
        <ActionMenu
          presentation={presentation}
          contextLabel={agent.name}
          items={[
            ...menuItems,
            ...(allowed && executable
              ? [
                  {
                    id: "copy",
                    label: "复制",
                    icon: <Copy size={16} />,
                    group: "manage",
                    onSelect: () => open("copy"),
                  },
                ]
              : []),
          ]}
        />
      )}
      {can("edit") && (
        <ResourceDeleteAction
          kind="agent"
          label="Agent"
          target={{ ...agent, version: `r${agent.revision}` }}
          allowed={allowed}
          remove={(reason) =>
            api.request(
              `/agents/${encodeURIComponent(agent.id)}`,
              agentSummarySchema.refine(
                (value) => value.id === agent.id,
                "删除回执与Agent不一致",
              ),
              {
                method: "DELETE",
                body: {
                  expected_revision: agent.revision,
                  reason,
                } satisfies components["schemas"]["DeleteAgentCommand"],
              },
            )
          }
          read={() =>
            api.request(
              `/agents/${encodeURIComponent(agent.id)}`,
              agentSummarySchema.refine(
                (value) => value.id === agent.id,
                "Agent状态响应不一致",
              ),
            )
          }
          reload={onReload}
        />
      )}
      {allowed && copied?.identity === identity && (
        <Link to={`/agents/${encodeURIComponent(copied.id)}`}>
          查看复制的未发布配置
        </Link>
      )}
    </>
  );
  return (
    <>
      {renderControls ? (
        renderControls({ toggle, menu })
      ) : (
        <div className="agent-management-actions">
          {toggle}
          {menu}
        </div>
      )}
      <ConfirmationDialog
        open={action !== null}
        contextKey={contextKey}
        title={
          action === "copy"
            ? "复制固定 Agent 修订"
            : `${agent.enabled ? "停用" : "启用"} Agent`
        }
        confirmLabel={
          action === "copy"
            ? "确认复制为私有草稿"
            : `确认${agent.enabled ? "停用" : "启用"}`
        }
        tone={action === "enabled" && agent.enabled ? "danger" : "primary"}
        description={
          action === "copy"
            ? "复制明确来源的配置与依赖引用；新配置私有、停用、未发布，不复制凭据、会话或历史。"
            : "启停产生新修订，已发布指针保持不变。停用不等于已取消在途外部请求；重新启用不恢复失败任务，也不自动发布草稿。"
        }
        onClose={() => setAction(null)}
        onConfirm={confirm}
      >
        <MetadataList
          items={[
            { label: "Agent", value: agent.name },
            { label: "当前编辑修订", value: `r${agent.revision}` },
            { label: "已发布修订", value: agent.active_revision ?? "未发布" },
          ]}
        />
        <fieldset
          className="agent-management-fields"
          disabled={
            pending || attempt.current.completed || attempt.current.unknown
          }
        >
          {action === "copy" ? (
            <>
              <AgentRevisionPicker
                key={agent.id}
                profileId={agent.id}
                label="复制来源修订"
                value={selection}
                onChange={setSelection}
              />
              <Field label="新 Agent 名称">
                <Input
                  value={name}
                  maxLength={AgentManagementLimits.nameLength}
                  onChange={(event) => setName(event.target.value)}
                />
              </Field>
            </>
          ) : (
            <Field label="启停原因">
              <Textarea
                value={reason}
                maxLength={AgentManagementLimits.reasonMax}
                onChange={(event) => setReason(event.target.value)}
              />
            </Field>
          )}
        </fieldset>
      </ConfirmationDialog>
    </>
  );
}
