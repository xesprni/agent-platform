/** 有界读取账号执行目录；固定修订读取核对对象身份，不探测数据库或下载凭据。 */
import { z } from "zod";
import { api, ApiDefaults } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { databaseResourcePageSchema } from "./databaseContracts";

interface DatabaseResourceQuery {
  page?: number;
  pageSize?: number;
  connectionId?: string;
  revision?: number;
}
export const databaseApi = {
  list(query: DatabaseResourceQuery, signal: AbortSignal) {
    const pageSize = query.pageSize ?? ApiDefaults.pageSize;
    const search = new URLSearchParams({
      offset: String((query.page ?? 0) * pageSize),
      limit: String(pageSize),
    });
    if (query.connectionId) search.set("connection_id", query.connectionId);
    if (query.revision !== undefined)
      search.set("revision", String(query.revision));
    return api.request(
      `/agent-resources/database?${search}`,
      databaseResourcePageSchema.refine(
        (response) =>
          response.items.every(
            (item) =>
              (!query.connectionId ||
                item.connection_id === query.connectionId) &&
              (query.revision === undefined ||
                item.revision === query.revision),
          ),
        "数据库目录与所选固定连接修订不一致",
      ),
      { signal },
    );
  },
  revisions(
    query: { connectionId: string; page: number; pageSize?: number },
    signal: AbortSignal,
  ) {
    const pageSize = query.pageSize ?? ApiDefaults.pageSize;
    return api.request(
      `/connections/${encodeURIComponent(query.connectionId)}/revisions?offset=${query.page * pageSize}&limit=${pageSize}`,
      listSchema(z.object({ revision: z.number().int().positive() })),
      { signal },
    );
  },
};
