import type { JsonObject } from "../../../api/contracts";
import type { PolicyListBinding } from "../../../api/listContracts";

/** 向普通规则消费者补充名单输出类型；名单本身不声明历史特征单位。 */
export function listOutputType(
  binding: PolicyListBinding,
  path: readonly string[],
): JsonObject | undefined {
  if (path.length === 1) {
    if (path[0] === "matched") return { type: "boolean" };
    if (path[0] === "list_kind") return { type: "string" };
    if (["entry_id", "reason", "source", "expires_at"].includes(path[0]))
      return { type: ["string", "null"] };
  }
  if (path.length === 2 && path[0] === "values") {
    const field = binding.fields.find((item) => item.name === path[1]);
    if (field)
      return {
        type: [field.type === "datetime" ? "string" : field.type, "null"],
      };
  }
  return undefined;
}
