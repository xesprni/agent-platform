/** 默认策略采用明确维护范围；租户目录分页不丢失当前选择。 */
import { useCallback } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { Field, Loading, Pagination, Select } from "../../components/ui";
import { usePagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";
import type { AgentConfigFieldsProps } from "./types";

interface DefaultPolicyFieldProps extends AgentConfigFieldsProps {
  disabled: boolean;
}

const policyOptionSchema = z.object({
  id: z.string(),
  name: z.string(),
});

/** 指定范围只展示原授权ID，旧配置不会因读取目录自动扩权。 */
export function AgentDefaultPolicyField(props: DefaultPolicyFieldProps) {
  if (props.config.permissions.policy_scope === "tenant")
    return <TenantDefaultPolicyField {...props} />;
  const { config, onChange, disabled } = props;
  const selected = config.basic.default_policy_id;
  return (
    <Field
      label="默认策略上下文"
      help="用于未另行指定策略的新会话。不会自动选择候选或改变已有会话；可选范围来自已授权策略。"
    >
      <Select
        value={selected ?? ""}
        disabled={disabled}
        onChange={(event) =>
          onChange({
            ...config,
            basic: {
              ...config.basic,
              default_policy_id: event.target.value || null,
            },
          })
        }
      >
        <option value="">不预设策略</option>
        {selected && !config.permissions.policy_ids.includes(selected) && (
          <option value={selected} disabled>
            {selected}（已不在授权范围）
          </option>
        )}
        {config.permissions.policy_ids.map((id) => (
          <option key={id} value={id}>
            {id}
          </option>
        ))}
      </Select>
    </Field>
  );
}

function TenantDefaultPolicyField({
  config,
  onChange,
  disabled,
}: DefaultPolicyFieldProps) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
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
  const selected = config.basic.default_policy_id;
  const selectedOnPage = query.data?.items.some((item) => item.id === selected);
  return (
    <div className="agent-basic-wide">
      <Field
        label="默认策略上下文"
        help="当前租户维护范围可选择本租户策略。翻页保留当前选择；保存时服务端重新核验归属。不会改变已有会话。"
      >
        <Select
          searchable
          value={selected ?? ""}
          disabled={disabled}
          onChange={(event) =>
            onChange({
              ...config,
              basic: {
                ...config.basic,
                default_policy_id: event.target.value || null,
              },
            })
          }
        >
          <option value="">不预设策略</option>
          {selected && !selectedOnPage && (
            <option value={selected}>{selected}（当前选择，未在本页）</option>
          )}
          {query.data?.items.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name} · {item.id}
            </option>
          ))}
        </Select>
      </Field>
      <Loading {...query} retry={query.reload} />
      {query.data && (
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
