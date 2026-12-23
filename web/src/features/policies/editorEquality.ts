/** 只比较编辑器的无环 JSON 值，不引入第三方编辑器运行时。 */
export function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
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
