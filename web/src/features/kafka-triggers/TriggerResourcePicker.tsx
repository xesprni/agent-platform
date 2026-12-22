/** 选择器有界读取资源目录，离页选择保留完整名称和精确编号。 */
import { useCallback } from "react";
import { z } from "zod";
import { api, ApiDefaults } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { Field, Loading, Pagination, Select } from "../../components/ui";
import { usePagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";

const optionSchema = z.object({
  id: z.string(),
  name: z.string(),
  kind: z.string().optional(),
  revision: z.number().nullable().optional(),
  active_revision: z.number().nullable().optional(),
  active_version: z.number().nullable().optional(),
  enabled: z.boolean().optional(),
  deleted_at: z.string().nullable().optional(),
});
export interface TriggerResourceOption {
  id: string;
  name: string;
  revision: number;
}
interface Props {
  resource: "connections" | "policies";
  value: string;
  selectedName: string;
  error?: string;
  requirePublished?: boolean;
  onChange: (item: TriggerResourceOption) => void;
}
export function TriggerResourcePicker({
  resource,
  value,
  selectedName,
  error,
  requirePublished = true,
  onChange,
}: Props) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/${resource}?limit=${pageSize}&offset=${page * pageSize}`,
          listSchema(optionSchema),
          { signal },
        ),
      [resource, pageSize, page],
    ),
  );
  const label = resource === "connections" ? "Kafka 数据源" : "关联 Workflow";
  return (
    <div>
      <Field label={label} error={error}>
        <Select
          value={value}
          required
          searchable
          searchPlaceholder={`搜索当前页${label}`}
          onChange={(event) => {
            const item = query.data?.items.find(
              (option) => option.id === event.target.value,
            );
            onChange(
              item
                ? {
                    id: item.id,
                    name: item.name,
                    revision:
                      item.revision ??
                      item.active_revision ??
                      item.active_version ??
                      1,
                  }
                : { id: "", name: "", revision: 1 },
            );
          }}
        >
          <option value="">请选择{label}</option>
          {value && !query.data?.items.some((item) => item.id === value) && (
            <option value={value}>
              {selectedName || `已选引用：${value}`}
            </option>
          )}
          {query.data?.items.map((item) => {
            const unavailable =
              Boolean(item.deleted_at) ||
              item.enabled === false ||
              (resource === "connections"
                ? item.kind !== "kafka"
                : requirePublished && !item.active_version);
            return (
              <option key={item.id} value={item.id} disabled={unavailable}>
                {item.name}
                {unavailable
                  ? resource === "connections" && item.kind !== "kafka"
                    ? "（非 Kafka）"
                    : "（当前不可用）"
                  : resource === "policies" && !item.active_version
                    ? "（未发布，可保存停用触发器）"
                    : ""}
              </option>
            );
          })}
        </Select>
      </Field>
      <Loading
        loading={query.loading}
        error={query.error}
        retry={query.reload}
      />
      {query.data &&
        (page > 0 ||
          query.data.total > pageSize ||
          pageSize !== ApiDefaults.pageSize) && (
          <Pagination
            page={page}
            pageSize={pageSize}
            total={query.data.total}
            onChange={setPage}
            onPageSizeChange={setPageSize}
          />
        )}
    </div>
  );
}
