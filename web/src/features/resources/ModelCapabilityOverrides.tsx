/** 模型级能力优先于连接默认值；保留被移除模型的旧覆盖，要求用户明确清理。 */
import { Checkbox, ChoiceRow } from "../../components/ui";
import type { ResourceDraft } from "./types";
import { ResourceFormLabels } from "./constants";
import { ModelContextWindowField } from "./ModelContextWindowField";
export function ModelCapabilityOverrides({
  draft,
  onChange,
}: {
  draft: ResourceDraft;
  onChange: (value: ResourceDraft["model_capabilities"]) => void;
}) {
  const identifiers = draft.identifiers
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
  const models = [
    ...new Set([...identifiers, ...Object.keys(draft.model_capabilities)]),
  ];
  return (
    <fieldset className="resource-form-wide resource-capabilities">
      <legend>按模型设置能力</legend>
      <p className="muted">
        未单独设置的模型使用默认能力。独立能力同样是管理员声明，请按服务实际支持情况核实。
      </p>
      {models.length === 0 && <p>先填写模型 ID。</p>}
      {models.map((id) => {
        const override = draft.model_capabilities[id];
        return (
          <div key={id} className="form-stack">
            <ChoiceRow
              label={`${id} · 独立能力`}
              description={
                !identifiers.includes(id)
                  ? "已移除模型，请取消覆盖。"
                  : undefined
              }
              checked={Boolean(override)}
              onChange={(event) => {
                const next = { ...draft.model_capabilities };
                if (event.target.checked) next[id] = { ...draft.capabilities };
                else delete next[id];
                onChange(next);
              }}
            />
            {override && (
              <>
                <div className="toolbar">
                  {ResourceFormLabels.capabilityOptions.map(
                    ({ key, label }) => (
                      <label key={key}>
                        <Checkbox
                          checked={override[key]}
                          onChange={(event) =>
                            onChange({
                              ...draft.model_capabilities,
                              [id]: {
                                ...override,
                                [key]: event.target.checked,
                              },
                            })
                          }
                        />
                        {label}
                      </label>
                    ),
                  )}
                </div>
                <ModelContextWindowField
                  label={`${id} · 上下文窗口（token）`}
                  value={override.context_window}
                  onChange={(value) =>
                    onChange({
                      ...draft.model_capabilities,
                      [id]: { ...override, context_window: value },
                    })
                  }
                />
              </>
            )}
          </div>
        );
      })}
    </fieldset>
  );
}
