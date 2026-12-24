/** 工作台按当前身份读取目录总数及前三项，不下载历史正文或扫描所有分页。 */
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";

const count = z.object({ total: z.number().int().nonnegative() });
const recent = listSchema(
  z.object({
    id: z.string(),
    title: z.string(),
    profile_id: z.string(),
    profile_name: z.string().optional(),
  }),
);
const tasks = listSchema(
  z.object({ id: z.string(), name: z.string(), enabled: z.boolean() }),
);
export const overview = {
  agents: (signal: AbortSignal) =>
    api.request("/agents?offset=0&limit=1", count, { signal }),
  cli: (signal: AbortSignal) =>
    api.request("/agent-cli/connections?offset=0&limit=1", count, { signal }),
  recent: (signal: AbortSignal) =>
    api.request("/agent-threads?offset=0&limit=3", recent, { signal }),
  tasks: (signal: AbortSignal) =>
    api.request("/schedules?offset=0&limit=3", tasks, { signal }),
};
