import { DebugOnly } from "../../../components/DebugMode";
/** LLM 卡片装配：一个策略草稿拥有节点配置和资产快照，本地状态只保存未应用选择。 */
import { useState, type ReactNode } from "react";
import { z } from "zod";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import {
  defaultLlmConfig,
  type PolicyLlmConfig,
} from "../../../api/llmContracts";
import { llmTextLimits } from "../../../api/generated/llmDefaults";
import {
  Disclosure,
  Field,
  Select,
  Textarea,
  MetadataList,
} from "../../../components/ui";
import { ResourceSnapshotContent, capabilitiesSchema } from "../../resources";
import { PolicyJsonEditor, usePolicyDraftInputs } from "../PolicyDraftInputs";
import { AssetBindingPicker } from "./AssetBindingPicker";
import { bindLlmAsset, updateLlmNode } from "./draft";
import { LlmBudgets } from "./LlmBudgets";
import { LlmToolFields } from "./LlmToolFields";
import { LlmSkillFields } from "./LlmSkillFields";
import { TaskTemplateField } from "./TaskTemplateField";
import "./llm.css";
const modelSnapshotSchema = z.object({
  model_ids: z.array(z.string()).default([]),
  capabilities: capabilitiesSchema.optional(),
  model_capabilities: z.record(z.string(), capabilitiesSchema).prefault({}),
});
export function LlmNodeEditor({
  node,
  bundle,
  disabled,
  onChange,
  inputBindings,
  preferSkill = false,
}: {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (value: PolicyBundle) => void;
  inputBindings: ReactNode;
  preferSkill?: boolean;
}) {
  const llm = node.config.llm ?? defaultLlmConfig();
  const [previousSchema, setPreviousSchema] = useState<Record<string, unknown>>(
    node.config.output_schema ?? {},
  );
  const { protect } = usePolicyDraftInputs();
  const update = (value: PolicyLlmConfig) =>
    onChange(updateLlmNode(bundle, node.id, value));
  const model = bundle.model_bindings?.[llm.model_ref];
  const modelSnapshot = modelSnapshotSchema.safeParse(model?.config);
  const modelIds = modelSnapshot.success ? modelSnapshot.data.model_ids : [];
  const capabilities = modelSnapshot.success
    ? (modelSnapshot.data.model_capabilities[llm.model_id] ??
      modelSnapshot.data.capabilities)
    : undefined;
  const modelError = !model
    ? undefined
    : !modelSnapshot.success
      ? "固定模型快照无法解析，请检查后重新绑定。"
      : !modelIds.length
        ? "这个版本没有可用模型，请更换连接或版本。"
        : llm.model_id && !modelIds.includes(llm.model_id)
          ? "此连接没有原模型，请重新选择。"
          : undefined;
  const schemaError =
    llm.output_mode === "json_schema" &&
    model &&
    llm.model_id &&
    capabilities?.structured_output !== true
      ? "该固定模型修订尚未声明支持 JSON Schema，请选择支持的模型。"
      : undefined;
  const modelPicker = (
    <AssetBindingPicker
      kind="model-connections"
      disabled={disabled}
      onApply={(binding) =>
        onChange(bindLlmAsset({ bundle, node, kind: "model", binding }))
      }
    />
  );
  return (
    <div className="policy-llm">
      <section aria-label="LLM 模型配置">
        {llm.model_ref && !model && (
          <p role="alert">找不到模型连接 {llm.model_ref}，请重新绑定。</p>
        )}
        {!model && modelPicker}
        {(model || llm.model_id) && (
          <Field
            label="模型 ID"
            error={modelError}
            hint={
              model && !llm.model_id ? "请选择本节点要使用的模型。" : undefined
            }
          >
            <Select
              searchable
              searchPlaceholder="搜索模型"
              disabled={disabled || !model}
              value={llm.model_id}
              onChange={(event) =>
                update({ ...llm, model_id: event.target.value })
              }
            >
              <option value="">选择模型 ID</option>
              {llm.model_id && !modelIds.includes(llm.model_id) && (
                <option value={llm.model_id}>
                  {llm.model_id}（不在固定修订中）
                </option>
              )}
              {modelIds.map((id) => (
                <option key={id} value={id}>
                  {id}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {model && (
          <Disclosure key={llm.model_ref} title="更换模型连接或修订" deferMount>
            {modelPicker}
          </Disclosure>
        )}
      </section>
      <LlmSkillFields
        llm={llm}
        bundle={bundle}
        preferSkill={preferSkill}
        disabled={disabled}
        update={update}
        onBind={(binding) =>
          onChange(bindLlmAsset({ bundle, node, kind: "skill", binding }))
        }
      />
      <section aria-label="LLM 提示词与输入">
        <TaskTemplateField
          value={llm.task_template}
          maxLength={llmTextLimits.task_template}
          bindings={node.bindings}
          disabled={disabled}
          onChange={(task_template) => update({ ...llm, task_template })}
        />
        {inputBindings}
        <Disclosure
          title="系统提示词（可选）"
          defaultOpen={Boolean(llm.system_prompt)}
        >
          <Field label="系统提示词">
            <Textarea
              disabled={disabled}
              rows={3}
              maxLength={llmTextLimits.system_prompt}
              value={llm.system_prompt}
              onChange={(event) =>
                update({ ...llm, system_prompt: event.target.value })
              }
            />
          </Field>
        </Disclosure>
      </section>
      <section aria-label="LLM 输出配置">
        <Field label="输出模式" error={schemaError}>
          <Select
            disabled={disabled}
            value={llm.output_mode}
            onChange={(event) => {
              const mode = event.target.value;
              if (mode !== "text" && mode !== "json_schema") return;
              protect(() => {
                if (llm.output_mode === "json_schema")
                  setPreviousSchema(node.config.output_schema ?? {});
                onChange(
                  updateLlmNode(
                    bundle,
                    node.id,
                    { ...llm, output_mode: mode },
                    mode === "text" ? {} : previousSchema,
                  ),
                );
              });
            }}
          >
            <option value="text">文本</option>
            <option value="json_schema">JSON Schema</option>
          </Select>
        </Field>
        {llm.output_mode === "text" ? (
          <p className="muted">
            后续节点可用 <code>nodes.{node.id}.text</code> 读取回复。
          </p>
        ) : (
          <PolicyJsonEditor
            label="LLM 输出 JSON Schema"
            value={node.config.output_schema ?? {}}
            disabled={disabled}
            onApply={(value) =>
              onChange(
                updateLlmNode(
                  bundle,
                  node.id,
                  llm,
                  z.record(z.string(), z.unknown()).parse(value),
                ),
              )
            }
          />
        )}
      </section>
      <Disclosure deferMount title={`工具 · ${llm.tools.builtin.length} 项`}>
        <LlmToolFields value={llm} onChange={update} disabled={disabled} />
      </Disclosure>
      <Disclosure title="调用预算与高级参数">
        <LlmBudgets value={llm} onChange={update} disabled={disabled} />
        {llm.temperature !== null && capabilities?.temperature !== true && (
          <p role="alert">
            当前模型未声明 temperature 支持，请留空或更换模型。
          </p>
        )}
        {llm.top_p !== null && capabilities?.top_p !== true && (
          <p role="alert">当前模型未声明 top_p 支持，请留空或更换模型。</p>
        )}
      </Disclosure>
      {model && (
        <Disclosure title="查看模型固定配置" keepMounted={false}>
          <MetadataList
            items={[
              { label: "固定连接", value: model.asset_id },
              {
                label: "修订",
                value: (
                  <>
                    r{model.revision}
                    <DebugOnly> · {model.digest.slice(0, 12)}</DebugOnly>
                  </>
                ),
              },
            ]}
          />
          <ResourceSnapshotContent
            kind="model-connections"
            config={model.config}
            documentKey={`model:${model.asset_id}:${model.revision}`}
          />
        </Disclosure>
      )}
    </div>
  );
}
