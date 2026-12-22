/** 目录删除固定对象与CAS；未知结果跨关闭保留，重试只核验权威删除标记。 */
import { useEffect, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import {
  ConfirmationDialog,
  Field,
  Button,
  MetadataList,
  Textarea,
  useToast,
} from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";

export interface DeletionReceipt {
  id: string;
  deleted_at?: string | null;
}
interface DeleteTarget {
  id: string;
  name: string;
  version: string;
  deleted_at?: string | null;
}
interface ResourceDeleteActionProps {
  kind: string;
  label: string;
  target: DeleteTarget;
  allowed: boolean;
  remove: (reason: string) => Promise<DeletionReceipt>;
  read: () => Promise<DeletionReceipt>;
  reload: () => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
}
class DeletionLimits {
  static readonly reasonMin = 5;
  static readonly reasonMax = 2000;
  static readonly pendingLimit = 128;
}
type DeletionStage = "submitted" | "unknown";
/** 仅保存公开目标及阶段，不保存身份凭据或回调；避免重开确认后盲重发。 */
class DeletionTransactions {
  private static readonly pending = new Map<string, DeletionStage>();

  static get(key: string): DeletionStage | undefined {
    return this.pending.get(key);
  }

  static reserve(key: string): void {
    if (
      !this.pending.has(key) &&
      this.pending.size >= DeletionLimits.pendingLimit
    )
      throw new Error("待核验删除过多，请先核验已有操作。");
    this.pending.set(key, "unknown");
  }

  static set(key: string, stage: DeletionStage): void {
    this.pending.set(key, stage);
  }

  static clear(key: string): void {
    this.pending.delete(key);
  }
}

export function ResourceDeleteAction({
  kind,
  label,
  target,
  allowed,
  remove,
  read,
  reload,
  onDirtyChange,
}: ResourceDeleteActionProps) {
  const { user } = useAuth();
  const toast = useToast();
  const identity = `${user?.tenant_id}:${user?.id}`;
  const key = `${identity}:${kind}:${target.id}`;
  const context = `${key}:${target.version}:${target.deleted_at ?? "active"}:${allowed}`;
  const currentContext = useRef(context);
  currentContext.current = context;
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [stage, setStage] = useState<DeletionStage>();
  const [pending, setPending] = useState(false);
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  const dirty = open && allowed && !stage && !pending && Boolean(reason);
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  const reasonError =
    !stage && reason && reason.trim().length < DeletionLimits.reasonMin
      ? "请填写至少5个字的删除原因。"
      : undefined;
  const busy = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function confirm(): Promise<void> {
    if (!allowed || target.deleted_at) throw new Error("此对象不能再次删除。");
    if (busy.current) throw new Error("删除状态核验中，请稍候。");
    const submittedContext = context;
    const existing = DeletionTransactions.get(key);
    if (!existing && reason.trim().length < DeletionLimits.reasonMin)
      throw new Error("请填写至少5个字的删除原因。");
    busy.current = true;
    setPending(true);
    try {
      if (!existing) {
        DeletionTransactions.reserve(key);
        try {
          const receipt = await remove(reason.trim());
          if (receipt.id !== target.id || !receipt.deleted_at)
            throw new Error("删除回执与目标不一致，请核验状态。");
          DeletionTransactions.set(key, "submitted");
          if (mounted.current && currentContext.current === submittedContext)
            setStage("submitted");
        } catch (cause) {
          if (
            cause instanceof ApiError &&
            cause.status >= 400 &&
            cause.status < 500
          )
            DeletionTransactions.clear(key);
          else {
            DeletionTransactions.set(key, "unknown");
            if (mounted.current && currentContext.current === submittedContext)
              setStage("unknown");
            throw new Error(
              `删除结果尚未确认；本次不会再次发送删除，请核验状态。${errorMessage(cause)}`,
            );
          }
          throw cause;
        }
      } else {
        const receipt = await read();
        if (receipt.id !== target.id || !receipt.deleted_at)
          throw new Error(
            "未确认目标已删除；不会再次发送删除。请核对详情后再处理。",
          );
        DeletionTransactions.set(key, "submitted");
        if (mounted.current && currentContext.current === submittedContext)
          setStage("submitted");
      }
      if (currentContext.current !== submittedContext) return;
      toast.notify({ message: `${label}已删除`, key: `deleted:${key}` });
      await reloadConfirmedState(reload);
      DeletionTransactions.clear(key);
    } finally {
      busy.current = false;
      if (mounted.current) setPending(false);
    }
  }

  return (
    <>
      <Button
        data-action-tone="danger"
        aria-label={`删除${label} ${target.name}`}
        variant="quiet"
        disabled={!allowed || Boolean(target.deleted_at)}
        onClick={() => {
          setStage(DeletionTransactions.get(key));
          setReason("");
          setOpen(true);
        }}
      >
        删除
      </Button>
      <ConfirmationDialog
        open={open}
        title={`删除${label}`}
        contextKey={context}
        confirmLabel={stage ? "核验删除状态" : "确认删除"}
        confirmDisabled={
          !stage && reason.trim().length < DeletionLimits.reasonMin
        }
        tone="primary"
        description="删除后不能继续编辑、启用或发起新任务。已有版本、运行和审计记录继续保留。"
        onClose={() => setOpen(false)}
        onConfirm={confirm}
      >
        <MetadataList
          items={[
            { label, value: target.name },
            { label: "当前版本", value: target.version },
          ]}
        />
        <Field
          label="删除原因"
          error={reasonError}
          hint="至少5个字，最多2000字。"
        >
          <Textarea
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={DeletionLimits.reasonMax}
            disabled={pending || Boolean(stage)}
          />
        </Field>
        {stage && (
          <p role="status">此操作只核验并刷新状态，不会重复发送删除。</p>
        )}
      </ConfirmationDialog>
    </>
  );
}
