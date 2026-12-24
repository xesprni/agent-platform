/** 复用 Agent 事件流，权威终态和历史内容由会话快照覆盖。 */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  CornerDownLeft,
  MessageSquarePlus,
  Send,
} from "lucide-react";
import { useAgentEvents } from "../agents";
import {
  Button,
  Feedback,
  MarkdownPreview,
  Select,
  Textarea,
} from "../../components/ui";
import {
  BotApi,
  type Bot,
  type Team,
  type History,
  type Workspace,
  type Partner,
} from "./api";
import type { Actions } from "./useTeam";

const progress: Record<string, string> = {
  QUEUED: "已排队",
  RUNNING: "处理中",
  RETRY_WAIT: "等待重试",
  SUCCEEDED: "已完成",
  FAILED: "执行失败",
  CANCELLED: "已取消",
  TIMED_OUT: "已超时",
  WAITING_APPROVAL: "等待确认",
  RECOVERY_PENDING: "等待恢复",
};
const active = new Set(["QUEUED", "RUNNING", "RETRY_WAIT", "RECOVERY_PENDING"]);
export function ChainCard({
  message: m,
}: {
  message: History["messages"][number];
}) {
  return (
    <article className="bot-chain">
      <div className="bot-row">
        <strong>{m.source}</strong>
        <ArrowRight aria-hidden="true" size={14} />
        <span>
          {m.kind === "reply"
            ? "已回报"
            : m.kind === "question"
              ? "提问"
              : "交接给"}
        </span>
        <strong>{m.target}</strong>
        {m.pending && <small>等待回报</small>}
      </div>
      <p>{m.content}</p>
      <small>
        协作链 {m.correlation_id.slice(0, 8)} · 第 {m.hop_depth} 层
      </small>
    </article>
  );
}
type Props = {
  team: Team;
  bot: Bot;
  workspace: Workspace;
  chat: string;
  history: History;
  actions: Actions;
  create: () => void;
};
export function Chat({
  team,
  bot,
  workspace,
  chat,
  history,
  actions,
  create,
}: Props) {
  const [text, type] = useState("");
  useEffect(() => {
    type("");
    choose("");
    change("handoff");
    reset(crypto.randomUUID());
  }, [bot.uid, chat]);
  const [target, choose] = useState("");
  const [kind, change] = useState<Partner["kind"]>("handoff");
  const [key, reset] = useState(() => crypto.randomUUID());
  const partners = team.bots.filter(
    (b) => b.enabled && bot.partners.includes(b.uid),
  );
  const current = history.turns.at(-1);
  const busy = !!current && active.has(current.status);
  const stream = useAgentEvents(
    busy && current ? current.uid : "",
    current?.attempt,
  );
  const feed = useRef<HTMLDivElement>(null);
  const userFacing = stream.reply?.content;
  useEffect(() => {
    const node = feed.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [history.turns.length, history.messages.length, userFacing]);
  const needs = workspace.items.some(
    (entry) => entry.chat_uid === chat && entry.state === "needs_you",
  );
  const matches = partners.filter((row) =>
    text.startsWith("@" + row.name + " "),
  );
  // 同名或前缀冲突时由用户明确选择 UID，避免误发给列表中的第一位。
  const mention =
    matches.length === 1
      ? matches[0]
      : matches.find((row) => row.uid === target);
  const ambiguous = matches.length > 1 && !mention;
  const recipient = mention?.uid || target;
  const content = mention ? text.slice(mention.name.length + 2) : text;
  const canSend =
    !bot.restricted &&
    bot.enabled &&
    !busy &&
    !needs &&
    !ambiguous &&
    content.trim() &&
    (!recipient || partners.some((p) => p.uid === recipient));
  function submit() {
    if (!canSend) return;
    void actions.run(async () => {
      await BotApi.send(
        bot.uid,
        chat,
        { content, request_id: key },
        recipient ? { target: recipient, kind } : undefined,
      );
      type("");
      choose("");
      reset(crypto.randomUUID());
    });
  }
  return (
    <section className="bot-chat">
      <div className="bot-between bot-chat-head">
        <Select
          aria-label="选择对话"
          value={chat}
          onChange={(e) => actions.select(bot.uid, e.target.value)}
          options={workspace.chats.map((c) => ({
            label: c.home ? c.title : "任务 · " + c.title,
            value: c.uid,
          }))}
        />
        <Button
          disabled={actions.pending || bot.restricted}
          onClick={create}
          icon={<MessageSquarePlus aria-hidden="true" size={15} />}
        >
          任务对话
        </Button>
      </div>
      <span className="sr-only" role="status" aria-live="polite">
        {needs ? "待我确认" : current ? progress[current.status] : ""}
      </span>
      {workspace.chats_truncated && (
        <small>仅列出最近 100 个对话，其他对话可从任务打开</small>
      )}
      <div ref={feed} className="bot-feed">
        {history.turns_truncated && <small>仅显示最近 40 轮对话</small>}
        {history.messages_truncated && <small>仅显示最近 40 条协作消息</small>}
        {!history.turns.length && !history.messages.length && (
          <div className="bot-welcome">
            <span
              aria-hidden="true"
              className="bot-face"
              data-color={bot.color}
            >
              {bot.avatar}
            </span>
            <h2>{bot.name}</h2>
            <p>{bot.description}</p>
          </div>
        )}
        {history.turns.map((turn) => (
          <div key={turn.uid} className="bot-turn">
            <p className="bot-user">{turn.content}</p>
            <strong>{bot.name}</strong>
            {turn.output ? (
              <MarkdownPreview text={turn.output} />
            ) : turn.uid === current?.uid && userFacing ? (
              <MarkdownPreview text={userFacing} streaming />
            ) : (
              <p>{progress[turn.status] ?? turn.status}</p>
            )}
            {turn.agent_uid && turn.status === "WAITING_APPROVAL" && !needs && (
              <Link
                to={"/agents/" + turn.agent_uid + "?thread=" + turn.thread_uid}
              >
                查看待批准的操作
              </Link>
            )}
          </div>
        ))}
        {history.messages.map((m) => (
          <ChainCard key={m.uid} message={m} />
        ))}
      </div>
      <div className="bot-composer">
        <Feedback error={stream.error} placement="inline" />
        {ambiguous && <p>有多位伙伴匹配，请从协作伙伴中选择接收人。</p>}
        <Textarea
          aria-label="消息"
          rows={3}
          disabled={bot.restricted || !bot.enabled || needs || actions.pending}
          placeholder={
            needs
              ? "请先回复任务卡中的问题"
              : bot.enabled
                ? "输入消息，或 @伙伴名称 发起协作"
                : "助手已停用"
          }
          value={text}
          onChange={(e) => {
            type(e.target.value);
            reset(crypto.randomUUID());
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              submit();
            }
          }}
        />
        <div className="bot-row">
          <Select
            aria-label="协作伙伴"
            value={recipient}
            disabled={!partners.length || matches.length === 1}
            onChange={(e) => {
              choose(e.target.value);
              reset(crypto.randomUUID());
            }}
            options={[
              { label: partners.length ? "@ 协作" : "未设置伙伴", value: "" },
              ...(matches.length ? matches : partners).map((p) => ({
                label:
                  "@" +
                  p.name +
                  (matches.length > 1 ? " · " + p.uid.slice(0, 8) : ""),
                value: p.uid,
              })),
            ]}
          />
          {recipient && (
            <Select
              aria-label="协作方式"
              value={kind}
              onChange={(e) => {
                change(e.target.value === "question" ? "question" : "handoff");
                reset(crypto.randomUUID());
              }}
            >
              <option value="handoff">交接</option>
              <option value="question">提问</option>
            </Select>
          )}
          {(busy || current?.status === "WAITING_APPROVAL") && current ? (
            <Button
              loading={actions.pending}
              onClick={() => void actions.run(() => BotApi.cancel(current.uid))}
            >
              停止运行
            </Button>
          ) : (
            <Button
              variant="primary"
              icon={
                recipient ? (
                  <CornerDownLeft aria-hidden="true" size={15} />
                ) : (
                  <Send aria-hidden="true" size={15} />
                )
              }
              loading={actions.pending}
              disabled={!canSend}
              onClick={submit}
            >
              {recipient ? "发起协作" : "发送"}
            </Button>
          )}
        </div>
      </div>
    </section>
  );
}
