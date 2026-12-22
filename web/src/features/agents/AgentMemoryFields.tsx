/** 记忆开关只改变复用范围，不表示停止持久化；持久消息与运行证据继续保留。 */
import { Field, Toggle, Input, Select } from "../../components/ui";
import type { AgentConfigFieldsProps } from "./types";
import { agentBudgetLimits } from "../../api/generated/agentBudgetLimits";
export function AgentMemoryFields({
  config,
  onChange,
}: AgentConfigFieldsProps) {
  return (
    <div className="form-stack">
      <Toggle
        checked={config.memory.enabled}
        onCheckedChange={(checked) =>
          onChange({
            ...config,
            memory: {
              ...config.memory,
              enabled: checked,
              cross_thread: !checked ? false : config.memory.cross_thread,
            },
          })
        }
        label="复用同会话上下文和工作区"
        description="保存 Agent 配置后生效。"
      />
      <p className="muted">
        开启后复用同一会话；关闭后按运行隔离。两种模式都会持久化至
        MySQL，均支持同一次运行中断后的恢复。
      </p>
      <Toggle
        checked={config.memory.cross_thread}
        disabled={!config.memory.enabled}
        onCheckedChange={(checked) =>
          onChange({
            ...config,
            memory: { ...config.memory, cross_thread: checked },
          })
        }
        label="读取并记录同身份跨会话经验"
        description="保存 Agent 配置后生效。"
      />
      <p className="muted">经验按租户、Agent和调用身份隔离。</p>
      <div className="form-grid">
        <Field
          label="跨会话经验保留期（天）"
          help="1–365天；清理到期经验，不删除会话消息、检查点或审计记录。"
        >
          <Input
            type="number"
            min={1}
            max={365}
            value={config.memory.retention_days}
            onChange={(event) =>
              onChange({
                ...config,
                memory: {
                  ...config.memory,
                  retention_days: Number(event.target.value),
                },
              })
            }
          />
        </Field>
        <Field
          label="上下文输入预算（token）"
          help={`留空表示自动跟随模型窗口，不额外限制；接近窗口时自动压缩。可填写 ${agentBudgetLimits.contextTokenBudget.minimum.toLocaleString()}–${agentBudgetLimits.contextTokenBudget.maximum.toLocaleString()} token，提前触发压缩。`}
        >
          <Input
            type="number"
            min={agentBudgetLimits.contextTokenBudget.minimum}
            max={agentBudgetLimits.contextTokenBudget.maximum}
            value={config.memory.context_token_budget ?? ""}
            placeholder="自动（跟随模型窗口）"
            onChange={(event) =>
              onChange({
                ...config,
                memory: {
                  ...config.memory,
                  context_token_budget:
                    event.target.value === ""
                      ? null
                      : Number(event.target.value),
                },
              })
            }
          />
        </Field>
      </div>
      {
        <Field
          label="工作区模式"
          help="管理会话草稿文件；技能包始终只读，不提供宿主文件路径或脚本执行。"
        >
          <Select
            value={config.workspace.mode}
            onChange={(event) =>
              onChange({
                ...config,
                workspace: {
                  mode:
                    event.target.value === "read_only"
                      ? "read_only"
                      : "thread_draft",
                },
              })
            }
          >
            <option value="thread_draft">会话草稿 · 允许写入与编辑</option>
            <option value="read_only">
              只读 · 保留已有文件，禁止写入与编辑
            </option>
          </Select>
        </Field>
      }
    </div>
  );
}
