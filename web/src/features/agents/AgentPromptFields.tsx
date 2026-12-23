/** 提示词采用用户值契约；示例按顺序成为本次请求的临时前缀。 */
import { useState } from "react";
import {
  Field,
  JsonEditor,
  ConfirmationDialog,
  Button,
  Checkbox,
  Select,
  Textarea,
  Panel,
  Disclosure,
} from "../../components/ui";
import { agentConfigSchema, type AgentConfig } from "./types";
class PromptFieldLimits {
  static readonly maxExamples = 8;
}
export function AgentPromptFields({
  config,
  onChange,
  onRawDirtyChange,
}: {
  config: AgentConfig;
  onChange: (config: AgentConfig) => void;
  onRawDirtyChange?: (source: string, dirty: boolean) => void;
}) {
  const [textConfirm, setTextConfirm] = useState(false);
  const prompt = config.prompt;
  const update = (next: Partial<AgentConfig["prompt"]>) =>
    onChange(
      agentConfigSchema.parse({ ...config, prompt: { ...prompt, ...next } }),
    );
  return (
    <div className="form-stack">
      <Field
        label="系统提示词"
        help="描述 Agent 的职责、语气和约束；默认提示词可直接作为起点。"
      >
        <Textarea
          rows={6}
          value={prompt.system_prompt}
          onChange={(event) => update({ system_prompt: event.target.value })}
        />
      </Field>
      <Field
        label="任务模板"
        help="使用下方允许的变量组合用户输入；修改后可直接打开提示词预览检查结果。"
      >
        <Textarea
          rows={4}
          value={prompt.task_template}
          onChange={(event) => update({ task_template: event.target.value })}
        />
      </Field>
      {
        <>
          <Field
            label="输入模式"
            help="普通对话选择文本；需要固定字段输入时使用 JSON 对象。切换不会自动转换已有示例。"
          >
            <Select
              value={prompt.input_mode}
              onChange={(event) =>
                update({
                  input_mode: event.target.value === "json" ? "json" : "text",
                })
              }
            >
              <option value="text">文本</option>
              <option value="json">JSON 对象</option>
            </Select>
          </Field>
          <p className="muted">
            切换模式会保留原 Schema
            与示例，请核对后预览；不兼容内容会被服务端拒绝。
          </p>
          <Disclosure title="可用模板变量">
            <fieldset>
              <legend>允许变量</legend>
              {(["input", "policy_id", "thread_id", "scenario"] as const).map(
                (name) => (
                  <label key={name}>
                    <Checkbox
                      checked={prompt.allowed_variables.includes(name)}
                      onChange={(event) =>
                        update({
                          allowed_variables: event.target.checked
                            ? [...prompt.allowed_variables, name]
                            : prompt.allowed_variables.filter(
                                (item) => item !== name,
                              ),
                        })
                      }
                    />
                    {`{${name}}`}
                  </label>
                ),
              )}
            </fieldset>
          </Disclosure>
          <Field
            label="输出模式"
            help="文本适合对话；结构化 JSON 适合需要固定输出字段的任务。"
          >
            <Select
              value={prompt.output_mode}
              onChange={(event) =>
                event.target.value === "text"
                  ? setTextConfirm(true)
                  : update({
                      output_mode: "json_schema",
                      output_schema: prompt.output_schema ?? { type: "object" },
                    })
              }
            >
              <option value="text">文本</option>
              <option value="json_schema">结构化 JSON</option>
            </Select>
          </Field>
          <ConfirmationDialog
            contextKey={textConfirm ? JSON.stringify(config.prompt) : ""}
            open={textConfirm}
            title="切换为文本输出"
            description="确认后清空输出 Schema；示例仍保留，请核对示例输出类型。"
            confirmLabel="切换并清空 Schema"
            onClose={() => setTextConfirm(false)}
            onConfirm={async () => {
              update({ output_mode: "text", output_schema: null });
            }}
          />
        </>
      }
      <Disclosure
        title="输入结构约束"
        description="可选。需要限定 JSON 字段或文本长度时设置。"
        defaultOpen={prompt.input_mode === "json"}
      >
        <JsonEditor
          onDirtyChange={(dirty) => onRawDirtyChange?.("input", dirty)}
          label="输入 JSON Schema"
          value={prompt.input_schema}
          onApply={(value) => update({ input_schema: value })}
        />
      </Disclosure>
      {prompt.output_mode === "json_schema" && (
        <JsonEditor
          key="output"
          onDirtyChange={(dirty) => onRawDirtyChange?.("output", dirty)}
          label="输出 JSON Schema"
          value={prompt.output_schema ?? {}}
          onApply={(value) => update({ output_schema: value })}
        />
      )}
      <Disclosure
        title={`对话示例（${prompt.examples.length} / ${PromptFieldLimits.maxExamples}）`}
        description="按顺序作为本次请求的示例前缀；不会成为历史消息。"
        defaultOpen={prompt.examples.length > 0}
      >
        <fieldset className="agent-prompt-examples">
          <legend className="sr-only">
            配置示例（最多{PromptFieldLimits.maxExamples}组）
          </legend>
          {prompt.examples.map((example, index) => (
            <Panel key={index} title={`示例 ${index + 1}`}>
              {typeof example.input === "string" ? (
                <Field label={`示例${index + 1}输入`}>
                  <Textarea
                    value={example.input}
                    onChange={(event) =>
                      update({
                        examples: prompt.examples.map((item, position) =>
                          position === index
                            ? { ...item, input: event.target.value }
                            : item,
                        ),
                      })
                    }
                  />
                </Field>
              ) : (
                <JsonEditor
                  onDirtyChange={(dirty) =>
                    onRawDirtyChange?.(`example-input-${index}`, dirty)
                  }
                  label={`示例${index + 1}输入 JSON`}
                  value={example.input}
                  onApply={(value) =>
                    update({
                      examples: prompt.examples.map((item, position) =>
                        position === index ? { ...item, input: value } : item,
                      ),
                    })
                  }
                />
              )}
              {typeof example.output === "string" ? (
                <Field label={`示例${index + 1}输出`}>
                  <Textarea
                    value={example.output}
                    onChange={(event) =>
                      update({
                        examples: prompt.examples.map((item, position) =>
                          position === index
                            ? { ...item, output: event.target.value }
                            : item,
                        ),
                      })
                    }
                  />
                </Field>
              ) : (
                <JsonEditor
                  onDirtyChange={(dirty) =>
                    onRawDirtyChange?.(`example-output-${index}`, dirty)
                  }
                  label={`示例${index + 1}输出 JSON`}
                  value={example.output}
                  onApply={(value) =>
                    update({
                      examples: prompt.examples.map((item, position) =>
                        position === index ? { ...item, output: value } : item,
                      ),
                    })
                  }
                />
              )}
              <Button
                type="button"
                onClick={() =>
                  update({
                    examples: prompt.examples.filter(
                      (_, position) => position !== index,
                    ),
                  })
                }
              >
                删除示例 {index + 1}
              </Button>
            </Panel>
          ))}
          <Button
            type="button"
            disabled={prompt.examples.length >= PromptFieldLimits.maxExamples}
            onClick={() =>
              update({
                examples: [
                  ...prompt.examples,
                  {
                    input: prompt.input_mode === "json" ? {} : "",
                    output: prompt.output_mode === "json_schema" ? {} : "",
                  },
                ],
              })
            }
          >
            添加示例
          </Button>
        </fieldset>
      </Disclosure>
    </div>
  );
}
