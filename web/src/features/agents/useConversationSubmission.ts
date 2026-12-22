/** 会话创建与消息接受分两步提交；未知响应冻结原请求，重试只使用服务端幂等键。 */
import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import { api, ApiError } from "../../api/client";
import type {
  CreateThreadRequest,
  SendAgentMessageRequest,
} from "../../api/requests";
import { agentRunSchema, threadSchema, type AgentPolicyContext } from "./types";
import type { AgentMessageInput } from "./AgentMessageComposer";
import type { ConversationTarget } from "./useConversationTarget";

interface SubmissionAttempt {
  scopeKey: string;
  generation: number;
  threadId: string;
  createBody: CreateThreadRequest | null;
  messageBody: SendAgentMessageRequest;
  target: ConversationTarget;
  uncertain: boolean;
}
interface ConversationSubmissionOptions {
  scopeKey: string;
  profileId: string;
  threadId: string;
  profileRevision: number | null | undefined;
  debug: boolean;
  policyContext?: AgentPolicyContext;
  target: ConversationTarget | null;
  canSubmit: boolean;
  canExecute: boolean;
  canDebug: boolean;
  onCreated: (thread: z.infer<typeof threadSchema>) => void;
  onAccepted: (threadId: string, run: z.infer<typeof agentRunSchema>) => void;
  onRejected: () => void;
}

class ConversationSubmissionErrors {
  /** 两个写入口均先查询幂等回执，再执行这些校验；原键收到它们证明没有接受消息。 */
  static readonly afterReceiptLookup = new Set([
    "THREAD_BUSY",
    "THREAD_PROFILE_CONFLICT",
    "THREAD_PROFILE_REQUIRED",
    "AGENT_INPUT_INVALID",
    "POLICY_CONTEXT_MISMATCH",
    "REVISION_CONFLICT",
    "AGENT_RESOURCE_DENIED",
  ]);
}

/** 只对明确业务4xx解锁；传输、5xx和成功坏正文都可能已经提交。 */
function definitelyRejected(
  cause: unknown,
  previouslyUncertain: boolean,
): boolean {
  return (
    cause instanceof ApiError &&
    cause.status >= 400 &&
    cause.status < 500 &&
    cause.code !== "HTTP_ERROR" &&
    cause.code !== "IDEMPOTENCY_CONFLICT" &&
    (!previouslyUncertain ||
      ConversationSubmissionErrors.afterReceiptLookup.has(cause.code))
  );
}

export function useConversationSubmission(
  options: ConversationSubmissionOptions,
) {
  const live = useRef(options);
  live.current = options;
  const epoch = useRef({ key: options.scopeKey, generation: 0 });
  if (epoch.current.key !== options.scopeKey)
    epoch.current = {
      key: options.scopeKey,
      generation: epoch.current.generation + 1,
    };
  const mounted = useRef(true);
  const inFlight = useRef(false);
  const attemptRef = useRef<SubmissionAttempt | null>(null);
  const [state, setState] = useState<{
    scopeKey: string;
    pending: boolean;
    attempt: SubmissionAttempt | null;
  }>({ scopeKey: options.scopeKey, pending: false, attempt: null });
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const current =
    state.scopeKey === options.scopeKey &&
    (!state.attempt || state.attempt.generation === epoch.current.generation)
      ? state
      : null;
  const attempt = current?.attempt ?? null;
  const send = async (input: AgentMessageInput): Promise<void> => {
    if (inFlight.current) throw new Error("消息正在提交，请等待。");
    const requestScope = options.scopeKey;
    const requestGeneration = epoch.current.generation;
    const assertCurrent = () => {
      if (
        !mounted.current ||
        live.current.scopeKey !== requestScope ||
        epoch.current.generation !== requestGeneration ||
        !live.current.canExecute
      )
        throw new DOMException("对话上下文已变化", "AbortError");
    };
    assertCurrent();
    let submitted =
      attemptRef.current?.scopeKey === requestScope &&
      attemptRef.current.generation === requestGeneration
        ? attemptRef.current
        : null;
    if (!submitted) {
      if (!options.canSubmit || !options.target)
        throw new Error("目标配置或会话状态尚未确认，请重试读取。");
      submitted = {
        scopeKey: requestScope,
        generation: requestGeneration,
        threadId: options.threadId,
        target: options.target,
        uncertain: false,
        createBody: options.threadId
          ? null
          : {
              profile_id: options.profileId,
              idempotency_key: crypto.randomUUID(),
              title: `对话 ${new Date().toLocaleString("zh-CN")}`,
              ...(options.debug
                ? { debug_revision: options.target.revision }
                : {}),
              ...(options.policyContext
                ? { policy_context: structuredClone(options.policyContext) }
                : {}),
            },
        messageBody: {
          ...structuredClone(input),
          ...(options.policyContext
            ? { policy_context: structuredClone(options.policyContext) }
            : {}),
          ...(options.debug
            ? {
                debug_revision: options.target.revision,
                ...(options.profileRevision
                  ? { expected_profile_revision: options.profileRevision }
                  : {}),
              }
            : {}),
        },
      };
      attemptRef.current = submitted;
    }
    const request = submitted;
    if (request.messageBody.debug_revision && !live.current.canDebug)
      throw new Error("当前身份已无调试权限，请恢复权限后核验原请求。");
    inFlight.current = true;
    setState({ scopeKey: requestScope, pending: true, attempt: request });
    try {
      if (!request.threadId && request.createBody) {
        const thread = await api.request("/agent-threads", threadSchema, {
          method: "POST",
          body: request.createBody,
        });
        assertCurrent();
        request.threadId = thread.id;
        request.uncertain = false;
        if (request.messageBody.debug_revision && thread.profile_revision)
          request.messageBody.expected_profile_revision =
            thread.profile_revision;
        live.current.onCreated(thread);
        // 正式发布指针可能在预览后变化；先采用创建回执，再阻止旧输入模式误发。
        if (!thread.profile_revision || !thread.input_mode)
          throw new ApiError(
            409,
            "THREAD_INPUT_UNCONFIRMED",
            "新会话配置尚未确认，请重读后发送。",
          );
        if (thread.input_mode !== request.target.inputMode)
          throw new ApiError(
            409,
            "THREAD_INPUT_MODE_CHANGED",
            "会话输入模式已变化，请核对保留的输入后重新发送。",
          );
        request.target = {
          ...request.target,
          revision: thread.profile_revision,
        };
      }
      assertCurrent();
      if (request.messageBody.debug_revision && !live.current.canDebug)
        throw new DOMException("调试权限已变化", "AbortError");
      const accepted = await api.request(
        `/agent-threads/${encodeURIComponent(request.threadId)}/messages`,
        agentRunSchema,
        { method: "POST", body: request.messageBody },
      );
      assertCurrent();
      attemptRef.current = null;
      setState({ scopeKey: requestScope, pending: false, attempt: null });
      live.current.onAccepted(request.threadId, accepted);
    } catch (cause) {
      if (
        mounted.current &&
        live.current.scopeKey === requestScope &&
        epoch.current.generation === requestGeneration
      ) {
        if (definitelyRejected(cause, request.uncertain)) {
          attemptRef.current = null;
          setState({ scopeKey: requestScope, pending: false, attempt: null });
          live.current.onRejected();
        } else {
          request.uncertain = true;
          setState({
            scopeKey: requestScope,
            pending: false,
            attempt: request,
          });
        }
      }
      throw cause;
    } finally {
      inFlight.current = false;
    }
  };
  return {
    send,
    pending: current?.pending ?? false,
    locked: Boolean(attempt),
    retryable: Boolean(attempt?.uncertain),
    target: attempt?.target,
  };
}
