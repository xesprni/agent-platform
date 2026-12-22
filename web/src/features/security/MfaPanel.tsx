/** 本地二维码与一次性恢复码；只有OTP确认后才启用MFA。 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { QRCodeSVG } from "qrcode.react";
import { Button, Field, Input, Feedback, CodeBlock } from "../../components/ui";
import { ApiError } from "../../api/client";
import type {
  EnrollmentRequest,
  ConfirmEnrollmentRequest,
  DisableMfaRequest,
} from "../auth/requests";
import { useMutation } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { FactorFields } from "../auth/FactorFields";
import {
  enrollmentSchema,
  recoverySchema,
  completeSchema,
  type FactorInput,
} from "../auth/contracts";
import { authRequest } from "../auth/session";
import type { z } from "zod";

function disableRequest(
  password: string,
  factor: FactorInput,
): DisableMfaRequest | undefined {
  if (factor.code) return { password, code: factor.code };
  if (factor.recovery_code)
    return { password, recovery_code: factor.recovery_code };
}

export function MfaPanel({ onDirty }: { onDirty: (dirty: boolean) => void }) {
  const auth = useAuth();
  const isAdmin = auth.user?.is_admin === true;
  const hasFactor = auth.user?.mfa_enabled === true;
  const mutation = useMutation();
  const runSecurityAction = async (action: () => Promise<void>) => {
    try {
      await action();
    } catch (cause) {
      if (!(cause instanceof ApiError && cause.status < 500)) {
        auth.invalidate(
          "安全变更结果尚未确认，请重新登录后核验 MFA 状态。恢复码不会再次显示。",
        );
      }
      throw cause;
    }
  };
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [factor, setFactor] = useState<FactorInput>({});
  const [enrollment, setEnrollment] = useState<z.infer<
    typeof enrollmentSchema
  > | null>(null);
  return (
    <div>
      <p>
        {hasFactor
          ? "已绑定验证器。"
          : "绑定验证器时，请输入新验证器生成的动态码。"}
        {isAdmin && "修改本人密码时，可使用已绑定验证器的动态码或恢复码。"}
        {hasFactor &&
          "关闭或更换验证器前，请验证当前密码及原验证器动态码或恢复码。"}
      </p>
      {hasFactor && (
        <p>
          原验证器和恢复码都不可用时，请联系管理员或部署负责人。取得专用凭证后，前往
          <Link to="/recover-mfa">恢复 MFA</Link>。
        </p>
      )}
      {enrollment ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void mutation.run(() =>
              runSecurityAction(async () => {
                const value = await authRequest(
                  "/auth/mfa/confirm",
                  recoverySchema,
                  {
                    enrollment_id: enrollment.enrollment_id,
                    code,
                  } satisfies ConfirmEnrollmentRequest,
                );
                setEnrollment(null);
                setCode("");
                setPassword("");
                auth.adopt(value);
                onDirty(false);
              }),
            );
          }}
        >
          <p>在验证器中扫描二维码，或手工录入密钥。二维码完全在本机生成。</p>
          <QRCodeSVG
            className="management-qr"
            value={enrollment.otpauth_uri}
            title="验证器绑定二维码"
          />
          <CodeBlock text={enrollment.secret} language="text" />
          <Field label="绑定动态码">
            <Input
              required
              autoComplete="one-time-code"
              inputMode="numeric"
              value={code}
              onChange={(e) => {
                setCode(e.target.value);
                onDirty(true);
              }}
            />
          </Field>
          <Button type="submit" loading={mutation.pending} variant="primary">
            验证并启用 MFA
          </Button>
          <Button
            disabled={mutation.pending}
            onClick={() => {
              setEnrollment(null);
              setCode("");
              setPassword("");
              onDirty(false);
            }}
          >
            取消绑定
          </Button>
        </form>
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void mutation.run(() =>
              runSecurityAction(async () => {
                if (hasFactor) {
                  const request = disableRequest(password, factor);
                  if (!request) return;
                  const value = await authRequest(
                    "/auth/mfa/disable",
                    completeSchema,
                    request,
                  );
                  auth.adopt(value);
                  setFactor({});
                  onDirty(false);
                } else {
                  setEnrollment(
                    await authRequest(
                      "/auth/mfa/enroll",
                      enrollmentSchema,
                      (isAdmin ? {} : { password }) satisfies EnrollmentRequest,
                    ),
                  );
                  onDirty(true);
                }
                setPassword("");
              }),
            );
          }}
        >
          {(!isAdmin || hasFactor) && (
            <Field label="MFA 操作当前密码">
              <Input
                required
                autoComplete="current-password"
                type="password"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  onDirty(
                    Boolean(
                      e.target.value || factor.code || factor.recovery_code,
                    ),
                  );
                }}
              />
            </Field>
          )}
          {hasFactor && (
            <FactorFields
              required
              onChange={(value) => {
                setFactor(value);
                onDirty(Boolean(password || value.code || value.recovery_code));
              }}
            />
          )}
          <Button type="submit" loading={mutation.pending}>
            {hasFactor ? "关闭 MFA" : "开始绑定验证器"}
          </Button>
        </form>
      )}
      <Feedback error={mutation.error} />
    </div>
  );
}
