/** 输出与规则共用唯一草稿；保存、审核、发布后才影响新运行。 */
import { useState } from "react";
import type { PolicyBundle } from "../../../api/contracts";
import {
  outputKindSchema,
  outputSourceSchema,
  outputStatusSchema,
  resultOutputSchema,
  type ResultOutput,
} from "../../../api/resultOutputContracts";
import {
  Button,
  Checkbox,
  Disclosure,
  Field,
  Input,
  Select,
} from "../../../components/ui";
import { ConnectionPicker } from "../editors/ConnectionPicker";
import { usePolicyInput } from "../PolicyDraftInputs";
import { OutputEditorDefaults } from "./constants";
import { KafkaOutputFields } from "./KafkaOutputFields";
import { DestinationPicker } from "./DestinationPicker";
import { RedisOutputFields } from "./RedisOutputFields";
import { applicationMysqlOutput } from "./draft";
import "./outputs.css";

interface Props {
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
}
export function PolicyOutputsEditor({ bundle, disabled, onChange }: Props) {
  const outputs = bundle.outputs ?? [];
  const [selected, setSelected] = useState(0);
  const [newKind, setNewKind] = useState<ResultOutput["kind"]>("kafka");
  const current = outputs[selected];
  const update = (output: ResultOutput, nextBundle = bundle) =>
    onChange({
      ...nextBundle,
      outputs: outputs.map((item, index) =>
        index === selected ? output : item,
      ),
    });
  const invalid = outputs.some(
    (item) =>
      !resultOutputSchema.safeParse(item).success ||
      (item.kind !== "mysql" && !item.connection_ref && !item.destination_id) ||
      (item.kind === "kafka" && item.destination_id == null && !item.topic) ||
      (item.kind === "redis" &&
        (!item.redis ||
          (["hash", "stream"].includes(item.redis.data_type) &&
            !Object.keys(item.redis.fields ?? {}).length))),
  );
  const duplicate = outputs.some((item, index) =>
    outputs.some(
      (other, otherIndex) => index !== otherIndex && other.id === item.id,
    ),
  );
  usePolicyInput(!disabled && (invalid || duplicate));
  return (
    <section className="policy-outputs form-stack">
      <p>
        选择已创建的独立投递目标。每次接受运行时固定目标配置；快照回放与模拟不对外输出。
      </p>
      <div className="form-grid">
        <Field label="选择输出目标">
          <Select
            value={String(selected)}
            disabled={!outputs.length}
            onChange={(event) => setSelected(Number(event.target.value))}
          >
            {!outputs.length && <option value="0">尚未配置输出</option>}
            {outputs.map((item, index) => (
              <option key={index} value={String(index)}>
                {item.id || "未命名"} · {OutputEditorDefaults.kinds[item.kind]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="新增目标类型">
          <Select
            value={newKind}
            disabled={disabled}
            onChange={(event) =>
              setNewKind(outputKindSchema.parse(event.target.value))
            }
          >
            {Object.entries(OutputEditorDefaults.kinds).map(([kind, label]) => (
              <option key={kind} value={kind}>
                {label}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <div className="toolbar">
        <Button
          disabled={
            disabled || outputs.length >= OutputEditorDefaults.maxTargets
          }
          onClick={() => {
            onChange({
              ...bundle,
              outputs: [...outputs, OutputEditorDefaults.output(newKind)],
            });
            setSelected(outputs.length);
          }}
        >
          添加输出目标
        </Button>
        {current && (
          <Button
            disabled={disabled}
            onClick={() => {
              onChange({
                ...bundle,
                outputs: outputs.filter((_, index) => index !== selected),
              });
              setSelected(0);
            }}
          >
            移除当前输出目标
          </Button>
        )}
      </div>
      {!disabled && (invalid || duplicate) && (
        <p role="status">
          {duplicate
            ? "输出目标编号不能重复。"
            : "请补齐目标编号及输出字段；外部投递还需选择独立投递目标。"}
        </p>
      )}
      {current && (
        <div key={`${selected}:${current.kind}`} className="form-stack">
          <Field
            label="输出目标编号"
            error={
              !current.id || duplicate ? "填写本策略内唯一编号。" : undefined
            }
          >
            <Input
              disabled={disabled}
              value={current.id}
              onChange={(event) =>
                update({ ...current, id: event.target.value })
              }
            />
          </Field>
          {["kafka", "http", "websocket"].includes(current.kind) &&
            (current.destination_id != null ? (
              <DestinationPicker
                kind={current.kind as "kafka" | "http" | "websocket"}
                value={current.destination_id}
                disabled={disabled}
                onChange={(destination_id) =>
                  update({ ...current, destination_id })
                }
              />
            ) : (
              <div>
                <p>此历史配置使用流程内连接。可改为引用独立投递目标。</p>
                <Button
                  disabled={disabled}
                  onClick={() =>
                    update({
                      ...current,
                      destination_id: "",
                      connection_ref: undefined,
                      path: undefined,
                      topic: undefined,
                    })
                  }
                >
                  改为引用独立目标
                </Button>
              </div>
            ))}
          {current.kind !== "mysql" && current.destination_id == null && (
            <ConnectionPicker
              bundle={bundle}
              selected={current.connection_ref ?? ""}
              connectionKind={
                current.kind === "websocket" ? "http" : current.kind
              }
              disabled={disabled}
              onChange={(nextBundle, ref) =>
                update({ ...current, connection_ref: ref }, nextBundle)
              }
            />
          )}
          {current.destination_id == null &&
            ["http", "websocket"].includes(current.kind) && (
              <Field
                label={
                  current.kind === "http"
                    ? "HTTP 回调路径"
                    : "WebSocket 推送路径"
                }
                hint={
                  current.kind === "websocket"
                    ? "目标接收结果后需返回同一 event_id 和 status=accepted 的确认。"
                    : "向目标服务 POST JSON 结果，2xx 视为接收确认。"
                }
              >
                <Input
                  value={current.path ?? "/"}
                  disabled={disabled}
                  onChange={(event) =>
                    update({ ...current, path: event.target.value })
                  }
                />
              </Field>
            )}
          {current.kind === "kafka" && (
            <>
              {current.destination_id == null && (
                <Field label="结果 Kafka Topic">
                  <Input
                    value={current.topic ?? ""}
                    disabled={disabled}
                    onChange={(event) =>
                      update({ ...current, topic: event.target.value })
                    }
                  />
                </Field>
              )}
              <KafkaOutputFields
                output={current}
                disabled={disabled}
                onChange={update}
              />
            </>
          )}
          {current.kind === "redis" && (
            <RedisOutputFields
              value={current.redis ?? OutputEditorDefaults.redis()}
              disabled={disabled}
              onChange={(redis) => update({ ...current, redis })}
            />
          )}
          {current.kind === "mysql" &&
            (current.connection_ref != null ? (
              <div>
                <p role="status">
                  此历史输出绑定外部连接 <code>{current.connection_ref}</code>
                  ，当前 MySQL
                  输出使用应用数据库。历史版本保持原样；修改草稿后需重新保存、检查并发布。
                </p>
                <Button
                  disabled={disabled}
                  onClick={() => update(applicationMysqlOutput(current))}
                >
                  改为应用库输出
                </Button>
              </div>
            ) : (
              <p>
                保存到应用数据库的结果表，按固定事件 ID 去重，无需选择连接。
              </p>
            ))}
          <Disclosure title="输出范围与重试预算">
            <fieldset
              disabled={
                disabled || Boolean(current.wallet_withdraw_v1_environment)
              }
            >
              <legend>运行来源（不勾选表示全部正式来源）</legend>
              <div className="output-checks">
                {outputSourceSchema.options.map((source) => (
                  <Checkbox
                    key={source}
                    label={OutputEditorDefaults.sources[source]}
                    checked={current.sources.includes(source)}
                    onChange={(event) =>
                      update({
                        ...current,
                        sources: event.target.checked
                          ? [...current.sources, source]
                          : current.sources.filter((item) => item !== source),
                      })
                    }
                  />
                ))}
              </div>
            </fieldset>
            <fieldset disabled={disabled}>
              <legend>运行终态（至少一个）</legend>
              <div className="output-checks">
                {outputStatusSchema.options.map((status) => (
                  <Checkbox
                    key={status}
                    label={OutputEditorDefaults.statuses[status]}
                    checked={current.statuses.includes(status)}
                    onChange={(event) =>
                      update({
                        ...current,
                        statuses: event.target.checked
                          ? [...current.statuses, status]
                          : current.statuses.filter((item) => item !== status),
                      })
                    }
                  />
                ))}
              </div>
            </fieldset>
            {current.destination_id == null && (
              <div className="form-grid">
                <Field label="单次投递超时（秒）">
                  <Input
                    type="number"
                    min={1}
                    disabled={disabled}
                    value={current.timeout_seconds}
                    onChange={(event) =>
                      update({
                        ...current,
                        timeout_seconds: Number(event.target.value),
                      })
                    }
                  />
                </Field>
                <Field label="自动尝试上限">
                  <Input
                    type="number"
                    min={1}
                    disabled={disabled}
                    value={current.max_attempts}
                    onChange={(event) =>
                      update({
                        ...current,
                        max_attempts: Number(event.target.value),
                      })
                    }
                  />
                </Field>
                <Field label="重试总期限（秒）">
                  <Input
                    type="number"
                    min={1}
                    disabled={disabled}
                    value={current.retry_deadline_seconds}
                    onChange={(event) =>
                      update({
                        ...current,
                        retry_deadline_seconds: Number(event.target.value),
                      })
                    }
                  />
                </Field>
                <Field label="结果体积上限（字节）">
                  <Input
                    type="number"
                    min={1}
                    disabled={disabled}
                    value={current.max_bytes}
                    onChange={(event) =>
                      update({
                        ...current,
                        max_bytes: Number(event.target.value),
                      })
                    }
                  />
                </Field>
              </div>
            )}
          </Disclosure>
        </div>
      )}
    </section>
  );
}
