/** 数据库账号绑定使用独立协议，旧 Doris 只读绑定仍按历史契约解释。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { listSchema, policyConnectionConfigSchema } from "../../api/contracts";

export {
  DatabaseAccountProtocol,
  DatabaseBindingLimits,
  databaseBindingSchema,
  databaseBindingsSchema,
} from "../../api/toolBindingContracts";
export type { DatabaseBinding } from "../../api/toolBindingContracts";
export const databaseResourceSchema: z.ZodType<
  components["schemas"]["DatabaseResourceItem"]
> = z.object({
  connection_id: z.string(),
  name: z.string(),
  kind: z.enum(["sql", "doris"]),
  doris_version: policyConnectionConfigSchema.shape.doris_version,
  revision: z.number().int().positive(),
  enabled: z.boolean(),
  deleted: z.boolean(),
  default_database: z.string().nullable(),
  can_execute: z.boolean(),
});
export const databaseResourcePageSchema = listSchema(databaseResourceSchema);
