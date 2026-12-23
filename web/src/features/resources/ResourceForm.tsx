/** 资源草稿由同一表单持有；章节只隐藏内容，不卸载秘密、能力或正文。 */
import { Button, Checkbox, Field, Input, Toggle } from "../../components/ui";
import { useEffect, useMemo, useRef, useState } from "react";
import { ModelCapabilityOverrides } from "./ModelCapabilityOverrides";
import { ModelContextWindowField } from "./ModelContextWindowField";
import { applyModelPreset, type ModelPreset } from "./modelProviders";
import { ResourceConnectionFields } from "./ResourceConnectionFields";
import { SkillPackageWorkspace } from "./SkillPackageWorkspace";
import { skillPackageProblems } from "./skillPackage";
import { ResourceFormLabels } from "./constants";
import {
  resourceDraft,
  type Asset,
  type ResourceDraft,
  type ResourceKind,
} from "./types";

export type ResourceFormSection = "basic" | "capabilities" | "content";
interface Props {
  kind: ResourceKind;
  presets?: ModelPreset[];
  initialPreset?: ModelPreset;
  asset?: Asset;
  pending: boolean;
  editable: boolean;
  onSave: (draft: ResourceDraft) => Promise<void>;
  onCancel: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  submitted?: boolean;
  section?: ResourceFormSection;
  onSectionChange?: (section: ResourceFormSection) => void;
  formId?: string;
  hideActions?: boolean;
}
export function ResourceForm({
  kind,
  presets,
  initialPreset,
  asset,
  pending,
  editable,
  onSave,
  onCancel,
  onDirtyChange,
  submitted = false,
  section,
  onSectionChange,
  formId,
  hideActions = false,
}: Props) {
  const [original] = useState(() => {
    const draft = resourceDraft(asset);
    return initialPreset ? applyModelPreset(draft, initialPreset) : draft;
  });
  const [draft, setDraft] = useState(original);
  const [validationRequested, setValidationRequested] = useState(0);
  const form = useRef<HTMLFormElement>(null);
  const originalJson = useMemo(() => JSON.stringify(original), [original]);
  const dirty = useMemo(
    () => JSON.stringify(draft) !== originalJson,
    [draft, originalJson],
  );
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange]);
  useEffect(() => {
    if (submitted) setDraft((current) => ({ ...current, secret: "" }));
  }, [submitted]);
  const update = <K extends keyof ResourceDraft>(
    key: K,
    value: ResourceDraft[K],
  ) => setDraft((previous) => ({ ...previous, [key]: value }));
  const hidden = (value: ResourceFormSection) =>
    section !== undefined && section !== value;
  return (
    <form
      ref={form}
      id={formId}
      className="form-stack resource-form"
      onInvalidCapture={(event) => {
        const first = Array.from(
          event.currentTarget.querySelectorAll<
            HTMLInputElement | HTMLTextAreaElement
          >("input, textarea"),
        ).find((control) => control.willValidate && !control.validity.valid);
        const value = first?.closest<HTMLElement>("[data-resource-section]")
          ?.dataset.resourceSection;
        if (
          value === "basic" ||
          value === "capabilities" ||
          value === "content"
        )
          onSectionChange?.(value);
      }}
      onSubmit={(event) => {
        if (event.target !== event.currentTarget) return;
        event.preventDefault();
        if (!editable || pending || submitted) return;
        // 编辑反馈可延迟，保存（含快捷键）必须同步校验本次提交的完整草稿。
        if (
          kind === "skills" &&
          skillPackageProblems(draft.skillPackage).length
        ) {
          onSectionChange?.("content");
          setValidationRequested((current) => current + 1);
          return;
        }
        void onSave(draft).catch(() => undefined);
      }}
    >
      <fieldset disabled={!editable || pending || submitted}>
        <legend className="sr-only">
          {asset
            ? `编辑修订 r${asset.revision}`
            : ResourceFormLabels.createActions[kind]}
        </legend>
        <section
          className={`resource-form-fields ${kind !== "skills" ? "resource-form-fields--connection" : ""}`}
          hidden={hidden("basic")}
          data-resource-section="basic"
          aria-label="基础信息"
        >
          <Field label="名称">
            <Input
              required
              value={draft.name}
              onChange={(event) => update("name", event.target.value)}
            />
          </Field>
          {asset && kind === "skills" && (
            <Toggle
              label="启用资源"
              checked={draft.enabled}
              onCheckedChange={(value) => update("enabled", value)}
              description="保存新修订后生效。"
            />
          )}
          {kind === "skills" ? (
            <Field label="说明">
              <Input
                value={draft.description}
                onChange={(event) => update("description", event.target.value)}
              />
            </Field>
          ) : (
            <>
              <ResourceConnectionFields
                kind={kind}
                presets={presets ?? []}
                onPreset={(preset) =>
                  setDraft((current) => applyModelPreset(current, preset))
                }
                draft={draft}
                asset={asset}
                onChange={update}
              />
              {asset && (
                <div className="resource-form-wide">
                  <Toggle
                    label="启用资源"
                    checked={draft.enabled}
                    onCheckedChange={(value) => update("enabled", value)}
                    description="保存新修订后生效。"
                  />
                </div>
              )}
            </>
          )}
        </section>
        {kind === "skills" ? (
          <section
            hidden={hidden("content")}
            data-resource-section="content"
            aria-label="正文配置"
          >
            <SkillPackageWorkspace
              value={draft.skillPackage}
              initialValue={resourceDraft(asset).skillPackage}
              documentKey={`skill:${asset?.id ?? "new"}:${asset?.revision ?? 0}`}
              readOnly={!editable || pending || submitted}
              onChange={(value) => update("skillPackage", value)}
              onSaveRequest={() => form.current?.requestSubmit()}
              validationRequested={validationRequested}
            />
          </section>
        ) : (
          <>
            {kind === "model-connections" && (
              <section
                hidden={hidden("capabilities")}
                data-resource-section="capabilities"
                className="form-stack"
                aria-label="模型能力配置"
              >
                <fieldset className="resource-capabilities">
                  <legend>默认模型能力</legend>
                  <p className="muted resource-form-wide">
                    以下为管理员声明，不是服务探测结果。请按提供方实际支持情况勾选；未知能力保持关闭，再通过明确的测试验证。
                  </p>
                  {ResourceFormLabels.capabilityOptions.map(
                    ({ key, label }) => (
                      <Checkbox
                        key={key}
                        label={label}
                        checked={draft.capabilities[key]}
                        onChange={(event) =>
                          update("capabilities", {
                            ...draft.capabilities,
                            [key]: event.target.checked,
                          })
                        }
                      />
                    ),
                  )}
                </fieldset>
                <ModelContextWindowField
                  value={draft.capabilities.context_window}
                  onChange={(value) =>
                    update("capabilities", {
                      ...draft.capabilities,
                      context_window: value,
                    })
                  }
                />
                <ModelCapabilityOverrides
                  draft={draft}
                  onChange={(value) => update("model_capabilities", value)}
                />
              </section>
            )}
          </>
        )}
      </fieldset>
      {!hideActions && (
        <div className="toolbar">
          <Button
            variant="primary"
            type="submit"
            disabled={!editable || pending || submitted}
          >
            {asset ? "保存新修订" : ResourceFormLabels.createActions[kind]}
          </Button>
          <Button onClick={onCancel} disabled={pending}>
            取消
          </Button>
        </div>
      )}
      {!editable && <p className="muted">当前账号无编辑此类资源的权限。</p>}
    </form>
  );
}
