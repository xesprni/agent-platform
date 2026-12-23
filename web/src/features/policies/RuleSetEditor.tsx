/** 在节点内编辑 ZEN 表达式，保留既有规则的命中顺序及运行配置。 */
import "./jdmSetup";
import { memo, useMemo, useRef, useLayoutEffect } from "react";
import {
  DecisionGraph,
  JdmConfigProvider,
  type DecisionTableType,
} from "@gorules/jdm-editor";
import {
  validateExpression,
  validateUnaryExpression,
} from "@gorules/zen-engine-wasm";
import { jsonObject, type JsonObject } from "../../api/contracts";
import { Button, Feedback, Field, Textarea } from "../../components/ui";
import { useJdmTheme } from "./useJdmTheme";
import {
  isSameRuleSetView,
  parseRuleSetForEditor,
  ruleSetIssueMessage,
} from "./jdmContract";

type RuleSetEditorProps = {
  rule: JsonObject;
  onChange: (rule: JsonObject) => void;
  disabled: boolean;
};

type RuleRow = DecisionTableType["rules"][number];
type RuleColumn = DecisionTableType["inputs"][number];

function withExpressionColumn(inputs: RuleColumn[]) {
  if (inputs.some((column) => !column.field)) return inputs;
  return [...inputs, { id: crypto.randomUUID(), name: "条件表达式" }];
}

function legacyComparisons(inputs: RuleColumn[], row: RuleRow) {
  return inputs.filter((column) => column.field && row[column.id]?.trim());
}

function comparisonExpression(column: RuleColumn, value: string) {
  // 只提升语义明确的数值比较，其他 ZEN 一元表达式保留字段上下文。
  const field = column.field;
  if (!field || !/^[a-zA-Z_][\w]*(?:\.[a-zA-Z_][\w]*)*$/.test(field))
    return null;
  if (!/^(?:>=|<=|>|<)\s*-?\d+(?:\.\d+)?$/.test(value.trim())) return null;
  return `${field} ${value.trim()}`;
}

/** 每个表实例独享有界语法结果，键包含一元/普通语境和未经修改的原文。卸载即释放。 */
class ExpressionChecks {
  private static readonly capacity = 500;
  private readonly cache = new Map<string, boolean>();
  readonly error = (value: string, unary = false): string | undefined => {
    if (!value.trim()) return undefined;
    const key = (unary ? "unary:" : "expression:") + value;
    let invalid = this.cache.get(key);
    if (invalid === undefined) {
      invalid = Boolean(
        unary ? validateUnaryExpression(value) : validateExpression(value),
      );
      if (this.cache.size >= ExpressionChecks.capacity) {
        const oldest = this.cache.keys().next();
        if (!oldest.done) this.cache.delete(oldest.value);
      }
      this.cache.set(key, invalid);
    }
    return invalid ? "ZEN 表达式语法有误" : undefined;
  };
}

function ExpressionRules({
  table,
  disabled,
  onChange,
}: {
  table: DecisionTableType;
  disabled: boolean;
  onChange: (content: DecisionTableType) => void;
}) {
  const { rules, inputs, outputs, hitPolicy } = table;
  const checks = useMemo(() => new ExpressionChecks(), []);
  // 行组件跨编辑复用，事件统一读取最新已提交表，不能用旧闭包覆盖邻行修改。
  const actions = useRef({ moveRule, replaceRule, removeRule });
  useLayoutEffect(() => {
    actions.current = { moveRule, replaceRule, removeRule };
  });
  function removeRule(index: number) {
    onChange({
      ...table,
      rules: rules.filter((_, position) => position !== index),
    });
  }

  function replaceRule(index: number, row: RuleRow, nextInputs = inputs) {
    onChange({
      ...table,
      inputs: nextInputs,
      rules: rules.map((previous, position) =>
        position === index ? row : previous,
      ),
    });
  }

  function addRule() {
    const nextInputs = withExpressionColumn(inputs);
    const condition = nextInputs.find((column) => !column.field);
    if (!condition) return;
    const fallback =
      hitPolicy === "first"
        ? rules.findIndex((row) =>
            inputs.every((column) => !row[column.id]?.trim()),
          )
        : -1;
    const next = [...rules];
    next.splice(fallback < 0 ? next.length : fallback, 0, {
      _id: crypto.randomUUID(),
      [condition.id]: "false",
    });
    onChange({ ...table, inputs: nextInputs, rules: next });
  }

  function moveRule(index: number, direction: -1 | 1) {
    const nextIndex = index + direction;
    if (nextIndex < 0 || nextIndex >= rules.length) return;
    const next = [...rules];
    [next[index], next[nextIndex]] = [next[nextIndex], next[index]];
    onChange({ ...table, rules: next });
  }

  return (
    <div className="node-expression-rules">
      <div className="actions">
        <Button disabled={disabled} onClick={addRule}>
          新建规则
        </Button>
        <span className="muted">
          {hitPolicy === "first"
            ? "从上到下匹配，返回第一条命中的结果"
            : "收集所有命中的结果"}
        </span>
      </div>
      {rules.length === 0 && <p className="muted">暂无规则</p>}
      {rules.map((row, index) => (
        <ExpressionRuleRow
          key={row._id}
          row={row}
          index={index}
          count={rules.length}
          inputs={inputs}
          outputs={outputs}
          disabled={disabled}
          actions={actions}
          expressionError={checks.error}
        />
      ))}
    </div>
  );
}

interface ExpressionRuleRowProps {
  row: RuleRow;
  index: number;
  count: number;
  inputs: RuleColumn[];
  outputs: DecisionTableType["outputs"];
  disabled: boolean;
  actions: React.RefObject<{
    moveRule: (index: number, direction: -1 | 1) => void;
    replaceRule: (index: number, row: RuleRow, inputs?: RuleColumn[]) => void;
    removeRule: (index: number) => void;
  }>;
  expressionError: ExpressionChecks["error"];
}
const ExpressionRuleRow = memo(
  function ExpressionRuleRow({
    row,
    index,
    count,
    inputs,
    outputs,
    disabled,
    actions,
    expressionError,
  }: ExpressionRuleRowProps) {
    const moveRule = (index: number, direction: -1 | 1) =>
      actions.current?.moveRule(index, direction);
    const replaceRule = (index: number, row: RuleRow, inputs?: RuleColumn[]) =>
      actions.current?.replaceRule(index, row, inputs);
    const removeRule = (index: number) => actions.current?.removeRule(index);
    const expressions = inputs.filter((column) => !column.field);
    const legacy = legacyComparisons(inputs, row);
    const comparisons = legacy.map((column) =>
      comparisonExpression(column, row[column.id]),
    );
    const canCombine =
      expressions.length <= 1 && comparisons.every((item) => item !== null);
    const condition = expressions[0];
    const existingCondition = condition && row[condition.id];
    const combined = [
      ...comparisons,
      ...(existingCondition?.trim() ? [existingCondition] : []),
    ];
    const conditionValue =
      combined.length > 1
        ? combined.map((item) => `(${item})`).join(" and ")
        : (combined[0] ?? existingCondition ?? "");
    return (
      <section
        className="node-expression-rule"
        aria-label={`规则 ${index + 1}`}
      >
        <div className="actions">
          <strong>规则 {index + 1}</strong>
          {!disabled && (
            <>
              <Button
                disabled={index === 0}
                onClick={() => moveRule(index, -1)}
              >
                上移
              </Button>
              <Button
                disabled={index === count - 1}
                onClick={() => moveRule(index, 1)}
              >
                下移
              </Button>
              <Button onClick={() => removeRule(index)}>移除</Button>
            </>
          )}
        </div>
        <div className="node-rule-expressions">
          <div className="node-rule-expression-group">
            {canCombine ? (
              <Field label="条件表达式" error={expressionError(conditionValue)}>
                <Textarea
                  rows={2}
                  disabled={disabled}
                  placeholder="留空时始终匹配"
                  value={conditionValue}
                  onChange={(event) => {
                    const nextInputs = withExpressionColumn(inputs);
                    const nextCondition = nextInputs.find(
                      (column) => !column.field,
                    );
                    if (!nextCondition) return;
                    const next = {
                      ...row,
                      [nextCondition.id]: event.target.value,
                    };
                    for (const column of legacy) delete next[column.id];
                    replaceRule(index, next, nextInputs);
                  }}
                />
              </Field>
            ) : (
              [...expressions, ...legacy].map((column) => (
                <Field
                  key={column.id}
                  error={expressionError(row[column.id] ?? "", !!column.field)}
                  label={
                    column.field ? `${column.field} 的条件表达式` : column.name
                  }
                >
                  <Textarea
                    rows={2}
                    disabled={disabled}
                    value={row[column.id] ?? ""}
                    onChange={(event) =>
                      replaceRule(index, {
                        ...row,
                        [column.id]: event.target.value,
                      })
                    }
                  />
                </Field>
              ))
            )}
          </div>
          {outputs.length > 0 && (
            <div className="node-rule-expression-group">
              {outputs.map((column) => (
                <Field
                  key={column.id}
                  label={`输出表达式 · ${column.field}`}
                  error={expressionError(row[column.id] ?? "")}
                >
                  <Textarea
                    rows={2}
                    disabled={disabled}
                    placeholder='例如 "REVIEW" 或 amount * 0.05'
                    value={row[column.id] ?? ""}
                    onChange={(event) =>
                      replaceRule(index, {
                        ...row,
                        [column.id]: event.target.value,
                      })
                    }
                  />
                </Field>
              ))}
            </div>
          )}
        </div>
      </section>
    );
  },
  (previous, next) =>
    previous.actions === next.actions &&
    previous.expressionError === next.expressionError &&
    previous.disabled === next.disabled &&
    previous.index === next.index &&
    previous.count === next.count &&
    isSameRuleSetView(previous.row, next.row) &&
    isSameRuleSetView(previous.inputs, next.inputs) &&
    isSameRuleSetView(previous.outputs, next.outputs),
);

export default function RuleSetEditor({
  rule,
  onChange,
  disabled,
}: RuleSetEditorProps) {
  const theme = useJdmTheme();
  const parsed = useMemo(() => parseRuleSetForEditor(rule), [rule]);
  if (!parsed.success)
    return (
      <Feedback
        placement="inline"
        error={ruleSetIssueMessage(parsed.error.issues)}
      />
    );

  const graph = parsed.data;
  const tables = graph.nodes.filter(
    (node) => node.type === "decisionTableNode",
  );

  function updateTable(id: string, content: DecisionTableType) {
    if (disabled || !Array.isArray(rule.nodes)) return;
    // ZEN 要求每条规则显式提供所有输入列。空字符串表示该列匹配任意值。
    const emptyConditions = Object.fromEntries(
      content.inputs.map((column) => [column.id, ""]),
    );
    const rules = content.rules.map((row) => ({ ...emptyConditions, ...row }));
    onChange({
      ...rule,
      nodes: rule.nodes.map((value) => {
        const raw = jsonObject.safeParse(value);
        return raw.success && raw.data.id === id
          ? {
              ...raw.data,
              content: {
                ...jsonObject.safeParse(raw.data.content).data,
                ...content,
                rules,
              },
            }
          : value;
      }),
    });
  }

  return tables.length ? (
    tables.map((table) => (
      <section key={table.id} aria-label={table.name}>
        {tables.length > 1 && <h4>{table.name}</h4>}
        <ExpressionRules
          table={table.content}
          disabled={disabled}
          onChange={(content) => updateTable(table.id, content)}
        />
      </section>
    ))
  ) : (
    <JdmConfigProvider theme={theme}>
      <div className="canvas rules-canvas" aria-label="节点规则结构">
        <DecisionGraph
          value={graph}
          disabled={disabled}
          onChange={(value) => {
            if (!disabled && !isSameRuleSetView(value, graph))
              onChange({ ...rule, ...value });
          }}
        />
      </div>
    </JdmConfigProvider>
  );
}
