import { ConfirmedStateButton } from "../../components/ConfirmedStateButton";
/** 连接启停没有修订 CAS；只在权威重读后改变开关，未知结果同次仅核验。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, api, errorMessage } from "../../api/client";
import { Button, Feedback } from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { connectionDetailSchema, type ConnectionDetail } from "./types";

export function ConnectionStateToggle({
  connection,
  canManage,
  reload,
  actionButton = false,
}: {
  connection: ConnectionDetail;
  canManage: boolean;
  reload: () => Promise<void>;
  actionButton?: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();
  const [outcome, setOutcome] = useState<"ready" | "submitted" | "unknown">(
    "ready",
  );
  const locked = useRef(false);
  const active = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const change = async (confirmed = false) => {
    if (locked.current || !canManage || connection.deleted_at) return;
    locked.current = true;
    setPending(true);
    setError(undefined);
    try {
      if (outcome === "ready") {
        try {
          await api.request(
            `/connections/${encodeURIComponent(connection.id)}`,
            connectionDetailSchema.refine(
              (value) => value.id === connection.id,
              "连接启停回执与当前对象不一致",
            ),
            { method: "PATCH", body: { enabled: !connection.enabled } },
          );
        } catch (cause) {
          if (!(cause instanceof ApiError && cause.status < 500)) {
            if (active.current) setOutcome("unknown");
            throw new Error(
              `${errorMessage(cause)} 本次写入结果尚未确认；请核验连接状态，同次操作不会再次写入。`,
            );
          }
          throw cause;
        }
        if (!active.current) return;
        setOutcome("submitted");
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
    <div className="connection-state-control">
      <ConfirmedStateButton
        actionButton={actionButton}
        name={connection.name}
        enabled={connection.enabled}
        contextKey={`${connection.id}:${connection.revision}:${connection.enabled}:${canManage}`}
        disabled={
          !canManage || Boolean(connection.deleted_at) || outcome !== "ready"
        }
        pending={pending}
        description="停止后连接不可用于新的请求，已有请求不自动撤回。启用不会重跑历史任务。"
        onConfirm={() => change(true)}
      />
      {outcome !== "ready" && (
        <Button
          size="small"
          disabled={pending}
          onClick={() => void change().catch(() => undefined)}
        >
          {outcome === "unknown" ? "核验连接状态" : "重新读取状态"}
        </Button>
      )}
      <Feedback error={error} />
    </div>
  );
}
