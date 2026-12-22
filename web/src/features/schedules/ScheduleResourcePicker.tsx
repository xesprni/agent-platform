/** 计划目标目录分页读取；保留当前固定引用，即使它不在当前目录页中。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback } from "react";
import { z } from "zod";
import { api, ApiDefaults } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { Field, Loading, Pagination, Select } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
const resourceSchema = z.object({
  id: z.string(),
  name: z.string(),
  enabled: z.boolean().optional(),
  deleted_at: z.string().nullable().optional(),
  active_revision: z.number().nullable().optional(),
  active_version: z.number().nullable().optional(),
});
export function ScheduleResourcePicker({
  resource,
  label,
  value,
  onChange,
  required = false,
}: {
  resource: "policies" | "agents" | "connections";
  label: string;
  value: string;
  required?: boolean;
  onChange: (id: string, revision?: number) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/${resource}?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(resourceSchema),
          { signal },
        ),
      [resource, page, pageSize],
    ),
  );
  return (
    <div>
      <Field label={label}>
        <Select
          required={required}
          value={value}
          onChange={(event) => {
            const next = query.data?.items.find(
              (item) => item.id === event.target.value,
            );
            onChange(
              event.target.value,
              next?.active_revision ?? next?.active_version ?? undefined,
            );
          }}
        >
          <option value="">请选择</option>
          {value && !query.data?.items.some((item) => item.id === value) && (
            <option value={value}>已选引用：{value}</option>
          )}
          {query.data?.items.map((item) => (
            <option
              key={item.id}
              value={item.id}
              disabled={item.enabled === false || Boolean(item.deleted_at)}
            >
              {item.name}
              {item.enabled === false ? "（已停用）" : ""}
            </option>
          ))}
        </Select>
      </Field>
      <Loading
        loading={query.loading}
        error={query.error}
        retry={query.reload}
      />
      {query.data &&
        (query.data.total > pageSize ||
          page > 0 ||
          pageSize !== ApiDefaults.pageSize) && (
          <Pagination
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            page={page}
            total={query.data.total}
            onChange={setPage}
          />
        )}
    </div>
  );
}
