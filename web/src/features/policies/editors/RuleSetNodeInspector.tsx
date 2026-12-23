/** 规则集节点独立配置；样例输入是已经完成映射的节点输入。 */
import { lazy, Suspense, useMemo, useState } from "react";
import { z } from "zod";
import { api, errorMessage } from "../../../api/client";
import {
  jsonObject,
  type PolicyBundle,
  type PolicyNode,
} from "../../../api/contracts";
import {
  Button,
  Disclosure,
  Feedback,
  Field,
  Textarea,
} from "../../../components/ui";
import { PolicyJsonEditor } from "../PolicyDraftInputs";
import { basicStep, inputStep, NodeSetup, NodeBasics } from "./NodeSetup";
import { RuleSetInputComposer } from "./RuleSetInputComposer";
import { inferFeatureInputs } from "./featureContractDraft";
import { ruleInputExample, ruleOutputTemplate } from "./ruleFieldTemplates";
import template from "./ruleset-template.json";

const RuleSetEditor = lazy(() => import("../RuleSetEditor"));
const tabs = [
  basicStep,
  inputStep,
  { value: "rules", label: "编写规则" },
  { value: "output", label: "输出格式" },
  { value: "simulate", label: "调试与模拟" },
];
const previewSchema = z.object({
  skipped: z.boolean(),
  result: jsonObject.nullable(),
});

export function RuleSetNodeInspector({
  onClose,
  node,
  bundle,
  disabled,
  onChange,
}: {
  onClose?: () => void;
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
}) {
  const [tab, setTab] = useState("info");
  const [previewVisited, setPreviewVisited] = useState(false);
  const [editingOutput, setEditingOutput] = useState(false);
  const { config } = node;
  const ruleRef = config.rule_ref ?? "";
  const rule = bundle.rules[ruleRef];
  const outputTemplate =
    tab === "output" &&
    Object.entries(config.output_schema ?? {}).every(
      ([key, value]) => key === "type" && value === "object",
    )
      ? ruleOutputTemplate(rule)
      : undefined;
  const update = (patch: Partial<PolicyNode["config"]>, rules = bundle.rules) =>
    onChange({
      ...bundle,
      rules,
      graph: {
        ...bundle.graph,
        nodes: bundle.graph.nodes.map((item) =>
          item.id === node.id
            ? { ...item, config: { ...config, ...patch } }
            : item,
        ),
      },
    });
  const inherited = Boolean(config.inherit_input_from);
  function composeInput(bindings: PolicyNode["bindings"]) {
    const inputNode = {
      ...node,
      config: {
        ...config,
        inherit_input_from: null,
        input_schema: inherited ? {} : config.input_schema,
      },
    };
    onChange({
      ...bundle,
      graph: {
        ...bundle.graph,
        nodes: bundle.graph.nodes.map((item) =>
          item.id === node.id
            ? {
                ...inputNode,
                bindings,
                config: {
                  ...inputNode.config,
                  input_schema: inferFeatureInputs(bundle, inputNode, bindings),
                },
              }
            : item,
        ),
      },
    });
  }
  const inputFields = [
    ...new Set([
      ...Object.keys(inherited ? {} : node.bindings),
      ...Object.keys(
        jsonObject.safeParse(config.input_schema?.properties).data ?? {},
      ),
    ]),
  ];
  const outputFields = Object.keys(
    jsonObject.safeParse(config.output_schema?.properties).data ?? {},
  );
  function saveRule(next: Record<string, unknown>) {
    const shared =
      ruleRef &&
      (bundle.graph.nodes.some(
        (item) => item.id !== node.id && item.config.rule_ref === ruleRef,
      ) ||
        Object.values(bundle.rules).some(
          (item) =>
            Array.isArray(item.nodes) &&
            item.nodes.some((value: unknown) => {
              const entry = jsonObject.safeParse(value).data;
              return (
                entry?.type === "decisionNode" &&
                jsonObject.safeParse(entry.content).data?.key === ruleRef
              );
            }),
        ));
    let name = ruleRef;
    if (!rule || shared) {
      name = `${node.id}.json`;
      for (let suffix = 2; Object.hasOwn(bundle.rules, name); suffix++)
        name = `${node.id}-${suffix}.json`;
    }
    update({ rule_ref: name }, { ...bundle.rules, [name]: next });
  }
  function createRule() {
    const columns = (fields: string[]) =>
      fields.map((field) => ({ id: crypto.randomUUID(), name: field, field }));
    const conditionId = crypto.randomUUID();
    saveRule({
      ...template,
      nodes: template.nodes.map((item) =>
        item.type === "decisionTableNode"
          ? {
              ...item,
              name: "节点规则",
              content: {
                hitPolicy: "first",
                inputs: [{ id: conditionId, name: "条件表达式" }],
                outputs: columns(
                  outputFields.length ? outputFields : ["decision"],
                ),
                rules: [{ _id: crypto.randomUUID(), [conditionId]: "false" }],
              },
            }
          : item,
      ),
    });
  }
  return (
    <NodeSetup
      steps={tabs}
      current={tab}
      onStep={(step) => {
        if (step === "simulate") setPreviewVisited(true);
        setTab(step);
      }}
      onClose={onClose}
      disabled={disabled}
      ruleset
    >
      <div hidden={tab !== "info"}>
        <NodeBasics
          node={node}
          bundle={bundle}
          disabled={disabled}
          onChange={onChange}
        />
      </div>
      <section
        role="tabpanel"
        aria-label={inputStep.label}
        hidden={tab !== "input"}
      >
        <RuleSetInputComposer
          node={node}
          bundle={bundle}
          disabled={disabled}
          onChange={composeInput}
        />
        {!inherited && (
          <Disclosure title="输入格式校验">
            <PolicyJsonEditor
              label="输入 JSON Schema"
              value={config.input_schema ?? {}}
              disabled={disabled}
              onApply={(value) =>
                update({
                  input_schema: jsonObject.parse(value),
                  inherit_input_from: null,
                })
              }
            />
          </Disclosure>
        )}
      </section>
      <section role="tabpanel" aria-label="编写规则" hidden={tab !== "rules"}>
        <div className="node-setup__inputs">
          <span>
            {inputFields.length
              ? `可用字段 · ${inputFields.join("、")}`
              : inherited
                ? "继承上游输出"
                : "未选择输入字段"}
          </span>
          <Button variant="quiet" onClick={() => setTab("input")}>
            调整输入
          </Button>
        </div>
        {tab === "rules" &&
          (rule ? (
            <Suspense fallback={<p>正在加载规则编辑器…</p>}>
              <RuleSetEditor
                key={ruleRef}
                rule={rule}
                disabled={disabled}
                onChange={saveRule}
              />
            </Suspense>
          ) : (
            <div className="node-rule-start">
              <p>每条规则包含条件和输出。按顺序匹配，返回第一条命中的结果。</p>
              <p className="muted">
                例如，当 <code>amount &gt;= 1000</code> 时，输出{" "}
                <code>"REVIEW"</code>。
              </p>
              <Button
                variant="primary"
                disabled={disabled}
                onClick={createRule}
              >
                新建规则
              </Button>
            </div>
          ))}
      </section>
      <section role="tabpanel" aria-label="输出格式" hidden={tab !== "output"}>
        <p className="muted">
          这里定义返回字段及类型，实际返回值由规则计算。无需限制格式时可直接调试。
        </p>
        {outputTemplate && !disabled && (
          <div className="node-setup__inputs">
            <span>
              规则返回 · {Object.keys(outputTemplate.properties).join("、")}
            </span>
            <Button
              disabled={editingOutput}
              onClick={() => update({ output_schema: outputTemplate })}
            >
              按规则填入字段
            </Button>
          </div>
        )}
        <PolicyJsonEditor
          label="输出 JSON Schema"
          onDirtyChange={setEditingOutput}
          applyOnChange
          value={config.output_schema ?? {}}
          disabled={disabled}
          onApply={(value) =>
            update({ output_schema: jsonObject.parse(value) })
          }
        />
      </section>
      <section
        role="tabpanel"
        aria-label="调试与模拟"
        hidden={tab !== "simulate"}
      >
        {!rule && (
          <div className="node-setup__inputs">
            <span>当前节点还没有规则。</span>
            <Button onClick={() => setTab("rules")}>前往编写规则</Button>
          </div>
        )}
        {previewVisited && (
          <RuleSetPreview
            visible={tab === "simulate"}
            inputFields={inputFields}
            node={node}
            bundle={bundle}
            disabled={disabled || !rule}
          />
        )}
      </section>
    </NodeSetup>
  );
}

function RuleSetPreview({
  visible,
  inputFields,
  node,
  bundle,
  disabled,
}: {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  inputFields: string[];
  visible: boolean;
}) {
  const [input, setInput] = useState("{\n}\n");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{
    key: string;
    value: z.infer<typeof previewSchema>;
  }>();
  const { rule_ref, input_schema, output_schema, when } = node.config;
  const settings = useMemo(
    () => ({
      rule_ref,
      rules: bundle.rules,
      input_schema,
      output_schema,
      when,
    }),
    [rule_ref, bundle.rules, input_schema, output_schema, when],
  );
  const needed = visible || Boolean(preview);
  const previewKey = useMemo(
    () => (needed ? JSON.stringify([input, settings]) : ""),
    [needed, input, settings],
  );
  async function run() {
    setError("");
    setPreview(undefined);
    let inputs;
    try {
      inputs = jsonObject.parse(JSON.parse(input));
    } catch {
      setError("请输入有效的 JSON 对象。");
      return;
    }
    setBusy(true);
    try {
      const value = await api.request("/rulesets/preview", previewSchema, {
        method: "POST",
        body: { ...settings, inputs },
      });
      setPreview({ key: previewKey, value });
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="node-setup__inputs">
        <span className="muted">
          仅运行本节点，使用模拟数据，不触发结果投递。
        </span>
        {inputFields.length > 0 && (
          <Button
            disabled={
              disabled || busy || !["", "{}"].includes(input.replace(/\s/g, ""))
            }
            onClick={() => {
              setInput(ruleInputExample(inputFields, input_schema));
              setError("");
            }}
          >
            填入输入模板
          </Button>
        )}
      </div>
      <Field
        label="模拟输入 JSON"
        hint="填写示例值后运行，查看规则返回的结果。"
      >
        <Textarea
          rows={7}
          value={input}
          onChange={(event) => {
            setInput(event.target.value);
            setError("");
          }}
        />
      </Field>
      <Button disabled={disabled || busy} onClick={() => void run()}>
        {busy ? "正在运行规则集…" : "运行规则集"}
      </Button>
      <Feedback error={error} placement="inline" />
      {preview?.key === previewKey &&
        (preview.value.skipped ? (
          <p role="status">执行条件未命中，规则集已跳过。</p>
        ) : (
          <Field label="模拟输出 JSON">
            <Textarea
              readOnly
              rows={7}
              value={JSON.stringify(preview.value.result, null, 2)}
            />
          </Field>
        ))}
    </>
  );
}
