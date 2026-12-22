/** 长期应用凭证仅在颁发时展示；响应未知只重读元数据，不能再次读取明文。 */
import type { IssueCredentialRequest } from "./requests";
import { useRef, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import {
  Button,
  DataTable,
  Field,
  Input,
  ConfirmationDialog,
} from "../../components/ui";
import { ManagedForm } from "../management/ManagedForm";
import { useOperationScope } from "../management/useOperationScope";
import {
  useDirectory,
  DirectoryState,
  DirectoryPagination,
  localTime,
  type OneTimeSecret,
} from "../management/shared";
import {
  credentialIssuedSchema,
  type Application,
  credentialSchema,
} from "./contracts";
export function ApplicationCredentials({
  application,
  disabled,
  reload,
  onDirty,
  onSecret,
  disabledReason,
}: {
  application: Application;
  disabled: boolean;
  reload: () => Promise<void>;
  onDirty: (dirty: boolean) => void;
  onSecret: (secret: OneTimeSecret) => void;
  disabledReason?: string;
}) {
  const query = useDirectory(
    `/applications/${application.id}/credentials`,
    credentialSchema,
  );
  const [name, setName] = useState("");
  const [operation, setOperation] = useState(() => crypto.randomUUID());
  const issued = useRef(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [confirmationId, setConfirmationId] = useState("");
  const scope = useOperationScope();
  const confirmation = `${application.id}:${application.revision}:${selected}:${confirmationId}`;
  const currentConfirmation = useRef(confirmation);
  currentConfirmation.current = confirmation;
  const [sent, setSent] = useState(false);
  const sentTargets = useRef(new Set<string>());
  return (
    <>
      <ManagedForm
        key={operation}
        disabled={disabled}
        disabledReason={disabledReason}
        label="颁发凭证"
        layout="workspace"
        clearInput={{
          hasInput: Boolean(name),
          onClear: () => {
            setName("");
            onDirty(false);
          },
        }}
        action={async () => {
          const value = await api.request(
            `/applications/${application.id}/credentials`,
            credentialIssuedSchema,
            {
              method: "POST",
              body: {
                name,
                operation_id: operation,
              } satisfies IssueCredentialRequest,
            },
          );
          issued.current = true;
          setName("");
          onDirty(false);
          onSecret({
            title: "应用凭证（仅显示一次）",
            value: value.client_secret,
          });
        }}
        verify={async () => {
          await reload();
          await query.reloadAsync();
          if (issued.current) {
            issued.current = false;
            setOperation(crypto.randomUUID());
          }
        }}
      >
        <DirectoryState query={query} />
        {query.data && (
          <DataTable label="应用凭证">
            <thead>
              <tr>
                <th>名称 / 指纹</th>
                <th>状态</th>
                <th>创建时间</th>
                <th>最近使用</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((item) => (
                <tr key={item.id}>
                  <td>
                    {item.name}
                    <p>
                      <code>{item.fingerprint}</code>
                    </p>
                  </td>
                  <td>
                    {item.revoked_at || !item.enabled ? "已禁用" : "有效"}
                  </td>
                  <td>{localTime(item.created_at)}</td>
                  <td>{localTime(item.last_used_at)}</td>
                  <td>
                    <Button
                      variant="quiet"
                      disabled={
                        disabled || Boolean(item.revoked_at) || !item.enabled
                      }
                      onClick={() => {
                        setSent(sentTargets.current.has(item.id));
                        setConfirmationId(crypto.randomUUID());
                        setSelected(item.id);
                      }}
                    >
                      禁用凭证
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
        <DirectoryPagination query={query} />
        <div className="management-section">
          <h3>颁发凭证</h3>
          <div className="management-fields">
            <Field label="凭证名称">
              <Input
                required
                maxLength={120}
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  onDirty(Boolean(e.target.value));
                }}
              />
            </Field>
          </div>
          <p>
            凭证与当前应用绑定，长期有效。关闭后无法再次读取完整凭证；响应未知时先核验元数据，必要时禁用后另行颁发。
          </p>
        </div>
      </ManagedForm>
      <ConfirmationDialog
        open={Boolean(selected)}
        contextKey={confirmation}
        title="禁用应用凭证"
        description="禁用后，此凭证立即失效；已受理运行继续按固定任务规则处理。"
        confirmLabel={sent ? "核验凭证状态" : "确认禁用"}
        onClose={() => {
          setSelected(null);
        }}
        onConfirm={async () => {
          if (!selected) return;
          const context = scope.capture();
          if (!sentTargets.current.has(selected)) {
            setSent(true);
            sentTargets.current.add(selected);
            onDirty(true);
            await api.request(
              `/applications/${application.id}/credentials/${selected}`,
              z.null(),
              { method: "DELETE" },
            );
          }
          scope.assertCurrent(context);
          if (currentConfirmation.current !== confirmation)
            throw new Error("凭证确认已变化，请重新核验。");
          await reload();
          await query.reloadAsync();
          onDirty(Boolean(name));
        }}
      />
    </>
  );
}
