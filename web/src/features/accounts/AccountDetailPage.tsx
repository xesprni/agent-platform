/** 账户详情按资料与安全分区；草稿以所见修订CAS提交。 */
import type {
  UpdateAccountRequest,
  AccountActionRequest,
  ResetAccountRequest,
  RecoverAccountMfaRequest,
} from "./requests";
import { useCallback, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../../api/client";
import {
  Field,
  Input,
  Textarea,
  Select,
  Panel,
  TaskPage,
  Loading,
  MetadataList,
  Tabs,
  Button,
  ConfirmationDialog,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import {
  PermissionBoundary,
  SecretDialog,
  identityKey,
  localTime,
  type OneTimeSecret,
} from "../management/shared";
import { useTaskSections } from "../management/useTaskSections";
import { ManagedForm } from "../management/ManagedForm";
import {
  accountSchema,
  accountResetSchema,
  accountMfaRecoverySchema,
  type Account,
} from "./contracts";

const emptySecurityReasons = { status: "", passwordReset: "", mfaRecovery: "" };
type SecurityReasons = typeof emptySecurityReasons;

export function AccountDetailPage() {
  const auth = useAuth();
  const { id = "" } = useParams();
  return (
    <PermissionBoundary permission="accounts.read">
      <Detail key={`${identityKey(auth.user)}:${id}`} id={id} />
    </PermissionBoundary>
  );
}
function Detail({ id }: { id: string }) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(`/accounts/${id}`, accountSchema, { signal }),
      [id],
    ),
  );
  const back = useReturnTo("/system/accounts");
  const [secret, setSecret] = useState<OneTimeSecret | null>(null);
  const sections = useTaskSections("profile");
  // 每次安全动作都会更新账号修订，其他动作的未提交原因须保留到本账号离页或主动放弃。
  const [reasons, setReasons] = useState(emptySecurityReasons);
  const [editorGeneration, setEditorGeneration] = useState(0);
  return (
    <TaskPage title={query.data?.display_name ?? "账号详情"} backTo={back}>
      <Panel>
        <Loading {...query} retry={query.reload} />
        {query.data && (
          <Editor
            key={`${query.data.revision}:${editorGeneration}`}
            account={query.data}
            sections={sections}
            reasons={reasons}
            onReasonChange={(action, value) =>
              setReasons((current) => ({ ...current, [action]: value }))
            }
            reload={query.reloadAsync}
            onSecret={setSecret}
            refreshing={query.loading}
            discard={async () => {
              await query.reloadAsync();
              setReasons(emptySecurityReasons);
              setEditorGeneration((current) => current + 1);
            }}
          />
        )}
        <SecretDialog secret={secret} onClose={() => setSecret(null)} />
      </Panel>
    </TaskPage>
  );
}
function Editor({
  account,
  sections,
  reasons,
  onReasonChange,
  reload,
  onSecret,
  refreshing,
  discard,
}: {
  account: Account;
  sections: ReturnType<typeof useTaskSections>;
  reasons: SecurityReasons;
  onReasonChange: (action: keyof SecurityReasons, value: string) => void;
  reload: () => Promise<void>;
  onSecret: (value: OneTimeSecret) => void;
  refreshing: boolean;
  discard: () => Promise<void>;
}) {
  const auth = useAuth();
  const { tab, visited, select } = sections;
  const [name, setName] = useState(account.display_name);
  const [isAdmin, setIsAdmin] = useState(account.is_admin);
  const [operation] = useState(() => crypto.randomUUID());
  const [mfaOperation] = useState(() => crypto.randomUUID());
  const editable = auth.can("accounts.manage") && !refreshing;
  const [discardOpen, setDiscardOpen] = useState(false);
  const profileDirty =
    name !== account.display_name || isAdmin !== account.is_admin;
  const securityDirty = Object.values(reasons).some(Boolean);
  const dirty = profileDirty || securityDirty;
  return (
    <div className="management-content">
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`${account.id}:${account.revision}`}
        resourceName="账号配置"
      />
      {dirty && (
        <div className="management-actions">
          <p>请先保存修改中的章节，再编辑其他章节。</p>
          <Button onClick={() => setDiscardOpen(true)}>放弃本地修改</Button>
        </div>
      )}
      <ConfirmationDialog
        open={discardOpen}
        contextKey={`${account.id}:${account.revision}`}
        title="放弃账号本地修改"
        confirmLabel="重读并放弃修改"
        onClose={() => setDiscardOpen(false)}
        onConfirm={discard}
      />
      <MetadataList
        items={[
          { label: "用户名", value: account.username },
          {
            label: "账号类型",
            value: account.is_admin ? "管理员" : "普通账号",
          },
          { label: "身份编号", value: account.id },
          {
            label: "状态",
            value: account.enabled ? account.credential_state : "已停用",
          },
          { label: "修订", value: account.revision },
          {
            label: "MFA",
            value: account.mfa_enabled ? "已启用" : "未绑定",
          },
          { label: "最近登录", value: localTime(account.last_login_at) },
        ]}
      />
      <Tabs
        value={tab}
        onChange={select}
        items={[
          { value: "profile", label: "基本资料" },
          { value: "security", label: "安全动作" },
          {
            value: "records",
            label: "登录与安全记录",
            disabled: !auth.can("security.audit.read"),
          },
        ]}
      />
      <section hidden={tab !== "profile"}>
        <ManagedForm
          disabled={!editable || securityDirty}
          action={async () => {
            await api.request(`/accounts/${account.id}`, accountSchema, {
              method: "PATCH",
              body: {
                display_name: name,
                expected_revision: account.revision,
                ...(isAdmin !== account.is_admin ? { is_admin: isAdmin } : {}),
              } satisfies UpdateAccountRequest,
            });
          }}
          verify={reload}
        >
          <Field label="显示名">
            <Input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field
            label="账号类型"
            hint={
              account.id === auth.user?.id
                ? "不能修改自己的管理员身份。"
                : "变更会使目标账号旧会话失效。"
            }
          >
            <Select
              value={isAdmin ? "admin" : "member"}
              disabled={!editable || account.id === auth.user?.id}
              onChange={(event) => setIsAdmin(event.target.value === "admin")}
            >
              <option value="member">普通账号</option>
              <option value="admin">管理员</option>
            </Select>
          </Field>
          <p>
            普通账号拥有一致的业务权限；管理员还可管理账号、应用凭证与安全策略。
          </p>
        </ManagedForm>
      </section>
      {visited.has("security") && (
        <section hidden={tab !== "security"}>
          <p>停用会撤销会话，重新启用不会恢复旧会话；密码重置不会关闭 MFA。</p>
          <ManagedForm
            disabled={!editable || profileDirty}
            label={account.enabled ? "停用账号" : "重新启用账号"}
            action={async () => {
              await api.request(
                `/accounts/${account.id}/${account.enabled ? "disable" : "enable"}`,
                accountSchema,
                {
                  method: "POST",
                  body: {
                    expected_revision: account.revision,
                    reason: reasons.status,
                  } satisfies AccountActionRequest,
                },
              );
              onReasonChange("status", "");
            }}
            verify={reload}
          >
            <Field label="启停原因">
              <Textarea
                required
                maxLength={500}
                value={reasons.status}
                onChange={(e) => onReasonChange("status", e.target.value)}
              />
            </Field>
          </ManagedForm>
          <div className="management-section">
            {account.id === auth.user?.id ? (
              <Link to="/settings/security">前往个人安全修改本人密码</Link>
            ) : (
              <ManagedForm
                disabled={!editable || profileDirty}
                label="生成一次性密码重置凭证"
                action={async () => {
                  const value = await api.request(
                    `/accounts/${account.id}/reset-password`,
                    accountResetSchema,
                    {
                      method: "POST",
                      body: {
                        expected_revision: account.revision,
                        reason: reasons.passwordReset,
                        operation_id: operation,
                      } satisfies ResetAccountRequest,
                    },
                  );
                  onReasonChange("passwordReset", "");
                  onSecret({
                    title: "一次性密码重置凭证",
                    value: value.reset_token,
                    expiresAt: value.expires_at,
                  });
                }}
                verify={reload}
              >
                <Field label="重置原因">
                  <Textarea
                    required
                    maxLength={500}
                    value={reasons.passwordReset}
                    onChange={(e) =>
                      onReasonChange("passwordReset", e.target.value)
                    }
                  />
                </Field>
              </ManagedForm>
            )}
          </div>
          <div className="management-section">
            <ManagedForm
              disabled={
                !editable ||
                profileDirty ||
                !account.mfa_enabled ||
                account.id === auth.user?.id
              }
              label="签发受限 MFA 恢复凭证"
              action={async () => {
                const value = await api.request(
                  `/accounts/${account.id}/recover-mfa`,
                  accountMfaRecoverySchema,
                  {
                    method: "POST",
                    body: {
                      expected_revision: account.revision,
                      reason: reasons.mfaRecovery,
                      operation_id: mfaOperation,
                    } satisfies RecoverAccountMfaRequest,
                  },
                );
                onReasonChange("mfaRecovery", "");
                onSecret({
                  title: "一次性 MFA 恢复凭证",
                  value: value.recovery_token,
                  expiresAt: value.expires_at,
                });
              }}
              verify={reload}
            >
              <p>
                仅在目标遗失全部因子和恢复码时使用。管理员不能替目标关闭
                MFA，也不会获得目标登录会话；目标需凭此凭证与本人当前密码完成恢复。不能为自己签发。
              </p>
              <Field label="MFA 恢复原因">
                <Textarea
                  required
                  maxLength={500}
                  value={reasons.mfaRecovery}
                  onChange={(e) =>
                    onReasonChange("mfaRecovery", e.target.value)
                  }
                />
              </Field>
            </ManagedForm>
          </div>
        </section>
      )}
      {tab === "records" && auth.can("security.audit.read") && (
        <section>
          <Link
            to={`/system/security/audits?actor_id=${encodeURIComponent(account.id)}`}
          >
            读取此账号的登录与安全操作记录
          </Link>
        </section>
      )}
    </div>
  );
}
