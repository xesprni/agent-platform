import { DebugOnly } from "../../components/DebugMode";
import { RefreshCw } from "lucide-react";
/** 不可逆清理必须明确确认和原因；统一运行、工具回执及审核证据始终保留。 */
import { useEffect, useRef, useState } from "react";
import {
  Field,
  Feedback,
  Loading,
  Status,
  Button,
  ChoiceRow,
  IconButton,
  Textarea,
} from "../../components/ui";
import { useOverlayActivity } from "../../components/overlay/ModalSurface";
import { FormDialog } from "../../components/overlay/FormDialog";
import {
  ThreadPurgeLimits,
  useThreadPurge,
  type FrozenThreadState,
} from "./useThreadPurge";
interface Props {
  threadId: string;
  canRequest: boolean;
  onFrozen: (state: FrozenThreadState) => void;
  /** 冻结立即生效，关联目录只有在设置可见时才刷新。 */
  onRefreshThreads?: () => void;
  onDirtyChange?: (dirty: boolean) => void;
}
export function AgentThreadPurge({
  threadId,
  canRequest,
  onFrozen,
  onRefreshThreads,
  onDirtyChange,
}: Props) {
  const [open, setOpen] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [reason, setReason] = useState("");
  const active = useOverlayActivity();
  const purge = useThreadPurge({ threadId, onFrozen, active });
  const progress = purge.query.data?.state;
  const refreshed = useRef<FrozenThreadState>();
  useEffect(() => {
    if (
      !active ||
      !progress ||
      progress === "ACTIVE" ||
      progress === refreshed.current
    )
      return;
    refreshed.current = progress;
    onRefreshThreads?.();
  }, [active, progress, onRefreshThreads]);
  const dirty =
    open && purge.query.data?.state === "ACTIVE" && (!!reason || confirmed);
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  const canSubmit =
    canRequest &&
    purge.query.data?.state === "ACTIVE" &&
    confirmed &&
    reason.trim().length >= ThreadPurgeLimits.minReasonLength &&
    !purge.mutation.pending;
  return (
    <>
      <Button type="button" onClick={() => setOpen(true)}>
        会话状态清理
      </Button>
      <FormDialog
        open={open}
        title="会话状态清理"
        contextKey={`${threadId}:${canRequest}`}
        onClose={() => {
          setOpen(false);
          setReason("");
          setConfirmed(false);
        }}
        pending={purge.mutation.pending}
        dirty={dirty}
        footer={<span />}
      >
        <p>
          仅清理会话消息、事件、checkpoint 和 Store 内容，操作不可逆。统一 Run
          输入和结果、规则工具回执、审核及审计证据仍然保留。
        </p>
        <Loading {...purge.query} retry={purge.refresh} />
        {purge.query.data && (
          <p>
            服务端状态：
            <Status value={purge.query.data.state} /> · 阶段：
            {purge.query.data.phase ?? "尚未开始"}
          </p>
        )}
        {purge.query.data?.completed_at && (
          <p>完成时间：{purge.query.data.completed_at}</p>
        )}
        {purge.query.data?.error_code && (
          <p role="alert">
            清理未完成<DebugOnly>（{purge.query.data.error_code}）</DebugOnly>
            ；后台将继续处理，可刷新进度。
          </p>
        )}
        {purge.pollExhausted && (
          <p>自动轮询已达到上限，清理仍由后台继续执行，请手动刷新进度。</p>
        )}
        <IconButton label="刷新清理进度" type="button" onClick={purge.refresh}>
          <RefreshCw size={16} aria-hidden="true" />
        </IconButton>
        {canRequest && purge.query.data?.state === "ACTIVE" && (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (canSubmit) void purge.submit(reason.trim());
            }}
          >
            <Field label="清理原因（至少 5 字）">
              <Textarea
                required
                minLength={ThreadPurgeLimits.minReasonLength}
                maxLength={ThreadPurgeLimits.maxReasonLength}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            </Field>
            <ChoiceRow
              label="我确认不可逆清理会话状态，并知晓运行及审核证据保留"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            <Button type="submit" disabled={!canSubmit}>
              确认不可逆清理会话状态
            </Button>
          </form>
        )}
        <Feedback error={purge.mutation.error} notice={purge.mutation.notice} />
      </FormDialog>
    </>
  );
}
