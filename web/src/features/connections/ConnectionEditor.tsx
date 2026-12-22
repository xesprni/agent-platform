/** 编辑配置与可选新凭据；留空沿用原凭据，保存成功后清除本地秘密。 */
import { Button, Feedback } from "../../components/ui";
import { Link } from "react-router-dom";
import { useEffect, useState } from "react";

import {
  type ConnectionFormSection,
  ConnectionConfigForm,
} from "./ConnectionConfigForm";
import { CredentialFields } from "./CredentialFields";
import { ConnectionDefaults, type ConnectionDetail } from "./types";
import { useConnectionSave } from "./useConnectionSave";
export function ConnectionEditor({
  connection,
  canManage,
  cancelTo,
  section,
  onSectionChange,
  onSaved,
  onDirtyChange,
}: {
  connection: ConnectionDetail;
  canManage: boolean;
  cancelTo?: string;
  section?: ConnectionFormSection;
  onSectionChange?: (section: ConnectionFormSection) => void;
  onSaved: (id: string) => void;
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const [config, setConfig] = useState(connection.config);
  const [credential, setCredential] = useState(ConnectionDefaults.credential);
  const [jsonDirty, setJsonDirty] = useState(false);
  const state = useConnectionSave(connection);
  const dirty =
    !state.submitted &&
    (JSON.stringify(config) !== JSON.stringify(connection.config) ||
      Boolean(credential.username || credential.password || credential.token) ||
      jsonDirty);
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange]);
  useEffect(() => {
    if (state.submitted) setCredential(ConnectionDefaults.credential);
  }, [state.submitted]);
  useEffect(() => {
    if (state.completed) onSaved(state.completed);
  }, [state.completed, onSaved]);
  const disabled =
    !canManage ||
    Boolean(connection.deleted_at) ||
    state.pending ||
    state.submitted;
  const save = () =>
    state.save({
      name: connection.name,
      kind: connection.kind,
      config,
      credential,
    });
  return (
    <form
      className={section ? "connection-task-form" : "form-stack"}
      onInvalidCapture={(event) => {
        const form = event.currentTarget;
        const first = Array.from(
          form.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(
            "input, textarea",
          ),
        ).find((control) => control.willValidate && !control.validity.valid);
        const target = first?.closest<HTMLElement>("[data-connection-section]")
          ?.dataset.connectionSection;
        if (
          target === "address" ||
          target === "limits" ||
          target === "json" ||
          target === "credentials"
        )
          onSectionChange?.(target);
      }}
      onSubmit={(event) => {
        event.preventDefault();
        if (!disabled && !jsonDirty) void save();
      }}
    >
      <div className={section ? "connection-task-fields" : undefined}>
        <ConnectionConfigForm
          section={section}
          value={config}
          kind={connection.kind}
          disabled={disabled}
          onChange={setConfig}
          onDirtyChange={setJsonDirty}
        />
        <div
          hidden={
            section !== undefined &&
            section !== "address" &&
            section !== "credentials"
          }
          data-connection-section="address"
        >
          <CredentialFields
            kind={connection.kind}
            value={credential}
            onChange={setCredential}
            disabled={disabled}
          />
          <p className="muted">
            已保存凭据不会回显。全部留空保留原凭据；修改时请填写完整凭据。
            新凭据仅验证本次新修订，历史修订需通过“轮换凭据”另行选择并验证。
          </p>
        </div>
      </div>
      <div className="connection-form-actions">
        {cancelTo && (
          <Link className="ui-button" to={cancelTo}>
            取消
          </Link>
        )}
        <Feedback
          error={state.error}
          notice={state.submitted ? "修订已提交；重试仅重新读取。" : undefined}
        />
        {state.submitted ? (
          <Button
            disabled={state.pending}
            type="button"
            onClick={() => void save()}
          >
            重新读取已保存连接
          </Button>
        ) : (
          <Button
            type="submit"
            variant="primary"
            disabled={disabled || jsonDirty}
          >
            保存新修订
          </Button>
        )}
        {jsonDirty && (
          <p role="status">请先应用或还原 JSON 输入，再保存修订。</p>
        )}
      </div>
    </form>
  );
}
