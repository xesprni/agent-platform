import { Reference } from "../../components/DebugMode";
/** 新绑定只固定账号连接、修订和预算；数据库账号决定 SQL 权限，不维护表列矩阵。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useState } from "react";
import {
  Button,
  Field,
  Input,
  Loading,
  Pagination,
  Select,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { databaseApi } from "./databaseApi";
import { ConnectionPresentation } from "../connections";
import {
  DatabaseBindingLimits,
  DatabaseAccountProtocol,
  type DatabaseBinding,
} from "./databaseContracts";
import type { AgentConfigFieldsProps } from "./types";

function DatabaseBindingFields({
  binding,
  permitted,
  onChange,
  onRemove,
}: {
  binding: DatabaseBinding;
  permitted: boolean;
  onChange: (binding: DatabaseBinding) => void;
  onRemove: () => void;
}) {
  const [selecting, setSelecting] = useState(false);
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        databaseApi.list(
          { connectionId: binding.connection_id, revision: binding.revision },
          signal,
        ),
      [binding.connection_id, binding.revision],
    ),
  );
  const resource =
    !query.loading && !query.error ? query.data?.items[0] : undefined;
  return (
    <section
      className="agent-config-section"
      aria-label={`数据库 ${binding.connection_id}`}
    >
      <h4>
        {resource?.name ?? "固定数据库连接"} · r{binding.revision}
      </h4>
      <code>
        <Reference value={binding.connection_id} />
      </code>
      <Loading {...query} retry={query.reload} />
      {resource && (
        <p className="muted">
          {ConnectionPresentation.kind(resource.kind, resource.doris_version)} ·
          默认数据库：
          {resource.default_database ?? "未配置"} · 数据库账号权限
        </p>
      )}
      {(!permitted || (resource && !resource.can_execute)) && (
        <p role="status" className="alert">
          当前身份、连接状态或资源权限不满足执行条件。固定绑定已保留，运行仍由服务端检查。
        </p>
      )}
      <Button
        aria-expanded={selecting}
        onClick={() => setSelecting((current) => !current)}
      >
        {selecting ? "收起数据库修订" : "更换数据库修订"}
      </Button>
      {selecting && (
        <DatabaseRevisionPicker
          binding={binding}
          onChange={(revision) => onChange({ ...binding, revision })}
        />
      )}
      <div className="form-grid">
        <Field
          label="数据库返回行数上限（行）"
          help="可配置超过1000行；模型需显式请求更多行，结果仍受返回大小和超时预算约束。"
        >
          <Input
            required
            type="number"
            min={1}
            max={Number.MAX_SAFE_INTEGER}
            value={binding.max_rows}
            onChange={(event) =>
              onChange({ ...binding, max_rows: Number(event.target.value) })
            }
          />
        </Field>
        <Field label="数据库执行超时（毫秒）">
          <Input
            required
            type="number"
            min={1}
            max={DatabaseBindingLimits.timeoutMs}
            value={binding.timeout_ms}
            onChange={(event) =>
              onChange({ ...binding, timeout_ms: Number(event.target.value) })
            }
          />
        </Field>
      </div>
      <Button onClick={onRemove}>
        移除数据库绑定 <Reference value={binding.connection_id} />
      </Button>
    </section>
  );
}
function DatabaseRevisionPicker({
  binding,
  onChange,
}: {
  binding: DatabaseBinding;
  onChange: (revision: number) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        databaseApi.revisions(
          { connectionId: binding.connection_id, page, pageSize },
          signal,
        ),
      [binding.connection_id, page, pageSize],
    ),
  );
  return (
    <>
      <Field
        label="数据库固定连接修订"
        hint="更换修订只修改当前草稿；既有运行继续使用接受时固定的连接修订。"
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
export interface DatabaseBindingSelection {
  bindings: DatabaseBinding[];
  connectionIds: string[];
}

/** 固定账号绑定的共享表单；宿主负责工具选择和保存，不需要构造 Agent 配置。 */
export function DatabaseBindingEditor({
  value,
  onChange,
  allowAdd = true,
  contextHint = "此处只修改草稿，保存后可调试；正式会话使用已发布版本，已有会话需显式采用新版本。",
}: {
  value: DatabaseBindingSelection;
  onChange: (value: DatabaseBindingSelection) => void;
  contextHint?: string;
  allowAdd?: boolean;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [selectedId, setSelectedId] = useState("");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) => databaseApi.list({ page, pageSize }, signal),
      [page, pageSize],
    ),
  );
  const bindings = value.bindings;
  const selected =
    !query.loading && !query.error
      ? query.data?.items.find((item) => item.connection_id === selectedId)
      : undefined;
  const canAdd =
    allowAdd &&
    selected?.enabled &&
    !selected.deleted &&
    selected.can_execute &&
    bindings.length < DatabaseBindingLimits.maximum &&
    !bindings.some((binding) => binding.connection_id === selectedId);
  const update = (next: DatabaseBinding[]) =>
    onChange({ ...value, bindings: next });
  return (
    <section className="agent-config-section" aria-label="数据库账号执行绑定">
      <h3>数据库账号执行</h3>
      <p className="muted">
        添加连接同时选择
        database.execute、加入统一连接权限并固定修订和预算。按账号真实权限执行查询、数据修改和结构变更；每次调用独立提交，不支持跨调用事务。超时或断线可能已执行，结果未知时先核验回执。
        {contextHint}
      </p>
      <Loading {...query} retry={query.reload} />
      <div className="toolbar">
        <Field label="选择数据库连接">
          <Select
            disabled={query.loading || !!query.error}
            value={selectedId}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            <option value="">请选择连接</option>
            {query.data?.items.map((item) => (
              <option
                key={item.connection_id}
                value={item.connection_id}
                disabled={
                  !item.enabled ||
                  item.deleted ||
                  !item.can_execute ||
                  bindings.some(
                    (binding) => binding.connection_id === item.connection_id,
                  )
                }
              >
                {item.name} ·{" "}
                {ConnectionPresentation.kind(item.kind, item.doris_version)} · r
                {item.revision}
                {!item.can_execute || !item.enabled || item.deleted
                  ? "（不可用）"
                  : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Button
          disabled={!canAdd}
          onClick={() => {
            if (!selected || !canAdd) return;
            onChange({
              bindings: [
                ...bindings,
                {
                  binding_protocol_version: DatabaseAccountProtocol.version,
                  access_mode: DatabaseAccountProtocol.accessMode,
                  connection_id: selected.connection_id,
                  revision: selected.revision,
                  max_rows: DatabaseBindingLimits.defaultMaxRows,
                  timeout_ms: DatabaseBindingLimits.timeoutMs,
                },
              ],
              connectionIds: [
                ...new Set([...value.connectionIds, selected.connection_id]),
              ],
            });
            setSelectedId("");
          }}
        >
          添加数据库连接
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
      {bindings.map((binding) => (
        <DatabaseBindingFields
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
      {!!bindings.length && (
        <p className="muted">
          移除绑定保留统一连接权限，避免撤销其他工具仍需的访问；可在执行与权限中显式调整。
        </p>
      )}
    </section>
  );
}

/** 原 Agent 入口保留添加绑定时选择执行工具的既有行为。 */
export function DatabaseBindings({ config, onChange }: AgentConfigFieldsProps) {
  return (
    <DatabaseBindingEditor
      value={{
        bindings: config.tools.database_connections ?? [],
        connectionIds: config.permissions.connection_ids,
      }}
      onChange={(next) => {
        const added = next.bindings.some(
          (binding) =>
            !config.tools.database_connections?.some(
              (existing) => existing.connection_id === binding.connection_id,
            ),
        );
        onChange({
          ...config,
          tools: {
            ...config.tools,
            builtin: added
              ? [
                  ...new Set([
                    ...config.tools.builtin,
                    DatabaseAccountProtocol.toolName,
                  ]),
                ]
              : config.tools.builtin,
            database_connections: next.bindings,
          },
          permissions: {
            ...config.permissions,
            connection_ids: next.connectionIds,
          },
        });
      }}
    />
  );
}
