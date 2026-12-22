/** 在节点内编辑 ZEN 表达式，保留既有规则的命中顺序及运行配置。 */
import "./jdmSetup";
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

function expressionError(value: string, unary = false) {
  if (!value.trim()) return undefined;
  const validate = unary ? validateUnaryExpression : validateExpression;
  return validate(value) ? "ZEN 表达式语法有误" : undefined;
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

  const expressions = inputs.filter((column) => !column.field);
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
      {rules.map((row, index) => {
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
            key={row._id}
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
                    disabled={index === rules.length - 1}
                    onClick={() => moveRule(index, 1)}
                  >
                    下移
                  </Button>
                  <Button
                    onClick={() =>
                      onChange({
                        ...table,
                        rules: rules.filter(
                          (_, position) => position !== index,
                        ),
                      })
                    }
                  >
                    移除
                  </Button>
                </>
              )}
            </div>
            <div className="node-rule-expressions">
              <div className="node-rule-expression-group">
                {canCombine ? (
                  <Field
                    label="条件表达式"
                    error={expressionError(conditionValue)}
                  >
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
                      error={expressionError(
                        row[column.id] ?? "",
                        !!column.field,
                      )}
                      label={
                        column.field
                          ? `${column.field} 的条件表达式`
                          : column.name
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
      })}
    </div>
  );
}

export default function RuleSetEditor({
  rule,
  onChange,
  disabled,
}: RuleSetEditorProps) {
  const theme = useJdmTheme();
  const parsed = parseRuleSetForEditor(rule);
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
