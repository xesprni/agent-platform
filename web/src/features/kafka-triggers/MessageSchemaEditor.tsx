/** 触发器声明原始消息结构；表单只修改所选属性，保留其余 JSON Schema 约束。 */
import { useState } from "react";
import { z } from "zod";
import { kafkaInputConstraints } from "../../api/generated/kafkaInputConstraints";
import { jsonObject, type JsonObject } from "../../api/contracts";
import {
  Button,
  ChoiceRow,
  Disclosure,
  Feedback,
  Field,
  Input,
  JsonEditor,
  Select,
  Toggle,
} from "../../components/ui";
import "./message-schema.css";

const propertiesSchema = z.record(z.string(), jsonObject);
const requiredSchema = z.array(z.string());
const fieldTypes = [
  "string",
  "number",
  "integer",
  "boolean",
  "object",
  "array",
  "null",
];

export function MessageSchemaEditor({
  value,
  disabled,
  onChange,
  onDirtyChange,
}: {
  value: JsonObject | null;
  disabled: boolean;
  onChange: (value: JsonObject | null) => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const [rawDirty, setRawDirty] = useState(false);
  const [fieldDirty, setFieldDirty] = useState(false);
  const reportRaw = (dirty: boolean) => {
    setRawDirty(dirty);
    onDirtyChange(dirty || fieldDirty);
  };
  const reportField = (dirty: boolean) => {
    setFieldDirty(dirty);
    onDirtyChange(dirty || rawDirty);
  };
  return (
    <section className="message-schema-editor" aria-label="Kafka 消息结构">
      <h3>消息 Schema</h3>
      <Toggle
        label="声明消息结构并在执行前校验"
        checked={value !== null}
        disabled={disabled || rawDirty || fieldDirty}
        onCheckedChange={(enabled) =>
          onChange(
            enabled ? { type: "object", properties: {}, required: [] } : null,
          )
        }
        description="画布按这里声明的字段提供选择；校验不通过的消息会保留原文并拒绝对应 Workflow 分支。"
      />
      {value !== null && (
        <>
          <SchemaObjectEditor
            value={value}
            disabled={disabled || rawDirty}
            onChange={onChange}
            onDirtyChange={reportField}
          />
          <Disclosure title="高级消息 Schema JSON">
            <p className="muted">
              支持对象、数组、标量、可空、必填及长度/数值约束。引用、组合条件、正则和脚本不受支持，保存时由服务端校验。
            </p>
            <JsonEditor
              label="消息 Schema JSON"
              value={value}
              disabled={disabled || fieldDirty}
              onDirtyChange={reportRaw}
              onApply={(input) => {
                const schema = jsonObject.parse(input);
                if (schema.type !== "object")
                  throw new Error("消息 Schema 根类型必须为 object。");
                onChange(schema);
              }}
            />
          </Disclosure>
        </>
      )}
    </section>
  );
}

/** 属性选择仅改变编辑位置，嵌套对象与数组元素保持在同一份 Schema 中。 */
function SchemaObjectEditor({
  value,
  disabled,
  onChange,
  onDirtyChange,
}: {
  value: JsonObject;
  disabled: boolean;
  onChange: (value: JsonObject) => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const [path, setPath] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const options = objectLocations(value);
  const selected =
    options.find(
      (item) => JSON.stringify(item.path) === JSON.stringify(path),
    ) ?? options[0];
  if (!selected)
    return (
      <p className="muted">当前结构无法使用属性表单，请在高级 JSON 中调整。</p>
    );
  const properties = propertiesSchema.safeParse(
    selected.schema.properties ?? {},
  );
  const required = requiredSchema.safeParse(selected.schema.required ?? []);
  if (!properties.success || !required.success)
    return <p className="muted">属性或必填声明格式需要在高级 JSON 中修正。</p>;
  const update = (schema: JsonObject) =>
    onChange(replaceSchema(value, selected.path, schema));
  return (
    <div className="message-schema-fields">
      <Field label="编辑对象层级">
        <Select
          value={JSON.stringify(selected.path)}
          disabled={disabled || Boolean(name)}
          onChange={(event) => {
            const item = options.find(
              (option) => JSON.stringify(option.path) === event.target.value,
            );
            if (item) setPath(item.path);
          }}
        >
          {options.map((item) => (
            <option
              key={JSON.stringify(item.path)}
              value={JSON.stringify(item.path)}
            >
              {item.label}
            </option>
          ))}
        </Select>
      </Field>
      {Object.entries(properties.data).map(([key, schema]) => (
        <div className="message-schema-field" key={key}>
          <Field label={`${key} 类型`}>
            <Select
              value={
                typeof schema.type === "string"
                  ? schema.type
                  : Array.isArray(schema.type)
                    ? String(
                        schema.type.find((type) => type !== "null") ?? "null",
                      )
                    : ""
              }
              disabled={disabled}
              onChange={(event) => {
                const type = event.target.value;
                const next: JsonObject = { ...schema, type };
                if (type === "object" && !next.properties) next.properties = {};
                if (type === "array" && !next.items)
                  next.items = { type: "string" };
                update({
                  ...selected.schema,
                  properties: { ...properties.data, [key]: next },
                });
              }}
            >
              <option value="" disabled>
                未指定
              </option>
              {fieldTypes.map((type) => (
                <option key={type}>{type}</option>
              ))}
            </Select>
          </Field>
          <Field label={`${key} 说明`}>
            <Input
              value={
                typeof schema.description === "string" ? schema.description : ""
              }
              disabled={disabled}
              onChange={(event) =>
                update({
                  ...selected.schema,
                  properties: {
                    ...properties.data,
                    [key]: { ...schema, description: event.target.value },
                  },
                })
              }
            />
          </Field>
          {schema.type === "array" && (
            <Field label={`${key} 元素类型`}>
              <Select
                disabled={disabled}
                value={
                  jsonObject.safeParse(schema.items).success &&
                  typeof jsonObject.parse(schema.items).type === "string"
                    ? String(jsonObject.parse(schema.items).type)
                    : "string"
                }
                onChange={(event) =>
                  update({
                    ...selected.schema,
                    properties: {
                      ...properties.data,
                      [key]: {
                        ...schema,
                        items: {
                          ...(jsonObject.safeParse(schema.items).data ?? {}),
                          type: event.target.value,
                        },
                      },
                    },
                  })
                }
              >
                {fieldTypes.map((type) => (
                  <option key={type}>{type}</option>
                ))}
              </Select>
            </Field>
          )}
          <ChoiceRow
            label={`${key} 必填`}
            checked={required.data.includes(key)}
            disabled={disabled}
            onChange={(event) =>
              update({
                ...selected.schema,
                required: event.target.checked
                  ? [...required.data, key]
                  : required.data.filter((item) => item !== key),
              })
            }
          />
          <ChoiceRow
            label={`${key} 可空`}
            checked={Array.isArray(schema.type) && schema.type.includes("null")}
            disabled={disabled || schema.type === "null"}
            onChange={(event) => {
              const types = (
                Array.isArray(schema.type) ? schema.type : [schema.type]
              ).filter((type) => typeof type === "string" && type !== "null");
              update({
                ...selected.schema,
                properties: {
                  ...properties.data,
                  [key]: {
                    ...schema,
                    type: event.target.checked ? [...types, "null"] : types[0],
                  },
                },
              });
            }}
          />
          <Button
            disabled={disabled}
            aria-label={`移除消息字段 ${key}`}
            onClick={() => {
              const next = { ...properties.data };
              delete next[key];
              update({
                ...selected.schema,
                properties: next,
                required: required.data.filter((item) => item !== key),
              });
            }}
          >
            移除
          </Button>
        </div>
      ))}
      <div className="message-schema-add">
        <Field label="新消息字段">
          <Input
            value={name}
            disabled={disabled}
            onChange={(event) => {
              setName(event.target.value);
              onDirtyChange(Boolean(event.target.value));
            }}
          />
        </Field>
        <Button
          disabled={disabled || !name.trim()}
          onClick={() => {
            const key = name.trim();
            if (Object.hasOwn(properties.data, key)) {
              setError("该字段已存在。");
              return;
            }
            update({
              ...selected.schema,
              type: "object",
              properties: { ...properties.data, [key]: { type: "string" } },
            });
            setName("");
            onDirtyChange(false);
            setError("");
          }}
        >
          添加字段
        </Button>
      </div>
      <Feedback placement="inline" error={error} />
    </div>
  );
}

interface ObjectLocation {
  path: string[];
  label: string;
  schema: JsonObject;
}
function objectLocations(root: JsonObject): ObjectLocation[] {
  const result: ObjectLocation[] = [];
  const walk = (schema: JsonObject, path: string[], label: string) => {
    if (
      path.length > kafkaInputConstraints.maxDepth * 2 ||
      result.length >= kafkaInputConstraints.maxFields
    )
      return;
    if (
      schema.type === "object" ||
      (Array.isArray(schema.type) && schema.type.includes("object"))
    ) {
      result.push({ path, label, schema });
      const properties = propertiesSchema.safeParse(schema.properties ?? {});
      if (properties.success)
        for (const [name, child] of Object.entries(properties.data))
          walk(
            child,
            [...path, "properties", name],
            label === "消息正文" ? name : `${label}.${name}`,
          );
    }
    if (
      schema.type === "array" ||
      (Array.isArray(schema.type) && schema.type.includes("array"))
    ) {
      const item = jsonObject.safeParse(schema.items);
      if (item.success) walk(item.data, [...path, "items"], `${label}[]`);
    }
  };
  walk(root, [], "消息正文");
  return result;
}
function replaceSchema(
  root: JsonObject,
  path: string[],
  value: JsonObject,
): JsonObject {
  const [key, ...rest] = path;
  if (key === undefined) return value;
  const child = jsonObject.safeParse(root[key]);
  if (!child.success) return root;
  return { ...root, [key]: replaceSchema(child.data, rest, value) };
}
