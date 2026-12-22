/** 模型和 Agent 使用相同的局部模板语法。只插入绑定名，具体值在运行时由服务端填入。 */
import { useLayoutEffect, useRef, useState } from "react";
import type { PolicyNode } from "../../../api/contracts";
import { Field, Select, Textarea } from "../../../components/ui";
import "./llm.css";

interface TaskTemplateFieldProps {
  bindings: PolicyNode["bindings"];
  value: string;
  maxLength?: number;
  disabled: boolean;
  onChange: (value: string) => void;
}

/** 保留手写模板，支持在光标位置插入上一步绑定的输入或替换选中文字。 */
export function TaskTemplateField({
  bindings,
  value,
  maxLength,
  disabled,
  onChange,
}: TaskTemplateFieldProps) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const nextCursor = useRef<number>();
  const [error, setError] = useState("");
  const fields = Object.keys(bindings).filter(
    (key) => key !== "input" && /^[A-Za-z_][A-Za-z0-9_]*$/.test(key),
  );
  useLayoutEffect(() => {
    const cursor = nextCursor.current;
    if (cursor === undefined) return;
    nextCursor.current = undefined;
    textarea.current?.focus();
    textarea.current?.setSelectionRange(cursor, cursor);
  }, [value]);

  function insert(name: string) {
    const control = textarea.current;
    if (disabled || !control) return;
    const { selectionStart: start, selectionEnd: end } = control;
    const token = `{${name}}`;
    const next = value.slice(0, start) + token + value.slice(end);
    if (maxLength && next.length > maxLength) {
      setError(`插入后将超过 ${maxLength} 个字符，请先缩短任务模板。`);
      return;
    }
    setError("");
    if (next === value) return;
    nextCursor.current = start + token.length;
    onChange(next);
  }
  return (
    <div className="policy-task-template">
      <Field label="任务模板" error={error}>
        <Textarea
          ref={textarea}
          rows={3}
          maxLength={maxLength}
          placeholder="写明需要完成的任务，并插入输入字段"
          disabled={disabled}
          value={value}
          onChange={(event) => {
            setError("");
            onChange(event.target.value);
          }}
        />
      </Field>
      <div className="policy-task-template__tools">
        <small className="muted">
          {fields.length
            ? "{input} 代表全部输入，可插入单个字段。"
            : Object.keys(bindings).length
              ? "请用 {input} 传入全部字段。"
              : "{input} 目前为空对象。需要数据时，请在“选择输入”中添加字段。"}
        </small>
        {!disabled && (
          <Select
            aria-label="插入输入字段"
            placeholder="插入字段"
            value=""
            onChange={(event) => insert(event.target.value)}
          >
            <option value="input">全部输入 {"{input}"}</option>
            {fields.map((field) => (
              <option key={field} value={field}>{`{${field}}`}</option>
            ))}
          </Select>
        )}
      </div>
    </div>
  );
}
