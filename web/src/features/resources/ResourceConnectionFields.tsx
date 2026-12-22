/** 连接类资源的常用字段：服务地址与凭据同屏，秘密仍由父草稿单向提交。 */
import { Field, Input, Select } from "../../components/ui";
import {
  modelProtocol,
  protocolLabels,
  savedPreset,
  changedModelEndpoint,
  type ModelPreset,
} from "./modelProviders";
import { OpenRouterModelPicker } from "./OpenRouterModelPicker";
import type { Asset, ResourceDraft, ResourceKind } from "./types";

interface ResourceConnectionFieldsProps {
  kind: Exclude<ResourceKind, "skills">;
  draft: ResourceDraft;
  presets: ModelPreset[];
  onPreset: (preset: ModelPreset) => void;
  asset?: Asset;
  onChange: <Key extends keyof ResourceDraft>(
    key: Key,
    value: ResourceDraft[Key],
  ) => void;
}

export function ResourceConnectionFields({
  kind,
  draft,
  presets,
  onPreset,
  asset,
  onChange,
}: ResourceConnectionFieldsProps) {
  const model = kind === "model-connections";
  const saved = asset && savedPreset(asset, presets);
  const preset = presets.find(
    (p) => p.id === (draft.preset_id || saved?.id || "custom"),
  );
  const requiresFreshKey = model && asset && changedModelEndpoint(asset, draft);
  return (
    <>
      {model ? (
        <>
          <Field label="厂商">
            <Select
              value={preset?.id ?? draft.preset_id}
              onChange={(event) => {
                const next = presets.find((p) => p.id === event.target.value);
                if (next && next.id !== preset?.id) onPreset(next);
              }}
            >
              {!preset && (
                <option value={draft.preset_id}>
                  {draft.preset_id || "自定义连接"}
                </option>
              )}
              {presets.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="API 协议">
            <Select
              value={draft.provider}
              disabled={Boolean(preset && preset.id !== "custom")}
              onChange={(event) =>
                onChange("provider", modelProtocol.parse(event.target.value))
              }
            >
              {modelProtocol.options.map((protocol) => (
                <option key={protocol} value={protocol}>
                  {protocolLabels[protocol]}
                </option>
              ))}
            </Select>
          </Field>
        </>
      ) : (
        <Field
          label="传输协议"
          help="优先使用服务支持的 Streamable HTTP；已有 SSE 服务可继续选择 SSE。"
        >
          <Select
            value={draft.transport}
            onChange={(event) => {
              if (
                event.target.value === "sse" ||
                event.target.value === "streamable_http"
              )
                onChange("transport", event.target.value);
            }}
          >
            <option value="streamable_http">Streamable HTTP</option>
            <option value="sse">SSE</option>
          </Select>
        </Field>
      )}
      <div className="resource-form-wide">
        <Field
          label={model ? "API Base URL" : "MCP URL"}
          hint={model ? (preset?.region_hint ?? undefined) : undefined}
          help={
            model
              ? "填写模型服务给出的接口基础地址，包含所需的版本路径。"
              : "填写 MCP 服务完整接口地址，并选择服务支持的传输协议。"
          }
        >
          <Input
            type="url"
            required
            value={draft.url}
            onChange={(event) => {
              const next = event.target.value;
              onChange("url", next);
              if (!model && asset && next !== asset.url) onChange("secret", "");
            }}
          />
        </Field>
      </div>
      <Field
        label={model ? "模型 ID（逗号分隔）" : "允许工具（逗号分隔）"}
        hint={model ? preset?.model_hint : "留空撤销全部工具。"}
        help={
          model
            ? "使用服务实际支持的完整模型名称；多个名称用英文逗号分隔。登记名称不代表已验证模型能力。"
            : "填写服务实际提供的工具名称，多个名称用英文逗号分隔；不会自动授权发现到的全部工具。"
        }
      >
        <Input
          required={model}
          value={draft.identifiers}
          onChange={(event) => onChange("identifiers", event.target.value)}
        />
      </Field>
      <Field
        label={model ? "API key" : "Bearer token"}
        hint={
          requiresFreshKey
            ? "服务或协议已变更，请填写对应的新密钥。"
            : asset
              ? model
                ? "留空保留现有密钥，填写新值时轮换。"
                : draft.url !== asset.url
                  ? "服务地址已变更，旧令牌将被清除；需要认证时请重新填写。"
                  : "留空保留现有密钥，填写新值时轮换。"
              : (model ? preset?.auth_hint : undefined) ||
                "仅提交时发送，由服务端受控保存。"
        }
      >
        <Input
          type="password"
          autoComplete="new-password"
          value={draft.secret}
          onChange={(event) => onChange("secret", event.target.value)}
          required={
            model &&
            (!asset || requiresFreshKey || asset.has_credential === false)
          }
        />
      </Field>
      {model && preset?.id === "openrouter" && (
        <div className="resource-form-wide">
          <OpenRouterModelPicker
            value={draft.identifiers}
            onChange={(ids) => onChange("identifiers", ids)}
          />
        </div>
      )}
      {model && (preset?.docs_url || preset?.console_url) && (
        <div className="resource-form-wide model-provider-help">
          {preset.docs_url && (
            <a href={preset.docs_url} target="_blank" rel="noreferrer">
              {preset.name} 接入文档
            </a>
          )}
          {preset.console_url && (
            <a href={preset.console_url} target="_blank" rel="noreferrer">
              {preset.name} 控制台
            </a>
          )}
        </div>
      )}
    </>
  );
}
