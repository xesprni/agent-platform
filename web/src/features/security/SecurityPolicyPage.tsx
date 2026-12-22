/** 安全策略CAS编辑；新期限不会延长已经固定的会话截止。 */
import type { RequestBody } from "../../api/requests";
import { useCallback, useState } from "react";
import { api } from "../../api/client";
import { useRequest } from "../../hooks/useRequest";
import {
  Field,
  Input,
  Textarea,
  PageHeader,
  Panel,
  Loading,
} from "../../components/ui";
import { useAuth } from "../auth/AuthProvider";
import { PermissionBoundary } from "../management/shared";
import { ManagedForm } from "../management/ManagedForm";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { policySchema, SecurityLimits, type SecurityPolicy } from "./contracts";
export function SecurityPolicyPage() {
  return (
    <PermissionBoundary permission="security.read">
      <Page />
    </PermissionBoundary>
  );
}
function Page() {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request("/security/policy", policySchema, { signal }),
      [],
    ),
  );
  return (
    <div className="management-content">
      <PageHeader
        title="安全策略"
        description="管理人工会话、密码和再次验证的有效期限。"
      />
      <Panel>
        <Loading {...query} retry={query.reload} />
        {query.data && (
          <Editor
            key={query.data.revision}
            initial={query.data}
            reload={query.reloadAsync}
          />
        )}
      </Panel>
    </div>
  );
}
function Editor({
  initial,
  reload,
}: {
  initial: SecurityPolicy;
  reload: () => Promise<void>;
}) {
  const auth = useAuth();
  const [value, setValue] = useState(initial);
  const [reason, setReason] = useState("");
  const fields = [
    {
      key: "access_token_seconds" as const,
      label: "人工 access 有效期（秒）",
      min: SecurityLimits.minAccessSeconds,
      max: SecurityLimits.maxAccessSeconds,
    },
    {
      key: "refresh_token_seconds" as const,
      label: "Refresh 最长有效期（秒）",
      min: SecurityLimits.minRefreshSeconds,
      max: SecurityLimits.maxRefreshSeconds,
    },
    {
      key: "session_absolute_seconds" as const,
      label: "首次登录起固定会话上限（秒）",
      min: SecurityLimits.minSessionSeconds,
      max: SecurityLimits.maxSessionSeconds,
    },
    {
      key: "reauth_seconds" as const,
      label: "兼容接口近期验证窗口（秒）",
      min: SecurityLimits.minReauthSeconds,
      max: SecurityLimits.maxReauthSeconds,
    },
    {
      key: "password_min_length" as const,
      label: "密码最小字符数",
      min: SecurityLimits.minPasswordLength,
      max: SecurityLimits.maxPasswordLength,
    },
  ];
  return (
    <>
      <UnsavedChangesGuard
        dirty={
          JSON.stringify(value) !== JSON.stringify(initial) || Boolean(reason)
        }
        resourceKey={`security-policy:${initial.revision}`}
        resourceName="安全策略"
      />
      <p>
        默认人工 access 为 1 小时，会话与 Refresh 从首次登录起固定 48
        小时。没有空闲强制退出，刷新不会延长期限。缩短设置影响后续验证，延长设置不会延长现有会话。
      </p>
      <ManagedForm
        disabled={!auth.can("security.manage")}
        action={async () => {
          const { revision, mfa_mode, ...options } = value;
          void mfa_mode;
          await api.request("/security/policy", policySchema, {
            method: "PUT",
            body: {
              ...options,
              expected_revision: revision,
              reason,
            } satisfies RequestBody<"/admin/riskcenter/security/policy", "put">,
          });
        }}
        verify={reload}
      >
        <div className="management-fields">
          {fields.map((field) => (
            <Field key={field.key} label={field.label}>
              <Input
                required
                type="number"
                min={field.min}
                max={field.max}
                value={value[field.key]}
                onChange={(e) =>
                  setValue({ ...value, [field.key]: Number(e.target.value) })
                }
              />
            </Field>
          ))}
        </div>
        <Field label="变更原因">
          <Textarea
            required
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </Field>
        <p>
          {initial.mfa_mode === "local_password"
            ? "当前为本机开发模式，管理员和普通账号均可使用密码登录。"
            : "管理员和普通账号每次登录都须完成 MFA。未绑定的账号须先绑定验证器才能进入管理台。"}
          管理员修改本人密码、所有账号关闭或更换已绑定验证器时，仍须验证当前密码和原验证器动态码或恢复码。
        </p>
      </ManagedForm>
    </>
  );
}
