/** 登录视图只收集凭据，身份验证和会话生命周期交由 AuthProvider。 */
import { useState } from "react";
import { AuthLayout } from "./AuthLayout";
import { Button } from "../../components/Button";
import { Feedback } from "../../components/feedback";
import { Field } from "../../components/Field";
import { Input } from "../../components/controls";
import { useMutation } from "../../hooks/useRequest";
import { Link } from "react-router-dom";
import { FactorFields } from "./FactorFields";
import { LoginPasswordInput } from "./LoginPasswordInput";
import type { FactorInput } from "./contracts";
import { useAuth } from "./AuthProvider";
export function LoginPage({
  initialUsername = "",
  notice = "",
}: {
  initialUsername?: string;
  notice?: string;
}) {
  const auth = useAuth();
  const mutation = useMutation();
  const [factor, setFactor] = useState<FactorInput>({});
  const [username, setUsername] = useState(initialUsername);
  const [password, setPassword] = useState("");
  const [passwordVisible, setPasswordVisible] = useState(false);
  return (
    <AuthLayout
      heading={
        <>
          让每一次决策
          <br />
          有据可循。
        </>
      }
      description={
        <>
          策略编排、数据证据与 Agent 协作
          <br />
          在一个清晰、可追溯的工作空间中完成。
        </>
      }
    >
      <h2>{auth.challenge ? "验证第二因子" : "登录管理台"}</h2>
      <p className="muted">使用平台分配的账号继续</p>
      <Feedback notice={notice} />
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void mutation.run(async () => {
            if (auth.challenge) await auth.verifyMfa(factor);
            else {
              setPasswordVisible(false);
              await auth.login(username, password);
              setPassword("");
            }
          });
        }}
      >
        {auth.challenge ? (
          <>
            <p>
              验证截止：{new Date(auth.challenge.expires_at).toLocaleString()}
              （本地时间）
            </p>
            <FactorFields required onChange={setFactor} />
            <Button onClick={auth.cancelChallenge}>返回密码登录</Button>
          </>
        ) : (
          <>
            <Field label="用户名">
              <Input
                autoComplete="username"
                required
                value={username}
                onChange={(event) => setUsername(event.target.value)}
              />
            </Field>
            <Field label="密码">
              <LoginPasswordInput
                visible={passwordVisible}
                onToggle={() => setPasswordVisible((visible) => !visible)}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </Field>
          </>
        )}
        <Feedback error={mutation.error || auth.error} />
        <Button
          type="submit"
          variant="primary"
          className="login-submit"
          loading={mutation.pending}
        >
          {mutation.pending
            ? "正在验证…"
            : auth.challenge
              ? "完成验证"
              : "登录工作空间"}
        </Button>
      </form>
      <small>
        需要第二因素验证时，请按提示绑定验证器或输入动态码、恢复码。
      </small>
      <p>
        <Link to="/activate">激活账号</Link> ·{" "}
        <Link to="/reset-password">重设密码</Link> ·{" "}
        <Link to="/recover-mfa">恢复 MFA</Link>
      </p>
    </AuthLayout>
  );
}
