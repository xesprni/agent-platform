import { DiagnosticText, TraceId, DebugOnly } from "../../components/DebugMode";
import { usePagination } from "../../hooks/usePagination";
import { ArrowDown, MessageSquare, Plus, RefreshCw } from "lucide-react";
/** 会话索引与 SSE 分开呈现；模型正文通过安全 Markdown 预览，不执行 HTML。 */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import type { z } from "zod";
import { api, ApiDefaults } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Feedback,
  Loading,
  Status,
  Pagination,
  ConfirmationDialog,
  Button,
  Checkbox,
  IconButton,
  Select,
  JsonDetails,
  OverlayActivityScope,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { threadSchema, type AgentPolicyContext } from "./types";
import { DatabaseExecutionReceipts } from "./DatabaseExecutionReceipts";
import { AgentMessageComposer } from "./AgentMessageComposer";
import { AgentRunStop } from "./AgentRunStop";
import { AgentRunApproval } from "./AgentRunApproval";
import { useAgentSteering } from "./useAgentSteering";
import { AgentSteeringLabels } from "./agentSteering";
import { AgentConversationTranscript } from "./AgentConversationTranscript";
import { AgentConversationSettings } from "./AgentConversationSettings";
import type { AgentReplySource } from "./agentEventProjection";
import { AgentEventTimeline } from "./AgentEventTimeline";
import { ThreadProfileRevision } from "./ThreadProfileRevision";
import { AgentThreadPurge } from "./AgentThreadPurge";
import { useConversationRun } from "./useConversationRun";
import { useConversationSubmission } from "./useConversationSubmission";
import { useConversationTarget } from "./useConversationTarget";
import { usePinnedThread } from "./usePinnedThread";
import { useRecentAgentEvents } from "./useRecentAgentEvents";
import { useConversationScroll } from "./useConversationScroll";
import { useConversationMessages } from "./useConversationMessages";
import {
  AgentEarlierMessages,
  AgentNewerMessages,
} from "./AgentMessageHistory";
import { useAuth } from "../auth/AuthProvider";
import "./agent-chat.css";
type ThreadTarget = { kind: "existing"; id: string } | { kind: "new" };

/** 选择只保存公开编号；存储不可用时仍可开始临时会话。 */
function readThreadSelection(key: string): string {
  try {
    return sessionStorage.getItem(key) || "";
  } catch {
    return "";
  }
}

/** 精确会话未读取时保持未知，不能从目录所在页推断服务端已经释放运行。 */
function describeThreadActivity({
  frozen,
  threadId,
  selectedThread,
}: {
  frozen: boolean;
  threadId: string;
  selectedThread?: Pick<z.infer<typeof threadSchema>, "active_run_id">;
}): string {
  if (frozen) return "会话已冻结清理";
  if (!threadId) return "发送后自动创建";
  if (!selectedThread) return "会话状态未确认";
  if (selectedThread.active_run_id) return "活动运行占用中";
  if (selectedThread.active_run_id === null) return "当前无活动运行";
  return "运行占用状态未提供";
}

export function AgentChat({
  profileId,
  initialThreadId,
  revision,
  publishedRevision,
  policyContext,
  onSettled,
  disabled = false,
  initialMode,
  onDirtyChange,
  active: viewActive = true,
}: {
  profileId: string;
  /** 来自会话列表的精确初始会话，优先于浏览器上次选择。 */
  initialThreadId?: string;
  revision: number;
  /** 公开配置的当前生效指针；未知时不从草稿修订推断可采用版本。 */
  publishedRevision?: number | null;
  policyContext?: AgentPolicyContext;
  onSettled?: () => void;
  disabled?: boolean;
  /** 列表正式对话入口显式选择published；缺省保留原调试/候选侧栏行为。 */
  initialMode?: "debug" | "published";
  onDirtyChange?: (dirty: boolean) => void;
  /** 隐藏工作视图只停用Portal，保留会话、草稿与唯一SSE。 */
  active?: boolean;
}) {
  const { user, can } = useAuth();
  const canExecute = can("execute");
  const canRead = can("read");
  const canDebug = can("edit") && initialMode !== "published";
  // 候选身份进入持久选择键；修订不进入键，以便同候选保存后继续已有会话。
  const contextKey = policyContext
    ? `:${policyContext.policy_id}:${policyContext.change_id ?? "policy"}`
    : "";
  const modeKey = initialMode ? `:${initialMode}` : "";
  const selectionKey = `agent-platform.agent-thread:${user?.tenant_id}:${user?.id}:${profileId}${contextKey}${modeKey}`;
  const [selection, setSelection] = useState(() => ({
    key: selectionKey,
    id: initialThreadId ?? readThreadSelection(selectionKey),
    composerId: crypto.randomUUID(),
  }));
  const threadId =
    selection.key === selectionKey
      ? selection.id
      : readThreadSelection(selectionKey);
  const composerKey = `${selectionKey}:${selection.key === selectionKey ? selection.composerId : threadId}`;
  const selectThread = (id: string, preserveDraft = false) => {
    try {
      sessionStorage.setItem(selectionKey, id);
    } catch {
      /* 禁用存储不阻断当前对话。 */
    }
    setSelection((previous) => ({
      key: selectionKey,
      id,
      composerId:
        preserveDraft && previous.key === selectionKey
          ? previous.composerId
          : crypto.randomUUID(),
    }));
  };
  const {
    page: threadPage,
    setPage: setThreadPage,
    pageSize: threadPageSize,
    setPageSize: setThreadPageSize,
  } = usePagination();
  const [streamRevision, setStreamRevision] = useState(0);
  const [debug, setDebug] = useState(() =>
    initialMode ? initialMode === "debug" : !policyContext,
  );
  const approvalRegion = useRef<HTMLElement>(null);
  const [approvalDirty, setApprovalDirty] = useState(false);
  const [approvalPending, setApprovalPending] = useState(false);
  const [composerDirty, setComposerDirty] = useState(false);
  const [auxiliaryDirty, setAuxiliaryDirty] = useState({
    adoption: false,
    purge: false,
  });
  const [threadTarget, setThreadTarget] = useState<ThreadTarget | null>(null);
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  const conversationDirty = composerDirty || approvalDirty;
  const dirty =
    conversationDirty || auxiliaryDirty.adoption || auxiliaryDirty.purge;
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  const threadFilter = policyContext
    ? `&policy_id=${encodeURIComponent(policyContext.policy_id)}${policyContext.change_id ? `&change_id=${encodeURIComponent(policyContext.change_id)}` : ""}`
    : "";
  const threads = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agent-threads?profile_id=${profileId}${threadFilter}&offset=${threadPage * threadPageSize}&limit=${threadPageSize}`,
          listSchema(threadSchema),
          { signal },
        ),
      [profileId, threadFilter, threadPage, threadPageSize],
    ),
  );
  const pinnedThread = usePinnedThread({
    scopeKey: selectionKey,
    threadId,
    profileId,
    policyId: policyContext?.policy_id,
    changeId: policyContext?.change_id,
  });
  const [frozenThreadId, setFrozenThreadId] = useState("");
  const frozen = frozenThreadId === threadId && Boolean(threadId);
  const messages = useConversationMessages({
    scopeKey: selectionKey,
    threadId,
    enabled: !frozen && canRead,
    active: viewActive,
  });
  const availableThreads = threads.data?.items.filter(
    (thread) =>
      !policyContext ||
      (thread.policy_context?.policy_id === policyContext.policy_id &&
        thread.policy_context?.change_id === policyContext.change_id),
  );
  const selectedThread = pinnedThread.thread;
  const canReadConversation = !frozen && canRead && Boolean(selectedThread);
  const runId = canReadConversation ? selectedThread?.active_run_id || "" : "";
  const [observedRun, setObservedRun] = useState({
    scopeKey: "",
    threadId: "",
    runId: "",
  });
  useEffect(() => {
    if (runId) setObservedRun({ scopeKey: selectionKey, threadId, runId });
  }, [runId, threadId, selectionKey]);
  // 最近运行由服务端恢复；本地观察值只桥接发送成功到会话投影刷新的短暂间隔。
  const displayRunId = canReadConversation
    ? runId ||
      selectedThread?.latest_run_id ||
      (observedRun.scopeKey === selectionKey &&
      observedRun.threadId === threadId
        ? observedRun.runId
        : "")
    : "";
  const reloadDirectory = threads.reload;
  const reloadPinnedThread = pinnedThread.reload;
  const reloadDirectoryAsync = threads.reloadAsync;
  const reloadPinnedThreadAsync = pinnedThread.reloadAsync;
  const reloadThreads = useCallback(() => {
    reloadDirectory();
    reloadPinnedThread();
  }, [reloadDirectory, reloadPinnedThread]);
  const reloadThreadsAsync = useCallback(async () => {
    await Promise.all([reloadDirectoryAsync(), reloadPinnedThreadAsync()]);
  }, [reloadDirectoryAsync, reloadPinnedThreadAsync]);
  const reloadMessages = messages.reload;
  const freezeThread = useCallback(() => {
    setFrozenThreadId(threadId);
  }, [threadId]);
  const syncSettled = useCallback(() => {
    reloadThreads();
    reloadMessages();
    onSettled?.();
  }, [reloadThreads, reloadMessages, onSettled]);
  const active = useConversationRun({
    runId: displayRunId,
    activeRunId: runId,
    refreshKey: streamRevision,
    onSettled: syncSettled,
  });
  const stream = active.stream;
  const waitingRun = active.waitingRun;
  const approvalKey = waitingRun
    ? `${selectionKey}:${threadId}:${waitingRun.id}:${waitingRun.pending_approval?.attempt ?? "legacy"}:${canExecute}`
    : "";
  const recentEvents = useRecentAgentEvents({
    identityKey: `${selectionKey}:${threadId}:${can("read")}:${canExecute}:${canDebug}`,
    runId: displayRunId,
    events: stream.events,
    callChainEvents: stream.callChainEvents,
    reply: stream.reply,
    enabled: canReadConversation,
  });
  const messageScroll = useConversationScroll({
    scopeKey: `${selectionKey}:${threadId}`,
    active: viewActive,
    contentVersion: [
      canReadConversation,
      messages.data?.items.length,
      messages.data?.items.at(-1)?.id,
      recentEvents.runId,
      recentEvents.events.at(-1)?.id,
      active.current?.status,
      approvalKey,
    ].join(":"),
  });
  const announcedApproval = useRef("");
  useEffect(() => {
    // publish 中断之前可能已保存/送审，停写后同步画布才能让用户审核实际候选。
    if (
      active.resumable &&
      approvalKey &&
      announcedApproval.current !== approvalKey
    ) {
      announcedApproval.current = approvalKey;
      onSettled?.();
    }
  }, [active.resumable, approvalKey, onSettled]);
  const refresh = () => {
    reloadThreads();
    messages.reload();
    active.query.reload();
    steering.query.reload();
  };
  const target = useConversationTarget({
    scopeKey: selectionKey,
    profileId,
    revision,
    publishedRevision,
    debug: debug && canDebug,
    threadId,
    thread: selectedThread,
  });
  const canStartMessage =
    (!threadId ||
      Boolean(
        selectedThread?.profile_revision &&
          selectedThread.active_run_id === null,
      )) &&
    !frozen &&
    (!threadId || !pinnedThread.loading) &&
    canExecute &&
    !active.busy &&
    !approvalPending &&
    !disabled &&
    Boolean(target.target);
  const submission = useConversationSubmission({
    scopeKey: composerKey,
    profileId,
    threadId,
    profileRevision: selectedThread?.profile_revision,
    debug: debug && canDebug,
    policyContext,
    target: target.target,
    canSubmit: canStartMessage,
    canExecute,
    canDebug,
    onCreated: (thread) => {
      selectThread(thread.id, true);
      reloadDirectory();
    },
    onAccepted: (acceptedThreadId, acceptedRun) => {
      setObservedRun({
        scopeKey: selectionKey,
        threadId: acceptedThreadId,
        runId: acceptedRun.id,
      });
      refresh();
    },
    onRejected: refresh,
  });
  const acceptingCorrections = Boolean(
    runId &&
      active.current?.id === runId &&
      (active.current.status === "QUEUED" ||
        active.current.status === "RUNNING"),
  );
  const steering = useAgentSteering({
    scopeKey: `${composerKey}:${displayRunId}`,
    runId: displayRunId,
    canRead: canReadConversation,
    canExecute: canExecute && !frozen,
    canSubmit: acceptingCorrections && canExecute && !frozen && !disabled,
    events: stream.callChainEvents ?? stream.events,
    onChanged: reloadMessages,
  });
  const steeringMode = acceptingCorrections || steering.locked;
  const correctionById = useMemo(
    () =>
      new Map(
        steering.items.map((item) => [
          item.id,
          AgentSteeringLabels.status[item.status],
        ]),
      ),
    [steering.items],
  );
  const persistedReplies = useMemo(
    () =>
      (canReadConversation ? messages.data?.items : undefined)
        ?.filter((message) => message.role === "assistant")
        .map(({ run_id, content }) => ({ run_id, content })) ?? [],
    [canReadConversation, messages.data?.items],
  );
  const nextTarget = submission.target ?? target.target;
  const canSend =
    canExecute &&
    !submission.pending &&
    !approvalPending &&
    (submission.retryable || canStartMessage);
  return (
    <OverlayActivityScope active={viewActive}>
      <div className="chat-layout">
        <aside className="agent-conversation-settings">
          <div className="agent-conversation-settings__selection">
            <Select
              aria-label="会话"
              value={threadId}
              disabled={approvalPending || submission.locked || steering.locked}
              onChange={(event) => {
                if (conversationDirty)
                  setThreadTarget({ kind: "existing", id: event.target.value });
                else selectThread(event.target.value);
              }}
            >
              <option value="">新对话</option>
              {threadId &&
                !availableThreads?.some((thread) => thread.id === threadId) && (
                  <option value={threadId}>
                    {selectedThread?.title || threadId}（未在本页）
                  </option>
                )}
              {availableThreads?.map((thread) => (
                <option key={thread.id} value={thread.id}>
                  {thread.title || thread.id}
                </option>
              ))}
            </Select>
            <IconButton
              label="新建会话"
              disabled={
                !canExecute ||
                approvalPending ||
                submission.locked ||
                steering.locked
              }
              onClick={() => {
                if (conversationDirty) setThreadTarget({ kind: "new" });
                else selectThread("");
              }}
            >
              <Plus size={15} aria-hidden="true" />
            </IconButton>
          </div>
          <span className="agent-conversation-settings__status">
            <Status
              value={
                stream.connected && runId
                  ? "事件流已连接"
                  : runId
                    ? "事件流等待 / 已结束"
                    : "当前无活动运行"
              }
            />
          </span>
          <AgentConversationSettings
            newConversation={!threadId}
            contextKey={`${selectionKey}:${threadId}`}
            profileRevision={
              selectedThread
                ? (selectedThread.profile_revision ?? null)
                : undefined
            }
            availableRevision={
              canReadConversation &&
              !(debug && canDebug) &&
              publishedRevision &&
              selectedThread?.profile_revision &&
              publishedRevision > selectedThread.profile_revision
                ? publishedRevision
                : undefined
            }
            activitySummary={describeThreadActivity({
              frozen,
              threadId,
              selectedThread,
            })}
            messageDirty={composerDirty}
            settingsDirty={auxiliaryDirty.adoption || auxiliaryDirty.purge}
          >
            {threads.data &&
              (threads.data.total > threadPageSize ||
                threadPage > 0 ||
                threadPageSize !== ApiDefaults.pageSize) && (
                <Pagination
                  pageSize={threadPageSize}
                  onPageSizeChange={setThreadPageSize}
                  page={threadPage}
                  total={threads.data.total}
                  onChange={setThreadPage}
                />
              )}
            <label>
              <Checkbox
                checked={debug && canDebug}
                disabled={!canDebug || submission.locked}
                onChange={(event) => setDebug(event.target.checked)}
              />
              固定调试修订 r{revision}
            </label>
            <p className="muted">
              取消勾选使用已发布配置。调试仍执行真实工具与后端权限。
            </p>
            {policyContext && (
              <p className="muted">规则发布仍需在策略审核区批准。</p>
            )}
            {selectedThread && (
              <ThreadProfileRevision
                key={`profile:${selectedThread.id}`}
                threadId={selectedThread.id}
                profileId={profileId}
                current={selectedThread.profile_revision ?? null}
                busy={
                  Boolean(selectedThread.active_run_id) ||
                  approvalPending ||
                  submission.locked
                }
                canExecute={canExecute && !frozen && !submission.locked}
                onDirtyChange={(value) =>
                  setAuxiliaryDirty((current) =>
                    current.adoption === value
                      ? current
                      : { ...current, adoption: value },
                  )
                }
                onAdopt={async () => {
                  setDebug(false);
                  await reloadThreadsAsync();
                }}
              />
            )}
            {threadId && (
              <AgentThreadPurge
                key={threadId}
                threadId={threadId}
                canRequest={
                  canExecute &&
                  !frozen &&
                  !submission.locked &&
                  selectedThread?.active_run_id === null
                }
                onFrozen={freezeThread}
                onRefreshThreads={reloadThreads}
                onDirtyChange={(value) =>
                  setAuxiliaryDirty((current) =>
                    current.purge === value
                      ? current
                      : { ...current, purge: value },
                  )
                }
              />
            )}
          </AgentConversationSettings>
        </aside>
        <Loading {...threads} retry={threads.reload} />
        {threadId && <Loading {...pinnedThread} retry={pinnedThread.reload} />}
        <div className="agent-chat-main">
          {!frozen && <Loading {...messages} />}
          {policyContext && (
            <div className="agent-chat-context">
              <p className="muted">
                当前候选 · 修订 {policyContext.expected_revision ?? "未绑定"}
              </p>
              <JsonDetails title="策略上下文" value={policyContext} />
            </div>
          )}
          {selectedThread?.context_notice && (
            <p className="muted">{selectedThread.context_notice}</p>
          )}
          <Loading {...target} retry={target.reload} />
          {!threadId && <p className="muted">新对话 · 发送后自动创建</p>}
          {nextTarget && (
            <p className="muted" role="status">
              {debug && canDebug
                ? `下一轮调试 r${nextTarget.revision}${nextTarget.memoryEnabled ? " · 保留当前上下文" : ""}`
                : `下一轮使用 r${nextTarget.revision}`}
              {nextTarget.memoryEnabled === false
                ? " · 配置已关闭跨轮对话记忆"
                : ""}
            </p>
          )}
          {target.missingBinding && (
            <p role="status">此会话缺少固定配置，请新建对话后发送。</p>
          )}
          {threadId &&
            !pinnedThread.loading &&
            !pinnedThread.error &&
            !selectedThread && (
              <p role="status">原会话已不可用，请选择“新对话”继续。</p>
            )}
          {submission.retryable && (
            <p role="status">
              上次提交结果尚未确认。内容已保留，点击“核验并重试”将使用原请求标识，不重复执行已接受的消息。
            </p>
          )}
          {selectedThread?.profile_notice && (
            <p className="muted">{selectedThread.profile_notice}</p>
          )}
          {disabled && (
            <p role="status">
              请先保存本地编辑或刷新候选，再让 Agent 继续修改。
            </p>
          )}
          {frozen && (
            <p className="empty">
              此会话已冻结清理。请在“会话状态清理”查看进度；运行及审核证据保留。
            </p>
          )}
          {displayRunId && (
            <Loading {...active.query} retry={active.query.reload} />
          )}
          {active.current && (
            <p>
              {runId ? "当前运行" : "最近运行"}
              {active.current.profile_revision
                ? ` r${active.current.profile_revision}`
                : ""}
              ：
              {waitingRun ? (
                <Button
                  variant="quiet"
                  className="agent-chat-approval-link"
                  aria-label="查看待确认操作"
                  onClick={() => {
                    approvalRegion.current?.focus({ preventScroll: true });
                    approvalRegion.current?.scrollIntoView?.({
                      block: "start",
                      inline: "nearest",
                    });
                  }}
                >
                  待人工确认 <ArrowDown size={13} aria-hidden="true" />
                </Button>
              ) : (
                <Status value={active.current.status} />
              )}
            </p>
          )}
          <TraceId
            value={active.current?.request_trace_id ?? active.current?.trace_id}
          />
          {active.current?.error && (
            <p className="muted">
              失败原因：
              <DiagnosticText value={active.current.error.message} />
              <DebugOnly>（{active.current.error.code}）</DebugOnly>
            </p>
          )}
          {active.busy && !waitingRun && !acceptingCorrections && (
            <p className="muted">
              {active.stopping
                ? "正在停止，等待执行器确认停写后可开始下一轮。"
                : "当前会话仍被运行占用，确认停写后可开始下一轮。"}
            </p>
          )}
          <div className="messages" ref={messageScroll.viewportRef}>
            <div
              className="agent-chat-messages-content"
              ref={messageScroll.contentRef}
            >
              {canReadConversation && (
                <AgentEarlierMessages
                  history={messages}
                  onEarlier={() => {
                    void messages.loadEarlier(messageScroll.preparePrepend);
                  }}
                />
              )}
              {canReadConversation && messages.data && (
                <AgentConversationTranscript
                  key={`${selectionKey}:${threadId}:${canExecute}:${canDebug}`}
                  messages={messages.data.items}
                  replyPreviews={messages.data.replyPreviews}
                  displayRunId={displayRunId}
                  correctionById={correctionById}
                />
              )}
              {!frozen &&
                canRead &&
                !messages.loading &&
                !messages.error &&
                !waitingRun &&
                messages.data?.items.length === 0 &&
                recentEvents.events.length === 0 && (
                  <EmptyConversation
                    threadId={threadId}
                    source={recentEvents.runId ? stream.source : undefined}
                  />
                )}
              {canReadConversation && (
                <AgentNewerMessages
                  history={messages}
                  onLatest={() => {
                    messageScroll.followLatest();
                    messages.loadLatest();
                  }}
                />
              )}
              <AgentEventTimeline
                events={recentEvents.callChainEvents ?? recentEvents.events}
                source={recentEvents.runId ? stream.source : undefined}
                reply={recentEvents.reply}
                runId={recentEvents.runId}
                runStatus={active.current?.status}
                preview={
                  canReadConversation
                    ? messages.data?.replyPreviews[recentEvents.runId]
                    : undefined
                }
                persistedReplies={persistedReplies}
              />
              {waitingRun && (
                <AgentRunApproval
                  key={approvalKey}
                  regionRef={approvalRegion}
                  runId={waitingRun.id}
                  request={waitingRun.pending_approval}
                  canExecute={canExecute}
                  ready={active.resumable && !pinnedThread.loading}
                  readError={active.query.error}
                  onDirtyChange={setApprovalDirty}
                  onPendingChange={setApprovalPending}
                  onRefresh={async () => {
                    await active.query.reloadAsync();
                    setStreamRevision((value) => value + 1);
                    reloadThreads();
                    reloadMessages();
                  }}
                />
              )}
            </div>
          </div>
          <Feedback error={stream.error || steering.query.error} />
          {stream.exhausted && (
            <Button onClick={() => setStreamRevision((value) => value + 1)}>
              重新连接事件流
            </Button>
          )}
          <AgentMessageComposer
            key={composerKey}
            actions={
              <>
                <IconButton
                  label="刷新持久消息"
                  type="button"
                  onClick={refresh}
                  variant="quiet"
                >
                  <RefreshCw size={16} aria-hidden="true" />
                </IconButton>
                {displayRunId && (
                  <DatabaseExecutionReceipts runId={displayRunId} />
                )}
              </>
            }
            runControls={
              canExecute && runId && active.busy ? (
                <AgentRunStop
                  key={`${selectionKey}:${threadId}:${runId}`}
                  runId={runId}
                  cancellable={active.cancellable && !approvalPending}
                  stopping={active.stopping}
                  onRequested={refresh}
                />
              ) : null
            }
            structured={nextTarget?.inputMode === "json"}
            onDirtyChange={setComposerDirty}
            mode={steeringMode ? "steering" : "message"}
            disabled={
              steeringMode
                ? !canExecute ||
                  disabled ||
                  frozen ||
                  steering.pending ||
                  (!acceptingCorrections && !steering.retryable)
                : !canSend
            }
            editingDisabled={
              !canExecute || frozen || submission.locked || steering.locked
            }
            retrying={steeringMode ? steering.retryable : submission.retryable}
            onSend={steeringMode ? steering.send : submission.send}
          />
          <ConfirmationDialog
            open={threadTarget !== null}
            contextKey={`${selectionKey}:${threadId}:${threadTarget?.kind}:${threadTarget?.kind === "existing" ? threadTarget.id : ""}`}
            title={
              approvalDirty
                ? "切换前放弃未提交的内容？"
                : "切换前放弃未发送的消息？"
            }
            confirmLabel={approvalDirty ? "放弃并切换" : "放弃消息并切换"}
            cancelLabel="继续编写"
            tone="danger"
            onClose={() => setThreadTarget(null)}
            onConfirm={async () => {
              if (threadTarget === null) return;
              if (submission.locked || steering.locked)
                throw new Error("请先核验本次发送结果。");
              selectThread(threadTarget.kind === "new" ? "" : threadTarget.id);
            }}
          />
        </div>
      </div>
    </OverlayActivityScope>
  );
}

/** 只有增量而没有执行事件时，首批正文也应替换空态。 */
function EmptyConversation({
  threadId,
  source,
}: {
  threadId: string;
  source?: AgentReplySource;
}) {
  const receiving = useSyncExternalStore(
    source?.subscribe ?? (() => () => undefined),
    source?.isReceiving ?? (() => false),
  );
  if (receiving) return null;
  return (
    <div className="agent-chat-empty">
      <MessageSquare size={26} aria-hidden="true" />
      <h3>开始一段对话</h3>
      <p>
        {threadId
          ? "输入消息后发送，回复会保留在当前会话。"
          : "直接输入并发送，系统会自动创建会话。"}
      </p>
    </div>
  );
}
