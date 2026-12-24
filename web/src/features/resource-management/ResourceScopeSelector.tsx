import { Reference } from "../../components/DebugMode";
/** 共享资源范围选择；翻页与目录失败不移除已选范围，空选不授予权限。 */
import { useCallback } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { Loading, Pagination, ChoiceRow } from "../../components/ui";
import { usePagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";
const resourceSchema = z.object({
  id: z.string(),
  name: z.string(),
  enabled: z.boolean().optional(),
  deleted_at: z.string().nullable().optional(),
});
const resourceLabels = {
  policies: "策略",
  connections: "连接",
  lists: "名单",
  skills: "Skill 管理",
};
export function ResourceScopeSelector({
  kind,
  selected,
  onChange,
  disabled = false,
  title,
  description,
  databaseExecutionIds,
}: {
  kind: "policies" | "connections" | "lists" | "skills";
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
  title?: string;
  description?: string;
  databaseExecutionIds?: ReadonlySet<string>;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/${kind}?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(resourceSchema),
          { signal },
        ),
      [kind, page, pageSize],
    ),
  );
  const known = new Set(query.data?.items.map((item) => item.id));
  const executionStatus = (id: string) => {
    if (kind !== "connections") return undefined;
    if (databaseExecutionIds?.has(id)) return "已绑定数据库执行";
    return selected.includes(id) ? "仅资源可见" : "未绑定数据库执行";
  };
  const statusLabel = (item: z.infer<typeof resourceSchema>) => {
    if (item.deleted_at) return "（已删除）";
    if (item.enabled !== false) return "";
    return kind === "skills" ? "（已停用）" : "（不可用）";
  };
  const toggle = (id: string, checked: boolean) =>
    onChange(
      checked ? [...selected, id] : selected.filter((value) => value !== id),
    );
  return (
    <section
      className="agent-config-section"
      aria-label={`${resourceLabels[kind]}权限`}
    >
      <h3>{title ?? `允许访问的${resourceLabels[kind]}`}</h3>
      <p className="muted">
        {description ??
          "空选表示不授予资源权限。实际执行还需当前调用身份授权；分页不影响已选项。"}
      </p>
      <Loading {...query} retry={query.reload} />
      <div className="agent-tool-options">
        {query.data?.items.map((item) => (
          <ChoiceRow
            key={item.id}
            label={
              <>
                {item.name}
                {statusLabel(item)}
              </>
            }
            description={
              <>
                <code>
                  <Reference value={item.id} />
                </code>
                {kind === "connections" && ` · ${executionStatus(item.id)}`}
              </>
            }
            checked={selected.includes(item.id)}
            disabled={
              disabled ||
              (!selected.includes(item.id) &&
                ((kind !== "skills" && item.enabled === false) ||
                  !!item.deleted_at))
            }
            onChange={(event) => toggle(item.id, event.target.checked)}
          />
        ))}
      </div>
      {selected
        .filter((id) => !known.has(id))
        .map((id) => (
          <ChoiceRow
            key={id}
            label={`${id}（已授权，未在本页或当前不可见）`}
            description={executionStatus(id)}
            checked
            disabled={disabled}
            onChange={() => toggle(id, false)}
          />
        ))}
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </section>
  );
}
