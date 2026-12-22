/** 基本信息只编辑已实现字段；owner为服务端事实，默认策略只取现有授权范围。 */
import "./agent-basic.css";
import { Field, Input, Select, JsonDetails } from "../../components/ui";
import type { AgentConfig } from "./types";
import { AgentDefaultPolicyField } from "./AgentDefaultPolicyField";

interface AgentBasicFieldsProps {
  config: AgentConfig;
  ownerId?: string;
  ownerName?: string;
  visibility: "private" | "tenant";
  disabled: boolean;
  onChange: (config: AgentConfig) => void;
  onVisibilityChange: (visibility: "private" | "tenant") => void;
}
export function AgentBasicFields({
  config,
  ownerId,
  ownerName,
  visibility,
  disabled,
  onChange,
  onVisibilityChange,
}: AgentBasicFieldsProps) {
  const basic = config.basic;
  return (
    <div className="agent-basic-surface">
      <fieldset className="agent-basic-grid" disabled={disabled}>
        <legend>范围与默认上下文</legend>
        <Field label="拥有者">
          <Input
            readOnly
            value={ownerName ?? (ownerId ? "已指定账号" : "尚未提供")}
          />
        </Field>
        <Field
          label="可见范围"
          help="仅拥有者：私有使用。租户可见：其他账号仍需操作权限，不共享私人会话。收紧范围可能阻止关联计划继续派发。"
        >
          <Select
            value={visibility}
            onChange={(event) =>
              onVisibilityChange(
                event.target.value === "private" ? "private" : "tenant",
              )
            }
          >
            <option value="tenant">租户内可见</option>
            <option value="private">仅拥有者</option>
          </Select>
        </Field>
        <Field label="业务分类" help="新运行的业务分类，不授予策略或数据权限。">
          <Input
            required
            maxLength={120}
            value={basic.scenario}
            onChange={(event) =>
              onChange({
                ...config,
                basic: { ...basic, scenario: event.target.value },
              })
            }
          />
        </Field>
        <AgentDefaultPolicyField
          config={config}
          onChange={onChange}
          disabled={disabled}
        />
        <p className="muted agent-basic-wide">
          保存创建新修订，历史配置与已有运行保持不变。
        </p>
      </fieldset>
      <JsonDetails
        title="技术信息"
        value={{
          owner_id: ownerId ?? null,
          policy_scope: config.permissions.policy_scope ?? "selected",
          policy_ids: config.permissions.policy_ids,
        }}
      />
    </div>
  );
}
