/** Workflow 节点属性只编辑固定引用；映射、Schema 与离页保护复用画布公共能力。 */
import { useCallback } from "react";
import type { PolicyBundle, PolicyNode } from "../../api/contracts";
import { listSchema } from "../../api/contracts";
import { api } from "../../api/client";
import { defaultLlmConfig } from "../../api/llmContracts";
import {
  defaultWorkflowTool,
  workflowAgentSchema,
} from "../../api/workflowContracts";
import { agentSummarySchema } from "../agents";
import { useRequest } from "../../hooks/useRequest";
import { usePagination } from "../../hooks/usePagination";
import {
  Button,
  Disclosure,
  Field,
  Input,
  Select,
  Loading,
  Pagination,
} from "../../components/ui";
import { LlmToolFields, TaskTemplateField } from "../policies";
interface Props {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
}
export function WorkflowNodeEditor({
  node,
  bundle,
  disabled,
  onChange,
}: Props) {
  function update(config: PolicyNode["config"]) {
    onChange({
      ...bundle,
      graph: {
        ...bundle.graph,
        nodes: bundle.graph.nodes.map((item) =>
          item.id === node.id ? { ...item, config } : item,
        ),
      },
    });
  }
  if (node.kind === "agent")
    return <AgentFields node={node} disabled={disabled} update={update} />;
  const tool = node.config.tool ?? defaultWorkflowTool();
  return (
    <section aria-label="工具节点配置">
      <p className="muted">在“选择输入”中绑定参数。每个节点只调用一个工具。</p>
      {tool.name && (
        <p>
          当前工具 <code>{tool.name}</code>
        </p>
      )}
      <Disclosure
        deferMount
        defaultOpen={!tool.name}
        title={tool.name ? "更换工具或调整授权" : "选择工具与资源授权（必选）"}
      >
        <LlmToolFields
          description="MCP 和需要审批的工具请通过 Agent 调用。写入会更改数据，授权范围与当前身份共同限制执行。"
          disabled={disabled}
          value={{
            ...defaultLlmConfig(),
            tools: tool.tools,
            permissions: tool.permissions,
          }}
          onChange={(value) => {
            const added = value.tools.builtin.find(
              (name) => !tool.tools.builtin.includes(name),
            );
            const name = added ?? value.tools.builtin[0] ?? "";
            update({
              ...node.config,
              tool: {
                ...tool,
                name,
                tools: { ...value.tools, builtin: name ? [name] : [] },
                permissions: value.permissions,
              },
            });
          }}
        />
      </Disclosure>
      <TimeoutField
        value={tool.timeout_seconds}
        disabled={disabled}
        onChange={(timeout_seconds) =>
          update({ ...node.config, tool: { ...tool, timeout_seconds } })
        }
      />
    </section>
  );
}
function AgentFields({
  node,
  disabled,
  update,
}: {
  node: PolicyNode;
  disabled: boolean;
  update: (config: PolicyNode["config"]) => void;
}) {
  const value = node.config.agent ?? workflowAgentSchema.parse({});
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agents?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(agentSummarySchema),
          { signal },
        ),
      [page, pageSize],
    ),
  );
  const items = query.data?.items ?? [];
  const selected = items.find((item) => item.id === value.profile_id);
  const noOptions =
    !query.loading &&
    !query.error &&
    !items.some((item) => item.enabled && item.active_revision);
  const published = selected?.active_revision;
  return (
    <section aria-label="Agent 节点配置">
      <Loading {...query} retry={query.reload} />
      <Field
        label="Agent"
        hint="使用 MCP 时请确认该 Agent 已获工具授权。每次执行创建独立会话。"
      >
        <Select
          disabled={disabled}
          searchable
          searchPlaceholder="搜索本页 Agent"
          value={value.profile_id}
          onChange={(event) => {
            const agent = items.find((item) => item.id === event.target.value);
            if (agent?.id === value.profile_id) return;
            update({
              ...node.config,
              agent: {
                ...value,
                profile_id: event.target.value,
                revision: agent?.active_revision ?? value.revision,
              },
            });
          }}
        >
          <option value="">选择已发布 Agent（必选）</option>
          {value.profile_id && !selected && (
            <option value={value.profile_id}>
              {value.profile_id} · 固定 r{value.revision}（不在本页）
            </option>
          )}
          {items.map((item) => (
            <option
              key={item.id}
              value={item.id}
              disabled={!item.active_revision || !item.enabled}
            >
              {item.name}
              {item.id === value.profile_id
                ? ` · 固定 r${value.revision}`
                : item.active_revision
                  ? ` · r${item.active_revision}`
                  : " · 未发布"}
              {!item.enabled && "（已停用）"}
            </option>
          ))}
        </Select>
      </Field>
      {selected?.enabled &&
        published &&
        published !== value.revision &&
        !disabled && (
          <Button
            onClick={() =>
              update({
                ...node.config,
                agent: { ...value, revision: published },
              })
            }
          >
            改用已发布版本 r{published}
          </Button>
        )}
      {query.data && noOptions && (
        <div className="toolbar">
          <small className="muted">
            {page > 0 || query.data.total > pageSize
              ? "本页没有可选的 Agent，请切换分页。"
              : "请在“Agent 管理”中发布并启用 Agent，再刷新目录。"}
          </small>
          <Button variant="quiet" onClick={query.reload}>
            刷新目录
          </Button>
        </div>
      )}
      {query.data &&
        (page > 0 || query.data.total > Math.min(...pageSizeOptions)) && (
          <Pagination
            page={page}
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            total={query.data.total}
            onChange={setPage}
          />
        )}
      <TaskTemplateField
        bindings={node.bindings}
        value={value.task_template}
        maxLength={
          workflowAgentSchema.shape.task_template.unwrap().maxLength ??
          undefined
        }
        disabled={disabled}
        onChange={(task_template) =>
          update({ ...node.config, agent: { ...value, task_template } })
        }
      />
      <TimeoutField
        value={value.timeout_seconds}
        disabled={disabled}
        onChange={(timeout_seconds) =>
          update({ ...node.config, agent: { ...value, timeout_seconds } })
        }
      />
    </section>
  );
}

function TimeoutField({
  value,
  disabled,
  onChange,
}: {
  value: number;
  disabled: boolean;
  onChange: (seconds: number) => void;
}) {
  return (
    <Disclosure title={`超时设置 · ${value} 秒`}>
      <Field label="节点超时（秒）">
        <Input
          type="number"
          min={1}
          max={300}
          disabled={disabled}
          value={value}
          onChange={(event) => onChange(Number(event.target.value))}
        />
      </Field>
    </Disclosure>
  );
}
