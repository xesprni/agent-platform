/** 资源表单的统一动作与能力文案；协议字段保持原有英文契约。 */
import type { ResourceDraft, ResourceKind } from "./types";

export class ResourceFormLabels {
  static readonly createActions: Record<ResourceKind, string> = {
    "model-connections": "创建模型连接",
    "mcp-connections": "创建MCP连接",
    skills: "新建技能",
  };
  static readonly capabilityOptions: readonly {
    key: Exclude<keyof ResourceDraft["capabilities"], "context_window">;
    label: string;
  }[] = [
    { key: "streaming", label: "流式输出" },
    { key: "structured_output", label: "结构化输出" },
    { key: "temperature", label: "温度" },
    { key: "top_p", label: "采样范围" },
  ];
}
