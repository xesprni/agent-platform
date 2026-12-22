/** 资源节点与固定连接在同一草稿中创建，不写业务库、不接受凭据。 */
import { workflowAgentSchema } from "../../../api/workflowContracts";
import { defaultLlmConfig } from "../../../api/llmContracts";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import { nextNodeId } from "../editors/nodeIdentity";
import { OperationDefaults } from "../editors/operationDefaults";
export function appendConnectionNode(
  bundle: PolicyBundle,
  connection: PolicyBundle["connections"][string],
): { bundle: PolicyBundle; id: string } {
  const kind = connection.kind;
  if (
    !["sql", "doris", "postgresql", "sqlserver", "clickhouse", "starrocks", "http"].includes(
      kind,
    )
  )
    throw new Error("该连接不支持 Workflow 数据查询节点。");
  const id = nextNodeId("data", bundle.graph.nodes);
  const alias = `${connection.id}@r${connection.revision}`;
  let operation = `${id}_query`;
  while (Object.hasOwn(bundle.operations, operation)) operation += "_1";
  const node: PolicyNode = {
    id,
    kind: "data",
    config: { operation_ref: operation },
    bindings: {},
  };
  return {
    id,
    bundle: {
      ...bundle,
      connections: {
        ...bundle.connections,
        [alias]: bundle.connections[alias] ?? connection,
      },
      operations: {
        ...bundle.operations,
        [operation]: {
          revision: 1,
          connection_ref: alias,
          ...(kind === "http"
            ? { method: "GET", path: "/" }
            : {
                query: `SELECT 1 AS ready, ${kind === "clickhouse" ? "{as_of_time:String}" : ":as_of_time"} AS observed_at`,
                time_parameters: {
                  as_of_time: { feature: "ready", value: "as_of_time" },
                },
                outputs: { ready: "rows.0.ready" },
                features: {
                  ready: {
                    value_schema: { type: "integer" },
                    unit: "1",
                    window: { kind: "none" },
                    missing: "fail",
                    freshness: {
                      kind: "bounded",
                      max_age_seconds: OperationDefaults.probeFreshnessSeconds,
                    },
                    temporal: {
                      kind: "source",
                      event_time_path: "rows.0.observed_at",
                      available_at_path: "rows.0.observed_at",
                      watermark_path: "rows.0.observed_at",
                    },
                  },
                },
              }),
          read_only: true,
          timeout_seconds: OperationDefaults.timeoutSeconds,
          max_rows: OperationDefaults.maxRows,
          max_bytes: OperationDefaults.maxBytes,
          ...(kind === "http" ? { outputs: {} } : {}),
        },
      },
      graph: { ...bundle.graph, nodes: [...bundle.graph.nodes, node] },
    },
  };
}
export function intelligentNodeConfig(
  preset: "skill" | "mcp",
): PolicyNode["config"] {
  if (preset === "mcp")
    return {
      agent: {
        ...workflowAgentSchema.parse({}),
        task_template: "使用已授权的 MCP 工具完成任务：{input}",
      },
      output_schema: { type: "object" },
    };
  return {
    llm: {
      ...defaultLlmConfig(),
      output_mode: "text",
      task_template: "依据所绑定的 Skill 和授权工具完成任务：{input}",
    },
    output_schema: {
      type: "object",
      properties: { text: { type: "string" } },
      required: ["text"],
    },
  };
}
