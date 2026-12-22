/** 创建表单保留所有公开池字段与单向秘密；已提交后重试只读取真实对象。 */
import { Button, Feedback, Field, Input, Select } from "../../components/ui";
import { Link } from "react-router-dom";
import { useEffect, useRef, useState } from "react";

import {
  type ConnectionFormSection,
  ConnectionConfigForm,
} from "./ConnectionConfigForm";
import { CredentialFields } from "./CredentialFields";
import { ConnectionDefaults, type ConnectionKind } from "./types";
import {
  connectionDraftTestBody,
  useConnectionTest,
} from "./useConnectionTest";
import type { ConnectionCategory } from "./directoryCategory";
import { useConnectionSave } from "./useConnectionSave";
export function ConnectionCreateForm({
  category,
  canManage,
  cancelTo,
  section,
  onSectionChange,
  onCreated,
  onDirtyChange,
}: {
  category?: ConnectionCategory;
  canManage: boolean;
  cancelTo?: string;
  section?: ConnectionFormSection;
  onSectionChange?: (section: ConnectionFormSection) => void;
  onCreated: (id: string) => void | Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const initialKind = category === "http" ? "http" : "doris";
  const initialConfig =
    category === "http"
      ? { ...ConnectionDefaults.config, base_url: "" }
      : ConnectionDefaults.newDorisConfig;
  const [name, setName] = useState("");
  const [kind, setKind] = useState<ConnectionKind>(initialKind);
  const [config, setConfig] = useState(initialConfig);
  const [credential, setCredential] = useState(ConnectionDefaults.credential);
  const [jsonDirty, setJsonDirty] = useState(false);
  // 用户显式输入默认值也属于自定义，不能仅靠端口数值相等判断是否可替换。
  const portCustomized = useRef(false);
  const state = useConnectionSave();
  const probe = useConnectionTest({
    key: "connection-draft-test",
    label: "连接",
    enabled: canManage && !state.submitted,
  });
  const dirty =
    !state.submitted &&
    (Boolean(
      name || credential.username || credential.password || credential.token,
    ) ||
      kind !== initialKind ||
      JSON.stringify(config) !== JSON.stringify(initialConfig) ||
      jsonDirty);
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange]);
  useEffect(() => {
    if (state.submitted) setCredential(ConnectionDefaults.credential);
  }, [state.submitted]);
  useEffect(() => {
    if (state.completed) void onCreated(state.completed);
  }, [state.completed, onCreated]);
  const disabled =
    !canManage || state.pending || state.submitted || probe.pending;
  const save = () => state.save({ name, kind, config, credential });
  const dorisTypeValue = config.doris_version
    ? `doris-${config.doris_version}`
    : "";
  const selectedType = kind === "doris" ? dorisTypeValue : kind;
  const changeType = (next: string) => {
    if (category === "http" && next !== "http") return;
    if (category === "database" && (next === "http" || next === "kafka"))
      return;
    if (next === "doris-2" || next === "doris-4") {
      setKind("doris");
      setConfig((current) => ({
        ...current,
        doris_version: next === "doris-2" ? 2 : 4,
        ...(!portCustomized.current
          ? { port: ConnectionDefaults.dorisPort }
          : {}),
      }));
      return;
    }
    if (
      next === "sql" ||
      next === "postgresql" ||
      next === "sqlserver" ||
      next === "clickhouse" ||
      next === "starrocks" ||
      next === "http" ||
      next === "redis" ||
      next === "kafka"
    ) {
      setKind(next);
      if (!portCustomized.current && next !== "http")
        setConfig((current) => ({
          ...current,
          port: ConnectionDefaults.portFor(next),
        }));
    }
  };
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
        <div
          hidden={section !== undefined && section !== "address"}
          data-connection-section="address"
        >
          <div className="connection-form-grid">
            <Field label="名称">
              <Input
                required
                value={name}
                disabled={disabled}
                onChange={(event) => setName(event.target.value)}
              />
            </Field>
            <Field label="类型">
              <Select
                required
                value={selectedType}
                disabled={disabled || category === "http"}
                onChange={(event) => changeType(event.target.value)}
              >
                {category !== "http" && (
                  <>
                    <option value="" disabled>
                      请选择 Doris 版本
                    </option>
                    <option value="doris-2">Doris 2</option>
                    <option value="doris-4">Doris 4</option>
                    <option value="sql">MySQL</option>
                    <option value="postgresql">PostgreSQL</option>
                    <option value="sqlserver">SQL Server</option>
                    <option value="clickhouse">ClickHouse</option>
                    <option value="starrocks">StarRocks</option>
                    <option value="redis">Redis</option>
                    {!category && <option value="kafka">Kafka</option>}
                  </>
                )}
                {category !== "database" && (
                  <option value="http">HTTP API</option>
                )}
              </Select>
            </Field>
          </div>
        </div>
        <ConnectionConfigForm
          section={section}
          value={config}
          kind={kind}
          showDorisVersion={false}
          disabled={disabled}
          onChange={setConfig}
          onDirtyChange={setJsonDirty}
          onPortCustomize={() => {
            portCustomized.current = true;
          }}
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
            kind={kind}
            value={credential}
            onChange={setCredential}
            disabled={disabled}
          />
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
          notice={
            state.submitted
              ? "连接已登记；重试仅重新读取，不会重复创建。"
              : undefined
          }
        />
        <Button
          disabled={disabled || jsonDirty}
          loading={probe.pending}
          onClick={() =>
            void probe.test("/connections/test", () =>
              connectionDraftTestBody({ kind, config, credential }),
            )
          }
        >
          {probe.pending ? "正在测试…" : "测试连接"}
        </Button>
        <Button
          variant="primary"
          disabled={
            !canManage ||
            state.pending ||
            probe.pending ||
            (!state.submitted && jsonDirty)
          }
          type={state.submitted ? "button" : "submit"}
          onClick={state.submitted ? () => void save() : undefined}
        >
          {state.submitted ? "重新读取已登记连接" : "登记连接"}
        </Button>
      </div>
    </form>
  );
}
