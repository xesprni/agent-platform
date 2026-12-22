/** 预览读取当前草稿及固定依赖，不调用模型或远端；指纹变化后迟到响应不可冒充当前结果。 */
import { useEffect, useRef } from "react";
import type { components } from "../../api/generated/openapi";
import { api } from "../../api/client";
import {
  Loading,
  JsonDetails,
  MetadataList,
  HelpTip,
} from "../../components/ui";
import { useConfigPreview } from "./useConfigPreview";
import type { AgentConfig } from "./types";
import { runtimePreviewSchema, type RuntimePreview } from "./toolContracts";
class PreviewByteUnits {
  static readonly kibibyte = 1024;
  static readonly mebibyte = 1024 * 1024;
}
function displayBytes(value: number): string {
  if (value >= PreviewByteUnits.mebibyte)
    return `${(value / PreviewByteUnits.mebibyte).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} MiB`;
  if (value >= PreviewByteUnits.kibibyte)
    return `${(value / PreviewByteUnits.kibibyte).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} KiB`;
  return `${value.toLocaleString("zh-CN")} B`;
}
function workspaceLabel(workspace: RuntimePreview["workspace"]): string {
  if (!workspace) return "未提供";
  return workspace.mode === "read_only" ? "只读" : "会话草稿";
}
export interface AgentRuntimePreviewProps {
  profileId: string;
  revision: number;
  config: AgentConfig;
  disabled?: boolean;
  onValidated?: (fingerprint: string) => void;
}
export function runtimeFingerprint({
  profileId,
  revision,
  config,
}: Pick<
  AgentRuntimePreviewProps,
  "profileId" | "revision" | "config"
>): string {
  return JSON.stringify({ profileId, revision, config });
}
export function AgentRuntimePreview({
  profileId,
  revision,
  config,
  disabled = false,
  onValidated,
}: AgentRuntimePreviewProps) {
  const fingerprint = runtimeFingerprint({ profileId, revision, config });
  const validated = useRef(onValidated);
  validated.current = onValidated;
  const preview = useConfigPreview({
    fingerprint,
    enabled: !disabled,
    load: (signal) =>
      api.request(
        `/agents/${encodeURIComponent(profileId)}/runtime-preview`,
        runtimePreviewSchema.refine(
          (response) =>
            response.profile_id === profileId && response.revision === revision,
          "运行预览响应与当前对象或修订不一致",
        ),
        {
          method: "POST",
          signal,
          body: {
            expected_revision: revision,
            config,
          } satisfies components["schemas"]["RuntimePreviewCommand"],
        },
      ),
  });
  const value = preview.value;
  const builtinConfirmations = value
    ? new Set([
        ...value.interrupts.forced_builtin,
        ...value.interrupts.additional_builtin,
      ]).size
    : 0;
  useEffect(() => {
    validated.current?.(value && !value.issues.length ? fingerprint : "");
  }, [value, fingerprint]);
  return (
    <section className="agent-config-section" aria-label="运行配置预览">
      <Loading
        loading={preview.pending}
        error={preview.error}
        retry={preview.retry}
      />
      {value && (
        <div className="agent-runtime-facts">
          <MetadataList
            items={[
              {
                label: "工作区",
                value: workspaceLabel(value.workspace),
              },
              {
                label: "会话上下文",
                value:
                  value.memory.context_scope === "thread"
                    ? "同会话复用"
                    : "每次运行隔离",
              },
              {
                label: "跨会话经验",
                value: value.memory.cross_thread
                  ? `开启 · 保留${value.memory.retention_days}天`
                  : "关闭",
              },
              {
                label: "工具确认",
                value: `${builtinConfirmations}项内置工具及全部MCP工具需确认`,
              },
              ...(value.skill_budget
                ? [
                    {
                      label: "技能文件预算",
                      value: (
                        <span className="agent-runtime-budget">
                          <span>
                            {value.skill_budget.file_count} 个文件 · 初始占用{" "}
                            {displayBytes(value.skill_budget.state_bytes)} /{" "}
                            {displayBytes(value.skill_budget.state_limit_bytes)}
                            {" · 初始剩余 "}
                            {displayBytes(
                              value.skill_budget.remaining_initial_state_bytes,
                            )}
                          </span>
                          <HelpTip label="了解技能文件预算">
                            这是已启用技能投影到空工作区时的初始占用。会话文件还会继续计入工作区总预算，初始剩余值不代表本轮运行的全部可用额度；每个技能包也仍受独立容量限制。
                          </HelpTip>
                        </span>
                      ),
                    },
                  ]
                : []),
            ]}
          />
          <h4>绑定技能</h4>
          {!value.skills.length && <p className="muted">尚未绑定技能。</p>}
          {value.skills.map((skill, index) => (
            <p key={`${skill.skill_id}:${index}`}>
              <code>{skill.runtime_name}</code> · r{skill.revision} ·{" "}
              {skill.enabled ? "启用" : "停用"}
            </p>
          ))}
          <h4>远程工具连接</h4>
          {value.default_mcp && (
            <p>
              默认 MCP <code>{value.default_mcp}</code> · Grafana
              只读查询，调用需确认。
            </p>
          )}
          {!value.default_mcp && !value.mcp_connections.length && (
            <p className="muted">尚未绑定MCP连接。</p>
          )}
          {value.mcp_connections.map((binding) => (
            <p key={binding.connection_id}>
              <span>MCP连接 · r{binding.revision}</span> ·{" "}
              {binding.selection_source === "fixed_manifest"
                ? "已发布固定清单"
                : "未发布草稿当前登记修订"}
              <br />
              所选：{binding.allowed_tools.join("、") || "无（不授予能力）"}
              ；登记：{binding.registered_tools.join("、") || "无"}；超时{" "}
              {binding.timeout_seconds} 秒。{!binding.enabled && "连接已停用。"}
            </p>
          ))}
          {value.issues.length ? (
            <div role="alert" className="alert">
              <ul>
                {value.issues.map((issue, index) => (
                  <li key={`${issue.resource_id}:${index}`}>{issue.message}</li>
                ))}
              </ul>
            </div>
          ) : (
            <p role="status">
              未发现依赖问题；保存和运行时仍会重新校验权限与修订。
            </p>
          )}
          <JsonDetails title="技术信息与完整预览" value={value} />
        </div>
      )}
    </section>
  );
}
