/** 业务目录的策略筛选入口；有界加载策略，深链与跨页选择始终保留精确ID。 */
import { useCallback } from "react";
import { api, ApiDefaults } from "../api/client";
import { usePagination } from "../hooks/usePagination";
import { listSchema, policySchema } from "../api/contracts";
import { Field, Loading, Pagination, Select } from "./ui";
import { useRequest } from "../hooks/useRequest";

const policyOptionSchema = policySchema.pick({ id: true, name: true });
interface PolicyFilterProps {
  value: string;
  onChange: (policyId: string) => void;
  emptyMessage?: string;
  label?: string;
  allLabel?: string;
}
export function PolicyFilter({
  value,
  onChange,
  emptyMessage = "暂无可选策略，仍可查看全部记录。",
  label = "策略筛选",
  allLabel = "全部策略",
}: PolicyFilterProps) {
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    usePagination();
  const directory = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/policies?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(policyOptionSchema),
          { signal },
        ),
      [page, pageSize],
    ),
  );
  const inPage = directory.data?.items.some((policy) => policy.id === value);
  const missing = Boolean(value) && !directory.loading && !inPage;
  const selected = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (!missing) return null;
        const policy = await api.request(
          `/policies/${encodeURIComponent(value)}`,
          policyOptionSchema,
          { signal },
        );
        if (policy.id !== value)
          throw new Error("返回的策略与筛选编号不一致。");
        return policy;
      },
      [value, missing],
    ),
  );
  const selectedName =
    selected.data?.id === value ? selected.data.name : `已选策略：${value}`;
  return (
    <div className="run-policy-filter">
      <Field label={label}>
        <Select
          value={value}
          searchable
          searchPlaceholder="搜索当前页策略"
          popupWidth="wide"
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">{allLabel}</option>
          {value && !inPage && <option value={value}>{selectedName}</option>}
          {directory.data?.items.map((policy) => (
            <option key={policy.id} value={policy.id}>
              {policy.name}
            </option>
          ))}
        </Select>
      </Field>
      <Loading
        loading={directory.loading}
        error={directory.error}
        retry={directory.reload}
      />
      {!directory.loading &&
        !directory.error &&
        directory.data?.total === 0 && <small>{emptyMessage}</small>}
      {selected.error && value && (
        <small>所选策略名称暂不可用，筛选仍按编号生效。</small>
      )}
      {directory.data &&
        (directory.data.total > pageSize ||
          pageSize !== ApiDefaults.pageSize ||
          page > 0) && (
          <div role="group" aria-label="策略选项分页">
            <Pagination
              page={page}
              total={directory.data.total}
              onChange={setPage}
              pageSize={pageSize}
              pageSizeOptions={pageSizeOptions}
              onPageSizeChange={setPageSize}
            />
          </div>
        )}
    </div>
  );
}
