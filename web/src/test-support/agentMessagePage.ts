/** 为现有会话交互测试补齐严格游标协议；增量请求只返回游标之后的固定消息。 */
import type { components } from "../api/generated/openapi";
import type { AgentMessage } from "../features/agents/types";
export function agentMessagePageFixture(
  page: { items: AgentMessage[]; total: number },
  request: string | URL,
): components["schemas"]["AgentMessagePage"] {
  const url = new URL(request, "http://localhost");
  const after = url.searchParams.get("after");
  const items = after
    ? page.items.slice(page.items.findIndex((item) => item.id === after) + 1)
    : page.items;
  return {
    items: items.map((item) => ({
      ...item,
      run_id: item.run_id ?? "run",
      created_at: item.created_at ?? "2026-10-30T00:00:00Z",
    })),
    total: page.total,
    has_more: false,
    before_cursor: null,
  };
}
