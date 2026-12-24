import { useDebugMode } from "../../components/DebugMode";
/** 绑定选择只改变显式修订；分页不替换已选旧修订，正文由预览组件单独加载。 */
import { usePagination } from "../../hooks/usePagination";
import { Field, Loading, Pagination, Select } from "../../components/ui";
import { useCallback } from "react";

import { useRequest } from "../../hooks/useRequest";
import { assetVersionsApi, type AssetVersionSelection } from "./versions";

export function ResourceRevisionPicker({
  kind,
  assetId,
  revision,
  label,
  onChange,
}: AssetVersionSelection & {
  label: string;
  onChange: (revision: number) => void;
}) {
  const { enabled } = useDebugMode();
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        assetVersionsApi.options({ kind, assetId, page, pageSize, signal }),
      [kind, assetId, page, pageSize],
    ),
  );
  const visible = query.data?.items.some((item) => item.revision === revision);
  return (
    <div>
      <Field
        label={label}
        hint="始终绑定所选修订；翻页和更新资源不会自动切换版本。"
      >
        <Select
          value={revision}
          onChange={(event) => onChange(Number(event.target.value))}
        >
          {!visible && (
            <option value={revision}>r{revision}（当前选择，未在本页）</option>
          )}
          {query.data?.items.map((item) => (
            <option key={item.revision} value={item.revision}>
              r{item.revision}
              {enabled && ` · ${item.digest.slice(0, 12)}`}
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
    </div>
  );
}
