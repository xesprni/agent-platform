/** 节点创建从实时连接目录选择，显式固定公开修订；不复制秘密。 */
import { useCallback } from "react";
import { z } from "zod";
import { api } from "../../../api/client";
import { connectionSnapshotSchema, listSchema } from "../../../api/contracts";
import { Button, Drawer, Loading, Pagination } from "../../../components/ui";
import { useRequest } from "../../../hooks/useRequest";
import { usePagination } from "../../../hooks/usePagination";
const connectionSchema = connectionSnapshotSchema.extend({
  name: z.string(),
  enabled: z.boolean(),
});
export function WorkflowConnectionPicker({
  category,
  onClose,
  onSelect,
}: {
  category: "database" | "http";
  onClose: () => void;
  onSelect: (value: z.infer<typeof connectionSnapshotSchema>) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/connections?category=${category}&offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(connectionSchema),
          { signal },
        ),
      [category, page, pageSize],
    ),
  );
  const items =
    query.data?.items.filter((item) =>
      category === "http"
        ? item.kind === "http"
        : ["sql", "doris", "postgresql", "sqlserver", "clickhouse", "starrocks"].includes(
            item.kind,
          ),
    ) ?? [];
  return (
    <Drawer
      open
      onClose={onClose}
      title={category === "http" ? "选择 HTTP API 连接" : "选择数据库连接"}
      size="medium"
      description={
        category === "http"
          ? "选择后固定当前连接版本。接着设置请求方法、路径、参数和响应字段。"
          : "选择后固定当前连接版本。请将示例 SQL 换成业务查询，再设置输出字段、类型和时间。Redis 请通过工具节点调用。"
      }
    >
      <Loading
        {...query}
        retry={query.reload}
        empty={Boolean(query.data && !items.length)}
      />
      <div className="workflow-connection-options">
        {items.map((item) => (
          <Button
            key={item.id}
            disabled={!item.enabled}
            onClick={() => {
              const snapshot = {
                id: item.id,
                revision: item.revision,
                kind: item.kind,
                config: item.config,
                secret_ref: item.secret_ref,
              };
              onSelect(connectionSnapshotSchema.parse(snapshot));
            }}
          >
            <strong>{item.name}</strong>
            <small>
              {item.kind} · r{item.revision}
              {!item.enabled ? " · 已停用" : ""}
            </small>
          </Button>
        ))}
      </div>
      {query.data && (
        <Pagination
          page={page}
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </Drawer>
  );
}
