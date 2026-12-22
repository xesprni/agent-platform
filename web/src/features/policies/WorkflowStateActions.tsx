/** 发布、暂停和日志动作绑定当前身份与所见流程修订，不改变审核发布要求。 */
import { useRef, useState } from "react";
import type { z } from "zod";
import { policySchema } from "../../api/contracts";
import { Button, ConfirmationDialog, Field, Input } from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { workflowManagementApi } from "./workflowManagementApi";
import { WorkflowPublishDialog } from "./WorkflowPublishDialog";
import { WorkflowOperationsDialog } from "./WorkflowOperationsDialog";
type Workflow = z.infer<typeof policySchema>;
export function WorkflowStateActions(props: {
  policy: Workflow;
  reload: () => Promise<void>;
}) {
  const { user, can } = useAuth();
  return (
    <WorkflowStateSession
      key={`${user?.tenant_id}:${user?.id}:${can("publish")}:${props.policy.id}:${props.policy.active_version}:${props.policy.lifecycle_revision}`}
      {...props}
    />
  );
}
function WorkflowStateSession({
  policy,
  reload,
}: {
  policy: Workflow;
  reload: () => Promise<void>;
}) {
  const { can } = useAuth();
  const [action, setAction] = useState<"state" | "publish" | "logs" | null>(
    null,
  );
  const [reason, setReason] = useState("");
  const committed = useRef(false);
  const pause = !policy.paused;
  const label = policy.active_version && pause ? "暂停" : "发布";
  return (
    <>
      {can("publish") && (
        <Button
          data-action-tone={
            policy.active_version && pause ? "warning" : "success"
          }
          onClick={() => {
            committed.current = false;
            setReason("");
            setAction(policy.active_version ? "state" : "publish");
          }}
        >
          {label}
        </Button>
      )}
      <Button onClick={() => setAction("logs")}>操作日志</Button>
      {action === "publish" && (
        <WorkflowPublishDialog
          id={policy.id}
          name={policy.name}
          reload={reload}
          onClose={() => setAction(null)}
        />
      )}
      {action === "logs" && (
        <WorkflowOperationsDialog
          id={policy.id}
          name={policy.name}
          onClose={() => setAction(null)}
        />
      )}
      <ConfirmationDialog
        open={action === "state"}
        contextKey={`${policy.id}:${policy.lifecycle_revision}:${policy.active_version}`}
        title={`${label}流程`}
        description={
          pause
            ? "暂停后不再接受新的正式执行；已接受的运行继续完成，历史版本保留。"
            : "恢复当前已审核的发布版本，重新接受正式执行。"
        }
        confirmLabel={`确认${label}`}
        confirmDisabled={!reason.trim()}
        onClose={() => setAction(null)}
        onConfirm={async () => {
          if (!can("publish") || !policy.active_version)
            throw new Error("当前流程或发布权限已变化，请刷新。");
          if (!committed.current) {
            await workflowManagementApi.state(policy.id, {
              expected_revision: policy.lifecycle_revision ?? 1,
              expected_active_version: policy.active_version,
              paused: pause,
              reason: reason.trim(),
            });
            committed.current = true;
          }
          await reloadConfirmedState(reload);
        }}
      >
        <Field label="操作原因">
          <Input
            maxLength={2000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
      </ConfirmationDialog>
    </>
  );
}
