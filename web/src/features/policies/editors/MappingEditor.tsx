import { usePolicyInput } from "../PolicyDraftInputs";
/** 具名映射按行编辑；新增显式命名，重复字段不覆盖既有值。 */
import { useState } from "react";
import { Button, Input, Select, Field, Feedback } from "../../../components/ui";
interface MappingEditorProps {
  label: string;
  value: Record<string, string>;
  onChange: (value: Record<string, string>) => void;
  disabled: boolean;
  valueLabel: string;
  placeholder?: string;
  suggestions?: string[];
  renameFields?: boolean;
  nodeInput?: "withRequest" | "manual";
}
export function MappingEditor({
  label,
  value,
  onChange,
  disabled,
  valueLabel,
  placeholder,
  suggestions = [],
  renameFields = false,
  nodeInput,
}: MappingEditorProps) {
  const [name, setName] = useState("");
  usePolicyInput(Boolean(name));
  const [error, setError] = useState("");
  const showTitle = !nodeInput || Object.keys(value).length > 0;
  function addField(fromRequest: boolean) {
    const key = name.trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) {
      setError("字段名须以字母或下划线开头，仅包含字母、数字和下划线。");
      return;
    }
    if (Object.hasOwn(value, key)) {
      setError("此字段已存在，请直接编辑已有行。");
      return;
    }
    onChange({ ...value, [key]: fromRequest ? `request.${key}` : "" });
    setName("");
    setError("");
  }
  return (
    <section className="policy-editor-section" aria-label={label}>
      {showTitle && <h4>{nodeInput ? "已选字段" : label}</h4>}
      {Object.entries(value).map(([key, entry]) => (
        <div key={key} className="policy-mapping-row">
          {renameFields && (
            <Field label={nodeInput ? "本节点字段" : `${key} · 目标字段`}>
              <Input
                aria-label={nodeInput ? `${key} · 目标字段` : undefined}
                disabled={disabled}
                defaultValue={key}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    event.currentTarget.blur();
                  }
                }}
                onBlur={(event) => {
                  const nextName = event.target.value.trim();
                  event.target.value = key;
                  if (nextName === key) return;
                  if (
                    !/^[A-Za-z_][A-Za-z0-9_]*$/.test(nextName) ||
                    Object.hasOwn(value, nextName)
                  ) {
                    setError("目标字段须为唯一的标识符。");
                    return;
                  }
                  setError("");
                  onChange(
                    Object.fromEntries(
                      Object.entries(value).map(([name, source]) => [
                        name === key ? nextName : name,
                        source,
                      ]),
                    ),
                  );
                }}
              />
            </Field>
          )}
          <Field label={nodeInput ? valueLabel : `${key} · ${valueLabel}`}>
            <Input
              aria-label={nodeInput ? `${key} · ${valueLabel}` : undefined}
              value={entry}
              placeholder={placeholder}
              disabled={disabled}
              onChange={(event) =>
                onChange({ ...value, [key]: event.target.value })
              }
            />
          </Field>
          {suggestions.length > 0 && (
            <Field label={nodeInput ? "切换来源" : `${key} · 来源快捷选择`}>
              <Select
                aria-label={nodeInput ? `${key} · 来源快捷选择` : undefined}
                searchable={Boolean(nodeInput)}
                disabled={disabled}
                value=""
                onChange={(event) =>
                  onChange({ ...value, [key]: event.target.value })
                }
              >
                <option value="">选择来源</option>
                {suggestions.map((path) => (
                  <option key={path}>{path}</option>
                ))}
              </Select>
            </Field>
          )}
          <Button
            type="button"
            variant={nodeInput ? "quiet" : "secondary"}
            disabled={disabled}
            aria-label={`删除${label} ${key}`}
            onClick={() => {
              const next = { ...value };
              delete next[key];
              onChange(next);
            }}
          >
            移除
          </Button>
        </div>
      ))}
      {!nodeInput && !Object.keys(value).length && (
        <p className="muted">尚未配置{label}。</p>
      )}
      <div className="policy-mapping-row">
        <Field label={nodeInput ? "新字段名" : `${label}新字段`}>
          <Input
            aria-label={nodeInput ? `${label}新字段` : undefined}
            disabled={disabled}
            value={name}
            placeholder={nodeInput ? "如 amount" : "field_name"}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        {nodeInput === "withRequest" && (
          <Button
            disabled={disabled || !name.trim()}
            onClick={() => addField(true)}
          >
            绑定同名请求
          </Button>
        )}
        <Button
          type="button"
          disabled={disabled || !name.trim()}
          onClick={() => addField(false)}
        >
          添加字段
        </Button>
      </div>
      <Feedback placement="inline" error={error} />
    </section>
  );
}
