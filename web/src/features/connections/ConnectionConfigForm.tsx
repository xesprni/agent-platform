/** 地址、安全、协议高级参数与原始编辑共用草稿；切章节不卸载 JSON。 */
import {
  Disclosure,
  Field,
  Input,
  JsonEditor,
  Select,
  Toggle,
} from "../../components/ui";
import { useEffect, useState } from "react";
import { KafkaConnectionFields } from "./KafkaConnectionFields";
import { ConnectionAdvancedFields } from "./ConnectionAdvancedFields";
import {
  applicableConnectionConfig,
  mergeConnectionConfigDraft,
} from "./configuration";

import { policyConnectionConfigSchema } from "../../api/contracts";
import {
  type ConnectionConfig,
  type ConnectionKind,
  ConnectionDefaults,
} from "./types";
export type ConnectionFormSection =
  | "address"
  | "limits"
  | "json"
  | "credentials";
interface Props {
  section?: ConnectionFormSection;
  value: ConnectionConfig;
  kind: ConnectionKind;
  disabled: boolean;
  onChange: (value: ConnectionConfig) => void;
  onDirtyChange?: (dirty: boolean) => void;
  onPortCustomize?: () => void;
  showDorisVersion?: boolean;
}
export function ConnectionConfigForm({
  section,
  value,
  kind,
  disabled,
  onChange,
  onDirtyChange,
  onPortCustomize,
  showDorisVersion = true,
}: Props) {
  const [rawDirty, setRawDirty] = useState(false);
  useEffect(() => {
    onDirtyChange?.(rawDirty);
  }, [rawDirty, onDirtyChange]);
  const update = (patch: Partial<ConnectionConfig>) =>
    onChange({ ...value, ...patch });
  return (
    <div className="form-stack">
      <fieldset
        hidden={section !== undefined && section !== "address"}
        data-connection-section="address"
        className="connection-config-group connection-config-group--address"
      >
        <legend className="sr-only">连接地址</legend>
        {kind === "doris" && showDorisVersion && (
          <Field
            label="Doris 版本"
            help="固定在本次连接修订中。历史未声明版本时不会自动推断。"
          >
            <Select
              value={value.doris_version ?? ""}
              disabled={disabled}
              onChange={(event) => {
                const version = event.target.value;
                if (version === "2" || version === "4")
                  update({ doris_version: version === "2" ? 2 : 4 });
                else if (version === "") {
                  const next = { ...value };
                  delete next.doris_version;
                  onChange(next);
                }
              }}
            >
              <option value="">版本未声明（历史兼容）</option>
              <option value="2">Doris 2</option>
              <option value="4">Doris 4</option>
            </Select>
          </Field>
        )}
        {kind === "kafka" ? (
          <KafkaConnectionFields
            value={value}
            disabled={disabled}
            onChange={onChange}
          />
        ) : kind === "http" ? (
          <Field label="Base URL">
            <Input
              type="url"
              required
              value={value.base_url ?? ""}
              disabled={disabled}
              onChange={(event) => update({ base_url: event.target.value })}
            />
          </Field>
        ) : (
          <>
            <Field label="主机">
              <Input
                required
                value={value.host ?? ""}
                disabled={disabled}
                onChange={(event) => update({ host: event.target.value })}
              />
            </Field>
            <Field
              label="端口"
              help={
                kind === "clickhouse"
                  ? "HTTP(S)接口：HTTPS通常为8443，HTTP通常为8123；不是原生TCP端口9000。"
                  : kind === "starrocks"
                    ? "FE节点的MySQL协议端口，通常为9030。"
                    : kind === "sqlserver"
                      ? "SQL Server 默认使用1433端口，连接通过 ODBC Driver 18。"
                    : undefined
              }
            >
              <Input
                type="number"
                required
                min={1}
                max={65535}
                value={value.port ?? ConnectionDefaults.portFor(kind)}
                disabled={disabled}
                onChange={(event) => {
                  onPortCustomize?.();
                  update({ port: Number(event.target.value) });
                }}
              />
            </Field>
            {kind === "redis" ? (
              <Field label="Redis 数据库编号">
                <Input
                  type="number"
                  min={0}
                  max={255}
                  value={value.redis_database ?? 0}
                  disabled={disabled}
                  onChange={(event) =>
                    update({ redis_database: Number(event.target.value) })
                  }
                />
              </Field>
            ) : (
              <Field
                label="数据库"
                help="可选默认库；留空时SQL使用完整库表名。可访问范围由数据库账号权限决定。"
              >
                <Input
                  value={value.database ?? ""}
                  disabled={disabled}
                  onChange={(event) => update({ database: event.target.value })}
                />
              </Field>
            )}
          </>
        )}
        {kind !== "kafka" && (
          <Toggle
            label="验证 TLS"
            stateLabel="验证 TLS"
            hideLabel
            checked={value.tls ?? true}
            disabled={disabled}
            onCheckedChange={(checked) => update({ tls: checked })}
          />
        )}
        {kind !== "sqlserver" &&
          (kind === "kafka"
            ? value.kafka_security_protocol?.includes("SSL")
            : value.tls !== false) && (
            <div className="connection-config-ca">
              <Field
                label="CA 文件"
                help="自定义证书的服务端路径；使用系统可信证书时留空。"
              >
                <Input
                  value={value.ca_file ?? ""}
                  disabled={disabled}
                  onChange={(event) =>
                    update({ ca_file: event.target.value || null })
                  }
                />
              </Field>
            </div>
          )}
      </fieldset>
      <div
        hidden={section !== undefined && section !== "limits"}
        data-connection-section="limits"
      >
        <Disclosure
          defaultOpen={section !== undefined}
          title="连接池与高级参数"
          description="仅显示当前连接类型实际使用的参数；切换类型请返回基础信息。"
        >
          <ConnectionAdvancedFields
            kind={kind}
            value={value}
            disabled={disabled}
            onChange={onChange}
          />
        </Disclosure>
      </div>
      <div
        hidden={section !== undefined && section !== "json"}
        data-connection-section="json"
      >
        <Disclosure title="高级公开配置" defaultOpen={section !== undefined}>
          <JsonEditor
            label="连接配置 JSON"
            value={applicableConnectionConfig(kind, value)}
            disabled={disabled}
            onDirtyChange={setRawDirty}
            onApply={(config) => {
              const parsed = policyConnectionConfigSchema.safeParse(config);
              if (!parsed.success)
                throw new Error(
                  "连接配置字段类型不正确，请修正 JSON 后重新应用。",
                );
              if ("port" in parsed.data) onPortCustomize?.();
              onChange(mergeConnectionConfigDraft(kind, value, parsed.data));
            }}
          />
        </Disclosure>
      </div>
    </div>
  );
}
