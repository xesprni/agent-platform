import { DebugOnly, useDebugMode } from "../../components/DebugMode";
/** 按服务端分页展示不可变版本；未知记录保留原文，不推断发布时间或审核结果。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  DataTable,
  Tooltip,
  JsonDetails,
  Loading,
  Pagination,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";

const versionSchema = z.object({
  id: z.string(),
  version: z.number(),
  content_digest: z.string(),
  created_at: z.string(),
});
interface PolicyVersionHistoryProps {
  policyId: string;
  activeVersion: number | null;
}
export function PolicyVersionHistory({
  policyId,
  activeVersion,
}: PolicyVersionHistoryProps) {
  const { enabled } = useDebugMode();
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/policies/${policyId}/versions?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(z.unknown()),
          { signal },
        ),
      [policyId, page, pageSize],
    ),
  );
  return (
    <div className="version-history">
      <Loading
        {...query}
        empty={query.data?.items.length === 0}
        retry={query.reload}
      />
      {query.data && (
        <>
          <DataTable label="策略发布版本">
            <thead>
              <tr>
                <th>版本</th>
                <th>发布时间</th>
                <DebugOnly>
                  <th>内容摘要</th>
                </DebugOnly>
                <th>版本记录</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((item, index) => {
                const parsed = versionSchema.safeParse(item);
                if (!parsed.success)
                  return (
                    <tr key={`unknown-${index}`}>
                      <td colSpan={enabled ? 4 : 3}>
                        <JsonDetails title="未识别的版本记录" value={item} />
                      </td>
                    </tr>
                  );
                const version = parsed.data;
                return (
                  <tr key={version.id}>
                    <td>
                      版本 {version.version}
                      {version.version === activeVersion && (
                        <span className="status">当前生效</span>
                      )}
                    </td>
                    <td>
                      <time dateTime={version.created_at}>
                        {version.created_at.replace("T", " ")}
                      </time>
                    </td>
                    <DebugOnly>
                      <td>
                        <Tooltip content={version.content_digest}>
                          <code tabIndex={0}>
                            {version.content_digest.slice(0, 12)}
                          </code>
                        </Tooltip>
                      </td>
                    </DebugOnly>
                    <td>
                      <JsonDetails
                        title={`版本 ${version.version} 原始记录`}
                        value={item}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </DataTable>
          <Pagination
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            page={page}
            total={query.data.total}
            onChange={setPage}
          />
        </>
      )}
    </div>
  );
}
