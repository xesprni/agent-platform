/** 八页签共享 Profile 草稿；每个领域组件独立管理有界目录与请求状态。 */
import { AgentSelectionDrawer } from "./AgentSelectionDrawer";
import { AgentSkillFields } from "./AgentSkillFields";
import { AgentModelFields } from "./AgentModelFields";
import { AgentPromptFields } from "./AgentPromptFields";
import { AgentToolFields } from "./AgentToolFields";
import { AgentMemoryFields } from "./AgentMemoryFields";
import { AgentExecutionFields } from "./AgentExecutionFields";
import { JsonView } from "../../components/ui";
import type { AgentConfigFieldsProps } from "./types";
import "./agent-config.css";
export const agentTabs = [
  ["basic", "基本信息"],
  ["model", "模型"],
  ["prompt", "提示词"],
  ["skills", "技能"],
  ["tools", "工具"],
  ["memory", "记忆"],
  ["execution", "执行与权限"],
  ["debug", "调试"],
] as const;
export function AgentConfigForm({
  tab,
  fixedModelRevision,
  config,
  onChange,
  disabled = false,
  onRawDirtyChange,
}: AgentConfigFieldsProps & {
  tab: string;
  fixedModelRevision?: number;
  disabled?: boolean;
  onRawDirtyChange?: (source: string, dirty: boolean) => void;
}) {
  if (tab === "model")
    return (
      <AgentModelFields
        fixedModelRevision={fixedModelRevision}
        config={config}
        onChange={onChange}
      />
    );
  if (tab === "prompt")
    return (
      <AgentPromptFields
        config={config}
        onChange={onChange}
        onRawDirtyChange={onRawDirtyChange}
      />
    );
  if (tab === "skills")
    return (
      <AgentSelectionDrawer
        title="技能绑定"
        onDirtyChange={(dirty) => onRawDirtyChange?.("selection-skills", dirty)}
        summary={`已绑定 ${config.skills.length} 项，保留固定修订与顺序。`}
        config={config}
        onChange={onChange}
        disabled={disabled}
      >
        {(draft, apply) => <AgentSkillFields config={draft} onChange={apply} />}
      </AgentSelectionDrawer>
    );
  if (tab === "tools")
    return (
      <AgentToolFields
        config={config}
        onChange={onChange}
        disabled={disabled}
        layered
        onRawDirtyChange={onRawDirtyChange}
      />
    );
  if (tab === "memory")
    return <AgentMemoryFields config={config} onChange={onChange} />;
  if (tab === "execution")
    return (
      <AgentExecutionFields
        config={config}
        onChange={onChange}
        layered
        onRawDirtyChange={onRawDirtyChange}
        disabled={disabled}
      />
    );
  return <JsonView value={config} />;
}
