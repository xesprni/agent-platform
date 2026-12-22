/** 资源权限单一来源；分页只改变可见目录，未知或页外授权始终保留至用户移除。 */
import { Field, Select } from "../../components/ui";
import { ResourceScopeSelector as ResourceScope } from "../resource-management";
import { AgentSelectionDrawer } from "./AgentSelectionDrawer";
import type { AgentConfigFieldsProps } from "./types";
export function AgentResourcePermissions({
  config,
  onChange,
  layered = false,
  disabled = false,
  onRawDirtyChange,
}: AgentConfigFieldsProps & {
  layered?: boolean;
  disabled?: boolean;
  onRawDirtyChange?: (source: string, dirty: boolean) => void;
}) {
  const skillScope = config.permissions.skill_scope;
  const policyScope = config.permissions.policy_scope ?? "selected";
  if (layered)
    return (
      <AgentSelectionDrawer
        title="资源权限"
        onDirtyChange={(dirty) =>
          onRawDirtyChange?.("selection-permissions", dirty)
        }
        summary={`${policyScope === "tenant" ? "策略维护为当前租户范围，历史分析" : "策略"} ${config.permissions.policy_ids.length} 项，连接资源访问 ${config.permissions.connection_ids.length} 项，Skill 管理${skillScope?.mode === "tenant" ? "为当前租户范围" : ` ${skillScope?.skill_ids.length ?? 0} 项`}。连接资源访问不等同数据库执行绑定。`}
        config={config}
        onChange={onChange}
        disabled={disabled}
      >
        {(draft, apply) => (
          <AgentResourcePermissions config={draft} onChange={apply} />
        )}
      </AgentSelectionDrawer>
    );
  return (
    <>
      <section className="agent-config-section" aria-label="策略维护范围设置">
        <Field label="策略维护范围">
          <Select
            value={policyScope}
            disabled={disabled}
            onChange={(event) => {
              const policy_scope = event.target.value;
              if (policy_scope !== "selected" && policy_scope !== "tenant")
                return;
              onChange({
                ...config,
                permissions: { ...config.permissions, policy_scope },
              });
            }}
          >
            <option value="selected">仅指定策略</option>
            <option value="tenant">当前租户全部策略（含新建）</option>
          </Select>
        </Field>
        <p className="muted">
          {policyScope === "tenant"
            ? "允许维护当前租户的策略，包括新建策略。历史分析仍只允许下方单独勾选的策略；切换范围保留这些选择。"
            : "仅可维护下方勾选的策略，空选不授权。新建策略还需明确选择当前租户范围及新建工具。"}
          每次操作仍检查当前身份权限和会话绑定。
        </p>
      </section>
      <ResourceScope
        kind="policies"
        title={policyScope === "tenant" ? "允许分析历史的策略" : undefined}
        description={
          policyScope === "tenant"
            ? "这里仅授予历史分析范围，空选不允许读取策略运行历史，不影响当前租户策略维护。"
            : undefined
        }
        disabled={disabled}
        selected={config.permissions.policy_ids}
        onChange={(policy_ids) =>
          onChange({
            ...config,
            permissions: { ...config.permissions, policy_ids },
          })
        }
      />
      <ResourceScope
        kind="connections"
        title="允许发现与访问的连接资源"
        description="勾选只授予连接发现与资源访问权限，不会创建数据库执行绑定。需要执行 SQL 时，请到“工具”页的“数据库账号执行”添加连接并固定修订。实际执行仍检查工具选择、连接状态和当前身份权限；空选不授权，分页保留已选项。"
        databaseExecutionIds={
          new Set(
            config.tools.database_connections?.map(
              (binding) => binding.connection_id,
            ),
          )
        }
        disabled={disabled}
        selected={config.permissions.connection_ids}
        onChange={(connection_ids) =>
          onChange({
            ...config,
            permissions: { ...config.permissions, connection_ids },
          })
        }
      />
      <section className="agent-config-section" aria-label="Skill 管理范围设置">
        <Field label="Skill 管理范围">
          <Select
            value={skillScope?.mode ?? "selected"}
            disabled={disabled}
            onChange={(event) => {
              const mode = event.target.value;
              if (mode !== "selected" && mode !== "tenant") return;
              onChange({
                ...config,
                permissions: {
                  ...config.permissions,
                  skill_scope: { mode, skill_ids: [] },
                },
              });
            }}
          >
            <option value="selected">仅指定 Skill</option>
            <option value="tenant">当前租户全部 Skill（含新建）</option>
          </Select>
        </Field>
        <p className="muted">
          管理授权与「技能」页的运行绑定独立，使用 Skill 不代表可编辑它。
          空选不授权；创建需要当前租户范围及新建工具。切换范围清空指定选择，修改后仍需保存并发布
          Agent 配置。
        </p>
      </section>
      {(skillScope?.mode ?? "selected") === "selected" && (
        <ResourceScope
          kind="skills"
          disabled={disabled}
          selected={skillScope?.skill_ids ?? []}
          title="允许维护的 Skill"
          description="允许读取、编辑或启停所选 Skill；具体操作还需勾选相应工具。已停用 Skill 可选择以便重新启用。"
          onChange={(skill_ids) =>
            onChange({
              ...config,
              permissions: {
                ...config.permissions,
                skill_scope: { mode: "selected", skill_ids },
              },
            })
          }
        />
      )}
    </>
  );
}
