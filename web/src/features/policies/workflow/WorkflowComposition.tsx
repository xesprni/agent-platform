import { Reference, DebugOnly } from "../../../components/DebugMode";
/** 流程级入口、执行资源与投递引用统一展示；触发器独立管理，投递沿用同一草稿。 */
import { useCallback, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { z } from "zod";
import { ArrowRight, Play, Network, Send, Database } from "lucide-react";
import type { PolicyBundle } from "../../../api/contracts";
import { api } from "../../../api/client";
import { Button, Drawer, Loading } from "../../../components/ui";
import { useRequest } from "../../../hooks/useRequest";
import { usePolicyDraftInputs } from "../PolicyDraftInputs";
import { PolicyOutputsEditor } from "../outputs/PolicyOutputsEditor";
import { OutputEditorDefaults } from "../outputs/constants";
import "./workflow.css";
import { workflowDecisionSummary } from "./decisionSummary";
const entriesSchema = z.object({
  items: z.array(
    z.object({
      id: z.string(),
      kind: z.enum(["schedule", "kafka", "http", "websocket"]),
      name: z.string(),
      enabled: z.boolean(),
    }),
  ),
  total: z.number(),
});
const entryKinds = [
  {
    kind: "schedule",
    label: "定时任务",
    path: "/schedules",
    description: "按计划执行 Workflow",
  },
  {
    kind: "kafka",
    label: "Kafka 消费触发器",
    path: "/kafka-triggers",
    description: "消息路由命中后触发",
  },
  {
    kind: "http",
    label: "HTTP API 触发器",
    path: "/http-triggers",
    description: "外部请求通过认证后触发",
  },
  {
    kind: "websocket",
    label: "WebSocket 触发器",
    path: "/websocket-triggers",
    description: "入站消息触发 Workflow",
  },
] as const;
export function WorkflowComposition({
  policyId,
  bundle,
  disabled,
  onChange,
  children,
}: {
  policyId?: string;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
  children?: ReactNode;
}) {
  const [panel, setPanel] = useState<
    "entries" | "outputs" | "resources" | null
  >(null);
  const [outputsVisited, setOutputsVisited] = useState(false);
  const { protect } = usePolicyDraftInputs();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        policyId
          ? api.request(
              `/policies/${encodeURIComponent(policyId)}/entrypoints`,
              entriesSchema,
              { signal },
            )
          : Promise.resolve({ items: [], total: 0 }),
      [policyId],
    ),
  );
  const decisions = workflowDecisionSummary(bundle);
  const targetCount = bundle.outputs?.length ?? 0;
  const entrySummary = query.data
    ? query.data.total
      ? `${query.data.total} 个绑定`
      : "手动调试"
    : "查看绑定";
  const knowledgeRefs = new Map<
    string,
    { base_id: string; revision: number }
  >();
  for (const node of bundle.graph.nodes) {
    const ref = node.config.knowledge;
    if (node.kind === "knowledge" && ref?.base_id)
      knowledgeRefs.set(ref.base_id + "@" + ref.revision, ref);
  }
  const resourceCount =
    knowledgeRefs.size +
    Object.keys(bundle.connections).length +
    Object.keys(bundle.model_bindings ?? {}).length +
    Object.keys(bundle.skill_bindings ?? {}).length;
  const open = (value: typeof panel) =>
    protect(() => {
      if (value === "outputs") setOutputsVisited(true);
      setPanel(value);
    });
  return (
    <>
      <section className="workflow-composition" aria-label="Workflow 组成">
        <div className="workflow-composition__flow">
          <Button
            variant="quiet"
            className="workflow-stage"
            onClick={() => open("entries")}
            aria-haspopup="dialog"
          >
            <Play size={14} aria-hidden="true" />
            触发入口
            <small>{entrySummary}</small>
          </Button>
          <ArrowRight size={14} aria-hidden="true" />
          <div
            className="workflow-stage workflow-stage--current"
            aria-current="step"
          >
            <Network size={14} aria-hidden="true" />
            <strong>{bundle.graph.nodes.length} 个节点</strong>
            {decisions.rulesets > 0 && (
              <small>· {decisions.rules} 条规则</small>
            )}
            {decisions.branches > 0 && (
              <small>· {decisions.branches} 个分支节点</small>
            )}
          </div>
          <ArrowRight size={14} aria-hidden="true" />
          <Button
            variant="quiet"
            className="workflow-stage"
            onClick={() => open("outputs")}
            aria-haspopup="dialog"
          >
            <Send size={14} aria-hidden="true" />
            结果投递
            <small>{targetCount ? `${targetCount} 个目标` : "未配置"}</small>
          </Button>
        </div>
        <div
          className="workflow-composition__tools"
          role="group"
          aria-label="流程工具"
        >
          <Button
            variant="quiet"
            aria-haspopup="dialog"
            onClick={() => open("resources")}
          >
            <Database size={14} aria-hidden="true" />
            资源引用{" "}
            <span className="workflow-tool-count">{resourceCount}</span>
          </Button>
          {children}
        </div>
      </section>
      <Drawer
        open={panel === "entries"}
        title="Workflow 触发入口"
        onClose={() => setPanel(null)}
        size="large"
        description="查看此流程已绑定的触发器。点击「管理」可添加或修改绑定。"
      >
        {!policyId && <p role="status">保存 Workflow 后可查看已绑定入口。</p>}
        <div className="workflow-entry-manual">
          <strong>手动调试</strong>
          <p>使用“调试与记录”输入样例验证已保存草稿；模拟不对外投递。</p>
        </div>
        <Loading {...query} retry={query.reload} />
        <div className="workflow-entry-grid">
          {entryKinds.map((kind) => (
            <section key={kind.kind}>
              <header>
                <h3>{kind.label}</h3>
                <Link to={kind.path}>管理</Link>
              </header>
              <p>{kind.description}</p>
              {query.data &&
                !query.data.items.some((item) => item.kind === kind.kind) && (
                  <small>尚未绑定此类入口</small>
                )}
              <ul>
                {query.data?.items
                  .filter((item) => item.kind === kind.kind)
                  .map((item) => (
                    <li key={item.id}>
                      <Link to={`${kind.path}/${encodeURIComponent(item.id)}`}>
                        {item.name}
                      </Link>
                      <span
                        className={`workflow-entry-state ${item.enabled ? "is-enabled" : "is-disabled"}`}
                      >
                        {item.enabled ? "已启用" : "已停止"}
                      </span>
                    </li>
                  ))}
              </ul>
            </section>
          ))}
        </div>
        {query.data && query.data.total > query.data.items.length && (
          <p role="status">每类最多展示 20 条，请到对应管理页查看全部绑定。</p>
        )}
      </Drawer>
      {outputsVisited && (
        <Drawer
          open={panel === "outputs"}
          keepMounted
          title="Workflow 结果投递"
          size="large"
          onClose={() => protect(() => setPanel(null))}
          description="选择投递目标，流程完成后异步发送结果。发布后生效，可在投递记录查看回执，补投不重新执行流程。"
        >
          <div className="workflow-output-summary">
            {bundle.outputs?.map((output) => (
              <span key={output.id}>
                {output.id} · {OutputEditorDefaults.kinds[output.kind]}
              </span>
            ))}
          </div>
          <PolicyOutputsEditor
            bundle={bundle}
            disabled={disabled}
            onChange={onChange}
          />
        </Drawer>
      )}
      <Drawer
        open={panel === "resources"}
        title="Workflow 资源引用"
        size="large"
        onClose={() => setPanel(null)}
        description="查看当前草稿引用的资源和版本。点击资源类型可管理连接与认证。"
      >
        <div className="workflow-resource-links">
          <Link to="/connections">数据库连接</Link>
          <Link to="/http-apis">Http API</Link>
          <Link to="/mcp-connections">MCP 连接</Link>
          <Link to="/knowledge-bases">知识库管理</Link>
          <Link to="/skills">技能管理</Link>
          <Link to="/model-connections">大模型管理</Link>
        </div>
        <section>
          <h3>数据连接 · {Object.keys(bundle.connections).length}</h3>
          <ul className="workflow-resource-list">
            {Object.entries(bundle.connections).map(([alias, connection]) => (
              <li key={alias}>
                <strong>{alias}</strong>
                <span>
                  {connection.kind} · r{connection.revision}
                </span>
              </li>
            ))}
          </ul>
        </section>
        {knowledgeRefs.size > 0 && (
          <section>
            <h3>知识库 · {knowledgeRefs.size}</h3>
            <ul className="workflow-resource-list">
              {Array.from(knowledgeRefs, ([key, ref]) => (
                <li key={key}>
                  <Link
                    to={`/knowledge-bases/${encodeURIComponent(ref.base_id)}?revision=${ref.revision}`}
                  >
                    查看固定修订 r{ref.revision}
                  </Link>
                  <span>
                    <Reference value={ref.base_id} />
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
        <section>
          <h3>模型与 Skill</h3>
          <ul className="workflow-resource-list">
            {[
              ...Object.entries(bundle.model_bindings ?? {}),
              ...Object.entries(bundle.skill_bindings ?? {}),
            ].map(([alias, binding]) => (
              <li key={alias}>
                <strong>{alias}</strong>
                <span>
                  r{binding.revision}
                  <DebugOnly> · {binding.digest.slice(0, 12)}</DebugOnly>
                </span>
              </li>
            ))}
          </ul>
        </section>
        <p className="muted">
          在模型或 Agent 节点配置中查看 MCP 连接、可用工具和授权范围。
        </p>
      </Drawer>
    </>
  );
}
