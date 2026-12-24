import { DebugOnly } from "../../components/DebugMode";
/** 使用真实分页版本，选中旧修订后翻页仍保留其摘要，不猜当前版本。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback } from "react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Disclosure,
  Field,
  Loading,
  Pagination,
  Select,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { agentRevisionSchema, type AgentRevision } from "./managementContracts";

interface AgentRevisionPickerProps {
  profileId: string;
  label: string;
  value: AgentRevision | null;
  disabled?: boolean;
  onChange: (value: AgentRevision | null) => void;
}
export function AgentRevisionPicker({
  profileId,
  label,
  value,
  onChange,
  disabled = false,
}: AgentRevisionPickerProps) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const { can, user } = useAuth();
  const identity = user ? `${user.tenant_id}:${user.id}` : null;
  const allowed = can("read");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed && identity
          ? api.request(
              `/agents/${encodeURIComponent(profileId)}/versions?offset=${page * pageSize}&limit=${pageSize}`,
              listSchema(agentRevisionSchema),
              { signal },
            )
          : Promise.resolve(null),
      [allowed, identity, profileId, page, pageSize],
    ),
  );
  return (
    <div className="agent-revision-picker">
      <Loading {...query} retry={query.reload} />
      {!query.loading && !query.error && query.data?.items.length === 0 && (
        <p>当前页没有可选择的修订。</p>
      )}
      <Field label={label}>
        <Select
          value={value?.revision ?? ""}
          disabled={
            disabled || !allowed || query.loading || Boolean(query.error)
          }
          onChange={(event) => {
            const selected = query.data?.items.find(
              (item) => item.revision === Number(event.target.value),
            );
            onChange(selected ?? null);
          }}
        >
          <option value="">请选择固定修订</option>
          {value &&
            !query.data?.items.some(
              (item) => item.revision === value.revision,
            ) && (
              <option value={value.revision}>
                r{value.revision}（已选择）
              </option>
            )}
          {query.data?.items.map((item) => (
            <option key={item.revision} value={item.revision}>
              r{item.revision} · {item.published ? "曾发布" : "未发布"}
            </option>
          ))}
        </Select>
      </Field>
      {value && (
        <DebugOnly>
          <Disclosure title="查看已选修订摘要">
            <code className="agent-management-digest">{value.digest}</code>
          </Disclosure>
        </DebugOnly>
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
    </div>
  );
}
