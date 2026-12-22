import { PolicyJsonEditor, usePolicyInput } from "../PolicyDraftInputs";
/** JSON Schema 的属性表单仅修改 properties/required；其他约束和未知关键字原样保留。 */
import { useState } from "react";
import { z } from "zod";
import { jsonObject, type JsonObject } from "../../../api/contracts";
import {
  Disclosure,
  Button,
  ChoiceRow,
  Input,
  Select,
  Field,
  Feedback,
} from "../../../components/ui";
const propertiesSchema = z.record(z.string(), jsonObject);
const requiredSchema = z.array(z.string());
export function SchemaFieldsEditor({
  label,
  value,
  onChange,
  disabled,
}: {
  label: string;
  value: JsonObject;
  onChange: (value: JsonObject) => void;
  disabled: boolean;
}) {
  const [name, setName] = useState("");
  usePolicyInput(Boolean(name));
  const [error, setError] = useState("");
  const properties = propertiesSchema.safeParse(value.properties ?? {});
  const required = requiredSchema.safeParse(value.required ?? []);
  const editable =
    properties.success &&
    required.success &&
    (!value.type || value.type === "object");
  return (
    <div className="policy-editor-section">
      <Disclosure title={label}>
        {editable ? (
          <>
            {Object.entries(properties.data).map(([key, field]) => (
              <div className="policy-schema-row" key={key}>
                <Field label={`${label} ${key} 类型`}>
                  <Select
                    disabled={disabled}
                    value={
                      typeof field.type === "string" ? field.type : "custom"
                    }
                    onChange={(event) =>
                      onChange({
                        ...value,
                        properties: {
                          ...properties.data,
                          [key]: { ...field, type: event.target.value },
                        },
                      })
                    }
                  >
                    <option value="custom" disabled>
                      高级类型 / 未指定
                    </option>
                    {[
                      "string",
                      "number",
                      "integer",
                      "boolean",
                      "object",
                      "array",
                      "null",
                    ].map((type) => (
                      <option key={type}>{type}</option>
                    ))}
                  </Select>
                </Field>
                <Field label={`${key} 单位（特征输入必填）`}>
                  <Input
                    disabled={disabled}
                    value={
                      typeof field["x-feature-unit"] === "string"
                        ? field["x-feature-unit"]
                        : ""
                    }
                    placeholder="count / CNY / 1"
                    onChange={(event) => {
                      const next = { ...field };
                      if (event.target.value)
                        next["x-feature-unit"] = event.target.value;
                      else delete next["x-feature-unit"];
                      onChange({
                        ...value,
                        properties: { ...properties.data, [key]: next },
                      });
                    }}
                  />
                </Field>
                <ChoiceRow
                  label={`${key} 接受 null`}
                  disabled={
                    disabled ||
                    !(
                      typeof field.type === "string" ||
                      Array.isArray(field.type)
                    )
                  }
                  checked={
                    Array.isArray(field.type) && field.type.includes("null")
                  }
                  onChange={(event) => {
                    const types = Array.isArray(field.type)
                      ? field.type.filter(
                          (item) => typeof item === "string" && item !== "null",
                        )
                      : typeof field.type === "string"
                        ? [field.type]
                        : [];
                    onChange({
                      ...value,
                      properties: {
                        ...properties.data,
                        [key]: {
                          ...field,
                          type: event.target.checked
                            ? [...types, "null"]
                            : types.length === 1
                              ? types[0]
                              : types,
                        },
                      },
                    });
                  }}
                />
                <ChoiceRow
                  label={`${key} 必填`}
                  disabled={disabled}
                  checked={required.data.includes(key)}
                  onChange={(event) =>
                    onChange({
                      ...value,
                      required: event.target.checked
                        ? [...required.data, key]
                        : required.data.filter((item) => item !== key),
                    })
                  }
                />
                <Button
                  type="button"
                  disabled={disabled}
                  onClick={() => {
                    const next = { ...properties.data };
                    delete next[key];
                    onChange({
                      ...value,
                      properties: next,
                      required: required.data.filter((item) => item !== key),
                    });
                  }}
                >
                  删除 {key}
                </Button>
              </div>
            ))}
            <div className="policy-mapping-row">
              <Field label={`${label}字段名`}>
                <Input
                  value={name}
                  disabled={disabled}
                  onChange={(event) => setName(event.target.value)}
                />
              </Field>
              <Button
                type="button"
                disabled={disabled || !name.trim()}
                onClick={() => {
                  const key = name.trim();
                  if (Object.hasOwn(properties.data, key)) {
                    setError("字段已存在。");
                    return;
                  }
                  onChange({
                    ...value,
                    type: "object",
                    properties: {
                      ...properties.data,
                      [key]: { type: "string" },
                    },
                  });
                  setName("");
                  setError("");
                }}
              >
                添加声明
              </Button>
            </div>
          </>
        ) : (
          <p className="muted">
            此 Schema
            含复杂属性或非对象类型，请使用下方高级编辑；原始约束会完整保留。
          </p>
        )}
        <Feedback placement="inline" error={error} />
        <Disclosure title="高级 JSON Schema">
          <PolicyJsonEditor
            label={`${label} JSON`}
            value={value}
            onApply={onChange}
            disabled={disabled}
          />
        </Disclosure>
      </Disclosure>
    </div>
  );
}
