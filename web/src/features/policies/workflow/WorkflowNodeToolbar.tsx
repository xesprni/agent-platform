/** 快捷入口与节点库共用能力说明和添加逻辑，流程级设置由概览区承载。 */
import { PanelRight, Plus } from "lucide-react";
import { Button, Tooltip } from "../../../components/ui";
import { nodeCatalog, type WorkflowNodePreset } from "./nodeCatalog";

const shortcutGroups = [
  {
    name: "判断与分支",
    shortcuts: [
      { preset: "ruleset", label: "规则集", name: "规则集节点" },
      { preset: "branch", label: "条件分支" },
      { preset: "merge", label: "分支汇合" },
    ],
  },
  {
    name: "资源与工具",
    shortcuts: [
      { preset: "skill", label: "Skill", name: "Skill 节点" },
      { preset: "http", label: "API", name: "API 节点" },
      { preset: "database", label: "Database", name: "Database 节点" },
      { preset: "knowledge", label: "知识库", name: "知识库节点" },
      { preset: "mcp", label: "MCP", name: "MCP 节点" },
    ],
  },
] satisfies {
  name: string;
  shortcuts: { preset: WorkflowNodePreset; label: string; name?: string }[];
}[];

interface WorkflowNodeToolbarProps {
  cannotAddNode: boolean;
  onOpenLibrary: () => void;
  onAdd: (preset: WorkflowNodePreset) => void;
  inspectorId: string;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
}

/** 只读或达到节点数上限时禁用新增，仍允许查看节点配置。 */
export function WorkflowNodeToolbar({
  cannotAddNode,
  onOpenLibrary,
  onAdd,
  inspectorId,
  inspectorOpen,
  onToggleInspector,
}: WorkflowNodeToolbarProps) {
  return (
    <div className="canvas-toolbar">
      <div className="canvas-node-tools" role="group" aria-label="添加业务节点">
        <Button
          variant="primary"
          disabled={cannotAddNode}
          aria-haspopup="dialog"
          onClick={onOpenLibrary}
        >
          <Plus size={15} aria-hidden="true" />
          添加节点
        </Button>
        {shortcutGroups.map((group) => (
          <div
            key={group.name}
            className="canvas-node-group"
            role="group"
            aria-label={group.name}
          >
            {group.shortcuts.map(({ preset, label, name }) => {
              const { icon: Icon, description } = nodeCatalog[preset];
              return (
                <Tooltip key={preset} content={description}>
                  <Button
                    variant="quiet"
                    aria-label={name}
                    disabled={cannotAddNode}
                    onClick={() => onAdd(preset)}
                  >
                    <Icon size={14} aria-hidden="true" />
                    {label}
                  </Button>
                </Tooltip>
              );
            })}
          </div>
        ))}
      </div>
      <Button
        className="canvas-inspector-toggle"
        title={inspectorOpen ? "收起节点配置" : "打开节点配置"}
        aria-label={inspectorOpen ? "收起节点配置" : "节点配置"}
        aria-expanded={inspectorOpen}
        aria-controls={inspectorId}
        onClick={onToggleInspector}
      >
        <PanelRight size={15} aria-hidden="true" />
        <span>节点配置</span>
      </Button>
    </div>
  );
}
