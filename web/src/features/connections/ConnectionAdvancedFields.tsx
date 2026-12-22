/** 协议高级参数的分组表单；配置与只读详情共用同一能力目录。 */
import { ChoiceRow, Field, Input } from "../../components/ui";
import { connectionCapabilities, connectionNumberValue } from "./configuration";
import { ConnectionPresentation } from "./presentation";
import type { ConnectionConfig, ConnectionKind } from "./types";

interface ConnectionAdvancedFieldsProps {
  kind: ConnectionKind;
  value: ConnectionConfig;
  disabled: boolean;
  onChange: (value: ConnectionConfig) => void;
}

export function ConnectionAdvancedFields({
  kind,
  value,
  disabled,
  onChange,
}: ConnectionAdvancedFieldsProps) {
  const capabilities = connectionCapabilities[kind];
  return (
    <div className="connection-advanced-fields">
      <header className="connection-protocol-summary">
        <strong>
          {ConnectionPresentation.kind(kind, value.doris_version)} 高级参数
        </strong>
        <p>{capabilities.description}</p>
      </header>
      {capabilities.groups.map((group) => (
        <fieldset key={group.title} className="connection-parameter-group">
          <legend>{group.title}</legend>
          <p className="connection-parameter-description">
            {group.description}
          </p>
          <div className="connection-parameter-fields">
            {group.fields.map((field) => (
              <Field key={field.key} label={field.label} help={field.help}>
                <Input
                  type="number"
                  step={field.integer ? 1 : "any"}
                  required={!field.optional}
                  min={field.min}
                  max={field.max}
                  disabled={disabled}
                  value={connectionNumberValue(value, field)}
                  placeholder={field.optional ? "自动继承" : undefined}
                  onChange={(event) =>
                    onChange({
                      ...value,
                      [field.key]:
                        event.target.value === "" && field.optional
                          ? null
                          : Number(event.target.value),
                    })
                  }
                />
              </Field>
            ))}
          </div>
          {group.prePing && (
            <ChoiceRow
              label="借用前检测连接（pre-ping）"
              disabled={disabled}
              checked={value.pool_pre_ping ?? true}
              onChange={(event) =>
                onChange({ ...value, pool_pre_ping: event.target.checked })
              }
            />
          )}
        </fieldset>
      ))}
    </div>
  );
}
