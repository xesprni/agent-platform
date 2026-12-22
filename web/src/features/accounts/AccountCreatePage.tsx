/** 开通账号仅生成一次性激活凭证；未知响应先核验目录，不重发创建。 */
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Button,
  Field,
  Input,
  Select,
  TaskPage,
  Panel,
} from "../../components/ui";
import { api } from "../../api/client";
import { useReturnTo } from "../../hooks/useListLocation";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { ManagedForm } from "../management/ManagedForm";
import {
  PermissionBoundary,
  SecretDialog,
  type OneTimeSecret,
} from "../management/shared";
import type { CreateAccountRequest } from "./requests";
import { listSchema } from "../../api/contracts";
import { accountSchema, type Account } from "./contracts";
import { accountCreatedSchema } from "./contracts";
export function AccountCreatePage() {
  return (
    <PermissionBoundary permission="accounts.manage">
      <Create />
    </PermissionBoundary>
  );
}
function Create() {
  const back = useReturnTo("/system/accounts");
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [display, setDisplay] = useState("");
  const [isAdmin, setIsAdmin] = useState(false);
  const [operation] = useState(() => crypto.randomUUID());
  const [secret, setSecret] = useState<OneTimeSecret | null>(null);
  const [verified, setVerified] = useState<Account[]>([]);
  const [created, setCreated] = useState(false);
  return (
    <TaskPage title="开通人工账号" backTo={back}>
      <Panel>
        <UnsavedChangesGuard
          dirty={!created && Boolean(username || display || isAdmin)}
          resourceKey="new-account"
          resourceName="新账号"
        />
        <ManagedForm
          label="开通并生成激活凭证"
          disabled={created}
          action={async () => {
            const result = await api.request(
              "/accounts",
              accountCreatedSchema,
              {
                method: "POST",
                body: {
                  username,
                  display_name: display,
                  is_admin: isAdmin,
                  operation_id: operation,
                } satisfies CreateAccountRequest,
              },
            );
            setCreated(true);
            setSecret({
              title: "一次性激活凭证",
              value: result.activation_token,
              expiresAt: result.expires_at,
            });
          }}
          verify={async () => {
            const page = await api.request(
              `/accounts?limit=25&offset=0&search=${encodeURIComponent(username)}`,
              listSchema(accountSchema),
            );
            setVerified(page.items);
          }}
        >
          <Field label="用户名">
            <Input
              required
              maxLength={120}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </Field>
          <Field label="显示名">
            <Input
              required
              maxLength={120}
              value={display}
              onChange={(e) => setDisplay(e.target.value)}
            />
          </Field>
          <Field label="账号类型">
            <Select
              value={isAdmin ? "admin" : "member"}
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
        {verified.length > 0 && (
          <p role="status">
            当前目录核验：
            {verified.map((account) => account.username).join("、")}
            。如凭证响应遗失，请从账号详情重新执行受控密码重置。
          </p>
        )}
        {created && (
          <Button onClick={() => navigate(back)}>返回账号目录</Button>
        )}
        <SecretDialog secret={secret} onClose={() => setSecret(null)} />
      </Panel>
    </TaskPage>
  );
}
