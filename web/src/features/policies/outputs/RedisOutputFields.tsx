/** Redis 类型与显式字段映射，追加写入的幂等由后端固定投递协议保证。 */
import { useState } from "react";
import { Button, Field, Input, Select } from "../../../components/ui";
import {
  redisTypeSchema,
  outputTemplateSchema,
  type RedisOutput,
  type OutputValue,
} from "../../../api/resultOutputContracts";
import { OutputEditorDefaults } from "./constants";
import { OutputValueEditor } from "./OutputValueEditor";
import { usePolicyInput } from "../PolicyDraftInputs";

interface Props {
  value: RedisOutput;
  disabled: boolean;
  onChange: (value: RedisOutput) => void;
}
export function RedisOutputFields({ value, disabled, onChange }: Props) {
  const mapped = value.data_type === "hash" || value.data_type === "stream";
  return (
    <div className="form-stack">
      <div className="form-grid">
        <Field label="Redis 数据类型">
          <Select
            value={value.data_type}
            disabled={disabled}
            onChange={(event) => {
              const type = redisTypeSchema.parse(event.target.value);
              onChange({
                ...value,
                data_type: type,
                value: value.value ?? { path: "result" },
                score:
                  type === "zset"
                    ? (value.score ?? { path: "result.score" })
                    : null,
                fields:
                  type === "hash" || type === "stream"
                    ? (value.fields ?? {})
                    : {},
              });
            }}
          >
            {Object.entries(OutputEditorDefaults.types).map(([type, label]) => (
              <option key={type} value={type}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label="Redis Key 模板"
          error={
            outputTemplateSchema.safeParse(value.key_template).success
              ? undefined
              : "模板占位符须完整，使用 source、result 或 event 字段路径。"
          }
          hint="可引用 {source.customer.id}、{result.priority}、{event.run_id}；缺失字段会明确拒绝投递。"
        >
          <Input
            value={value.key_template}
            disabled={disabled}
            onChange={(event) =>
              onChange({ ...value, key_template: event.target.value })
            }
          />
        </Field>
        <Field
          label="Redis TTL（秒）"
          hint="从投递意图生成时计时；补投不会延长到期时间。"
        >
          <Input
            type="number"
            min={1}
            max={31536000}
            value={value.ttl_seconds}
            disabled={disabled}
            onChange={(event) =>
              onChange({ ...value, ttl_seconds: Number(event.target.value) })
            }
          />
        </Field>
      </div>
      <p className="muted">
        同 key：String 覆盖，Hash 合并字段，List/Stream 追加，Set
        加入成员，Sorted Set
        更新成员分数。不同运行按实际投递顺序写入，不保证业务时间先后；重试会按事件去重。
      </p>
      {mapped ? (
        <RedisFieldMappings
          key={value.data_type}
          fields={value.fields ?? {}}
          disabled={disabled}
          onChange={(fields) => onChange({ ...value, fields })}
        />
      ) : (
        <OutputValueEditor
          label={
            value.data_type === "zset" || value.data_type === "set"
              ? "成员"
              : "值"
          }
          value={value.value ?? { path: "result" }}
          disabled={disabled}
          onChange={(binding) => onChange({ ...value, value: binding })}
        />
      )}
      {value.data_type === "zset" && (
        <OutputValueEditor
          label="分数"
          value={value.score ?? { path: "result.score" }}
          disabled={disabled}
          onChange={(score) => onChange({ ...value, score })}
        />
      )}
    </div>
  );
}
function RedisFieldMappings({
  fields,
  disabled,
  onChange,
}: {
  fields: Record<string, OutputValue>;
  disabled: boolean;
  onChange: (fields: Record<string, OutputValue>) => void;
}) {
  const [name, setName] = useState("");
  usePolicyInput(Boolean(name));
  const duplicate = Object.hasOwn(fields, name);
  return (
    <div className="form-stack">
      {Object.entries(fields).map(([key, binding]) => (
        <section key={key} className="output-field">
          <div className="toolbar">
            <strong>字段：{key}</strong>
            <Button
              disabled={disabled}
              onClick={() =>
                onChange(
                  Object.fromEntries(
                    Object.entries(fields).filter(([field]) => field !== key),
                  ),
                )
              }
            >
              移除字段 {key}
            </Button>
          </div>
          <OutputValueEditor
            label={key}
            value={binding}
            disabled={disabled}
            onChange={(next) => onChange({ ...fields, [key]: next })}
          />
        </section>
      ))}
      <Field
        label="新增 Redis 字段名 / 模板"
        error={
          duplicate
            ? "字段名已存在。"
            : name && !outputTemplateSchema.safeParse(name).success
              ? "字段模板格式无效。"
              : undefined
        }
      >
        <Input
          value={name}
          disabled={disabled}
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <Button
        disabled={
          disabled || !outputTemplateSchema.safeParse(name).success || duplicate
        }
        onClick={() => {
          onChange({ ...fields, [name]: { path: "result" } });
          setName("");
        }}
      >
        添加字段映射
      </Button>
      {!Object.keys(fields).length && (
        <p role="status">Hash / Stream 至少需要一个字段映射。</p>
      )}
    </div>
  );
}
