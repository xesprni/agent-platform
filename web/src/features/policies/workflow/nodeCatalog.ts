/** 画布快捷入口和节点库共用的能力说明，不改变底层的节点执行类型。 */
import {
  BookOpen,
  Database,
  Globe,
  Sparkles,
  Braces,
  GitBranch,
  Bot,
  Plug,
  FileCode,
  LogIn,
  LogOut,
  Split,
  GitMerge,
  Layers,
} from "lucide-react";
import type { PolicyNode } from "../../../api/contracts";

type NodeKind = PolicyNode["kind"] | "database" | "http" | "skill" | "mcp";
interface NodeCatalogEntry {
  name: string;
  description: string;
  keywords?: string;
  icon: typeof Database;
}

export const nodeCatalog = {
  ruleset: {
    name: "规则集",
    description: "用多条表达式判断或计算结果。",
    keywords: "判断规则 ZEN JDM 决策表",
    icon: GitBranch,
  },
  branch: {
    name: "条件分支",
    description: "走首个满足条件的分支，否则走默认路径。",
    keywords: "条件判断 嵌套分支",
    icon: Split,
  },
  merge: {
    name: "分支汇合",
    description: "让不同分支回到同一处理步骤。",
    keywords: "合并",
    icon: GitMerge,
  },
  knowledge: {
    name: "知识库检索",
    description: "按问题查找答案和来源。",
    icon: BookOpen,
  },
  database: {
    name: "数据库查询",
    description: "选择数据库连接，编写 SQL 查询。",
    keywords: "MySQL PostgreSQL Doris ClickHouse StarRocks",
    icon: Database,
  },
  http: {
    name: "HTTP API 请求",
    description: "选择接口，传入参数并读取响应。",
    icon: Globe,
  },
  data: {
    name: "数据操作",
    description: "复用或新建流程中的取数操作。",
    keywords: "数据质量",
    icon: Database,
  },
  tool: {
    name: "工具调用",
    description: "调用一次已授权的内置工具。",
    icon: Braces,
  },
  agent: {
    name: "Agent",
    description: "把任务交给已发布的 Agent。",
    keywords: "智能体 人工确认 执行追踪",
    icon: Bot,
  },
  llm: {
    name: "LLM 模型",
    description: "给模型提示词，指定输出格式。",
    keywords: "大模型",
    icon: Sparkles,
  },
  skill: {
    name: "Skill 任务",
    description: "让模型按指定技能和附件执行任务。",
    icon: FileCode,
  },
  mcp: {
    name: "MCP 协作",
    description: "通过已发布 Agent 调用授权的 MCP 工具。",
    keywords: "白名单 人工确认",
    icon: Plug,
  },
  context: {
    name: "上下文",
    description: "将触发请求中的字段整理成输入。",
    icon: LogIn,
  },
  feature: {
    name: "特征",
    description: "计算字段值，指定类型和单位。",
    icon: Braces,
  },
  aggregate: {
    name: "聚合",
    description: "汇总多个上游节点的输出。",
    icon: Layers,
  },
  output: {
    name: "输出",
    description: "生成流程最终结果，供后续投递。",
    keywords: "异步发送",
    icon: LogOut,
  },
} satisfies Partial<Record<NodeKind, NodeCatalogEntry>>;

export type WorkflowNodePreset = keyof typeof nodeCatalog;

interface NodeLibraryGroup {
  title: string;
  presets: WorkflowNodePreset[];
}

const groups: NodeLibraryGroup[] = [
  { title: "判断与分支", presets: ["ruleset", "branch", "merge"] },
  { title: "数据与连接", presets: ["knowledge", "database", "http", "data"] },
  { title: "工具与智能", presets: ["tool", "agent", "llm", "skill", "mcp"] },
  { title: "流程控制", presets: ["context", "feature", "aggregate", "output"] },
];

/** 支持按能力名称、英文快捷名称或用途检索，如 Database 节点、SQL、判断。 */
export function searchNodeGroups(search: string): NodeLibraryGroup[] {
  const needle = search.toLowerCase().replace(/\s+/g, "").replace(/节点$/, "");
  if (!needle) return groups;
  return groups
    .map((group) => ({
      ...group,
      presets: group.presets.filter((preset) => {
        const { name, description, keywords }: NodeCatalogEntry =
          nodeCatalog[preset];
        return [preset, name, description, keywords].some((text) =>
          text?.toLowerCase().replace(/\s+/g, "").includes(needle),
        );
      }),
    }))
    .filter((group) => group.presets.length);
}
