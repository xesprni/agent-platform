/** 共享修订写入与核验由单一会话协调，失活后不更新旧页面或重发未知写入。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { triggerApi } from "./api";
import type { KafkaSubscription } from "./types";

interface Options {
  subscription: KafkaSubscription;
  reload: () => Promise<void>;
}
export function useSubscriptionRevision({ subscription, reload }: Options) {
  const [revision, setRevision] = useState(
    String(subscription.connection_revision),
  );
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [revisionError, setRevisionError] = useState("");
  const [phase, setPhase] = useState<"ready" | "submitted" | "unknown">(
    "ready",
  );
  const lock = useRef(false);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const submit = async () => {
    if (lock.current || !active.current || subscription.enabled_triggers > 0)
      return;
    if (
      !/^[1-9]\d*$/.test(revision) ||
      !Number.isSafeInteger(Number(revision))
    ) {
      setRevisionError("连接修订必须为有效的正整数。");
      return;
    }
    lock.current = true;
    setPending(true);
    setError("");
    setRevisionError("");
    try {
      if (phase === "ready") {
        try {
          await triggerApi.reviseSubscription(subscription.id, {
            expected_revision: subscription.revision,
            connection_revision: Number(revision),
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
      if (active.current) setError(errorMessage(cause));
    } finally {
      lock.current = false;
      if (active.current) setPending(false);
    }
  };
  return {
    revision,
    setRevision,
    pending,
    error,
    revisionError,
    phase,
    submit,
    dirty:
      phase === "ready" &&
      revision !== String(subscription.connection_revision),
  };
}
