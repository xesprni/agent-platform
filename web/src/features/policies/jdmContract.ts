/** 适配ZEN与锁定编辑器的展示字段差异；只创建视图副本，不修改或保存业务规则。 */
import { decisionModelSchema } from "@gorules/jdm-editor/dist/schema";

class JdmDiagnosticLimits {
  static readonly paths = 3;
  static readonly pathCharacters = 120;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 旧ZEN规则可省略边的展示类型；显式非法值和其他结构错误仍由编辑器schema拒绝。 */
export function parseRuleSetForEditor(
  value: unknown,
): ReturnType<typeof decisionModelSchema.safeParse> {
  const view =
    isObject(value) && Array.isArray(value.edges)
      ? {
          ...value,
          edges: value.edges.map((edge: unknown) =>
            isObject(edge) && !Object.hasOwn(edge, "type")
              ? { ...edge, type: "edge" }
              : edge,
          ),
        }
      : value;
  return decisionModelSchema.safeParse(view);
}

/** 编辑器会在挂载及受控值更新时回传相同视图；字段顺序差异不构成用户编辑。 */
export function isSameRuleSetView(left: unknown, right: unknown): boolean {
  if (Object.is(left, right)) return true;
  if (Array.isArray(left) && Array.isArray(right)) {
    return (
      left.length === right.length &&
      left.every((value: unknown, index) =>
        isSameRuleSetView(value, right[index]),
      )
    );
  }
  if (!isObject(left) || !isObject(right)) return false;
  const keys = Object.keys(left);
  return (
    keys.length === Object.keys(right).length &&
    keys.every(
      (key) =>
        Object.hasOwn(right, key) && isSameRuleSetView(left[key], right[key]),
    )
  );
}

/** 只显示有界字段路径，不将规则正文或第三方异常原文带进错误提示。 */
export function ruleSetIssueMessage(
  issues: ReadonlyArray<{ path: (string | number)[] }>,
): string {
  const paths = issues.slice(0, JdmDiagnosticLimits.paths).map((issue) =>
    issue.path
      .map((part) => (typeof part === "number" ? `[${part}]` : `.${part}`))
      .join("")
      .replace(/^\./, "")
      .slice(0, JdmDiagnosticLimits.pathCharacters),
  );
  return `规则文件字段格式不兼容：${paths.join("、") || "content"}，请通过包配置修复。`;
}
