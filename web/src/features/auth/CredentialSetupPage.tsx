/** 一次性凭证手动粘贴，不从URL读取；消费成功后回到密码登录。 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { Input } from "../../components/controls";
import { Feedback } from "../../components/feedback";
import { Panel } from "../../components/layout";
import { useManagedAction } from "../management/useManagedAction";
import { api } from "../../api/client";
import { authRequest, resetSession } from "./session";
import type { SetPasswordRequest, RecoverMfaRequest } from "./requests";
import { completedSchema } from "./contracts";
export function CredentialSetupPage({
  mode,
}: {
  mode: "activate" | "reset-password" | "recover-mfa";
}) {
  const [token, setToken] = useState("");
  const [password, setPassword] = useState("");
  const [done, setDone] = useState(false);
  const mutation = useManagedAction();
  const recovery = mode === "recover-mfa";
  return (
    <main className="credential-setup">
      <Panel
        title={
          mode === "activate" ? "激活账号" : recovery ? "恢复 MFA" : "重设密码"
        }
      >
        {done ? (
          <>
            <p role="status">
              {recovery
                ? "因子恢复已完成。请正常重新登录，并按提示重新绑定验证器。"
                : "密码已设置。请使用新密码登录。"}
            </p>
            <Link to="/policies">返回登录</Link>
          </>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (mutation.phase !== "ready") return;
              void mutation.execute(async () => {
                await authRequest(
                  recovery ? "/auth/mfa/recover" : `/auth/${mode}`,
                  completedSchema,
                  recovery
                    ? ({ token, password } satisfies RecoverMfaRequest)
                    : ({
                        token,
                        new_password: password,
                      } satisfies SetPasswordRequest),
                  "POST",
                  { anonymous: true },
                );
                setToken("");
                setPassword("");
                setDone(true);
                resetSession(true);
                api.expire();
              });
            }}
          >
            <p>请粘贴管理员通过可信渠道交付的一次性凭证。凭证不会自动登录。</p>
            <Field label="一次性凭证">
              <Input
                required
                autoComplete="off"
                type="password"
                value={token}
                onChange={(event) => setToken(event.target.value)}
              />
            </Field>
            <Field label={recovery ? "当前密码" : "新密码"}>
              <Input
                required
                minLength={recovery ? 1 : 15}
                maxLength={256}
                autoComplete={recovery ? "current-password" : "new-password"}
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </Field>
            <Feedback error={mutation.error} />
            {mutation.phase === "unknown" && (
              <p role="status">
                结果尚未确认，请返回登录核验；不要重复提交一次性凭证。
              </p>
            )}
            <Button
              variant="primary"
              type="submit"
              loading={mutation.pending}
              disabled={mutation.phase !== "ready"}
            >
              {recovery ? "验证并恢复 MFA" : "设置个人密码"}
            </Button>
          </form>
        )}
      </Panel>
    </main>
  );
}
