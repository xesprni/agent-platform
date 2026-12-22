/** 知识库资源和固定修订检索共用同一组服务端契约。 */
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";

const baseSchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string().nullish(),
  enabled: z.boolean(),
  revision: z.number().int(),
  article_count: z.number().int(),
});
const articleSchema = z.object({
  id: z.string(),
  question: z.string(),
  answer: z.string(),
  aliases: z.array(z.string()),
  source: z.string().nullish(),
  enabled: z.boolean(),
  revision: z.number().int(),
});
const resultSchema = z.object({
  matched: z.boolean(),
  answer: z.string().nullable(),
  reason: z.string(),
  citations: z.array(
    z.object({
      knowledge_base_id: z.string(),
      knowledge_base_name: z.string(),
      knowledge_base_revision: z.number(),
      article_id: z.string(),
      article_revision: z.number(),
      question: z.string(),
      source: z.string().nullish(),
    }),
  ),
});
export type KnowledgeBase = z.infer<typeof baseSchema>;
export type KnowledgeArticle = z.infer<typeof articleSchema>;
export type KnowledgeResult = z.infer<typeof resultSchema>;

const root = "/knowledge-bases";
const basePath = (id: string) => root + "/" + encodeURIComponent(id);
const articlePath = (baseId: string) => basePath(baseId) + "/articles";
type PageQuery = {
  page: number;
  pageSize: number;
  q: string;
  revision?: number;
};
function filter(query: PageQuery) {
  return (
    "?" +
    new URLSearchParams({
      offset: String(query.page * query.pageSize),
      limit: String(query.pageSize),
      q: query.q,
      ...(query.revision ? { revision: String(query.revision) } : {}),
    }).toString()
  );
}
export const knowledgeApi = {
  bases: (query: PageQuery, signal?: AbortSignal) =>
    api.request(root + filter(query), listSchema(baseSchema), { signal }),
  base: (id: string, signal?: AbortSignal) =>
    api.request(basePath(id), baseSchema, { signal }),
  articles: (id: string, query: PageQuery, signal?: AbortSignal) =>
    api.request(articlePath(id) + filter(query), listSchema(articleSchema), {
      signal,
    }),
  saveBase: (
    value: Partial<Pick<KnowledgeBase, "name" | "description" | "enabled">>,
    current?: KnowledgeBase,
  ) =>
    api.request(current ? basePath(current.id) : root, baseSchema, {
      method: current ? "PATCH" : "POST",
      body: current ? { ...value, expected_revision: current.revision } : value,
    }),
  saveArticle: (
    baseId: string,
    value: Partial<
      Pick<
        KnowledgeArticle,
        "question" | "answer" | "aliases" | "source" | "enabled"
      >
    >,
    current?: KnowledgeArticle,
  ) =>
    api.request(
      articlePath(baseId) +
        (current ? "/" + encodeURIComponent(current.id) : ""),
      articleSchema,
      {
        method: current ? "PATCH" : "POST",
        body: current
          ? { ...value, expected_revision: current.revision }
          : value,
      },
    ),
  deleteBase: (current: KnowledgeBase) =>
    api.request(basePath(current.id), z.unknown(), {
      method: "DELETE",
      body: { expected_revision: current.revision },
    }),
  deleteArticle: (baseId: string, current: KnowledgeArticle) =>
    api.request(
      articlePath(baseId) + "/" + encodeURIComponent(current.id),
      z.unknown(),
      { method: "DELETE", body: { expected_revision: current.revision } },
    ),
  search: (
    id: string,
    query: string,
    revision?: number,
    signal?: AbortSignal,
  ) =>
    api.request(basePath(id) + "/search", resultSchema, {
      method: "POST",
      body: { query, revision },
      signal,
    }),
};
