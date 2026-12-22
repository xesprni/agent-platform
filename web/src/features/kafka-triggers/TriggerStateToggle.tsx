import { ConfirmedStateButton } from "../../components/ConfirmedStateButton";
/** 启停以 CAS 回执及权威重读为准，未确认写入同次只核验状态。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { Button, Feedback } from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { triggerApi } from "./api";
import type { KafkaTrigger } from "./types";

export function TriggerStateToggle({
  trigger,
  canEdit,
  canExecute,
  reload,
  actionButton = false,
}: {
  trigger: KafkaTrigger;
  canEdit: boolean;
  canExecute: boolean;
  reload: () => Promise<void>;
  actionButton?: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [phase, setPhase] = useState<"ready" | "submitted" | "unknown">(
    "ready",
  );
  const locked = useRef(false);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const change = async (confirmed = false) => {
    if (locked.current || !canEdit || (!trigger.enabled && !canExecute)) return;
    locked.current = true;
    setPending(true);
    setError("");
    try {
      if (phase === "ready") {
        try {
          await triggerApi.setEnabled(trigger.id, {
            expected_revision: trigger.revision,
            enabled: !trigger.enabled,
          });
        } catch (cause) {
          if (
            !(cause instanceof ApiError && cause.status < 500) &&
            active.current
          )
            setPhase("unknown");
          throw cause;
        }
        if (!active.current) return;
        setPhase("submitted");
        await reloadConfirmedState(reload);
      } else await reload();
    } catch (cause) {
      if (confirmed) throw cause;
      if (active.current) setError(errorMessage(cause));
    } finally {
      locked.current = false;
      if (active.current) setPending(false);
    }
  };
  return (
    <div className="kafka-trigger-state">
      <ConfirmedStateButton
        actionButton={actionButton}
        name={trigger.name}
        enabled={trigger.enabled}
        contextKey={`${trigger.id}:${trigger.revision}:${trigger.enabled}:${canEdit}`}
        disabled={
          !canEdit || (!trigger.enabled && !canExecute) || phase !== "ready"
        }
        pending={pending}
        description="停止后不再消费新消息，在途运行继续完成；启用后按原消费配置继续，不重跑已有 Workflow。"
        onConfirm={() => change(true)}
      />
      {phase !== "ready" && (
        <Button
          disabled={pending}
          onClick={() => void change().catch(() => undefined)}
        >
          {phase === "unknown" ? "核验触发器状态" : "重新读取状态"}
        </Button>
      )}
      {phase === "unknown" && <small>启停结果尚未确认，本次只核验状态。</small>}
      <Feedback error={error} />
    </div>
  );
}
