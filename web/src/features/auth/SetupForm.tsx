/** 首次管理员表单；确认密码仅在本地核对，不随创建请求发送。 */
import { useState } from "react";
import { ApiError } from "../../api/client";
import { Button } from "../../components/Button";
import { Feedback } from "../../components/feedback";
import { Field } from "../../components/Field";
import { Input } from "../../components/controls";
import { useMutation } from "../../hooks/useRequest";
import { createAdministrator, readSetupStatus } from "./setupApi";

export function SetupForm({
  minimum,
  onComplete,
}: {
  minimum: number;
  onComplete: (username: string, notice: string) => void;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [checked, setChecked] = useState(false);
  const mutation = useMutation();
  const mismatch = password !== confirmation;

  async function submit() {
    setChecked(true);
    if (mismatch) return;
    await mutation.run(async () => {
      try {
        await createAdministrator({ username, password });
      } catch (cause) {
        if (cause instanceof ApiError && cause.code === "SETUP_COMPLETE") {
          onComplete("", "系统已完成初始化，请使用已有账号登录。");
          return;
        }
        // 响应丢失时先核验权威状态，不能将另一位部署人员的成功误报为本人成功。
        if (!(cause instanceof ApiError) || cause.status >= 500) {
          const latest = await readSetupStatus().catch(() => undefined);
          if (latest?.state === "complete") {
            onComplete("", "系统已完成初始化，请使用管理员账号登录。");
            return;
          }
        }
        throw cause;
      }
      onComplete(
        username,
        "管理员账号已创建，请使用刚设置的密码登录，并按提示完成验证器绑定。",
      );
    });
  }
  return (
    <>
      <h2>创建管理员账号</h2>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <Field label="管理员用户名" hint="最多 120 个字符，不含空白字符。">
          <Input
            autoComplete="username"
            required
            pattern={"\\S+"}
            maxLength={120}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
        </Field>
        <Field label="密码" hint={`使用 ${minimum} 至 256 个字符。`}>
          <Input
            type="password"
            autoComplete="new-password"
            required
            minLength={minimum}
            maxLength={256}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </Field>
        <Field
          label="确认密码"
          error={checked && mismatch ? "两次输入的密码不一致" : undefined}
        >
          <Input
            type="password"
            autoComplete="new-password"
            required
            maxLength={256}
            value={confirmation}
            onChange={(event) => setConfirmation(event.target.value)}
          />
        </Field>
        <Feedback placement="inline" error={mutation.error} />
        <Button
          type="submit"
          className="login-submit"
          variant="primary"
          loading={mutation.pending}
        >
          创建管理员账号
        </Button>
      </form>
    </>
  );
}
