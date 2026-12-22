/** 执行预算按用途与单位展示；强制中断只读，可选中断只能引用已选内置工具。 */
import { useCallback } from "react";
import { api } from "../../api/client";
import { Button, Field, Loading, ChoiceRow, Input } from "../../components/ui";
import { agentBudgetLimits } from "../../api/generated/agentBudgetLimits";
import { useRequest } from "../../hooks/useRequest";
import { toolCatalogSchema } from "./toolContracts";
import { AgentResourcePermissions } from "./AgentResourcePermissions";
import { defaultConfig, type AgentConfigFieldsProps } from "./types";
const budgets = [
  {
    key: "timeout_seconds",
    label: "单次运行总时限（秒）",
    hint: "留空表示不设时限。设置秒数时累计模型和工具的活动时间，不计人工确认等待时间；主动取消和其他额度仍有效。",
  },
  { key: "max_model_calls", label: "模型调用上限（次）" },
  { key: "max_tool_calls", label: "工具调用上限（次）" },
  {
    key: "max_tokens",
    label: "单次运行总预算（token）",
  },
  {
    key: "max_concurrency",
    label: "单次运行内工具并发上限",
    hint: "控制一次运行中可并行执行的工具数量；不是会话或运行并发。同一会话始终只有一个写入者。",
  },
] as const;
const relaxedBudgetKeys = [
  "timeout_seconds",
  "max_model_calls",
  "max_tool_calls",
  "max_tokens",
] as const;
const relaxedExecutionDefaults = defaultConfig().execution;
export function AgentExecutionFields({
  config,
  onChange,
  layered = false,
  disabled = false,
  onRawDirtyChange,
}: AgentConfigFieldsProps & {
  layered?: boolean;
  disabled?: boolean;
  onRawDirtyChange?: (source: string, dirty: boolean) => void;
}) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request("/agent-tools", toolCatalogSchema, { signal }),
      [],
    ),
  );
  const interrupts = config.execution.interrupt_tools ?? [];
  const relaxed = relaxedBudgetKeys.every(
    (key) => config.execution[key] === relaxedExecutionDefaults[key],
  );
  return (
    <div className="form-stack">
      <div className="toolbar">
        <Button
          disabled={disabled || relaxed}
          onClick={() => {
            if (disabled) return;
            const execution = { ...config.execution, timeout_seconds: relaxedExecutionDefaults.timeout_seconds };
            for (const key of relaxedBudgetKeys)
              if (key !== "timeout_seconds") execution[key] = relaxedExecutionDefaults[key];
            onChange({ ...config, execution });
          }}
        >
          采用宽松预算
        </Button>
        <span className="muted">
          使用新建默认预算，仅修改当前草稿；保存并发布后生效。
        </span>
      </div>
      <div className="form-grid">
        {budgets.map((budget) => (
          <Field
            key={budget.key}
            label={budget.label}
            help={
              "hint" in budget
                ? budget.hint
                : "限制单次运行的资源消耗，不改变当前身份权限。"
            }
          >
            <Input
              type="number"
              min={agentBudgetLimits.execution[budget.key].minimum}
              max={agentBudgetLimits.execution[budget.key].maximum}
              disabled={disabled}
              value={config.execution[budget.key] ?? ""}
              placeholder={budget.key === "timeout_seconds" ? "不设时限" : undefined}
              onChange={(event) =>
                onChange({
                  ...config,
                  execution: {
                    ...config.execution,
                    [budget.key]: budget.key === "timeout_seconds" && event.target.value === ""
                      ? null : Number(event.target.value),
                  },
                })
              }
            />
          </Field>
        ))}
      </div>
      <section className="agent-config-section" aria-label="人工确认策略">
        <h3>工具执行前人工确认</h3>
        <p>
          策略发布、回退、删除与所有 MCP 工具强制人工确认，不能关闭。Agent
          不能代替人工审批规则。
        </p>
        <p className="muted">
          自动计划遇到确认步骤会进入等待人工状态，不会自动批准。
        </p>
        <Loading {...query} retry={query.reload} />
        {
          <div className="agent-tool-options">
            {config.tools.builtin.map((name) => {
              const item = query.data?.items.find((tool) => tool.name === name);
              return (
                <ChoiceRow
                  key={name}
                  label={`${name}${item?.forced_interrupt ? "（强制）" : "（可选）"}`}
                  disabled={disabled || !item || item.forced_interrupt}
                  checked={item?.forced_interrupt || interrupts.includes(name)}
                  onChange={(event) =>
                    onChange({
                      ...config,
                      execution: {
                        ...config.execution,
                        interrupt_tools: event.target.checked
                          ? [...interrupts, name]
                          : interrupts.filter((value) => value !== name),
                      },
                    })
                  }
                />
              );
            })}
          </div>
        }
        {!config.tools.builtin.length && (
          <p>先在工具页签选择内置工具，再设置可选确认。</p>
        )}
      </section>
      <AgentResourcePermissions
        config={config}
        onChange={onChange}
        layered={layered}
        onRawDirtyChange={onRawDirtyChange}
        disabled={disabled}
      />
    </div>
  );
}
