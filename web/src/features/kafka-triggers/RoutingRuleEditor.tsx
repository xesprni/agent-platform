/** 可视化字段条件不执行表达式；未完成条件阻止保存和预览。 */
import { useState } from "react";
import { Button, Field, Input, Select, Toggle } from "../../components/ui";
import { RoutePresentation, type RoutingRule } from "./routingContracts";

type Operator = keyof typeof RoutePresentation.operators;
interface ConditionDraft {
  key: string;
  pointer: string;
  operator: Operator;
  text: string;
}
class ConditionInput {
  static parse(row: ConditionDraft): RoutingRule["conditions"][number] {
    if (!/^\/(?:[^~]|~[01])*$/.test(row.pointer) || row.pointer.length > 256)
      throw new Error("请填写有效 JSON Pointer，例如 /data/event_type。");
    let value:
      | string
      | number
      | boolean
      | null
      | (string | number | boolean | null)[];
    try {
      value = JSON.parse(row.text);
    } catch {
      value = row.text;
    }
    if (row.operator === "IN") {
      if (
        !Array.isArray(value) ||
        value.length < 1 ||
        value.length > 64 ||
        value.some(
          (item) =>
            item !== null &&
            !["string", "number", "boolean"].includes(typeof item),
        )
      )
        throw new Error(
          '属于集合需要 JSON 数组，例如 ["withdrawal","deposit"]。',
        );
    } else if (
      Array.isArray(value) ||
      (value !== null && typeof value === "object")
    )
      throw new Error("比较值请填写文本、数字、布尔或 null。");
    if (
      ["GT", "GTE", "LT", "LTE"].includes(row.operator) &&
      (typeof value !== "number" || !Number.isFinite(value))
    )
      throw new Error("大小比较需要填写有效数字。");
    if (row.operator === "EXISTS" && typeof value !== "boolean")
      throw new Error("请选择字段存在或不存在。");
    if (JSON.stringify(value).length > 4096) throw new Error("比较值过长。");
    return { pointer: row.pointer, operator: row.operator, value };
  }
}
export function RoutingRuleEditor({
  value,
  onChange,
  onDirtyChange,
  disabled = false,
}: {
  value: RoutingRule | null;
  onChange: (rule: RoutingRule | null) => void;
  onDirtyChange: (dirty: boolean) => void;
  disabled?: boolean;
}) {
  const [enabled, setEnabled] = useState(value !== null);
  const [mode, setMode] = useState<"ALL" | "ANY">(value?.mode ?? "ALL");
  const [rows, setRows] = useState<ConditionDraft[]>(
    () =>
      value?.conditions.map((condition, index) => ({
        key: String(index),
        pointer: condition.pointer,
        operator: condition.operator,
        text: JSON.stringify(condition.value ?? null),
      })) ?? [{ key: "initial", pointer: "", operator: "EQ", text: "" }],
  );
  const [error, setError] = useState("");
  const apply = (next: ConditionDraft[], nextMode = mode) => {
    setRows(next);
    setMode(nextMode);
    try {
      onChange({ mode: nextMode, conditions: next.map(ConditionInput.parse) });
      onDirtyChange(false);
      setError("");
    } catch (cause) {
      onDirtyChange(true);
      setError(cause instanceof Error ? cause.message : "请完成路由条件。");
    }
  };
  return (
    <section className="kafka-route-conditions" aria-label="消息匹配条件">
      <Toggle
        label="按消息字段匹配"
        checked={enabled}
        disabled={disabled}
        onCheckedChange={(checked) => {
          setEnabled(checked);
          if (checked) apply(rows);
          else {
            onChange(null);
            onDirtyChange(false);
            setError("");
          }
        }}
        description="关闭时匹配此 Topic 的所有消息；开启后只有满足条件的消息才调用本条规则的 Workflow。"
      />
      {enabled && (
        <>
          <Field label="条件组合">
            <Select
              value={mode}
              disabled={disabled}
              onChange={(event) =>
                apply(rows, event.target.value as "ALL" | "ANY")
              }
            >
              <option value="ALL">全部满足（AND）</option>
              <option value="ANY">任一满足（OR）</option>
            </Select>
          </Field>
          {rows.map((row, index) => (
            <div className="kafka-route-condition-row" key={row.key}>
              <Field label={`字段路径 ${index + 1}`}>
                <Input
                  value={row.pointer}
                  placeholder="/data/event_type"
                  maxLength={256}
                  disabled={disabled}
                  onChange={(event) =>
                    apply(
                      rows.map((item) =>
                        item.key === row.key
                          ? { ...item, pointer: event.target.value }
                          : item,
                      ),
                    )
                  }
                />
              </Field>
              <Field label={`比较方式 ${index + 1}`}>
                <Select
                  value={row.operator}
                  disabled={disabled}
                  onChange={(event) =>
                    apply(
                      rows.map((item) =>
                        item.key === row.key
                          ? {
                              ...item,
                              operator: event.target.value as Operator,
                              text:
                                event.target.value === "EXISTS"
                                  ? "true"
                                  : item.text,
                            }
                          : item,
                      ),
                    )
                  }
                >
                  {Object.entries(RoutePresentation.operators).map(
                    ([operator, label]) => (
                      <option key={operator} value={operator}>
                        {label}
                      </option>
                    ),
                  )}
                </Select>
              </Field>
              <Field
                label={`比较值 ${index + 1}`}
                hint={
                  row.operator === "EXISTS"
                    ? undefined
                    : "文本直接输入；数字、布尔使用 JSON；字符串数字加引号。"
                }
              >
                {row.operator === "EXISTS" ? (
                  <Select
                    disabled={disabled}
                    value={row.text}
                    onChange={(event) =>
                      apply(
                        rows.map((item) =>
                          item.key === row.key
                            ? { ...item, text: event.target.value }
                            : item,
                        ),
                      )
                    }
                  >
                    <option value="true">存在</option>
                    <option value="false">不存在</option>
                  </Select>
                ) : (
                  <Input
                    value={row.text}
                    maxLength={4096}
                    disabled={disabled}
                    onChange={(event) =>
                      apply(
                        rows.map((item) =>
                          item.key === row.key
                            ? { ...item, text: event.target.value }
                            : item,
                        ),
                      )
                    }
                  />
                )}
              </Field>
              <Button
                disabled={disabled || rows.length === 1}
                onClick={() =>
                  apply(rows.filter((item) => item.key !== row.key))
                }
              >
                移除条件 {index + 1}
              </Button>
            </div>
          ))}
          <Button
            disabled={disabled || rows.length >= 16}
            onClick={() =>
              apply([
                ...rows,
                {
                  key: crypto.randomUUID(),
                  pointer: "",
                  operator: "EQ",
                  text: "",
                },
              ])
            }
          >
            添加条件
          </Button>
          {error && (
            <p role="status" className="field-error">
              {error}
            </p>
          )}
        </>
      )}
    </section>
  );
}
