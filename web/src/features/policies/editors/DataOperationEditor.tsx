/** 在节点内编辑查询与输出。共享操作及连接仍写入同一个 Workflow 草稿。 */
import {
  PolicyJsonEditor,
  usePolicyDraftInputs,
  usePolicyInput,
} from "../PolicyDraftInputs";
import { useRef, useState, type ReactNode } from "react";
import {
  type DataOperation,
  type PolicyBundle,
  type PolicyNode,
  operationSchema,
} from "../../../api/contracts";
import {
  Disclosure,
  Button,
  Input,
  Select,
  Textarea,
  Field,
  Feedback,
} from "../../../components/ui";
import { FeatureContractEditor } from "./FeatureContractEditor";
import { TemporalParametersEditor } from "./TemporalParametersEditor";
import { ConnectionPicker } from "./ConnectionPicker";
import { DataOutputFields } from "./DataOutputFields";
import { QualityEditor } from "./QualityEditor";
import { SchemaFieldsEditor } from "./SchemaFieldsEditor";
import { OperationDefaults } from "./operationDefaults";
import "./data-operation.css";
interface DataOperationEditorProps {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
  /** 节点绑定紧邻查询展示，仍由节点编辑器拥有数据与更新逻辑。 */
  inputBindings?: ReactNode;
}
/** 创建和修改操作时一并保留固定连接、预算与现有的高级字段。 */
export function DataOperationEditor({
  node,
  bundle,
  disabled,
  onChange,
  inputBindings,
}: DataOperationEditorProps) {
  const [name, setName] = useState("");
  usePolicyInput(Boolean(name));
  const [error, setError] = useState("");
  const { protect } = usePolicyDraftInputs();
  const reference = node.config.operation_ref ?? "";
  const operation = bundle.operations[reference];
  const connection = operation && bundle.connections[operation.connection_ref];
  const inputLocation = inputBindings ? "下方的输入绑定" : "“选择输入”";
  const queryEditor = useRef<HTMLTextAreaElement>(null);
  const parameterNames = [
    ...new Set([
      ...Object.keys(node.bindings),
      ...Object.keys(operation?.time_parameters ?? {}),
    ]),
  ];
  const sqlNames = parameterNames.filter((key) =>
    /^[A-Za-z_][A-Za-z0-9_]*$/.test(key),
  );
  const outputNames = Object.keys(operation?.outputs ?? {});
  const declaredNames = Object.keys(operation?.features ?? {});
  const missingDetails = outputNames.filter((name) => {
    const definition = operation?.features?.[name];
    const temporal = definition?.temporal;
    return (
      !definition?.value_schema.type ||
      !definition.unit ||
      temporal?.kind !== "source" ||
      !temporal.event_time_path ||
      !temporal.available_at_path ||
      !temporal.watermark_path
    );
  });
  const timeParameters = operation?.time_parameters ?? {};
  const conflicts = Object.keys(timeParameters).filter((name) =>
    Object.hasOwn(node.bindings, name),
  );
  const orphanParameters = Object.entries(timeParameters)
    .filter(([, parameter]) => !outputNames.includes(parameter.feature))
    .map(([name]) => name);
  const select = (key: string, next = bundle) =>
    onChange({
      ...next,
      graph: {
        ...next.graph,
        nodes: next.graph.nodes.map((item) =>
          item.id === node.id
            ? { ...item, config: { ...item.config, operation_ref: key } }
            : item,
        ),
      },
    });
  const update = (value: DataOperation, next = bundle) =>
    onChange({
      ...next,
      operations: { ...next.operations, [reference]: value },
    });
  const users = bundle.graph.nodes.filter(
    (item) => item.config.operation_ref === reference,
  ).length;
  const validation = operation && operationSchema.safeParse(operation);
  function insertParameter(placeholder: string) {
    const editor = queryEditor.current;
    if (disabled || !operation || !editor) return;
    const { value, selectionStart, selectionEnd } = editor;
    const query =
      value.slice(0, selectionStart) + placeholder + value.slice(selectionEnd);
    update({ ...operation, query });
    const caret = selectionStart + placeholder.length;
    editor.focus();
    requestAnimationFrame(() => {
      if (editor.value === query) editor.setSelectionRange(caret, caret);
    });
  }
  return (
    <section className="policy-data-operation">
      <Disclosure
        title="数据操作与连接"
        defaultOpen={!connection}
        description={
          connection
            ? `${reference} · ${connection.kind} r${connection.revision}`
            : operation
              ? "请选择数据库或 HTTP API 连接。"
              : "先选已有操作，或为本节点创建一个新操作。"
        }
      >
        <Field label="数据操作">
          <Select
            disabled={disabled}
            value={reference}
            onChange={(event) => {
              const key = event.target.value;
              protect(() => select(key));
            }}
          >
            <option value="">选择已有操作</option>
            {Object.keys(bundle.operations).map((key) => (
              <option key={key}>{key}</option>
            ))}
          </Select>
        </Field>
        <Disclosure title="新建数据操作" defaultOpen={!operation}>
          <div className="policy-mapping-row">
            <Field label="新数据操作名称">
              <Input
                disabled={disabled}
                value={name}
                placeholder="account-summary"
                onChange={(event) => setName(event.target.value)}
              />
            </Field>
            <Button
              type="button"
              disabled={disabled || !name.trim()}
              onClick={() => {
                const key = name.trim();
                if (Object.hasOwn(bundle.operations, key)) {
                  setError("操作名称已存在，请选择已有操作。");
                  return;
                }
                select(key, {
                  ...bundle,
                  operations: {
                    ...bundle.operations,
                    [key]: {
                      revision: 1,
                      connection_ref: "",
                      read_only: true,
                      timeout_seconds: OperationDefaults.timeoutSeconds,
                      max_rows: OperationDefaults.maxRows,
                      max_bytes: OperationDefaults.maxBytes,
                      outputs: {},
                    },
                  },
                });
                setName("");
                setError("");
              }}
            >
              创建操作
            </Button>
          </div>
        </Disclosure>
        {operation && (
          <ConnectionPicker
            bundle={bundle}
            selected={operation.connection_ref}
            disabled={disabled}
            onChange={(next, key) =>
              update({ ...operation, connection_ref: key }, next)
            }
          />
        )}
      </Disclosure>
      <Feedback placement="inline" error={error} />
      {operation && (
        <>
          {users > 1 && (
            <p className="muted">
              此操作由 {users} 个节点共用，修改会影响这些节点。
            </p>
          )}
          {conflicts.length > 0 && (
            <Feedback
              placement="inline"
              error={`${conflicts.join("、")} 已用作可信时间参数，请为同名输入改名或移除它。`}
            />
          )}
          {connection?.kind === "http" ? (
            <div className="data-request">
              <div className="data-http-fields">
                <Field label="HTTP 方法">
                  <Select
                    disabled={disabled}
                    value={operation.method ?? "GET"}
                    onChange={(event) => {
                      const method = event.target.value;
                      if (method === "GET" || method === "POST")
                        update({ ...operation, method });
                    }}
                  >
                    <option>GET</option>
                    <option>POST</option>
                  </Select>
                </Field>
                <Field
                  label="HTTP 相对路径"
                  error={
                    operation.path &&
                    (!operation.path.startsWith("/") ||
                      operation.path.startsWith("//") ||
                      operation.path.includes("\\"))
                      ? "请使用以单个 / 开头的路径，如 /v1/account。"
                      : undefined
                  }
                >
                  <Input
                    disabled={disabled}
                    value={operation.path ?? ""}
                    placeholder="/v1/account/summary"
                    onChange={(event) =>
                      update({ ...operation, path: event.target.value })
                    }
                  />
                </Field>
              </div>
              <p className="muted">
                在{inputLocation}中配置请求参数。
                {operation.method === "POST"
                  ? "POST 只读接口接收 JSON 请求体。"
                  : "GET 将标量作为查询参数发送。"}
              </p>
              {parameterNames.length > 0 && (
                <p className="data-http-parameters">
                  {operation.method === "POST" ? "请求体字段" : "查询参数"} ·{" "}
                  {parameterNames.join("、")}
                </p>
              )}
            </div>
          ) : (
            <>
              <div className="policy-query-editor data-request">
                <Field label="参数化 SQL">
                  <Textarea
                    ref={queryEditor}
                    rows={5}
                    spellCheck={false}
                    disabled={disabled}
                    value={operation.query ?? ""}
                    placeholder={
                      connection?.kind === "clickhouse"
                        ? "SELECT account_id, score FROM review_scores WHERE account_id = {account_id:String}"
                        : "SELECT account_id, score FROM review_scores WHERE account_id = :account_id"
                    }
                    onChange={(event) =>
                      update({ ...operation, query: event.target.value })
                    }
                  />
                </Field>
                {sqlNames.length > 0 && (
                  <div
                    className="data-sql-parameters"
                    role="group"
                    aria-label="插入 SQL 参数"
                  >
                    <span>插入参数</span>
                    {sqlNames.map((key) => {
                      const token =
                        connection?.kind === "clickhouse"
                          ? `{${key}:String}`
                          : `:${key}`;
                      return (
                        <Button
                          key={key}
                          disabled={disabled}
                          aria-label={`插入 ${token}`}
                          title={
                            Object.hasOwn(timeParameters, key)
                              ? "由系统提供，可在“可信时间参数”中调整"
                              : `来自 ${node.bindings[key]}`
                          }
                          onClick={() => insertParameter(token)}
                        >
                          <code>{token}</code>
                          {Object.hasOwn(timeParameters, key) && (
                            <small>系统时间</small>
                          )}
                        </Button>
                      );
                    })}
                  </div>
                )}
                <p className="muted">
                  仅支持只读查询。业务参数在{inputLocation}中绑定同名字段。
                  {connection?.kind === "clickhouse"
                    ? "按实际类型填写占位符，如 {account_id:String}。"
                    : "用 :参数名 引用输入。"}
                </p>
              </div>
            </>
          )}
          {!connection && (
            <Feedback
              placement="inline"
              error="请在“数据操作与连接”中选择一个连接。"
            />
          )}
        </>
      )}
      {inputBindings}
      {operation && (
        <>
          {validation && !validation.success && (
            <Feedback
              placement="inline"
              error={validation.error.issues
                .map((issue) => `${issue.path.join(".")}：${issue.message}`)
                .join("；")}
            />
          )}
          <DataOutputFields
            key={reference}
            operation={operation}
            http={connection?.kind === "http"}
            disabled={disabled}
            onChange={update}
          />
          {(outputNames.length > 0 || declaredNames.length > 0) && (
            <Disclosure
              title="输出类型与时间来源"
              defaultOpen={missingDetails.length > 0}
              description={
                missingDetails.length
                  ? `请补齐 ${missingDetails.join("、")} 的类型、单位和来源时间路径。`
                  : undefined
              }
            >
              <FeatureContractEditor
                names={outputNames}
                value={operation.features ?? {}}
                source
                bindings={[]}
                disabled={disabled}
                onChange={(features) => update({ ...operation, features })}
              />
            </Disclosure>
          )}
          <SchemaFieldsEditor
            label="操作输入参数类型"
            value={operation.input_schema ?? {}}
            disabled={disabled}
            onChange={(input_schema) => update({ ...operation, input_schema })}
          />
          {orphanParameters.length > 0 && (
            <Feedback
              placement="inline"
              error={`请在“可信时间参数”中为 ${orphanParameters.join("、")} 重选输出字段，或移除不再需要的参数。`}
            />
          )}
          <TemporalParametersEditor
            names={declaredNames}
            value={operation.time_parameters ?? {}}
            disabled={disabled}
            onChange={(time_parameters) =>
              update({ ...operation, time_parameters })
            }
          />
          <QualityEditor
            featureMode
            value={operation.quality ?? {}}
            disabled={disabled}
            onChange={(quality) => update({ ...operation, quality })}
          />
          <Disclosure
            title="取数预算与修订"
            description="限制单次查询的时间、返回行数与响应大小。"
          >
            <div className="policy-budget-grid">
              <Field label="取数超时（秒）">
                <Input
                  type="number"
                  min={0.001}
                  max={300}
                  step="any"
                  disabled={disabled}
                  value={
                    operation.timeout_seconds ??
                    OperationDefaults.timeoutSeconds
                  }
                  onChange={(event) =>
                    update({
                      ...operation,
                      timeout_seconds: Number(event.target.value),
                    })
                  }
                />
              </Field>
              <Field label="最大返回行数">
                <Input
                  type="number"
                  min={1}
                  max={10000}
                  disabled={disabled}
                  value={operation.max_rows ?? OperationDefaults.maxRows}
                  onChange={(event) =>
                    update({
                      ...operation,
                      max_rows: Number(event.target.value),
                    })
                  }
                />
              </Field>
              <Field label="最大响应字节数">
                <Input
                  type="number"
                  min={1}
                  max={10485760}
                  disabled={disabled}
                  value={operation.max_bytes ?? OperationDefaults.maxBytes}
                  onChange={(event) =>
                    update({
                      ...operation,
                      max_bytes: Number(event.target.value),
                    })
                  }
                />
              </Field>
              <Field label="操作修订">
                <Input
                  type="number"
                  min={1}
                  value={operation.revision ?? 1}
                  disabled={disabled}
                  onChange={(event) =>
                    update({
                      ...operation,
                      revision: Number(event.target.value),
                    })
                  }
                />
              </Field>
            </div>
          </Disclosure>
          <Disclosure title="高级操作配置">
            <PolicyJsonEditor
              key={reference}
              label="数据操作 JSON"
              value={operation}
              disabled={disabled}
              onApply={(value) => update(operationSchema.parse(value))}
            />
          </Disclosure>
        </>
      )}
    </section>
  );
}
