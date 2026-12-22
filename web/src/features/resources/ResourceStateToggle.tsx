import { ConfirmedStateButton } from "../../components/ConfirmedStateButton";
/** 资源启停沿用修订 CAS；已提交或结果未知时，同次操作仅重读。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { Button, Feedback } from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { resourceApi } from "./api";
import type { Asset, ResourceKind } from "./types";

export function ResourceStateToggle({
  kind,
  asset,
  editable,
  reload,
  actionButton = false,
}: {
  kind: ResourceKind;
  asset: Asset;
  editable: boolean;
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
    if (locked.current || !editable || asset.deleted_at) return;
    locked.current = true;
    setPending(true);
    setError(undefined);
    try {
      if (outcome === "ready") {
        try {
          await resourceApi.setEnabled(kind, asset);
        } catch (cause) {
          if (!(cause instanceof ApiError && cause.status < 500)) {
            if (active.current) setOutcome("unknown");
            throw new Error(
              `${errorMessage(cause)} 本次写入结果尚未确认；请核验资源状态，同次操作不会再次写入。`,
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
    <div className="resource-state-control">
      <ConfirmedStateButton
        actionButton={actionButton}
        name={asset.name}
        enabled={asset.enabled}
        contextKey={`${asset.id}:${asset.revision}:${asset.enabled}:${editable}`}
        disabled={!editable || Boolean(asset.deleted_at) || outcome !== "ready"}
        pending={pending}
        description="状态变更产生新修订，历史版本保留；启用不会重新执行已有 Workflow。"
        onConfirm={() => change(true)}
      />
      {outcome !== "ready" && (
        <Button
          size="small"
          disabled={pending}
          onClick={() => void change().catch(() => undefined)}
        >
          {outcome === "unknown" ? "核验资源状态" : "重新读取状态"}
        </Button>
      )}
      <Feedback error={error} />
    </div>
  );
}
