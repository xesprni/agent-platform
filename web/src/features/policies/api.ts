import type { WorkflowDomain } from "./WorkflowDomainField";
import type { DirectoryPageQuery } from "../resource-management/types";
/** 策略及审核流程使用同一接口，CAS revision 在写请求中显式传递。 */
import type {
  CreatePolicyRequest,
  CreateChangeRequest,
  SaveChangeRequest,
  ChangeActionArguments,
  RollbackPolicyRequest,
} from "../../api/requests";
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { api } from "../../api/client";
import {
  changeSchema,
  bundleSchema,
  jsonObject,
  listSchema,
  policySchema,
  type PolicyBundle,
} from "../../api/contracts";
/** 同步策略模拟需要覆盖本地120秒运行预算及回执传输；其它动作沿用公共默认。 */
export class PolicyRequestBudgets {
  static readonly simulationTimeoutMs = 150000;
}
/** 写入前校验当前契约；只检查而不替换正文，避免解析默认值改变提交内容。 */
function validateChangeBundle(bundle: PolicyBundle): void {
  const parsed = bundleSchema.safeParse(bundle);
  if (!parsed.success)
    throw new Error(
      `策略配置未通过校验：${parsed.error.issues.map((issue) => `${issue.path.join(".")}：${issue.message}`).join("；")}`,
    );
}

export const policyApi = {
  list: (
    query: DirectoryPageQuery & { name?: string; business_domain?: WorkflowDomain },
    signal?: AbortSignal,
  ) =>
    api.request(
      `/policies?offset=${query.page * query.pageSize}&limit=${query.pageSize}${query.name ? `&name=${encodeURIComponent(query.name)}` : ""}${query.business_domain ? `&business_domain=${encodeURIComponent(query.business_domain)}` : ""}`,
      listSchema(policySchema),
      { signal },
    ),
  detail: (id: string, signal?: AbortSignal) =>
    api.request(`/policies/${id}`, policySchema, { signal }),
  remove: (id: string, body: components["schemas"]["DeletePolicyCommand"]) =>
    api.request(
      `/policies/${encodeURIComponent(id)}`,
      policySchema.refine((value) => value.id === id, "删除回执与策略不一致"),
      { method: "DELETE", body },
    ),
  create: (body: CreatePolicyRequest) =>
    api.request("/policies", policySchema, { method: "POST", body }),
  changes: (id: string, signal?: AbortSignal) =>
    api.request(`/changes?policy_id=${id}`, listSchema(changeSchema), {
      signal,
    }),
  change: (id: string, signal?: AbortSignal) =>
    api.request(`/changes/${id}`, changeSchema, { signal }),
  createChange: async (
    id: string,
    bundle: PolicyBundle,
    base_version: number | null,
  ) => {
    validateChangeBundle(bundle);
    return api.request(`/policies/${id}/changes`, changeSchema, {
      method: "POST",
      body: { bundle, base_version } satisfies CreateChangeRequest,
    });
  },
  save: async (id: string, revision: number, bundle: PolicyBundle) => {
    validateChangeBundle(bundle);
    return api.request(`/changes/${id}`, changeSchema, {
      method: "PATCH",
      body: { expected_revision: revision, bundle } satisfies SaveChangeRequest,
    });
  },
  action: (id: string, ...[action, body]: ChangeActionArguments) =>
    api.request(`/changes/${id}/${action}`, z.unknown(), {
      method: "POST",
      body,
      ...(action === "simulate"
        ? { timeoutMs: PolicyRequestBudgets.simulationTimeoutMs }
        : {}),
    }),
  diff: (id: string, signal?: AbortSignal) =>
    api.request(
      `/changes/${id}/diff`,
      z
        .object({
          diff: z.string(),
          revision: z.number(),
          base_version: z.number().nullable(),
        })
        .passthrough(),
      { signal },
    ),
  versions: (id: string, signal?: AbortSignal) =>
    api.request(`/policies/${id}/versions`, listSchema(jsonObject), { signal }),
  rollback: (id: string, body: RollbackPolicyRequest) =>
    api.request(`/policies/${id}/rollback`, z.unknown(), {
      method: "POST",
      body,
    }),
};
export function emptyBundle(): PolicyBundle {
  return {
    schema_version: 2,
    graph: {
      nodes: [
        { id: "request", kind: "context", config: {}, bindings: {} },
        {
          id: "output",
          kind: "output",
          config: {},
          bindings: { result: "nodes.request" },
        },
      ],
      edges: [{ source: "request", target: "output" }],
    },
    rules: {},
    operations: {},
    connections: {},
    input_schema: {},
    output_schema: {},
  };
}
