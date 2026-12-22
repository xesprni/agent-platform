import { usePolicyInput } from "../PolicyDraftInputs";
/** 可信时间参数映射，参数值来自服务端 as_of，不接受用户填时间常量。 */
import { useState } from "react";
import type { TemporalParameter } from "../../../api/featureContracts";
import {
  Disclosure,
  Button,
  Input,
  Select,
  Field,
} from "../../../components/ui";
export function TemporalParametersEditor({
  value,
  names,
  disabled,
  onChange,
}: {
  value: Record<string, TemporalParameter>;
  names: string[];
  disabled: boolean;
  onChange: (value: Record<string, TemporalParameter>) => void;
}) {
  const [name, setName] = useState("");
  usePolicyInput(Boolean(name));
  return (
    <div className="policy-editor-section">
      <Disclosure title="可信时间参数">
        <p className="muted">
          滚动窗口须配置起止参数，并在 SQL 使用对应占位符；HTTP
          会发送这些参数。同名普通绑定会被拒绝。
        </p>
        {Object.entries(value).map(([key, parameter]) => (
          <div key={key} className="policy-mapping-row">
            <span>{key}</span>
            <Field label={`${key} 来源特征`}>
              <Select
                disabled={disabled}
                value={parameter.feature}
                onChange={(event) =>
                  onChange({
                    ...value,
                    [key]: { ...parameter, feature: event.target.value },
                  })
                }
              >
                <option value="">选择特征</option>
                {names.map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </Select>
            </Field>
            <Field label={`${key} 时间值`}>
              <Select
                disabled={disabled}
                value={parameter.value}
                onChange={(event) => {
                  const selected = event.target.value;
                  if (
                    selected === "as_of_time" ||
                    selected === "window_start" ||
                    selected === "window_end"
                  )
                    onChange({
                      ...value,
                      [key]: { ...parameter, value: selected },
                    });
                }}
              >
                <option value="as_of_time">固定评估时间</option>
                <option value="window_start">窗口开始</option>
                <option value="window_end">窗口结束</option>
              </Select>
            </Field>
            <Button
              disabled={disabled}
              onClick={() => {
                const next = { ...value };
                delete next[key];
                onChange(next);
              }}
            >
              删除 {key}
            </Button>
          </div>
        ))}
        <div className="policy-mapping-row">
          <Field label="新时间参数名">
            <Input
              disabled={disabled}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Button
            type="button"
            disabled={
              disabled ||
              !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) ||
              Object.hasOwn(value, name)
            }
            onClick={() => {
              onChange({
                ...value,
                [name]: { feature: "", value: "as_of_time" },
              });
              setName("");
            }}
          >
            添加时间参数
          </Button>
        </div>
      </Disclosure>
    </div>
  );
}
