/** 适配ZEN与锁定编辑器的展示字段差异；只创建视图副本，不修改或保存业务规则。 */
import { decisionModelSchema } from "@gorules/jdm-editor/dist/schema";
import { jdmEditorLimits } from "../../api/generated/controlFlowDefaults";

type RuleSetIssue = {
  path: (string | number)[];
  localMessage?: string;
};

type RuleSetParseResult =
  | ReturnType<typeof decisionModelSchema.safeParse>
  | { success: false; error: { issues: RuleSetIssue[] } };

class JdmDiagnosticLimits {
  static readonly paths = 3;
  static readonly pathCharacters = 120;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 先查数组长度，再计原始规则的紧凑 JSON 字节数，避免为超限输入复制边或构造大量校验错误。
 * 后端按整个包限额，单条规则先用同一上限。纯 JDM 无独立边数限制，编辑器借用业务图预算。
 */
function checkEditorBudget(value: unknown): RuleSetIssue | undefined {
  const { maxBundleBytes, maxRuleNodes, maxGraphEdges } = jdmEditorLimits;
  if (isObject(value)) {
    if (Array.isArray(value.nodes) && value.nodes.length > maxRuleNodes)
      return {
        path: ["nodes"],
        localMessage: `规则节点超过 ${maxRuleNodes} 个，请通过包配置精简后再编辑。`,
      };
    if (Array.isArray(value.edges) && value.edges.length > maxGraphEdges)
      return {
        path: ["edges"],
        localMessage: `规则连线超过编辑器上限 ${maxGraphEdges} 条，请通过包配置编辑。`,
      };
  }
  try {
    const json = JSON.stringify(value);
    // UTF-16 码元数是 UTF-8 字节数的下界，明显超限时省去编码副本。
    if (
      json.length > maxBundleBytes ||
      new TextEncoder().encode(json).byteLength > maxBundleBytes
    )
      return {
        path: ["content"],
        localMessage: `规则 JSON 超过 ${maxBundleBytes} 字节，请通过包配置精简后再编辑。`,
      };
  } catch {
    return {
      path: ["content"],
      localMessage: "规则无法序列化为 JSON，请通过包配置修复。",
    };
  }
}

/** 旧ZEN规则可省略边的展示类型；显式非法值和其他结构错误仍由编辑器schema拒绝。 */
export function parseRuleSetForEditor(value: unknown): RuleSetParseResult {
  const issue = checkEditorBudget(value);
  if (issue) return { success: false, error: { issues: [issue] } };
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
  issues: ReadonlyArray<RuleSetIssue>,
): string {
  if (issues[0]?.localMessage) return issues[0].localMessage;
  const paths = issues.slice(0, JdmDiagnosticLimits.paths).map((issue) =>
    issue.path
      .map((part) => (typeof part === "number" ? `[${part}]` : `.${part}`))
      .join("")
      .replace(/^\./, "")
      .slice(0, JdmDiagnosticLimits.pathCharacters),
  );
  return `规则文件字段格式不兼容：${paths.join("、") || "content"}，请通过包配置修复。`;
}
