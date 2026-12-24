import { Reference } from "../../components/DebugMode";
/** Doris 绑定读取固定修订和实时授权，不探测数据库；列范围只展示，不能由表单扩权。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useState } from "react";
import { z } from "zod";
import { api, ApiDefaults } from "../../api/client";
import { listSchema } from "../../api/contracts";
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
import { AgentToolDefaults, dorisResourceSchema } from "./toolContracts";
import type { AgentConfigFieldsProps, DorisBinding } from "./types";
import { ConnectionPresentation } from "../connections";
const revisionsSchema = listSchema(z.object({ revision: z.number().int() }));
function DorisRevisionPicker({
  binding,
  onChange,
}: {
  binding: DorisBinding;
  onChange: (next: number) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/connections/${encodeURIComponent(binding.connection_id)}/revisions?offset=${page * pageSize}&limit=${pageSize}`,
          revisionsSchema,
          { signal },
        ),
      [binding.connection_id, page, pageSize],
    ),
  );
  return (
    <>
      <Field
        label="Doris 固定连接修订"
        hint="更换修订后必须重新选择该修订数据库的授权表。"
      >
        <Select
          value={binding.revision}
          onChange={(event) => onChange(Number(event.target.value))}
        >
          {!query.data?.items.some(
            (item) => item.revision === binding.revision,
          ) && (
            <option value={binding.revision}>
              r{binding.revision}（当前选择，未在本页）
            </option>
          )}
          {query.data?.items.map((item) => (
            <option key={item.revision} value={item.revision}>
              r{item.revision}
            </option>
          ))}
        </Select>
      </Field>
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </>
  );
}
function DorisBindingFields({
  binding,
  permitted,
  onChange,
  onRemove,
}: {
  binding: DorisBinding;
  permitted: boolean;
  onChange: (next: DorisBinding) => void;
  onRemove: () => void;
}) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agent-resources/doris?connection_id=${encodeURIComponent(binding.connection_id)}&revision=${binding.revision}&offset=0&limit=${ApiDefaults.pageSize}`,
          listSchema(dorisResourceSchema).refine(
            (response) =>
              response.items.every(
                (item) =>
                  item.connection_id === binding.connection_id &&
                  item.revision === binding.revision,
              ),
            "Doris授权目录与固定连接修订不一致",
          ),
          { signal },
        ),
      [binding.connection_id, binding.revision],
    ),
  );
  const resource = query.data?.items.find(
    (item) => item.revision === binding.revision,
  );
  const [versions, setVersions] = useState(false);
  const tables = resource?.tables ?? {};
  return (
    <section
      className="agent-config-section"
      aria-label={`Doris ${binding.connection_id}`}
    >
      <h4>
        {resource?.name ?? "固定 Doris 连接"} · r{binding.revision}
      </h4>
      <code>
        <Reference value={binding.connection_id} />
      </code>
      <Loading {...query} retry={query.reload} />
      {resource && (
        <p className="muted">
          {ConnectionPresentation.kind("doris", resource.doris_version)}
        </p>
      )}
      {!permitted && (
        <p role="alert" className="alert">
          连接已不在当前资源权限中。请在资源权限中重新选择；当前绑定不会自动扩权。
        </p>
      )}
      {resource && !resource.can_analyze && (
        <p className="alert">
          当前身份或连接状态不允许执行分析；配置可查看，运行仍会检查数据读取与执行权限。
        </p>
      )}
      <Button
        type="button"
        aria-expanded={versions}
        onClick={() => setVersions((value) => !value)}
      >
        {versions ? "收起连接修订" : "更换连接修订"}
      </Button>
      {versions && (
        <DorisRevisionPicker
          binding={binding}
          onChange={(revision) =>
            onChange({ ...binding, revision, database: "", tables: [] })
          }
        />
      )}
      <Field label="Doris 数据库" hint="仅列出该固定修订的有效授权库。">
        <Select
          value={binding.database}
          onChange={(event) =>
            onChange({ ...binding, database: event.target.value, tables: [] })
          }
        >
          <option value="">请选择授权数据库</option>
          {binding.database && binding.database !== resource?.database && (
            <option value={binding.database}>
              {binding.database}（当前绑定，授权不可用）
            </option>
          )}
          {resource && (
            <option value={resource.database}>{resource.database}</option>
          )}
        </Select>
      </Field>
      <p>授权表与列（列权限由管理员维护）</p>
      <div className="agent-tool-options">
        {Object.entries(tables).map(([table, columns]) => (
          <ChoiceRow
            key={table}
            label={table}
            description={`授权列：${columns.join("、") || "未授予列"}`}
            checked={binding.tables.includes(table)}
            disabled={
              !binding.tables.includes(table) &&
              (binding.database !== resource?.database ||
                !resource?.enabled ||
                resource.deleted)
            }
            onChange={(event) =>
              onChange({
                ...binding,
                tables: event.target.checked
                  ? [...binding.tables, table]
                  : binding.tables.filter((value) => value !== table),
              })
            }
          />
        ))}
      </div>
      {binding.tables
        .filter((table) => !(table in tables))
        .map((table) => (
          <ChoiceRow
            key={table}
            label={`${table}（已绑定，授权当前不可用）`}
            checked
            onChange={() =>
              onChange({
                ...binding,
                tables: binding.tables.filter((value) => value !== table),
              })
            }
          />
        ))}
      <div className="form-grid">
        <Field label="Doris 返回行数上限（行）">
          <Input
            type="number"
            min={1}
            max={1000}
            value={binding.max_rows}
            onChange={(event) =>
              onChange({ ...binding, max_rows: Number(event.target.value) })
            }
          />
        </Field>
        <Field label="Doris 查询超时（毫秒）">
          <Input
            type="number"
            min={1}
            max={30000}
            value={binding.timeout_ms}
            onChange={(event) =>
              onChange({ ...binding, timeout_ms: Number(event.target.value) })
            }
          />
        </Field>
      </div>
      <Button type="button" onClick={onRemove}>
        移除 Doris 绑定 <Reference value={binding.connection_id} />
      </Button>
    </section>
  );
}
export interface DorisBindingSelection {
  bindings: DorisBinding[];
  connectionIds: string[];
}

/** 共享历史 Doris 绑定字段，保持原固定修订与只读授权契约。 */
export function DorisBindingEditor({
  value,
  onChange,
  allowAdd = true,
}: {
  value: DorisBindingSelection;
  onChange: (value: DorisBindingSelection) => void;
  allowAdd?: boolean;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [selectedId, setSelectedId] = useState("");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agent-resources/doris?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(dorisResourceSchema),
          { signal },
        ),
      [page, pageSize],
    ),
  );
  const bindings = value.bindings;
  const selected = query.data?.items.find(
    (item) => item.connection_id === selectedId,
  );
  const update = (next: DorisBinding[]) =>
    onChange({ ...value, bindings: next });
  return (
    <section className="agent-config-section" aria-label="Doris 授权绑定">
      <h3>Doris 数据分析</h3>
      <p className="muted">
        历史绑定继续使用固定修订、只读查询与库表列授权。新账号执行请另建数据库绑定并明确保存新修订；不会自动删除或转换此处历史配置。
      </p>
      <Loading {...query} retry={query.reload} />
      {allowAdd && (
        <div className="toolbar">
          <Field label="选择已授权 Doris 连接">
            <Select
              value={selectedId}
              onChange={(event) => setSelectedId(event.target.value)}
            >
              <option value="">请选择授权连接</option>
              {query.data?.items.map((item) => (
                <option
                  key={item.connection_id}
                  value={item.connection_id}
                  disabled={
                    !item.enabled ||
                    item.deleted ||
                    bindings.some(
                      (binding) => binding.connection_id === item.connection_id,
                    )
                  }
                >
                  {item.name} ·{" "}
                  {ConnectionPresentation.kind("doris", item.doris_version)} ·{" "}
                  {item.database} · r{item.revision}
                  {!item.enabled || item.deleted ? "（不可用）" : ""}
                </option>
              ))}
            </Select>
          </Field>
          <Button
            type="button"
            disabled={
              !selected?.enabled ||
              selected.deleted ||
              bindings.length >= AgentToolDefaults.maxBindings ||
              bindings.some((binding) => binding.connection_id === selectedId)
            }
            onClick={() => {
              if (
                !selected?.enabled ||
                selected.deleted ||
                bindings.some(
                  (binding) => binding.connection_id === selected.connection_id,
                )
              )
                return;
              onChange({
                bindings: [
                  ...bindings,
                  {
                    connection_id: selected.connection_id,
                    revision: selected.revision,
                    catalog: "internal",
                    database: selected.database,
                    tables: [],
                    max_rows: AgentToolDefaults.dorisMaxRows,
                    timeout_ms: AgentToolDefaults.dorisTimeoutMs,
                  },
                ],
                connectionIds: [
                  ...new Set([...value.connectionIds, selected.connection_id]),
                ],
              });
              setSelectedId("");
            }}
          >
            添加 Doris 绑定
          </Button>
        </div>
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
      {bindings.map((binding) => (
        <DorisBindingFields
          key={binding.connection_id}
          binding={binding}
          permitted={value.connectionIds.includes(binding.connection_id)}
          onChange={(next) =>
            update(
              bindings.map((item) =>
                item.connection_id === next.connection_id ? next : item,
              ),
            )
          }
          onRemove={() =>
            update(
              bindings.filter(
                (item) => item.connection_id !== binding.connection_id,
              ),
            )
          }
        />
      ))}
    </section>
  );
}

/** 原 Agent 表单适配入口，只投影绑定和资源授权。 */
export function DorisBindings({
  config,
  onChange,
  allowAdd = true,
}: AgentConfigFieldsProps & { allowAdd?: boolean }) {
  return (
    <DorisBindingEditor
      value={{
        bindings: config.tools.doris_connections,
        connectionIds: config.permissions.connection_ids,
      }}
      allowAdd={allowAdd}
      onChange={(next) =>
        onChange({
          ...config,
          tools: { ...config.tools, doris_connections: next.bindings },
          permissions: {
            ...config.permissions,
            connection_ids: next.connectionIds,
          },
        })
      }
    />
  );
}
