/** Workflow 仅选择独立目标，完整地址及认证在结果投递目录维护。 */
import { useCallback, useState } from "react";
import { api } from "../../../api/client";
import { listSchema } from "../../../api/contracts";
import { Button, Field, Input, Loading, Select } from "../../../components/ui";
import { useRequest } from "../../../hooks/useRequest";
import {
  destinationAddress,
  destinationSchema,
  type DestinationKind,
} from "../../deliveries/destinationContracts";
export function DestinationPicker({
  kind,
  value,
  disabled,
  onChange,
}: {
  kind: DestinationKind;
  value: string;
  disabled: boolean;
  onChange: (id: string) => void;
}) {
  const [name, setName] = useState(""),
    [filter, setFilter] = useState(""),
    [page, setPage] = useState(0);
  const path = `/delivery-destinations?${new URLSearchParams({ kind, enabled: "true", name: filter, limit: "25", offset: String(page * 25) })}`;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(path, listSchema(destinationSchema), { signal }),
      [path],
    ),
  );
  const items = query.data?.items ?? [];
  const matched = items.find((item) => item.id === value);
  const missing = Boolean(value) && !query.loading && !matched;
  const selectedQuery = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        missing
          ? api.request(
              `/delivery-destinations/${encodeURIComponent(value)}`,
              destinationSchema,
              { signal },
            )
          : Promise.resolve(null),
      [value, missing],
    ),
  );
  const selected =
    matched ?? (selectedQuery.data?.id === value ? selectedQuery.data : null);
  return (
    <div className="form-stack">
      <div className="toolbar">
        <Field label="搜索投递目标">
          <Input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Button
          onClick={() => {
            setFilter(name);
            setPage(0);
          }}
        >
          搜索目标
        </Button>
      </div>
      <Field
        label="引用投递目标"
        hint="地址、认证及重试参数在‘结果投递与通知’中独立管理。"
      >
        <Select
          value={value}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">请选择投递目标</option>
          {value && !matched && (
            <option value={value}>
              {selected?.name ?? value}
              {selected && (!selected.enabled || selected.deleted_at)
                ? "（不可用）"
                : ""}
            </option>
          )}
          {items.map((row) => (
            <option key={row.id} value={row.id}>
              {row.name}
            </option>
          ))}
        </Select>
      </Field>
      {selected && (
        <p>
          {destinationAddress(selected)} · 配置 v{selected.active_version}
          {!selected.enabled || selected.deleted_at
            ? " · 目标已停用或删除，请更换目标"
            : ""}
        </p>
      )}
      <Loading {...query} empty={!items.length} retry={query.reload} />
      {selectedQuery.error && (
        <Loading {...selectedQuery} retry={selectedQuery.reload} />
      )}
      <div className="toolbar">
        <Button disabled={page === 0} onClick={() => setPage(page - 1)}>
          上一页目标
        </Button>
        <Button
          disabled={!query.data || (page + 1) * 25 >= query.data.total}
          onClick={() => setPage(page + 1)}
        >
          下一页目标
        </Button>
      </div>
    </div>
  );
}
