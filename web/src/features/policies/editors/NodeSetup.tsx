/** 页签与前后步共用同一位置，翻页只切换可见区域，不保存或重建输入。 */
import { useLayoutEffect, useRef, type ReactNode } from "react";
import { ArrowLeft, ArrowRight } from "lucide-react";
import {
  Button,
  Disclosure,
  Field,
  Input,
  Tabs,
  Textarea,
} from "../../../components/ui";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import { NodeIdentityEditor } from "../branching/NodeIdentityEditor";
import { usePolicyDraftInputs } from "../PolicyDraftInputs";
import { workflowNodeLabel } from "../workflow/nodePresentation";
import { nodeCatalog } from "../workflow/nodeCatalog";
import "./node-setup.css";

export const basicStep = { value: "info", label: "基本信息" };
export const inputStep = { value: "input", label: "选择输入" };
export const executionStep = { value: "execute", label: "执行配置" };

export function NodeSetup({
  steps,
  current,
  onStep,
  onClose,
  disabled,
  children,
  ruleset = false,
}: {
  steps: { value: string; label: string }[];
  current: string;
  onStep: (step: string) => void;
  onClose?: () => void;
  disabled: boolean;
  children: ReactNode;
  ruleset?: boolean;
}) {
  const body = useRef<HTMLDivElement>(null);
  const { blocking } = usePolicyDraftInputs();
  const index = steps.findIndex((step) => step.value === current);
  const previous = steps[index - 1];
  const next = steps[index + 1];
  useLayoutEffect(() => {
    if (body.current) body.current.scrollTop = 0;
  }, [current]);
  const advance = (step: string) => {
    onStep(step);
    body.current?.focus({ preventScroll: true });
  };
  return (
    <div
      className={`policy-node-form node-setup${ruleset ? " ruleset-node-form" : ""}`}
    >
      <Tabs
        label={ruleset ? "规则集节点配置步骤" : "节点配置步骤"}
        items={steps}
        value={current}
        onChange={onStep}
      />
      <div
        ref={body}
        tabIndex={-1}
        className="node-setup__body"
        aria-label={steps[index]?.label}
        role="group"
      >
        {children}
      </div>
      <div className="node-setup__nav">
        {!disabled && blocking && (
          <small role="status" className="node-setup__notice">
            有未应用的输入，保存草稿前请先应用或恢复。
          </small>
        )}
        <span className="muted">
          {disabled
            ? "只读"
            : !next
              ? "更改需保存草稿"
              : `第 ${index + 1} / ${steps.length} 步`}
        </span>
        {previous && (
          <Button variant="quiet" onClick={() => advance(previous.value)}>
            <ArrowLeft size={14} aria-hidden="true" />
            上一步
          </Button>
        )}
        {next ? (
          <Button variant="primary" onClick={() => advance(next.value)}>
            下一步 · {next.label}
            <ArrowRight size={14} aria-hidden="true" />
          </Button>
        ) : (
          onClose && (
            <Button variant="primary" onClick={onClose}>
              返回画布
            </Button>
          )
        )}
      </div>
    </div>
  );
}

export function NodeBasics({
  node,
  bundle,
  disabled,
  onChange,
  onRenamed,
  preferSkill,
}: {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (next: PolicyBundle) => void;
  onRenamed?: (id: string) => void;
  preferSkill?: boolean;
}) {
  const { config, kind } = node;
  const type = preferSkill
    ? nodeCatalog.skill.name
    : workflowNodeLabel(node, bundle);
  const entry = Object.values(nodeCatalog).find((item) => item.name === type);
  const description =
    kind === "agent" ? nodeCatalog.mcp.description : entry?.description;
  const update = (patch: Partial<PolicyNode["config"]>) =>
    onChange({
      ...bundle,
      graph: {
        ...bundle.graph,
        nodes: bundle.graph.nodes.map((item) =>
          item.id === node.id
            ? { ...node, config: { ...config, ...patch } }
            : item,
        ),
      },
    });
  return (
    <section
      role="tabpanel"
      aria-label={basicStep.label}
      className="node-setup__basics"
    >
      <div className="node-setup__purpose">
        <strong>{type}</strong>
        {description && <span className="muted">{description}</span>}
      </div>
      <div className="node-setup__names">
        <Field label="节点名称" hint="选填，留空时显示节点 ID">
          <Input
            disabled={disabled}
            maxLength={100}
            placeholder="给节点起个易懂的名称"
            value={config.display_name ?? ""}
            onChange={(event) =>
              update({ display_name: event.target.value || null })
            }
          />
        </Field>
        <Field label="节点 ID" hint="系统自动生成">
          <Input readOnly value={node.id} />
        </Field>
      </div>
      <Field label="节点能力简介" hint="选填">
        <Textarea
          disabled={disabled}
          maxLength={500}
          rows={2}
          value={config.capability_description ?? ""}
          placeholder="简单说明这个节点在流程中的用途"
          onChange={(event) =>
            update({ capability_description: event.target.value || null })
          }
        />
      </Field>
      {kind !== "ruleset" && !disabled && (
        <Disclosure title="修改节点 ID">
          <NodeIdentityEditor
            node={node}
            bundle={bundle}
            disabled={disabled}
            onChange={onChange}
            onRenamed={onRenamed}
          />
        </Disclosure>
      )}
    </section>
  );
}
