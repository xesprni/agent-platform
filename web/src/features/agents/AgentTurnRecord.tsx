/** 对话中已结束轮次的只读记录。展开才取当前页，收起或换轮时取消读取。 */
import { useCallback, useMemo, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import type { components } from "../../api/generated/openapi";
import {
  Button,
  Disclosure,
  Feedback,
  JsonDetails,
  Loading,
  MarkdownPreview,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { AgentCallChain } from "./AgentCallChain";
import { projectCallChain } from "./callChain";
import { eventSchema } from "./types";

const eventPageSchema = z.object({
  run_id: z.string(),
  status: z.string(),
  items: z.array(eventSchema),
  has_more: z.boolean(),
  next_after: z.number().int().positive().nullable(),
});
type RecordKind = components["schemas"]["AgentEventHistoryKind"];

function RecordPage({ runId, kind }: { runId: string; kind: RecordKind }) {
  // 只保留已访问页的游标和当前一页载荷，完整长运行可逐页阅读。
  const [cursors, setCursors] = useState([0]);
  const after = cursors[cursors.length - 1];
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        const params = new URLSearchParams({ after: String(after), kind });
        const page = await api.request(
          `/agent-runs/${encodeURIComponent(runId)}/events/page?${params}`,
          eventPageSchema,
          { signal },
        );
        let last = after;
        if (page.run_id !== runId)
          throw new Error("执行记录与当前轮次不一致。");
        for (const event of page.items) {
          if (
            event.id !== `${runId}:${event.sequence}` ||
            event.sequence <= last
          )
            throw new Error("执行记录的归属或顺序异常。");
          if (
            kind === "reply" &&
            (event.type !== "message.delta" ||
              typeof event.payload.content !== "string")
          )
            throw new Error("过程输出的正文格式异常。");
          last = event.sequence;
        }
        if (page.has_more && (last === after || page.next_after !== last))
          throw new Error("执行记录缺少有效的下一页游标。");
        return { after, page };
      },
      [runId, kind, after],
    ),
  );
  const page = query.data?.after === after ? query.data.page : undefined;
  const chain = useMemo(
    () =>
      kind === "trace" && page
        ? projectCallChain(page.items, page.status)
        : undefined,
    [kind, page],
  );
  const next = page?.next_after;
  return (
    <>
      <Loading loading={query.loading} />
      {query.error && (
        <>
          <Feedback placement="inline" error={query.error} />
          <Button onClick={query.reload}>重新读取</Button>
        </>
      )}
      {page && (
        <>
          {!page.items.length && (
            <p className="muted">
              {kind === "reply"
                ? "本轮没有已记录的过程输出。"
                : "本轮没有已记录的执行步骤。"}
            </p>
          )}
          {chain && chain.steps.length > 0 && (
            <AgentCallChain
              key={after}
              chain={chain}
              paged={page.has_more || after > 0}
            />
          )}
          {chain && !chain.steps.length && page.items.length > 0 && (
            <JsonDetails title="本页原始事件" value={page.items} />
          )}
          {kind === "reply" && page.items.length > 0 && (
            <MarkdownPreview
              text={page.items.map((event) => event.payload.content).join("")}
            />
          )}
        </>
      )}
      {(after > 0 || page?.has_more) && (
        <div className="agent-chat-history__actions">
          <Button
            disabled={!after || query.loading}
            onClick={() => setCursors((previous) => previous.slice(0, -1))}
          >
            上一页
          </Button>
          <span>第 {cursors.length} 页</span>
          <Button
            disabled={!page?.has_more || !next || query.loading}
            onClick={() => {
              if (next) setCursors((previous) => [...previous, next]);
            }}
          >
            下一页
          </Button>
        </div>
      )}
    </>
  );
}

/** 只读折叠区按消息所属 run 寻址，历史记录不会重新订阅实时流或产生运行操作。 */
export function AgentTurnRecord({
  runId,
  kind = "trace",
  includeReply = false,
}: {
  runId: string;
  kind?: RecordKind;
  includeReply?: boolean;
}) {
  return (
    <div className="agent-turn-record" data-conversation-scroll-anchor="">
      <Disclosure
        title={kind === "trace" ? "查看本轮执行记录" : "分段阅读过程输出"}
        keepMounted={false}
      >
        <RecordPage runId={runId} kind={kind} />
        {includeReply && (
          <Disclosure title="查看本轮过程输出" keepMounted={false}>
            <RecordPage runId={runId} kind="reply" />
          </Disclosure>
        )}
      </Disclosure>
    </div>
  );
}
