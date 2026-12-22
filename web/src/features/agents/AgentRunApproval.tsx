/** 一个卡片实例绑定当前会话的一次中断，处理决定提交与回执不确定时的核验。 */
import { useEffect, useRef, useState, type Ref } from "react";
import { api, ApiError, errorMessage } from "../../api/client";
import type { ResumeAgentRequest } from "../../api/requests";
import { useToast } from "../../components/ui";
import { AgentApprovalCard } from "./AgentApprovalCard";
import { agentRunSchema, type PendingAgentApproval } from "./types";

type Decision = ResumeAgentRequest["decision"];
type Verification = "none" | "accepted" | "required";

export interface AgentApprovalControls {
  actions: PendingAgentApproval["actions"];
  canExecute: boolean;
  ready: boolean;
  pending: boolean;
  verificationOnly: boolean;
  error: string;
  reviewId: string;
  setReviewId: (value: string) => void;
  decide: (decision: Decision) => void;
  verify: () => void;
}

interface AgentRunApprovalProps {
  runId: string;
  regionRef: Ref<HTMLElement>;
  request?: PendingAgentApproval | null;
  canExecute: boolean;
  ready: boolean;
  readError: string;
  onRefresh: () => Promise<void>;
  onDirtyChange: (dirty: boolean) => void;
  onPendingChange: (pending: boolean) => void;
}

/** 调用方按身份、运行和 attempt 挂载。未知结果只允许读取，成功回执也不重复发送。 */
export function AgentRunApproval({
  runId,
  regionRef,
  request,
  canExecute,
  ready,
  readError,
  onRefresh,
  onDirtyChange,
  onPendingChange,
}: AgentRunApprovalProps) {
  const [reviewId, setReviewId] = useState("");
  const [verification, setVerification] = useState<Verification>("none");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const busy = useRef(false);
  const mounted = useRef(true);
  const toast = useToast();
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      onDirtyChange(false);
      onPendingChange(false);
    };
  }, [onDirtyChange, onPendingChange]);
  useEffect(() => {
    onDirtyChange(
      canExecute && verification !== "accepted" && Boolean(reviewId.trim()),
    );
  }, [canExecute, verification, reviewId, onDirtyChange]);

  async function submitOrVerify(decision?: Decision) {
    if (!canExecute || busy.current) return;
    if (decision && (!ready || verification !== "none")) return;
    busy.current = true;
    setPending(true);
    onPendingChange(true);
    setError("");
    let accepted = verification === "accepted";
    let refreshing = !decision;
    try {
      if (decision) {
        await api.request(
          `/agent-runs/${encodeURIComponent(runId)}/resume`,
          agentRunSchema.refine((run) => run.id === runId),
          {
            method: "POST",
            body: {
              decision,
              expected_attempt: request?.attempt,
              review_id:
                decision === "approve"
                  ? reviewId.trim() || undefined
                  : undefined,
            } satisfies ResumeAgentRequest,
          },
        );
        if (!mounted.current) return;
        accepted = true;
        setVerification("accepted");
        toast.notify({
          message:
            decision === "approve"
              ? "已确认操作，Agent 将继续运行。"
              : "已拒绝操作，Agent 将继续运行。",
        });
      }
      refreshing = true;
      await onRefresh();
      // 同一批仍在等待且之前没有成功回执时，完成核验后可重新作决定。
      if (mounted.current && !accepted) setVerification("none");
    } catch (cause) {
      if (!mounted.current) return;
      const message = errorMessage(cause);
      if (refreshing) {
        setError(`${accepted ? "决定已提交。" : ""}状态刷新失败。${message}`);
      } else if (
        cause instanceof ApiError &&
        cause.status < 500 &&
        cause.code !== "HTTP_ERROR"
      ) {
        if (
          cause.code === "APPROVAL_ATTEMPT_CONFLICT" ||
          cause.code === "INVALID_STATE" ||
          cause.code === "WRITER_NOT_STOPPED"
        )
          setVerification("required");
        setError(message);
      } else {
        setVerification("required");
        setError(`提交结果尚未确认。${message}`);
      }
    } finally {
      busy.current = false;
      if (mounted.current) {
        setPending(false);
        onPendingChange(false);
      }
    }
  }
  return (
    <AgentApprovalCard
      regionRef={regionRef}
      approval={{
        actions: request?.actions ?? [],
        canExecute,
        ready,
        pending,
        verificationOnly: verification !== "none" || Boolean(readError),
        error: error || readError,
        reviewId,
        setReviewId,
        decide: (decision) => void submitOrVerify(decision),
        verify: () => void submitOrVerify(),
      }}
    />
  );
}
