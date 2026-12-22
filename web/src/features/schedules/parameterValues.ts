/** 自由 JSON 边界的字段读取，不以强制断言掩盖未知类型。 */
import { jsonObject, type JsonObject } from "../../api/contracts";
export function objectParameter(value: unknown): JsonObject {
  const parsed = jsonObject.safeParse(value);
  return parsed.success ? parsed.data : {};
}
export function stringParameter(value: unknown): string {
  return typeof value === "string" ? value : "";
}
export function numberParameter(value: unknown, fallback: number): number {
  return typeof value === "number" ? value : fallback;
}
