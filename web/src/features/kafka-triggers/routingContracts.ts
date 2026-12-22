/** 消息路由只支持有限字段条件，与服务端公开协议保持同名枚举。 */
import { z } from "zod";
import type { components } from "../../api/generated/openapi";

const scalar = z.union([
  z.string(),
  z.number().finite(),
  z.boolean(),
  z.null(),
]);
export const routingRuleSchema = z.object({
  mode: z.enum(["ALL", "ANY"]),
  conditions: z
    .array(
      z.object({
        pointer: z.string().min(1).max(256).regex(/^\//),
        operator: z.enum([
          "EQ",
          "NE",
          "GT",
          "GTE",
          "LT",
          "LTE",
          "IN",
          "CONTAINS",
          "EXISTS",
        ]),
        value: z.union([scalar, z.array(scalar).max(64)]).optional(),
      }),
    )
    .min(1)
    .max(16),
});
export type RoutingRule = z.infer<typeof routingRuleSchema>;
export interface RouteDraft {
  key: string;
  name: string;
  policyId: string;
  policyName: string;
  routingRule: RoutingRule | null;
}
export const routesPreviewSchema = z.object({
  valid_json: z.boolean(),
  schema_valid: z.boolean(),
  diagnostic: z.string().nullable(),
  routes: z.array(
    z.object({ name: z.string(), policy_id: z.string(), matched: z.boolean() }),
  ),
});
export type RoutesPreview = z.infer<typeof routesPreviewSchema>;
export type PreviewRoutesCommand =
  components["schemas"]["PreviewMessageRoutesCommand"];
export class RoutePresentation {
  static readonly operators = {
    EQ: "等于",
    NE: "不等于",
    GT: "大于",
    GTE: "大于等于",
    LT: "小于",
    LTE: "小于等于",
    IN: "属于集合",
    CONTAINS: "包含",
    EXISTS: "是否存在",
  } as const;
}
