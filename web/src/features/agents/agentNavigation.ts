/** 详情只读视图与旧 query 入口；配置编辑由独立路由承载，正式会话不采用草稿。 */
import type { AgentSummary } from "./types";
export type AgentDetailView =
  | "configuration"
  | "overview"
  | "conversation"
  | "runs"
  | "versions";
export class AgentNavigation {
  static readonly viewParameter = "view";
  static detailPath(profileId: string, view: AgentDetailView): string {
    const path = `/agents/${encodeURIComponent(profileId)}`;
    return view === "overview" ? path : `${path}?${this.viewParameter}=${view}`;
  }
  static view(search: string): AgentDetailView {
    const value = new URLSearchParams(search).get(this.viewParameter);
    return value === "conversation" || value === "runs" || value === "versions"
      ? value
      : "overview";
  }
  static isExecutable(
    agent: Pick<AgentSummary, "execution_available" | "deleted_at">,
  ): boolean {
    return agent.execution_available === true && !agent.deleted_at;
  }
  static canConverse(
    agent: Pick<
      AgentSummary,
      "enabled" | "active_revision" | "execution_available" | "deleted_at"
    >,
    canExecute: boolean,
  ): boolean {
    return (
      canExecute &&
      this.isExecutable(agent) &&
      agent.enabled &&
      agent.active_revision !== null
    );
  }
}
