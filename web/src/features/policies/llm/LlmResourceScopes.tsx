/** 工具资源范围与 Skill 内容绑定独立；空选不授权，切换页码不改变选择。 */
import { Field, Select, Disclosure } from "../../../components/ui";
import { ResourceScopeSelector } from "../../resource-management";
import type { PolicyLlmConfig } from "../../../api/llmContracts";
type Permissions = PolicyLlmConfig["permissions"];
export function LlmResourceScopes({
  value,
  onChange,
  disabled,
}: {
  value: Permissions;
  onChange: (value: Permissions) => void;
  disabled: boolean;
}) {
  return (
    <div>
      <p className="muted">
        工具选择与资源授权同时生效，每次执行仍验证当前身份权限。Skill
        内容绑定不会授予 Skill 管理权限。
      </p>
      <Disclosure deferMount title="策略范围">
        <Field label="策略维护范围">
          <Select
            value={value.policy_scope}
            disabled={disabled}
            onChange={(event) => {
              const policy_scope = event.target.value;
              if (policy_scope === "selected" || policy_scope === "tenant")
                onChange({ ...value, policy_scope });
            }}
          >
            <option value="selected">仅指定策略</option>
            <option value="tenant">当前租户全部策略（含新建）</option>
          </Select>
        </Field>
        <ResourceScopeSelector
          kind="policies"
          title={
            value.policy_scope === "tenant"
              ? "允许分析历史的策略"
              : "允许访问的策略"
          }
          description="历史读取只使用指定策略；切换维护范围保留历史读取选择。"
          selected={value.policy_ids}
          disabled={disabled}
          onChange={(policy_ids) => onChange({ ...value, policy_ids })}
        />
      </Disclosure>
      <Disclosure deferMount title="连接资源范围">
        <ResourceScopeSelector
          kind="connections"
          title="允许访问的连接资源"
          description="资源访问不等于数据库执行绑定。SQL 执行需在工具区另行固定连接修订。"
          selected={value.connection_ids}
          disabled={disabled}
          onChange={(connection_ids) => onChange({ ...value, connection_ids })}
        />
      </Disclosure>
      <Disclosure deferMount title="Skill 管理范围">
        <Field label="Skill 管理范围">
          <Select
            value={value.skill_scope.mode}
            disabled={disabled}
            onChange={(event) => {
              const mode = event.target.value;
              if (mode === "selected" || mode === "tenant")
                onChange({ ...value, skill_scope: { mode, skill_ids: [] } });
            }}
          >
            <option value="selected">仅指定 Skill</option>
            <option value="tenant">当前租户全部 Skill（含新建）</option>
          </Select>
        </Field>
        {value.skill_scope.mode === "selected" && (
          <ResourceScopeSelector
            kind="skills"
            selected={value.skill_scope.skill_ids}
            disabled={disabled}
            onChange={(skill_ids) =>
              onChange({
                ...value,
                skill_scope: { mode: "selected", skill_ids },
              })
            }
          />
        )}
      </Disclosure>
    </div>
  );
}
