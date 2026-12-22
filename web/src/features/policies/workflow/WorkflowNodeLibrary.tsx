/** 节点库只添加单项能力，入口与异步投递由流程级配置管理。 */
import { useState } from "react";
import { Button, Drawer, Input } from "../../../components/ui";
import {
  nodeCatalog,
  searchNodeGroups,
  type WorkflowNodePreset,
} from "./nodeCatalog";

export type { WorkflowNodePreset } from "./nodeCatalog";

interface NodeLibraryProps {
  open: boolean;
  disabled: boolean;
  onClose: () => void;
  onAdd: (preset: WorkflowNodePreset) => void;
}

/** 选择单项能力，节点创建及所需的连接选择统一由画布处理。 */
export function WorkflowNodeLibrary({
  open,
  disabled,
  onClose,
  onAdd,
}: NodeLibraryProps) {
  return (
    <Drawer
      open={open}
      onClose={onClose}
      title="Workflow 节点库"
      size="medium"
      description="每个节点负责一项任务。添加后，在画布上连线组合。"
    >
      <NodeLibraryOptions disabled={disabled} onAdd={onAdd} />
    </Drawer>
  );
}

function NodeLibraryOptions({
  disabled,
  onAdd,
}: Pick<NodeLibraryProps, "disabled" | "onAdd">) {
  const [search, setSearch] = useState("");
  const filtered = searchNodeGroups(search);
  return (
    <>
      <Input
        data-dialog-initial
        aria-label="搜索节点"
        placeholder="搜索节点名称或用途，如判断、SQL、Skill…"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
      />
      <div className="workflow-node-library">
        {filtered.map((group) => (
          <section key={group.title} aria-label={group.title}>
            <h3>{group.title}</h3>
            <div className="workflow-node-library__items">
              {group.presets.map((preset) => {
                const item = nodeCatalog[preset];
                return (
                  <Button
                    key={preset}
                    disabled={disabled}
                    className="workflow-node-library__item"
                    onClick={() => onAdd(preset)}
                  >
                    <item.icon size={18} aria-hidden="true" />
                    <span>
                      <strong>{item.name}</strong>
                      <small>{item.description}</small>
                    </span>
                  </Button>
                );
              })}
            </div>
          </section>
        ))}
        {!filtered.length && (
          <p role="status">没有匹配的节点，请换个关键词。</p>
        )}
      </div>
    </>
  );
}
