/** 条件顺序与出口目标使用同一策略草稿；默认出口始终保留。 */
import { ArrowDown, ArrowUp } from "lucide-react";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import type { BranchConfig } from "../../../api/controlFlowContracts";
import { controlFlowDefaults } from "../../../api/generated/controlFlowDefaults";
import {
  Button,
  Field,
  IconButton,
  Input,
  Select,
} from "../../../components/ui";
import { branchCases, setBranchTarget, updateBranch } from "./draft";
import "./branching.css";

interface BranchEditorProps {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
}

export function BranchEditor({
  node,
  bundle,
  disabled,
  onChange,
}: BranchEditorProps) {
  const config = node.config.branch;
  if (!config)
    return <p role="alert">缺少条件分支配置，请在高级配置中补齐 branch。</p>;
  const update = (branch: BranchConfig) =>
    onChange(updateBranch(bundle, node, branch));
  const changeCase = (
    id: string,
    patch: Partial<BranchConfig["cases"][number]>,
  ) =>
    update({
      ...config,
      cases: config.cases.map((entry) =>
        entry.id === id ? { ...entry, ...patch } : entry,
      ),
    });
  const move = (index: number, offset: number) => {
    const next = [...config.cases];
    const moved = next.splice(index, 1)[0];
    if (!moved) return;
    next.splice(index + offset, 0, moved);
    update({ ...config, cases: next });
  };
  const targets = bundle.graph.nodes.filter(
    (item) =>
      item.id !== node.id && item.kind !== "context" && item.kind !== "output",
  );
  const targetField = (id: string, label: string) => {
    const current =
      bundle.graph.edges.find(
        (edge) => edge.source === node.id && edge.source_case === id,
      )?.target ?? "";
    return (
      <Field label={`${label} · 目标节点`}>
        <Select
          value={current}
          disabled={disabled}
          onChange={(event) =>
            onChange(setBranchTarget(bundle, node.id, id, event.target.value))
          }
        >
          <option value="">选择此路径的第一个节点</option>
          {current && !targets.some((item) => item.id === current) && (
            <option value={current}>{current}（目标需修正）</option>
          )}
          {targets.map((item) => (
            <option key={item.id} value={item.id}>
              {item.id}
            </option>
          ))}
        </Select>
      </Field>
    );
  };
  return (
    <section className="policy-branch-editor" aria-label="条件分支配置">
      <p className="muted">
        从上到下判断，走第一条命中的路径。未命中时走默认路径。
        {!targets.length && "请先在画布添加分支目标或汇合节点。"}
      </p>
      {config.cases.map((entry, index) => (
        <section
          key={entry.id}
          className="policy-branch-case"
          aria-label={`条件 ${index + 1}`}
        >
          <div className="policy-branch-case-heading">
            <strong>
              {index + 1}. {entry.label || entry.id}
            </strong>
            <div className="policy-branch-actions">
              <IconButton
                label={`上移条件 ${entry.label || entry.id}`}
                disabled={disabled || index === 0}
                onClick={() => move(index, -1)}
              >
                <ArrowUp size={14} />
              </IconButton>
              <IconButton
                label={`下移条件 ${entry.label || entry.id}`}
                disabled={disabled || index === config.cases.length - 1}
                onClick={() => move(index, 1)}
              >
                <ArrowDown size={14} />
              </IconButton>
              <Button
                disabled={disabled || config.cases.length <= 1}
                onClick={() =>
                  update({
                    ...config,
                    cases: config.cases.filter((item) => item.id !== entry.id),
                  })
                }
              >
                移除条件 {index + 1}
              </Button>
            </div>
          </div>
          <Field label={`条件 ${index + 1} · 名称`}>
            <Input
              value={entry.label}
              maxLength={controlFlowDefaults.maxLabelLength}
              disabled={disabled}
              onChange={(event) =>
                changeCase(entry.id, { label: event.target.value })
              }
            />
          </Field>
          <Field label={`条件 ${index + 1} · ZEN 表达式`}>
            <Input
              value={entry.condition}
              maxLength={controlFlowDefaults.maxConditionLength}
              disabled={disabled}
              placeholder="matched == true"
              onChange={(event) =>
                changeCase(entry.id, { condition: event.target.value })
              }
            />
          </Field>
          {targetField(entry.id, `条件 ${index + 1}`)}
        </section>
      ))}
      <Button
        disabled={
          disabled || config.cases.length >= controlFlowDefaults.maxCases
        }
        onClick={() => {
          const used = new Set(branchCases(config).map((entry) => entry.id));
          let number = 1;
          while (used.has(`case_${number}`)) number += 1;
          update({
            ...config,
            cases: [
              ...config.cases,
              { id: `case_${number}`, label: `条件 ${number}`, condition: "" },
            ],
          });
        }}
      >
        添加条件
      </Button>
      <section className="policy-branch-case" aria-label="默认分支">
        <strong>默认分支</strong>
        <Field label="默认分支 · 名称">
          <Input
            value={config.default_case.label}
            maxLength={controlFlowDefaults.maxLabelLength}
            disabled={disabled}
            onChange={(event) =>
              update({
                ...config,
                default_case: {
                  ...config.default_case,
                  label: event.target.value,
                },
              })
            }
          />
        </Field>
        {targetField(config.default_case.id, "默认分支")}
      </section>
      <p className="muted">
        需省略的查询放在路径内部。各路径通过对应的分支汇合节点形成结果；空路径可直接选择汇合节点。
      </p>
    </section>
  );
}
