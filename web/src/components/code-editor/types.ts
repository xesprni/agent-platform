/** 代码编辑器仅承载文本交互，不持有资源权限、网络请求或保存事务。 */
export type CodeLanguage =
  | "plaintext"
  | "python"
  | "javascript"
  | "typescript"
  | "shell"
  | "json"
  | "yaml"
  | "markdown"
  | "sql";

export interface CodeEditorProps {
  /** 工作区内稳定的文件身份；跨资源或固定修订须使用不同命名空间。 */
  documentId: string;
  value: string;
  language: CodeLanguage;
  label: string;
  readOnly?: boolean;
  /** 当前包的文件集合，用于释放已删除/重命名文件的撤销状态。 */
  documentIds?: readonly string[];
  onChange?: (value: string, documentId: string) => void;
  onSaveRequest?: () => void;
}

/** 语言映射只使用有限后缀，不把用户路径拼成动态模块地址。 */
export function codeLanguage(path: string): CodeLanguage {
  const extension = path.split(".").at(-1)?.toLowerCase();
  switch (extension) {
    case "py":
      return "python";
    case "js":
    case "mjs":
    case "cjs":
      return "javascript";
    case "ts":
    case "tsx":
      return "typescript";
    case "sh":
    case "bash":
      return "shell";
    case "json":
      return "json";
    case "yaml":
    case "yml":
      return "yaml";
    case "md":
      return "markdown";
    case "sql":
      return "sql";
    default:
      return "plaintext";
  }
}
