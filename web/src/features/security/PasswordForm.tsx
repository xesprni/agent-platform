/** 改密成功撤销旧会话，清除秘密后要求重新登录。 */
import { useState } from "react";
import { Button, Feedback, Field, Input } from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { FactorFields } from "../auth/FactorFields";
import { completedSchema, type FactorInput } from "../auth/contracts";
import { authRequest, resetSession } from "../auth/session";
import { ApiError, api } from "../../api/client";
import type { ChangePasswordRequest } from "../auth/requests";
export function PasswordForm({
  onDirty,
  onEnroll,
}: {
  onDirty: (dirty: boolean) => void;
  onEnroll: () => void;
}) {
  const auth = useAuth();
  const mutation = useMutation();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [factor, setFactor] = useState<FactorInput>({});
  if (auth.user?.is_admin && !auth.user.mfa_enabled)
    return (
      <div>
        <p>修改本人密码需要当前密码和 MFA。请先绑定验证器。</p>
        <Button onClick={onEnroll}>前往绑定验证器</Button>
      </div>
    );
  return (
    <form
      className="management-form"
      onSubmit={(event) => {
        event.preventDefault();
        void mutation.run(async () => {
          try {
            await authRequest(
              "/auth/password",
              completedSchema,
              {
                current_password: current,
                new_password: next,
                ...factor,
              } satisfies ChangePasswordRequest,
              "PUT",
            );
          } catch (cause) {
            if (!(cause instanceof ApiError && cause.status < 500))
              auth.invalidate(
                "密码变更结果尚未确认，请重新登录核验；不要重复提交。",
              );
            throw cause;
          }
          setCurrent("");
          setNext("");
          resetSession(true);
          api.expire();
        });
      }}
    >
      <p>成功后所有旧设备会话失效，请重新登录。已启用 MFA 会保留。</p>
      <div className="management-fields">
        <Field label="当前密码">
          <Input
            required
            autoComplete="current-password"
            type="password"
            value={current}
            onChange={(e) => {
              setCurrent(e.target.value);
              onDirty(Boolean(e.target.value || next));
            }}
          />
        </Field>
        <Field label="新密码">
          <Input
            required
            autoComplete="new-password"
            minLength={15}
            maxLength={256}
            type="password"
            value={next}
            onChange={(e) => {
              setNext(e.target.value);
              onDirty(Boolean(e.target.value || current));
            }}
          />
        </Field>
      </div>
      {(auth.user?.is_admin || auth.user?.mfa_required) &&
        auth.user.mfa_enabled && <FactorFields required onChange={setFactor} />}
      <Feedback error={mutation.error} />
      <div>
        <Button type="submit" variant="primary" loading={mutation.pending}>
          修改密码并退出旧会话
        </Button>
      </div>
    </form>
  );
}
