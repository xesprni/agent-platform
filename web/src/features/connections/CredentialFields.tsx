/** 秘密只在提交时发送；详情读取或修订切换不回填历史凭据。 */
import { Field, Input } from "../../components/ui";

import type { CredentialDraft, ConnectionKind } from "./types";
export function CredentialFields({
  kind,
  value,
  onChange,
  disabled,
}: {
  kind: ConnectionKind;
  value: CredentialDraft;
  onChange: (value: CredentialDraft) => void;
  disabled: boolean;
}) {
  return (
    <fieldset className="connection-config-group connection-credential-fields">
      <legend>访问凭据</legend>
      {kind === "http" ? (
        <Field label="Bearer token">
          <Input
            type="password"
            autoComplete="new-password"
            disabled={disabled}
            value={value.token}
            onChange={(event) =>
              onChange({ ...value, token: event.target.value })
            }
          />
        </Field>
      ) : (
        <>
          <Field label="用户名">
            <Input
              autoComplete="off"
              disabled={disabled}
              value={value.username}
              onChange={(event) =>
                onChange({ ...value, username: event.target.value })
              }
            />
          </Field>
          <Field label="密码">
            <Input
              type="password"
              autoComplete="new-password"
              disabled={disabled}
              value={value.password}
              onChange={(event) =>
                onChange({ ...value, password: event.target.value })
              }
            />
          </Field>
        </>
      )}
    </fieldset>
  );
}
