/** 构建工具与浏览器通过入口 HTML 中的同一标识识别前端产物。 */
export const consoleBuildMetaName = "ap-console-build";

/** 开发页、旧页面或代理错误页可能没有有效的构建指纹。 */
export function readConsoleBuild(page: Document): string | undefined {
  const value = page.head.querySelector<HTMLMetaElement>(
    `meta[name="${consoleBuildMetaName}"]`,
  )?.content;
  return value && /^[a-f0-9]{64}$/.test(value) ? value : undefined;
}
