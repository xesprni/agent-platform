/** 写入与权威重读分阶段；成功写入后只重读，绝不重放创建或秘密轮换。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { useToast } from "../../components/ui";
import { resourceApi } from "./api";
import {
  resourceLabels,
  type Asset,
  type ResourceDraft,
  type ResourceKind,
} from "./types";
export function useResourceSave({
  kind,
  asset,
}: {
  kind: ResourceKind;
  asset?: Asset;
}) {
  const toast = useToast();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [completed, setCompleted] = useState<string>();
  const savedId = useRef<string>();
  const busy = useRef(false);
  const active = useRef(false);
  const controller = useRef<AbortController>();
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      controller.current?.abort();
    };
  }, []);
  const save = async (draft: ResourceDraft) => {
    if (busy.current || !active.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    try {
      if (!savedId.current) {
        const saved = await resourceApi.save({ kind, asset, draft });
        savedId.current = saved.id;
        if (!active.current) return;
        setSubmitted(true);
      }
      const id = savedId.current;
      controller.current = new AbortController();
      await reloadConfirmedState(() =>
        resourceApi
          .detail(kind, id, controller.current?.signal)
          .then(() => undefined),
      );
      if (active.current) {
        setCompleted(id);
        toast.notify(`${resourceLabels[kind]}已保存`);
      }
    } catch (cause) {
      if (active.current)
        setError(
          errorMessage(cause) +
            (!savedId.current &&
            !(cause instanceof ApiError && cause.status < 500)
              ? " 本次写入结果尚未确认；重试前请先核对目录，以免重复创建或提交。"
              : ""),
        );
      throw cause;
    } finally {
      busy.current = false;
      if (active.current) setPending(false);
    }
  };
  return { pending, error, submitted, completed, save };
}
