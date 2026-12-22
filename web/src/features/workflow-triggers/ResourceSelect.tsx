/** 按页选取单一公开资源；翻页不丢失已选引用，不加载秘密或Workflow正文。 */
import { useCallback } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { Field, Select, Pagination, Loading } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { usePagination } from "../../hooks/usePagination";
const optionSchema = z.object({
  id: z.string(),
  name: z.string(),
  enabled: z.boolean().optional(),
  deleted_at: z.string().nullable().optional(),
});
export function ResourceSelect({
  resource,
  label,
  value,
  onChange,
}: {
  resource: "policies" | "applications";
  label: string;
  value: string;
  onChange: (id: string) => void;
}) {
  const { page, pageSize, setPage, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/${resource}?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(optionSchema),
          { signal },
        ),
      [resource, page, pageSize],
    ),
  );
  return (
    <div>
      <Field label={label}>
        <Select
          required
          value={value}
          onChange={(event) => onChange(event.target.value)}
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
            </option>
          ))}
        </Select>
      </Field>
      <Loading {...query} retry={query.reload} />
      {query.data && (query.data.total > pageSize || page > 0) && (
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
