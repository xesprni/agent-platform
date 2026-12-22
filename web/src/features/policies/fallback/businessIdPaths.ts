/** 在消息模板中定位直接引用业务编号的输出字段，路径按消费方收到的 JSON 层级展示。 */
type Template =
  | string
  | number
  | boolean
  | null
  | readonly Template[]
  | { readonly [key: string]: Template };

function childPath(parent: string, key: string) {
  if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(key))
    return parent ? `${parent}.${key}` : key;
  return `${parent}[${JSON.stringify(key)}]`;
}

export function businessIdPaths(body: Template, field?: string): string[] {
  const paths: string[] = [];
  function visit(node: Template, destination: string) {
    if (node === null || typeof node !== "object") return;
    if (Array.isArray(node)) {
      node.forEach((child, index) => visit(child, `${destination}[${index}]`));
      return;
    }
    // 字面量和条件分支中的同名路径不能直接断言为该次投递的编号。
    if ("$literal" in node || "$cases" in node) return;
    if ("$path" in node) {
      const path = node.$path;
      if (
        path === "event.business_id" ||
        path === "source.business_id" ||
        (field &&
          (path === `result.${field}` || path === `event.result.${field}`))
      ) {
        paths.push(destination);
      } else if (field && (path === "result" || path === "event.result")) {
        paths.push(childPath(destination, field));
      }
      return;
    }
    for (const [key, child] of Object.entries(node))
      visit(child, childPath(destination, key));
  }
  visit(body, "");
  return paths;
}
