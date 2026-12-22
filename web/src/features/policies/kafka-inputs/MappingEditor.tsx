/** 单个触发器的固定来源、字段映射和显式 Schema 升级；消息预览由专用组件请求服务端。 */
import { useCallback, useState } from "react";
import type { JsonObject, PolicyBundle } from "../../../api/contracts";
import type { KafkaInputEntry } from "../../../api/kafkaInputContracts";
import { kafkaInputConstraints } from "../../../api/generated/kafkaInputConstraints";
import {
  Button,
  Disclosure,
  Feedback,
  Field,
  Input,
  JsonDetails,
  Loading,
} from "../../../components/ui";
import { useRequest } from "../../../hooks/useRequest";
import { usePolicyInput } from "../PolicyDraftInputs";
import { kafkaInputApi } from "./api";
import { KafkaInputEditorDefaults } from "./constants";
import { FieldSourcePicker } from "./FieldSourcePicker";
import { KafkaInputPreview } from "./KafkaInputPreview";
import { mergeMappingInputSchema } from "./mapping";

export function MappingEditor({
  changeId,
  mapping,
  latestRevision,
  latestDigest,
  bundle,
  disabled,
  active,
  onChange,
  onRemove,
  onSchema,
}: {
  changeId: string;
  mapping: KafkaInputEntry;
  latestRevision?: number;
  latestDigest?: string | null;
  bundle: PolicyBundle;
  disabled: boolean;
  active: boolean;
  onChange: (mapping: KafkaInputEntry) => void;
  onRemove: () => void;
  onSchema: (schema: JsonObject) => void;
}) {
  const [inspectRevision, setInspectRevision] = useState<number>();
  const [newField, setNewField] = useState("");
  const [newPointer, setNewPointer] = useState<string>();
  const [error, setError] = useState("");
  usePolicyInput(Boolean(newField) || newPointer !== undefined);
  const revision = inspectRevision ?? mapping.source_revision;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        kafkaInputApi.source({
          changeId,
          triggerId: mapping.trigger_id,
          revision,
          signal,
        }),
      [changeId, mapping.trigger_id, revision],
    ),
  );
  const showingNew =
    query.data !== undefined &&
    query.data.source_revision !== mapping.source_revision;
  const fields = query.data?.fields ?? [];
  const locked = disabled || query.loading || !query.data || showingNew;
  const wallet = mapping.cashier_withdraw_v1_site;
  const orderRequest = kafkaInputConstraints.cashierWithdrawRequest;
  const canUseWallet =
    !Object.keys(mapping.data).length &&
    Object.entries(mapping.request).every(
      ([key, value]) =>
        !value || value === orderRequest[key as keyof typeof orderRequest],
    );
  return (
    <section className="kafka-input-mapping" aria-label="当前消息映射">
      <div className="kafka-input-heading">
        <h3>{query.data?.name ?? "消息映射"}</h3>
        <span className="muted">固定来源 r{mapping.source_revision}</span>
        <Button disabled={disabled} onClick={onRemove}>
          移除此映射
        </Button>
      </div>
      <Loading
        loading={query.loading}
        error={query.error}
        retry={query.reload}
      />
      {latestRevision &&
        latestDigest !== undefined &&
        latestDigest !== mapping.source_schema_digest &&
        !showingNew && (
          <div className="kafka-input-schema-notice">
            <p>
              触发器消息 Schema 已更新，当前映射仍使用 r
              {mapping.source_revision}。
            </p>
            <Button
              disabled={disabled}
              onClick={() => setInspectRevision(latestRevision)}
            >
              查看最新 Schema
            </Button>
          </div>
        )}
      {showingNew && (
        <div className="kafka-input-schema-notice">
          <JsonDetails
            title={`待采用来源 r${query.data?.source_revision} Schema`}
            value={query.data?.message_schema}
          />
          <Button
            disabled={
              disabled ||
              !query.data?.message_schema ||
              !query.data.schema_digest
            }
            onClick={() => {
              const source = query.data;
              if (source?.message_schema && source.schema_digest) {
                onChange({
                  ...mapping,
                  source_revision: source.source_revision,
                  source_schema: source.message_schema,
                  source_schema_digest: source.schema_digest,
                });
                setInspectRevision(undefined);
              }
            }}
          >
            采用此 Schema，保留字段映射
          </Button>
          <Button onClick={() => setInspectRevision(undefined)}>
            保留原修订
          </Button>
        </div>
      )}
      <Disclosure title="钱包提现订单 PO">
        <Field
          label="订单站点 siteId"
          help="填写后按 CashierWithdrawOrderPO 接入，只接受此站点。请在空白映射中启用。"
        >
          <Input
            value={wallet ?? ""}
            disabled={locked || !canUseWallet}
            onChange={(event) => {
              const site = event.target.value;
              if (site)
                onChange({
                  ...mapping,
                  request: { ...orderRequest },
                  cashier_withdraw_v1_site: site,
                });
              else {
                const next = { ...mapping };
                delete next.cashier_withdraw_v1_site;
                onChange(next);
              }
            }}
          />
        </Field>
      </Disclosure>
      {wallet ? (
        <p>
          订单号 orderId 用于幂等和业务关联，userId
          转为字符串。金额按订单汇率折算为 USDT。
        </p>
      ) : (
        <>
          <p className="muted">
            四个标准字段必须显式取值。事件时间需要时区；可选来源缺失也会拒绝，不自动补默认值。
          </p>
          <div className="kafka-input-standard-fields">
            {KafkaInputEditorDefaults.requestFields.map(({ name, label }) => {
              return (
                <FieldSourcePicker
                  key={name}
                  label={`${label} · ${name}`}
                  value={mapping.request[name]}
                  fields={fields}
                  disabled={locked}
                  onChange={(pointer) =>
                    onChange({
                      ...mapping,
                      request: { ...mapping.request, [name]: pointer },
                    })
                  }
                />
              );
            })}
          </div>
          <h4>业务输入 data</h4>
          {Object.entries(mapping.data).map(([name, pointer]) => (
            <div className="kafka-input-business-field" key={name}>
              <FieldSourcePicker
                label={`业务字段 ${name}`}
                value={pointer}
                fields={fields}
                allowRoot
                disabled={locked}
                onChange={(value) =>
                  onChange({
                    ...mapping,
                    data: { ...mapping.data, [name]: value },
                  })
                }
              />
              <Button
                disabled={locked}
                aria-label={`移除业务字段 ${name}`}
                onClick={() => {
                  const next = { ...mapping.data };
                  delete next[name];
                  onChange({ ...mapping, data: next });
                }}
              >
                移除
              </Button>
            </div>
          ))}
          <div className="kafka-input-add-field">
            <Field label="新业务字段名">
              <Input
                disabled={locked}
                value={newField}
                placeholder="amount"
                onChange={(event) => setNewField(event.target.value)}
              />
            </Field>
            <FieldSourcePicker
              label="新业务字段来源"
              value={newPointer}
              fields={fields}
              allowRoot
              disabled={locked}
              onChange={setNewPointer}
            />
            <Button
              disabled={
                locked ||
                newPointer === undefined ||
                !newField.trim() ||
                Object.keys(mapping.data).length >=
                  KafkaInputEditorDefaults.maxDataFields
              }
              onClick={() => {
                if (newPointer === undefined) return;
                const name = newField.trim();
                if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
                  setError(
                    "字段名须以字母或下划线开头，仅含字母、数字和下划线。",
                  );
                  return;
                }
                if (
                  KafkaInputEditorDefaults.reservedNames.has(name) ||
                  Object.hasOwn(mapping.data, name)
                ) {
                  setError("此名称已存在或属于执行请求保留字段。");
                  return;
                }
                onChange({
                  ...mapping,
                  data: { ...mapping.data, [name]: newPointer },
                });
                setNewField("");
                setNewPointer(undefined);
                setError("");
              }}
            >
              添加业务字段
            </Button>
          </div>
          <p className="muted">
            业务字段可通过 request.amount 或 request.data.amount
            读取；选择整个消息正文可将原文对象放入 data.payload。
          </p>
          <Disclosure title="策略输入类型与固定来源">
            <Button
              disabled={
                locked ||
                Object.values(mapping.request).some((pointer) => !pointer)
              }
              onClick={() => {
                try {
                  onSchema(mergeMappingInputSchema(bundle, mapping));
                  setError("");
                } catch (cause) {
                  setError(
                    cause instanceof Error
                      ? cause.message
                      : "输入类型合并失败。",
                  );
                }
              }}
            >
              将映射类型合并到策略输入 Schema
            </Button>
            <p className="muted">
              显式合并会保留已有约束；类型冲突需先处理。消息 Schema
              描述原文，策略输入 Schema 描述映射后的 request。
            </p>
            <JsonDetails
              title="固定消息 Schema"
              value={mapping.source_schema}
            />
            <JsonDetails title="策略输入 Schema" value={bundle.input_schema} />
            <JsonDetails title="完整映射配置" value={mapping} />
          </Disclosure>
        </>
      )}
      <Feedback placement="inline" error={error} />
      <Button
        variant="quiet"
        onClick={() => {
          setNewField("");
          setNewPointer(undefined);
        }}
        disabled={Boolean(wallet) || (!newField && newPointer === undefined)}
      >
        清除新字段输入
      </Button>
      <KafkaInputPreview
        changeId={changeId}
        mapping={mapping}
        inputSchema={bundle.input_schema}
        active={active && !showingNew}
      />
    </section>
  );
}
