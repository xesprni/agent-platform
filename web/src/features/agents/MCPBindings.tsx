import { Reference } from "../../components/DebugMode";
/** MCP 目录是登记白名单；工具 Schema 由实际运行握手发现，表单不访问远端。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useState } from "react";
import { api } from "../../api/client";
import {
  Field,
  Loading,
  Pagination,
  Button,
  ChoiceRow,
  Input,
  Select,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { resourceApi } from "../resources/api";
import { AgentToolDefaults, mcpCatalogSchema } from "./toolContracts";
import type { AgentConfigFieldsProps, MCPBinding } from "./types";

function MCPToolSubset({
  binding,
  onChange,
}: {
  binding: MCPBinding;
  onChange: (next: MCPBinding) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/mcp-connections/${encodeURIComponent(binding.connection_id)}/catalog?offset=${page * pageSize}&limit=${pageSize}`,
          mcpCatalogSchema.refine(
            (response) => response.asset_id === binding.connection_id,
            "MCP目录与当前连接不一致",
          ),
          { signal },
        ),
      [binding.connection_id, page, pageSize],
    ),
  );
  const names = new Set(query.data?.items.map((item) => item.name));
  const toggle = (name: string, checked: boolean) =>
    onChange({
      ...binding,
      allowed_tools: checked
        ? [...binding.allowed_tools, name]
        : binding.allowed_tools.filter((value) => value !== name),
    });
  return (
    <>
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <p className="muted">
          登记目录 r{query.data.revision} ·{" "}
          {query.data.enabled ? "连接已启用" : "连接已停用"}。这不是远端工具
          Schema；Schema 在运行时发现。已发布配置 的固定修订以运行预览为准。
        </p>
      )}
      <div className="agent-tool-options">
        {query.data?.items.map((item) => (
          <ChoiceRow
            key={item.name}
            label={item.name}
            disabled={
              !query.data?.enabled && !binding.allowed_tools.includes(item.name)
            }
            checked={binding.allowed_tools.includes(item.name)}
            onChange={(event) => toggle(item.name, event.target.checked)}
          />
        ))}
      </div>
      {binding.allowed_tools
        .filter((name) => !names.has(name))
        .map((name) => (
          <ChoiceRow
            key={name}
            label={`${name}（已选择，未在本页或登记已变化；保留至显式移除）`}
            checked
            onChange={() => toggle(name, false)}
          />
        ))}
      {!binding.allowed_tools.length && (
        <p role="status">未选工具，此绑定不授予任何 MCP 能力。</p>
      )}
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
      <Field
        label="MCP 单次工具超时（秒）"
        help="1–120秒；同时受运行总时限约束。"
      >
        <Input
          type="number"
          min={1}
          max={120}
          value={binding.timeout_seconds}
          onChange={(event) =>
            onChange({
              ...binding,
              timeout_seconds: Number(event.target.value),
            })
          }
        />
      </Field>
    </>
  );
}
export function MCPBindings({ config, onChange }: AgentConfigFieldsProps) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [selectedId, setSelectedId] = useState("");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        resourceApi.list("mcp-connections", { page, pageSize }, signal),
      [page, pageSize],
    ),
  );
  const bindings = config.tools.mcp_connections;
  const ids = bindings.map((item) => item.connection_id);
  const selected = query.data?.items.find((item) => item.id === selectedId);
  const updateBindings = (next: MCPBinding[]) => {
    onChange({
      ...config,
      tools: { ...config.tools, mcp_connections: next },
    });
  };
  return (
    <section className="agent-config-section" aria-label="MCP 连接绑定">
      <h3>MCP 连接</h3>
      {query.data?.default_mcp && (
        <p>
          默认 MCP <code>{query.data.default_mcp}</code> 提供 Grafana
          只读查询，无需添加连接。
        </p>
      )}
      <p className="muted">
        所有 MCP 调用均需人工确认。下方可添加管理员登记的连接并选择工具。
      </p>
      <Loading {...query} retry={query.reload} />
      <div className="toolbar">
        <Field label="选择已登记 MCP 连接">
          <Select
            value={selectedId}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            <option value="">请选择连接</option>
            {query.data?.items.map((item) => (
              <option
                key={item.id}
                value={item.id}
                disabled={!item.enabled || ids.includes(item.id)}
              >
                {item.name}
                {!item.enabled ? "（停用）" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Button
          type="button"
          disabled={
            !selected?.enabled ||
            ids.includes(selectedId) ||
            ids.length >= AgentToolDefaults.maxBindings
          }
          onClick={() => {
            if (!selected?.enabled || ids.includes(selected.id)) return;
            updateBindings([
              ...bindings,
              {
                connection_id: selected.id,
                allowed_tools: [],
                timeout_seconds: AgentToolDefaults.mcpTimeoutSeconds,
              },
            ]);
            setSelectedId("");
          }}
        >
          添加 MCP 连接
        </Button>
      </div>
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
      {ids.map((id) => (
        <section
          key={id}
          className="agent-config-section"
          aria-label={`MCP ${id}`}
        >
          <h4>
            {query.data?.items.find((item) => item.id === id)?.name ??
              "已绑定连接（未在本页）"}
          </h4>
          {bindings
            ?.filter((item) => item.connection_id === id)
            .map((binding) => (
              <MCPToolSubset
                key={id}
                binding={binding}
                onChange={(next) =>
                  updateBindings(
                    bindings.map((item) =>
                      item.connection_id === id ? next : item,
                    ),
                  )
                }
              />
            ))}
          <Button
            type="button"
            onClick={() =>
              updateBindings(
                bindings.filter((item) => item.connection_id !== id),
              )
            }
          >
            移除 MCP 连接 <Reference value={id} />
          </Button>
        </section>
      ))}
    </section>
  );
}
