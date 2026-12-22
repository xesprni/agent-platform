/** 策略专用工具目录只允许无需审批项；无法使用或页外的既有选择仍可移除。 */
import { useCallback, useState } from "react";
import { api } from "../../../api/client";
import { agentToolLimits } from "../../../api/generated/agentToolLimits";
import {
  llmToolCatalogSchema,
  type PolicyLlmConfig,
} from "../../../api/llmContracts";
import { DatabaseAccountProtocol } from "../../../api/toolBindingContracts";
import {
  Button,
  ChoiceRow,
  Disclosure,
  Field,
  Input,
  Loading,
  Pagination,
  JsonDetails,
} from "../../../components/ui";
import { usePagination } from "../../../hooks/usePagination";
import { useRequest } from "../../../hooks/useRequest";
import { DatabaseBindingEditor, DorisBindingEditor } from "../../agents";
import { LlmResourceScopes } from "./LlmResourceScopes";
export function LlmToolFields({
  value,
  onChange,
  disabled,
  description,
}: {
  value: PolicyLlmConfig;
  onChange: (value: PolicyLlmConfig) => void;
  disabled: boolean;
  description?: string;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [search, setSearch] = useState("");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/policy-llm/tools?offset=${page * pageSize}&limit=${pageSize}`,
          llmToolCatalogSchema,
          { signal },
        ),
      [page, pageSize],
    ),
  );
  const selected = new Set(value.tools.builtin);
  const known = new Set(query.data?.items.map((item) => item.name));
  const updateTools = (builtin: string[]) =>
    onChange({ ...value, tools: { ...value.tools, builtin } });
  const remove = (name: string) =>
    updateTools(value.tools.builtin.filter((item) => item !== name));
  return (
    <div>
      {query.data?.default_mcp && (
        <p>
          默认 MCP <code>{query.data.default_mcp}</code> 提供 Grafana
          只读查询，无需勾选。
          {value.max_tool_calls > 0
            ? "查询占用本节点的工具调用额度。"
            : "当前工具调用上限为 0，无法查询。"}
        </p>
      )}
      <p className="muted">
        {description ??
          "仅可选择无需审批的内置工具。MCP 工具请通过 Agent 调用。写入会更改数据，授权范围与当前身份共同限制执行。"}
      </p>
      <Field label="筛选本页工具">
        <Input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </Field>
      <Loading {...query} retry={query.reload} />
      {!query.loading &&
        !query.error &&
        query.data &&
        !query.data.items.length && (
          <p className="muted">
            {page > 0
              ? "本页没有工具，请返回上一页。"
              : "没有可用工具，请联系管理员检查工具权限。"}
          </p>
        )}
      <div className="policy-llm-tools">
        {query.data?.items
          .filter((item) =>
            `${item.name} ${item.description}`
              .toLocaleLowerCase()
              .includes(search.trim().toLocaleLowerCase()),
          )
          .map((item) => (
            <ChoiceRow
              key={item.name}
              label={`${item.name}${item.side_effect ? " · 可写入" : ""}`}
              description={
                <>
                  {item.description}
                  {!item.available && (
                    <p>{item.unavailable_reason ?? "当前不可用"}</p>
                  )}
                  <JsonDetails
                    title={`${item.name} 参数结构`}
                    value={item.input_schema}
                  />
                </>
              }
              checked={selected.has(item.name)}
              disabled={
                disabled ||
                (!selected.has(item.name) &&
                  (!item.available ||
                    query.loading ||
                    Boolean(query.error) ||
                    selected.size >= agentToolLimits.maxBuiltins))
              }
              onChange={(event) => {
                if (!event.target.checked) remove(item.name);
                else if (
                  item.available &&
                  !query.loading &&
                  !query.error &&
                  selected.size < agentToolLimits.maxBuiltins
                )
                  updateTools([...value.tools.builtin, item.name]);
              }}
            />
          ))}
      </div>
      {query.data && (
        <Pagination
          page={page}
          pageSize={pageSize}
          total={query.data.total}
          onChange={setPage}
          onPageSizeChange={setPageSize}
        />
      )}
      {value.tools.builtin
        .filter((name) => !known.has(name))
        .map((name) => (
          <div className="toolbar" key={name}>
            <span>{name}（已选择，未在本页目录）</span>
            <Button disabled={disabled} onClick={() => remove(name)}>
              移除 {name}
            </Button>
          </div>
        ))}
      <Disclosure
        deferMount
        title="数据库账号执行"
        description="固定连接修订与预算；SQL 权限由数据库账号决定。"
      >
        <fieldset disabled={disabled}>
          <DatabaseBindingEditor
            allowAdd={
              selected.has(DatabaseAccountProtocol.toolName) ||
              selected.size < agentToolLimits.maxBuiltins
            }
            value={{
              bindings: value.tools.database_connections,
              connectionIds: value.permissions.connection_ids,
            }}
            contextHint="修改进入当前策略草稿；评估使用固定策略版本与连接修订。"
            onChange={(selection) => {
              const added = selection.bindings.some(
                (item) =>
                  !value.tools.database_connections.some(
                    (previous) => previous.connection_id === item.connection_id,
                  ),
              );
              onChange({
                ...value,
                tools: {
                  ...value.tools,
                  database_connections: selection.bindings,
                  builtin: added
                    ? [
                        ...new Set([
                          ...value.tools.builtin,
                          DatabaseAccountProtocol.toolName,
                        ]),
                      ]
                    : value.tools.builtin,
                },
                permissions: {
                  ...value.permissions,
                  connection_ids: selection.connectionIds,
                },
              });
            }}
          />
        </fieldset>
      </Disclosure>
      <Disclosure deferMount title="Doris 只读兼容绑定">
        <fieldset disabled={disabled}>
          <DorisBindingEditor
            value={{
              bindings: value.tools.doris_connections,
              connectionIds: value.permissions.connection_ids,
            }}
            onChange={(selection) =>
              onChange({
                ...value,
                tools: {
                  ...value.tools,
                  doris_connections: selection.bindings,
                },
                permissions: {
                  ...value.permissions,
                  connection_ids: selection.connectionIds,
                },
              })
            }
          />
        </fieldset>
      </Disclosure>
      <Disclosure deferMount title="工具资源授权范围">
        <LlmResourceScopes
          value={value.permissions}
          disabled={disabled}
          onChange={(permissions) => onChange({ ...value, permissions })}
        />
      </Disclosure>
    </div>
  );
}
