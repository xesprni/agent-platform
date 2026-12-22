/** 只读概览按用途、配置事实和使用说明分层，不读取或猜测运行配置。 */
import { MetadataList, Panel, Status } from "../../components/ui";
import type { AgentSummary } from "./types";

export function AgentOverviewSummary({ agent }: { agent: AgentSummary }) {
  return (
    <Panel title="配置概览" className="agent-overview-panel">
      <div className="agent-overview-layout">
        <section className="agent-overview-description" aria-label="用途说明">
          <h3>用途说明</h3>
          <p>{agent.description || "尚未填写说明"}</p>
        </section>
        <div className="agent-overview-facts">
          <MetadataList
            items={[
              {
                label: "状态",
                value: (
                  <Status
                    value={
                      agent.deleted_at
                        ? "DELETED"
                        : agent.enabled
                          ? "ENABLED"
                          : "DISABLED"
                    }
                    label={
                      agent.deleted_at
                        ? "已删除"
                        : agent.enabled
                          ? "已启用"
                          : "已停用"
                    }
                    tone={
                      !agent.deleted_at && agent.enabled ? "success" : "neutral"
                    }
                  />
                ),
              },
              { label: "当前草稿", value: `r${agent.revision}` },
              {
                label: "正式生效",
                value: agent.active_revision
                  ? `r${agent.active_revision}`
                  : "未发布",
              },
              {
                label: "可见范围",
                value:
                  agent.visibility === "private" ? "仅拥有者" : "租户内可见",
              },
            ]}
          />
        </div>
      </div>
      <p className="agent-overview-note">
        正式对话使用已发布配置；编辑与固定草稿调试在编辑页进行。
      </p>
    </Panel>
  );
}
