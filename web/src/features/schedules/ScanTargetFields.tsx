/** 扫描参数明确游标、水位和预算；只编辑受管来源操作，不创建平台业务 SQL。 */
import type { JsonObject } from "../../api/contracts";
import {
  Disclosure,
  Field,
  JsonEditor,
  Input,
  Select,
  Textarea,
} from "../../components/ui";
import { ScheduleResourcePicker } from "./ScheduleResourcePicker";
import {
  numberParameter,
  objectParameter,
  stringParameter,
} from "./parameterValues";
import { ScanDefaults } from "./constants";
export function ScanTargetFields({
  value,
  onChange,
  onRawDirtyChange,
}: {
  value: JsonObject;
  onChange: (value: JsonObject) => void;
  onRawDirtyChange?: (source: string, dirty: boolean) => void;
}) {
  const operation = objectParameter(value.operation);
  const cursor = objectParameter(value.initial_cursor);
  const quality = objectParameter(operation.quality);
  const update = (key: string, next: unknown) =>
    onChange({ ...value, [key]: next });
  const updateOperation = (key: string, next: unknown) =>
    update("operation", {
      ...operation,
      connection_ref: stringParameter(value.connection_id),
      [key]: next,
    });
  return (
    <fieldset className="form-stack">
      <legend>扫描数据来源</legend>
      <ScheduleResourcePicker
        resource="connections"
        label="扫描连接"
        required
        value={stringParameter(value.connection_id)}
        onChange={(id, revision) =>
          onChange({
            ...value,
            connection_id: id,
            connection_revision: revision ?? 1,
            operation: { ...operation, connection_ref: id },
          })
        }
      />
      <Field label="固定连接修订">
        <Input
          required
          type="number"
          min={1}
          value={numberParameter(value.connection_revision, 1)}
          onChange={(event) =>
            update("connection_revision", Number(event.target.value))
          }
        />
      </Field>
      <Field label="参数化扫描 SQL">
        <Textarea
          rows={5}
          value={stringParameter(operation.query)}
          onChange={(event) =>
            updateOperation("query", event.target.value || null)
          }
        />
      </Field>
      <p className="muted">
        SQL 使用 :cursor_event_time、:cursor_event_id、:window_end
        参数，按事件时间和稳定事件 ID 递增排序；HTTP 来源可在下方填写路径。
      </p>
      <Field label="HTTP 路径（SQL 来源留空）">
        <Input
          value={stringParameter(operation.path)}
          onChange={(event) =>
            updateOperation("path", event.target.value || null)
          }
        />
      </Field>
      <Field label="HTTP 方法">
        <Select
          value={stringParameter(operation.method) || "GET"}
          onChange={(event) => updateOperation("method", event.target.value)}
        >
          <option>GET</option>
          <option>POST</option>
        </Select>
      </Field>
      <Field label="初始事件时间（ISO 8601，含时区）">
        <Input
          required
          placeholder="2026-10-23T00:00:00Z"
          value={stringParameter(cursor.event_time)}
          onChange={(event) =>
            update("initial_cursor", {
              ...cursor,
              event_time: event.target.value,
            })
          }
        />
      </Field>
      <Field label="初始事件 ID（可空）">
        <Input
          value={stringParameter(cursor.event_id)}
          onChange={(event) =>
            update("initial_cursor", {
              ...cursor,
              event_id: event.target.value,
            })
          }
        />
      </Field>
      <div className="form-grid">
        <Field label="每批最多事件数">
          <Input
            required
            type="number"
            min={1}
            max={ScanDefaults.batchSizeLimit}
            value={numberParameter(value.batch_size, ScanDefaults.batchSize)}
            onChange={(event) =>
              update("batch_size", Number(event.target.value))
            }
          />
        </Field>
        <Field label="每轮最大批数">
          <Input
            required
            type="number"
            min={1}
            max={ScanDefaults.batchesLimit}
            value={numberParameter(value.max_batches, ScanDefaults.maxBatches)}
            onChange={(event) =>
              update("max_batches", Number(event.target.value))
            }
          />
        </Field>
        <Field label="单次取数超时（秒）">
          <Input
            required
            type="number"
            min={ScanDefaults.minTimeoutSeconds}
            max={ScanDefaults.maxTimeoutSeconds}
            step="any"
            value={numberParameter(
              operation.timeout_seconds,
              ScanDefaults.timeoutSeconds,
            )}
            onChange={(event) =>
              updateOperation("timeout_seconds", Number(event.target.value))
            }
          />
        </Field>
      </div>
      <Field label="来源完整性">
        <Select
          value={stringParameter(value.source_consistency) || "watermark"}
          onChange={(event) => update("source_consistency", event.target.value)}
        >
          <option value="watermark">数据可能迟到，要求完整摄入水位</option>
          <option value="append_only">来源明确保证严格追加</option>
        </Select>
      </Field>
      {value.source_consistency !== "append_only" && (
        <Field label="完整摄入水位路径">
          <Input
            required
            value={stringParameter(quality.watermark_path)}
            onChange={(event) =>
              updateOperation("quality", {
                ...quality,
                watermark_path: event.target.value,
              })
            }
          />
        </Field>
      )}
      <Disclosure title="扫描输出映射与高级预算">
        <JsonEditor
          onDirtyChange={(dirty) => onRawDirtyChange?.("scan", dirty)}
          label="扫描操作 JSON"
          value={operation}
          onApply={(next) => update("operation", next)}
        />
      </Disclosure>
    </fieldset>
  );
}
