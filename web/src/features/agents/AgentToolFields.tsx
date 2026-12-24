/** 内置工具由服务端注册表驱动，移除工具与对应中断策略作为同一次本地修改。 */
import { useCallback, useState } from "react";
import { api } from "../../api/client";
import {
  Button,
  ConfirmationDialog,
  Loading,
  ChoiceRow,
  Disclosure,
  Field,
  Feedback,
  Input,
  Select,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import {
  AgentToolFamilies,
  toolCatalogSchema,
  toolFamilySchema,
} from "./toolContracts";
import { AgentSelectionDrawer } from "./AgentSelectionDrawer";
import { MCPBindings } from "./MCPBindings";
import { KnowledgeBindings } from "./KnowledgeBindings";
import { databaseBindingsSchema } from "./databaseContracts";
import { DatabaseBindings } from "./DatabaseBindings";
import { DorisBindings } from "./DorisBindings";
import type { AgentConfigFieldsProps } from "./types";
import { agentToolLimits } from "../../api/generated/agentToolLimits";
import { agentCreationTools } from "../../api/generated/agentCreationTools";
export function AgentToolFields({
  config,
  onChange,
  disabled = false,
  layered = false,
  onRawDirtyChange,
}: AgentConfigFieldsProps & {
  disabled?: boolean;
  layered?: boolean;
  onRawDirtyChange?: (source: string, dirty: boolean) => void;
}) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request("/agent-tools", toolCatalogSchema, { signal }),
      [],
    ),
  );
  const [removing, setRemoving] = useState<string[] | null>(null);
  const [search, setSearch] = useState("");
  const [family, setFamily] = useState("");
  const remove = (names: readonly string[]) => {
    const targets = new Set(names);
    onChange({
      ...config,
      tools: {
        ...config.tools,
        builtin: [...new Set(config.tools.builtin)].filter(
          (value) => !targets.has(value),
        ),
      },
      execution: config.execution.interrupt_tools
        ? {
            ...config.execution,
            interrupt_tools: config.execution.interrupt_tools.filter(
              (value) => !targets.has(value),
            ),
          }
        : config.execution,
    });
  };
  const requestRemove = (names: string[]) => {
    if (disabled || !names.length) return;
    if (config.execution.interrupt_tools?.some((name) => names.includes(name)))
      setRemoving(names);
    else remove(names);
  };
  const toggle = (name: string, checked: boolean) => {
    if (disabled) return;
    if (!checked) {
      requestRemove([name]);
      return;
    }
    if (
      query.loading ||
      query.error ||
      !query.data?.items.some((item) => item.name === name && item.available)
    )
      return;
    const next = [...new Set([...config.tools.builtin, name])];
    if (next.length > agentToolLimits.maxBuiltins) return;
    onChange({ ...config, tools: { ...config.tools, builtin: next } });
  };
  const known = new Set(query.data?.items.map((item) => item.name));
  const selected = new Set(config.tools.builtin);
  // agent-tools是完整的非分页注册目录；全选不使用受分类/搜索影响的可见子集。
  const allAvailable =
    query.data?.items
      .filter((item) => item.available)
      .map((item) => item.name) ?? [];
  const allSelected = [...new Set([...config.tools.builtin, ...allAvailable])];
  const catalogReady = Boolean(query.data) && !query.loading && !query.error;
  const exceedsLimit = allSelected.length > agentToolLimits.maxBuiltins;
  const selectAll = () => {
    if (disabled || !catalogReady || !allAvailable.length || exceedsLimit)
      return;
    onChange({ ...config, tools: { ...config.tools, builtin: allSelected } });
  };
  const searchText = search.trim().toLocaleLowerCase();
  const visibleTools = query.data?.items.filter(
    (item) =>
      (!family || item.family === family) &&
      (!searchText ||
        `${item.name} ${item.description}`
          .toLocaleLowerCase()
          .includes(searchText)),
  );
  return (
    <div className="form-stack">
      <section className="agent-config-section" aria-label="内置工具目录">
        <h3>内置工具</h3>
        <p className="muted">
          工具能力取Agent
          配置与当前身份权限的交集。登记工具的参数契约由服务端统一维护。
        </p>
        <div className="form-grid">
          <Field label="搜索内置工具">
            <Input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </Field>
          <Field label="工具类别">
            <Select
              value={family}
              onChange={(event) => setFamily(event.target.value)}
            >
              <option value="">全部类别</option>
              {toolFamilySchema.options.map((value) => (
                <option key={value} value={value}>
                  {AgentToolFamilies.labels[value]}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Loading {...query} retry={query.reload} />
        <div className="toolbar" role="group" aria-label="内置工具批量选择">
          <Button
            disabled={
              disabled ||
              !catalogReady ||
              !allAvailable.length ||
              exceedsLimit ||
              allAvailable.every((name) => selected.has(name))
            }
            onClick={selectAll}
          >
            全选可用工具
          </Button>
          <Button
            disabled={
              disabled ||
              !catalogReady ||
              !config.tools.builtin.some((name) => known.has(name))
            }
            onClick={() => {
              if (catalogReady)
                requestRemove([...selected].filter((name) => known.has(name)));
            }}
          >
            清空目录内选择
          </Button>
        </div>
        <p className="muted">
          全选覆盖完整目录，不受筛选影响；保留目录外已选项，最多选择{" "}
          {agentToolLimits.maxBuiltins} 项。
        </p>
        {selected.has(agentCreationTools.policy) &&
          config.permissions.policy_scope !== "tenant" && (
            <Feedback
              placement="inline"
              error={`已选择新建策略工具 ${agentCreationTools.policy}。发布前请在「执行与权限 → 资源权限」将「策略维护范围」设为「当前租户全部策略（含新建）」；也可以取消此工具。工具选择不会自动扩大资源授权。`}
            />
          )}
        {selected.has(agentCreationTools.skill) &&
          config.permissions.skill_scope?.mode !== "tenant" && (
            <Feedback
              placement="inline"
              error={`已选择新建 Skill 工具 ${agentCreationTools.skill}。发布前请在「执行与权限 → 资源权限」将「Skill 管理范围」设为当前租户；也可以取消此工具。使用技能的绑定不会授予管理权限。`}
            />
          )}
        {exceedsLimit && (
          <p role="status">
            保留已有选择后，全选会超过 {agentToolLimits.maxBuiltins}{" "}
            项上限；请先移除部分选择。
          </p>
        )}

        {query.data && (
          <p className="muted">
            显示 {visibleTools?.length ?? 0} / {query.data.items.length}{" "}
            项，已选择 {selected.size} 项。筛选不改变已选工具。
          </p>
        )}
        <div className="agent-tool-options">
          {visibleTools?.map((item) => (
            <ChoiceRow
              key={item.name}
              label={
                <>
                  <code>{item.name}</code>
                  {item.forced_interrupt ? " · 必须人工确认" : ""}
                </>
              }
              description={
                <>
                  {item.description}
                  {item.side_effect ? " · 会修改数据或配置" : ""}
                  {!item.available
                    ? ` · 当前身份无权使用，所需权限：${item.required_permissions.join("、")}`
                    : ""}
                </>
              }
              checked={config.tools.builtin.includes(item.name)}
              disabled={
                disabled ||
                (!config.tools.builtin.includes(item.name) &&
                  (!catalogReady ||
                    !item.available ||
                    selected.size >= agentToolLimits.maxBuiltins))
              }
              onChange={(event) => toggle(item.name, event.target.checked)}
            />
          ))}
        </div>
        {query.data && visibleTools?.length === 0 && (
          <p className="muted">没有匹配的内置工具。</p>
        )}
        {[...selected]
          .filter((name) => !known.has(name))
          .map((name) => (
            <ChoiceRow
              key={name}
              label={`${name}（已选择，当前目录不可用）`}
              checked
              disabled={disabled}
              onChange={() => toggle(name, false)}
            />
          ))}
      </section>
      <Disclosure title="知识库绑定" deferMount description={`已绑定 ${config.tools.knowledge_base_ids?.length ?? 0} 个库`}>
        <KnowledgeBindings config={config} onChange={onChange} disabled={disabled} />
      </Disclosure>
      {layered ? (
        <>
          <AgentSelectionDrawer
            title="MCP 绑定"
            onDirtyChange={(dirty) =>
              onRawDirtyChange?.("selection-mcp", dirty)
            }
            summary={`已绑定 ${config.tools.mcp_connections.length} 项自定义连接。默认连接无需手动绑定。`}
            config={config}
            onChange={onChange}
            disabled={disabled}
          >
            {(draft, apply) => <MCPBindings config={draft} onChange={apply} />}
          </AgentSelectionDrawer>
          <AgentSelectionDrawer
            title="数据库账号执行"
            validate={(draft) =>
              databaseBindingsSchema.safeParse(
                draft.tools.database_connections ?? [],
              ).success
                ? undefined
                : "请核对数据库绑定：固定修订须为正整数，返回行数为1–1000，执行超时为1–30000毫秒，最多10个连接。"
            }
            onDirtyChange={(dirty) =>
              onRawDirtyChange?.("selection-database", dirty)
            }
            summary={`已绑定 ${config.tools.database_connections?.length ?? 0} 项。按账号权限执行，固定连接修订和资源预算。`}
            config={config}
            onChange={onChange}
            disabled={disabled}
          >
            {(draft, apply) => (
              <DatabaseBindings config={draft} onChange={apply} />
            )}
          </AgentSelectionDrawer>
          {!!config.tools.doris_connections.length && (
            <AgentSelectionDrawer
              title="历史 Doris 只读绑定"
              onDirtyChange={(dirty) =>
                onRawDirtyChange?.("selection-doris", dirty)
              }
              summary="旧绑定保留原只读、库表列授权；不会自动转换为账号执行。"
              config={config}
              onChange={onChange}
              disabled={disabled}
            >
              {(draft, apply) => (
                <DorisBindings
                  config={draft}
                  onChange={apply}
                  allowAdd={false}
                />
              )}
            </AgentSelectionDrawer>
          )}
        </>
      ) : (
        <>
          <MCPBindings config={config} onChange={onChange} />
          <DatabaseBindings config={config} onChange={onChange} />
          {!!config.tools.doris_connections.length && (
            <Disclosure title="历史 Doris 只读绑定">
              <DorisBindings
                config={config}
                onChange={onChange}
                allowAdd={false}
              />
            </Disclosure>
          )}
        </>
      )}
      <ConfirmationDialog
        open={removing !== null}
        contextKey={
          removing !== null ? `${JSON.stringify(config)}:${disabled}` : ""
        }
        title="移除工具及中断设置"
        description={
          removing?.length === 1
            ? `移除 ${removing[0]}，同时移除该工具的可选人工确认设置。只修改当前草稿。`
            : `移除 ${removing?.length ?? 0} 项目录内工具及对应可选人工确认设置。目录外选择与其他绑定保留，只修改当前草稿。`
        }
        confirmLabel="移除工具与中断设置"
        onClose={() => setRemoving(null)}
        onConfirm={async () => {
          if (disabled || !removing)
            throw new Error("当前配置不可编辑，请重新确认。");
          remove(removing);
        }}
      />
    </div>
  );
}
