/** 将结果路径映射为下游字段。仅建议路径和字段名，不猜测返回类型或时间口径。 */
import { useState } from "react";
import type { DataOperation } from "../../../api/contracts";
import { Button, Feedback, Field, Input } from "../../../components/ui";
import { usePolicyInput } from "../PolicyDraftInputs";
import { newFeatureDefinition } from "./FeatureContractEditor";
import { reconcileFeatureNames } from "./featureContractDraft";

interface DataOutputFieldsProps {
  operation: DataOperation;
  http: boolean;
  disabled: boolean;
  onChange: (operation: DataOperation) => void;
}

/** SQL 允许输入首行列名，完整路径及 HTTP 返回路径按原文写入。 */
export function DataOutputFields({
  operation,
  http,
  disabled,
  onChange,
}: DataOutputFieldsProps) {
  const [source, setSource] = useState("");
  const [alias, setAlias] = useState("");
  const [error, setError] = useState("");
  usePolicyInput(Boolean(source || alias));
  const outputs = operation.outputs ?? {};
  const features = operation.features ?? {};
  const field = source.trim();
  const path =
    !http &&
    field &&
    !field.includes(".") &&
    !field.includes("[") &&
    field !== "rows"
      ? `rows.0.${field}`
      : field;
  const suggested = path.split(".").at(-1) ?? "";
  const name = alias.trim() || suggested;

  function add() {
    if (!/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(name)) {
      setError(
        "请填写输出字段名，使用字母、数字和下划线，以字母或下划线开头，最多 64 个字符。",
      );
      return;
    }
    if (Object.hasOwn(outputs, name)) {
      setError("此输出字段已存在，请更换字段名或编辑已有路径。");
      return;
    }
    onChange({
      ...operation,
      outputs: { ...outputs, [name]: path },
      features: Object.hasOwn(features, name)
        ? features
        : {
            ...features,
            [name]: newFeatureDefinition(true, []),
          },
    });
    setSource("");
    setAlias("");
    setError("");
  }

  function remove(key: string) {
    const next = { ...outputs };
    delete next[key];
    onChange({
      ...operation,
      outputs: next,
      features: reconcileFeatureNames(
        Object.keys(outputs),
        Object.keys(next),
        features,
      ),
    });
  }

  return (
    <section
      className="policy-editor-section data-output-fields"
      aria-label="输出映射"
    >
      <h4>选择返回字段</h4>
      <p className="muted">
        {http
          ? "按返回 JSON 填写路径，如 data.score。顶层数组用 body.0.score。"
          : "填写列名即取第一行，如 score。其他行请填完整路径，如 rows.1.score。"}
      </p>
      {Object.entries(outputs).map(([key, value]) => (
        <div className="data-output-row" key={key}>
          <Field label={`${key} · 响应路径`}>
            <Input
              value={value}
              disabled={disabled}
              placeholder={http ? "data.score" : "rows.0.score"}
              onChange={(event) =>
                onChange({
                  ...operation,
                  outputs: { ...outputs, [key]: event.target.value },
                })
              }
            />
          </Field>
          <Button
            disabled={disabled}
            aria-label={`删除输出映射 ${key}`}
            onClick={() => remove(key)}
          >
            移除
          </Button>
        </div>
      ))}
      <div className="data-output-row">
        <Field label={http ? "返回 JSON 路径" : "列名或返回路径"}>
          <Input
            disabled={disabled}
            value={source}
            placeholder={http ? "data.score" : "score"}
            onChange={(event) => {
              setSource(event.target.value);
              setError("");
            }}
          />
        </Field>
        <Field label="输出字段名">
          <Input
            disabled={disabled}
            value={alias}
            placeholder={suggested || "默认使用原字段名"}
            onChange={(event) => {
              setAlias(event.target.value);
              setError("");
            }}
          />
        </Field>
        <Button disabled={disabled || !field} onClick={add}>
          添加字段
        </Button>
      </div>
      {field && (
        <p className="muted" aria-live="polite">
          {path} → {name}
        </p>
      )}
      <Feedback placement="inline" error={error} />
    </section>
  );
}
