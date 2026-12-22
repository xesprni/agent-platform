/** 从流程已知的请求与输出中挑选字段，继续以节点 bindings 作为唯一输入。 */
import { Check, Plus } from "lucide-react";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import { Button, Field, Input, Select } from "../../../components/ui";
import { inputSources, nextInputName, sourceFields } from "./inputSources";
import { MappingEditor } from "./MappingEditor";
import "./node-input-fields.css";

interface NodeInputFieldsProps {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bindings: PolicyNode["bindings"]) => void;
}

interface FieldChoice {
  source: string;
  group: string;
  field?: string;
  label: string;
  value: string;
}

const inlineChoiceLimit = 4;

/** 请求只取已声明字段。特征节点的输入在服务端必须来自命名特征。 */
function availableFields(
  bundle: PolicyBundle,
  node: PolicyNode,
): FieldChoice[] {
  const choices: FieldChoice[] = [];
  if (node.kind !== "feature") {
    const requestFields = new Set(sourceFields(bundle.input_schema));
    for (const entry of bundle.kafka_inputs?.entries ?? []) {
      for (const field of Object.keys(entry.data)) {
        if (field && !/[.[\]]/.test(field)) requestFields.add(field);
      }
    }
    for (const field of requestFields) {
      choices.push({
        source: "request",
        group: "流程请求",
        field,
        label: field,
        value: "request." + field,
      });
    }
  }
  for (const source of inputSources(bundle, node, true)) {
    if (source.wholeOutput && node.kind === "feature") continue;
    const group =
      source.name === source.id ? source.name : source.name + " · " + source.id;
    for (const field of source.fields) {
      choices.push({
        source: source.id,
        group,
        field,
        label: field,
        value: source.root + "." + field,
      });
    }
    if (source.wholeOutput && node.kind !== "knowledge") {
      choices.push({
        source: source.id,
        group,
        label: "完整输出",
        value: source.root,
      });
    }
  }
  return choices;
}

/** 点击后立即应用到草稿，重名字段自动加来源前缀，已绑定的路径不再重复添加。 */
export function NodeInputFields({
  node,
  bundle,
  disabled,
  onChange,
}: NodeInputFieldsProps) {
  const fields = availableFields(bundle, node);
  const selected = new Set(Object.values(node.bindings));
  const queryOnly = node.kind === "knowledge";
  const options = fields.map((field) => ({
    ...field,
    keywords: field.group + " " + field.value,
    disabled: selected.has(field.value),
  }));
  function addField(choice: FieldChoice) {
    if (disabled || selected.has(choice.value)) return;
    const key = queryOnly
      ? "query"
      : nextInputName(node.bindings, choice.source, choice.field);
    onChange({ ...node.bindings, [key]: choice.value });
  }
  return (
    <div className="policy-node-bindings node-input-fields">
      {options.length > inlineChoiceLimit ? (
        <Field label={queryOnly ? "选择问题字段" : "从已有字段添加"}>
          <Select
            disabled={disabled}
            options={options}
            value=""
            searchable
            placeholder="按来源或字段名搜索"
            onChange={(event) => {
              const choice = fields.find(
                ({ value }) => value === event.target.value,
              );
              if (choice) addField(choice);
            }}
          />
        </Field>
      ) : (
        options.length > 0 && (
          <div
            className="node-input-choices"
            role="group"
            aria-label={queryOnly ? "选择问题字段" : "从已有字段添加"}
          >
            {options.map((choice) => (
              <Button
                key={choice.value}
                disabled={disabled || choice.disabled}
                aria-label={`${queryOnly ? "选择" : "添加"} ${choice.group} 的 ${choice.label}`}
                icon={
                  choice.disabled ? (
                    <Check size={13} aria-hidden />
                  ) : (
                    <Plus size={13} aria-hidden />
                  )
                }
                onClick={() => addField(choice)}
              >
                {choice.group} · {choice.label}
              </Button>
            ))}
          </div>
        )
      )}
      {queryOnly &&
      Object.keys(node.bindings).every((name) => name === "query") ? (
        <Field label="客户问题来源" hint="将此字段作为检索问题 query。">
          <Input
            disabled={disabled}
            value={node.bindings.query ?? ""}
            placeholder="request.question"
            onChange={(event) => onChange({ query: event.target.value })}
          />
        </Field>
      ) : (
        <>
          <MappingEditor
            label="输入绑定"
            value={node.bindings}
            valueLabel="来源路径"
            placeholder="request.amount 或 nodes.source.score"
            nodeInput={
              !queryOnly && node.kind !== "feature" ? "withRequest" : "manual"
            }
            suggestions={fields.map(({ value }) => value)}
            renameFields
            disabled={disabled}
            onChange={onChange}
          />
          <small className="muted">
            {queryOnly ? (
              "知识库仅接收 query，请移除其他字段。"
            ) : node.kind === "feature" ? (
              "特征输入只能引用已声明的特征字段。"
            ) : (
              <>
                同名请求直接取 <code>request.amount</code>
                。如需其他来源，添加字段后填写路径，如{" "}
                <code>nodes.source.score</code>。
              </>
            )}
          </small>
        </>
      )}
    </div>
  );
}
