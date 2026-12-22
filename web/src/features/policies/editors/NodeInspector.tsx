/** 按业务节点类型装配专用编辑器；所有编辑直接汇入同一个 PolicyBundle 草稿。 */
import { useState } from "react";
import { z } from "zod";
import {
  nodeConfigSchema,
  type PolicyBundle,
  type PolicyNode,
} from "../../../api/contracts";
import {
  Button,
  Disclosure,
  Input,
  Field,
  JsonDetails,
} from "../../../components/ui";
import { KnowledgeNodeFields } from "../../knowledge/KnowledgeNodeFields";
import { WorkflowNodeEditor } from "../../workflows";
import { PolicyJsonEditor } from "../PolicyDraftInputs";
import { LlmNodeEditor } from "../llm/LlmNodeEditor";
import { BranchEditor } from "../branching/BranchEditor";
import { MergeEditor } from "../branching/MergeEditor";
import {
  NodeBasics,
  NodeSetup,
  basicStep,
  inputStep,
  executionStep,
} from "./NodeSetup";
import { NodeInputFields } from "./NodeInputFields";
import type { WorkflowNodePreset } from "../workflow/nodeCatalog";
import { FeatureContractEditor } from "./FeatureContractEditor";
import {
  inferFeatureInputs,
  reconcileFeatureNames,
} from "./featureContractDraft";
import { DataOperationEditor } from "./DataOperationEditor";
import { MappingEditor } from "./MappingEditor";
import { QualityEditor } from "./QualityEditor";
import { RuleSetNodeInspector } from "./RuleSetNodeInspector";
import { SchemaFieldsEditor } from "./SchemaFieldsEditor";

const steps = [basicStep, inputStep, executionStep];
// 汇合从路径读取数据，无需单独填写普通输入绑定。
const mergeSteps = [basicStep, { value: "execute", label: "路径映射" }];

/** 普通节点共用输入和输出编辑，规则集保留独立的编排与调试页签。 */
export function NodeInspector({
  node,
  bundle,
  disabled,
  onChange,
  onKafkaInput,
  onRenamed,
  onClose,
  preset,
}: {
  onClose?: () => void;
  preset?: WorkflowNodePreset;
  onRenamed?: (id: string) => void;
  onKafkaInput?: () => void;
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
}) {
  const update = (patch: Partial<PolicyNode>) =>
    onChange({
      ...bundle,
      graph: {
        ...bundle.graph,
        nodes: bundle.graph.nodes.map((item) =>
          item.id === node.id ? { ...item, ...patch } : item,
        ),
      },
    });
  const [tab, setTab] = useState(() =>
    preset
      ? "info"
      : ["context", "output"].includes(node.kind)
        ? "input"
        : "execute",
  );
  const preferSkill =
    node.kind === "llm" &&
    (preset === "skill" || Boolean(node.config.llm?.skills.length));
  const fields = Object.keys(node.bindings);
  const config = node.config;
  if (node.kind === "ruleset")
    return (
      <RuleSetNodeInspector
        onClose={onClose}
        node={node}
        bundle={bundle}
        disabled={disabled}
        onChange={onChange}
      />
    );
  const sourceFeatures =
    node.kind === "data"
      ? (bundle.operations[config.operation_ref ?? ""]?.features ?? {})
      : (config.features ?? {});
  const derivedOutput = {
    type: "object",
    properties: Object.fromEntries(
      Object.entries(sourceFeatures).map(([name, feature]) => [
        name,
        feature.value_schema,
      ]),
    ),
  };
  return (
    <NodeSetup
      current={tab}
      onStep={setTab}
      steps={node.kind === "merge" ? mergeSteps : steps}
      onClose={onClose}
      disabled={disabled}
    >
      <div hidden={tab !== "info"}>
        <NodeBasics
          node={node}
          bundle={bundle}
          disabled={disabled}
          onChange={onChange}
          onRenamed={onRenamed}
          preferSkill={preferSkill}
        />
      </div>
      {node.kind !== "merge" && (
        <section
          role="tabpanel"
          hidden={tab !== "input"}
          className="node-contract-section"
          aria-label={inputStep.label}
        >
          <NodeInputFields
            node={node}
            bundle={bundle}
            disabled={disabled}
            onChange={(bindings) =>
              update({
                bindings,
                config: {
                  ...config,
                  input_schema: inferFeatureInputs(bundle, node, bindings),
                },
              })
            }
          />
          {node.kind !== "list_lookup" && (
            <SchemaFieldsEditor
              label="输入字段类型（JSON）"
              value={config.input_schema ?? {}}
              disabled={disabled}
              onChange={(input_schema) =>
                update({ config: { ...config, input_schema } })
              }
            />
          )}
        </section>
      )}
      <div
        role="tabpanel"
        hidden={tab !== "execute"}
        aria-label={node.kind === "merge" ? "路径映射" : executionStep.label}
      >
        <section className="node-contract-section">
          {!["merge", "list_lookup", "data"].includes(node.kind) && (
            <div className="node-setup__inputs">
              <span>
                {fields.length
                  ? `输入字段 · ${fields.join("、")}`
                  : "未选择输入字段"}
              </span>
              <Button variant="quiet" onClick={() => setTab("input")}>
                {fields.length ? "调整输入" : "选择输入"}
              </Button>
            </div>
          )}
          {node.kind === "branch" && (
            <BranchEditor
              node={node}
              bundle={bundle}
              disabled={disabled}
              onChange={onChange}
            />
          )}
          {node.kind === "merge" && (
            <MergeEditor
              node={node}
              bundle={bundle}
              disabled={disabled}
              onChange={onChange}
            />
          )}
          {node.kind === "knowledge" && (
            <KnowledgeNodeFields
              inputConfiguredSeparately
              node={node}
              disabled={disabled}
              update={update}
            />
          )}
          {node.kind === "context" && (
            <p className="muted">
              {fields.length
                ? "已选字段会传给后续节点。"
                : "未绑定请求字段时，流程输入为空对象 {}。"}
            </p>
          )}
          {node.kind === "context" && onKafkaInput && (
            <Button onClick={onKafkaInput}>配置 Kafka 消息输入</Button>
          )}
          {node.kind === "output" && (
            <p className="muted">
              已选字段将原样返回。需要发送到外部系统时，请在画布上方配置“结果投递”。
            </p>
          )}
          {node.kind === "data" && (
            <DataOperationEditor
              node={node}
              bundle={bundle}
              disabled={disabled}
              onChange={onChange}
              inputBindings={null}
            />
          )}
          {node.kind === "list_lookup" && (
            <p role="alert">名单功能已移除。请删除此历史节点并重新连接流程。</p>
          )}
          {["tool", "agent"].includes(node.kind) && (
            <WorkflowNodeEditor
              node={node}
              bundle={bundle}
              disabled={disabled}
              onChange={onChange}
            />
          )}
          {node.kind === "llm" && (
            <LlmNodeEditor
              preferSkill={preferSkill}
              key={node.id}
              node={node}
              bundle={bundle}
              disabled={disabled}
              onChange={onChange}
              inputBindings={null}
            />
          )}
          {["feature", "aggregate"].includes(node.kind) && (
            <MappingEditor
              label="输出表达式"
              value={config.expressions ?? {}}
              valueLabel="ZEN 表达式"
              placeholder="amount * 0.1"
              disabled={disabled}
              onChange={(expressions) =>
                update({
                  config: {
                    ...config,
                    expressions,
                    ...(node.kind === "feature"
                      ? {
                          features: reconcileFeatureNames(
                            Object.keys(config.expressions ?? {}),
                            Object.keys(expressions),
                            config.features ?? {},
                          ),
                        }
                      : {}),
                  },
                })
              }
            />
          )}
          {node.kind === "feature" && (
            <FeatureContractEditor
              names={Object.keys(config.expressions ?? {})}
              value={config.features ?? {}}
              source={false}
              bindings={Object.keys(node.bindings)}
              disabled={disabled}
              onChange={(features) =>
                update({ config: { ...config, features } })
              }
            />
          )}
          {!["branch", "merge"].includes(node.kind) && (
            <Disclosure title="执行条件" defaultOpen={Boolean(config.when)}>
              <Field label="执行条件（ZEN 表达式，可空）">
                <Input
                  disabled={disabled}
                  value={config.when ?? ""}
                  placeholder="amount > 0"
                  onChange={(event) =>
                    update({
                      config: { ...config, when: event.target.value || null },
                    })
                  }
                />
              </Field>
            </Disclosure>
          )}
        </section>
        <section
          className="node-contract-section"
          aria-label="节点输出数据格式"
        >
          {!["feature", "data", "list_lookup", "llm"].includes(node.kind) && (
            <SchemaFieldsEditor
              label="输出字段类型（JSON）"
              value={config.output_schema ?? {}}
              disabled={disabled}
              onChange={(output_schema) =>
                update({ config: { ...config, output_schema } })
              }
            />
          )}

          {["data", "feature"].includes(node.kind) && (
            <JsonDetails
              title="输出 JSON Schema（按字段生成）"
              value={derivedOutput}
            />
          )}
          {node.kind === "llm" && (
            <JsonDetails
              title="预览模型输出 JSON Schema"
              value={config.output_schema ?? {}}
            />
          )}
        </section>
        {!["branch", "merge"].includes(node.kind) && (
          <QualityEditor
            liveLookup={node.kind === "list_lookup"}
            executionOnly={node.kind === "llm"}
            featureMode={["feature", "data"].includes(node.kind)}
            value={config.quality ?? {}}
            disabled={disabled}
            onChange={(quality) => update({ config: { ...config, quality } })}
          />
        )}
        <Disclosure title="高级节点配置与绑定">
          <p className="muted">
            已知字段会校验类型。未知字段会保留，但可能无法通过服务端检查。
          </p>
          <PolicyJsonEditor
            label="节点 config JSON"
            value={config}
            disabled={disabled}
            onApply={(value) =>
              update({ config: nodeConfigSchema.parse(value) })
            }
          />
          <PolicyJsonEditor
            label="节点 bindings JSON"
            value={node.bindings}
            disabled={disabled}
            onApply={(value) =>
              update({
                bindings: z.record(z.string(), z.string()).parse(value),
              })
            }
          />
        </Disclosure>
      </div>
    </NodeSetup>
  );
}
