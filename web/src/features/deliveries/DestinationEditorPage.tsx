import { DiagnosticText } from "../../components/DebugMode";
/** 目标配置与认证在资源页面完成，凭据仅写入且不持久化在浏览器。 */
import { useCallback, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, errorMessage } from "../../api/client";
import {
  Button,
  Field,
  Input,
  Loading,
  PageHeader,
  Panel,
  Select,
  Textarea,
  Toggle,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import {
  destinationSchema,
  destinationKind,
  destinationTitles,
  type Destination,
  type DestinationKind,
} from "./destinationContracts";
import type { components } from "../../api/generated/openapi";
import "./destination-editor.css";
type Configuration = components["schemas"]["DestinationConfiguration"];
type AuthMode = "none" | "basic" | "bearer" | "header";
export function DestinationEditorPage() {
  const { kind, id } = useParams(),
    auth = useAuth(),
    parsed = destinationKind.safeParse(kind);
  if (!auth.can("read") || !auth.can("edit") || !auth.can("connections.manage"))
    return <p role="status">当前身份无投递目标管理权限。</p>;
  if (!parsed.success) return <p role="status">投递方式不存在。</p>;
  return id ? (
    <ExistingDestination
      key={`${id}:${auth.user?.id}`}
      id={id}
      kind={parsed.data}
    />
  ) : (
    <DestinationEditor key={`${kind}:${auth.user?.id}`} kind={parsed.data} />
  );
}
function ExistingDestination({
  id,
  kind,
}: {
  id: string;
  kind: DestinationKind;
}) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(`/delivery-destinations/${id}`, destinationSchema, {
          signal,
        }),
      [id],
    ),
  );
  if (!query.data) return <Loading {...query} retry={query.reload} />;
  if (query.data.kind !== kind || query.data.deleted_at)
    return <p role="status">目标类型不匹配或已删除，请返回目录。</p>;
  return (
    <DestinationEditor
      key={`${id}:${query.data.revision}`}
      kind={kind}
      existing={query.data}
    />
  );
}
function DestinationEditor({
  kind,
  existing,
}: {
  kind: DestinationKind;
  existing?: Destination;
}) {
  const navigate = useNavigate(),
    c = existing?.configuration;
  const [name, setName] = useState(existing?.name ?? ""),
    [description, setDescription] = useState(existing?.description ?? "");
  // 配置编辑不切换启停状态；新目标保存后由列表统一启用。
  const enabled = existing?.enabled ?? false;
  const [url, setUrl] = useState(c?.url ?? ""),
    [topic, setTopic] = useState(c?.topic ?? ""),
    [brokers, setBrokers] = useState(
      c?.kafka?.bootstrap_servers.join("\n") ?? "",
    );
  const [protocol, setProtocol] = useState<
      NonNullable<NonNullable<Configuration["kafka"]>["security_protocol"]>
    >(c?.kafka?.security_protocol ?? "PLAINTEXT"),
    [mechanism, setMechanism] = useState<
      NonNullable<NonNullable<Configuration["kafka"]>["sasl_mechanism"]>
    >(c?.kafka?.sasl_mechanism ?? "PLAIN");
  const [mode, setMode] = useState<AuthMode>(
      ["none", "basic", "bearer", "header"].includes(c?.auth_mode ?? "")
        ? (c?.auth_mode as AuthMode)
        : "none",
    ),
    [header, setHeader] = useState(c?.auth_header ?? "X-API-Key"),
    [replace, setReplace] = useState(!existing?.authentication_configured),
    [username, setUsername] = useState(""),
    [password, setPassword] = useState(""),
    [token, setToken] = useState("");
  const [timeout, setTimeout] = useState(c?.timeout_seconds ?? 10),
    [attempts, setAttempts] = useState(c?.max_attempts ?? 5),
    [deadline, setDeadline] = useState(c?.retry_deadline_seconds ?? 86400),
    [maxBytes, setMaxBytes] = useState(c?.max_bytes ?? 1048576);
  const [busy, setBusy] = useState(false),
    [pending, setPending] = useState<{
      id: string;
      operationId: string;
      revision: number;
    } | null>(null),
    [error, setError] = useState("");
  const locked = busy || !!pending,
    sasl = String(protocol).startsWith("SASL"),
    back = `/delivery-channels/${kind}`;
  const check = async () => {
    if (!pending) return;
    setBusy(true);
    setError("");
    try {
      const value = await api.request(
        `/delivery-destinations/${pending.id}`,
        destinationSchema,
      );
      if (
        value.revision !== pending.revision ||
        value.configuration.operation_id !== pending.operationId
      )
        throw new Error(
          "暂未确认本次保存结果，请继续核对或返回目录检查，不要重复提交。",
        );
      setPassword("");
      setToken("");
      setUsername("");
      navigate(back);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    if (locked) return;
    setError("");
    if (!name.trim()) {
      setError("请填写目标名称。");
      return;
    }
    if (kind === "kafka" && (!brokers.trim() || !topic.trim())) {
      setError("请填写 Broker 地址和 Topic。");
      return;
    }
    if (kind !== "kafka" && !url.trim()) {
      setError("请填写完整连接地址。");
      return;
    }
    if (
      ((kind === "kafka" && sasl && replace) ||
        (kind !== "kafka" && mode === "basic" && replace)) &&
      (!username || !password)
    ) {
      setError("请填写认证用户名和密码。");
      return;
    }
    if (
      kind !== "kafka" &&
      replace &&
      ["bearer", "header"].includes(mode) &&
      !token
    ) {
      setError("请填写认证令牌。");
      return;
    }
    const operationId = crypto.randomUUID(),
      id = existing?.id ?? operationId;
    const configuration: Configuration = {
      kind,
      timeout_seconds: timeout,
      max_attempts: attempts,
      retry_deadline_seconds: deadline,
      max_bytes: maxBytes,
      ...(kind === "kafka"
        ? {
            topic: topic.trim(),
            kafka: {
              bootstrap_servers: brokers
                .split(/[,\n]+/)
                .map((x) => x.trim())
                .filter(Boolean),
              security_protocol: protocol,
              sasl_mechanism: mechanism,
              ...(sasl && replace
                ? { credential: { username, password } }
                : {}),
            },
          }
        : {
            url: url.trim(),
            ...(replace
              ? {
                  auth: {
                    mode,
                    username,
                    password,
                    token,
                    header_name: header,
                  },
                }
              : {}),
          }),
    };
    setBusy(true);
    try {
      await api.request(
        `/delivery-destinations${existing ? `/${id}` : ""}`,
        destinationSchema,
        {
          method: existing ? "PATCH" : "POST",
          body: {
            operation_id: operationId,
            name: name.trim(),
            description,
            enabled,
            configuration,
            ...(existing ? { expected_revision: existing.revision } : {}),
          },
        },
      );
      setPassword("");
      setToken("");
      setUsername("");
      navigate(back);
    } catch (e) {
      setError(errorMessage(e));
      if (!(e instanceof ApiError && e.status < 500))
        setPending({
          id,
          operationId,
          revision: existing ? existing.revision + 1 : 1,
        });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="destination-editor-page">
      <PageHeader
        title={`${existing ? "编辑" : "新建"} ${destinationTitles[kind]} 目标`}
        description="目标独立保存，Workflow 通过名称选择引用；认证信息加密保存，不回显。"
      />
      <Panel className="destination-editor-panel">
        <form
          className="destination-editor"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <fieldset disabled={locked} className="destination-editor__fields">
            <legend className="sr-only">投递目标配置</legend>
            <section
              className="destination-editor__section"
              aria-labelledby="destination-basic-heading"
            >
              <h2 id="destination-basic-heading">基本信息</h2>
              <div className="destination-editor__grid">
                <Field label="目标名称">
                  <Input
                    value={name}
                    maxLength={160}
                    onChange={(e) => setName(e.target.value)}
                  />
                </Field>
                <div className="destination-editor__wide">
                  <Field label="目标说明">
                    <Textarea
                      value={description}
                      rows={3}
                      maxLength={2000}
                      onChange={(e) => setDescription(e.target.value)}
                    />
                  </Field>
                </div>
              </div>
              <p className="destination-editor__note">
                启用与停止请在列表操作栏中管理。新建目标默认停用。
              </p>
            </section>
            <section
              className="destination-editor__section"
              aria-labelledby="destination-connection-heading"
            >
              <h2 id="destination-connection-heading">连接与认证</h2>
              <div className="destination-editor__grid">
                {kind === "kafka" ? (
                  <>
                    <div className="destination-editor__wide">
                      <Field
                        label="Kafka Broker 地址"
                        hint="多个 host:port 用逗号或换行分隔。"
                      >
                        <Textarea
                          value={brokers}
                          rows={3}
                          onChange={(e) => setBrokers(e.target.value)}
                        />
                      </Field>
                    </div>
                    <Field label="结果 Topic">
                      <Input
                        value={topic}
                        maxLength={200}
                        onChange={(e) => setTopic(e.target.value)}
                      />
                    </Field>
                    <Field label="安全协议">
                      <Select
                        value={protocol}
                        onChange={(e) => {
                          setProtocol(e.target.value as typeof protocol);
                          setReplace(true);
                          setPassword("");
                          setUsername("");
                        }}
                      >
                        {["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"].map(
                          (x) => (
                            <option key={x}>{x}</option>
                          ),
                        )}
                      </Select>
                    </Field>
                    {sasl && (
                      <Field label="SASL 认证机制">
                        <Select
                          value={mechanism}
                          onChange={(e) =>
                            setMechanism(e.target.value as typeof mechanism)
                          }
                        >
                          {["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"].map(
                            (x) => (
                              <option key={x}>{x}</option>
                            ),
                          )}
                        </Select>
                      </Field>
                    )}
                  </>
                ) : (
                  <div className="destination-editor__wide">
                    <Field
                      label={
                        kind === "http"
                          ? "HTTP API 连接地址"
                          : "WebSocket 连接地址"
                      }
                      hint={
                        kind === "http"
                          ? "完整 http(s) 地址，投递方式为 POST JSON。"
                          : "完整 ws(s) 地址，接收端需返回同 event_id 且 status=accepted 的确认。"
                      }
                    >
                      <Input
                        value={url}
                        placeholder={
                          kind === "http"
                            ? "https://example.com/results"
                            : "wss://example.com/results"
                        }
                        onChange={(e) => setUrl(e.target.value)}
                      />
                    </Field>
                  </div>
                )}
                {existing?.authentication_configured && (
                  <div className="destination-editor__wide">
                    <Toggle
                      label="更新认证信息"
                      checked={replace}
                      onCheckedChange={(value) => {
                        setReplace(value);
                        setPassword("");
                        setToken("");
                        setUsername("");
                        if (!value)
                          setMode((c?.auth_mode ?? "none") as AuthMode);
                      }}
                      description="未选择更新时保留现有凭据；认证信息不会回显。"
                    />
                  </div>
                )}
                {kind !== "kafka" && (
                  <Field label="认证方式">
                    <Select
                      disabled={!replace}
                      value={mode}
                      onChange={(e) => {
                        setMode(e.target.value as AuthMode);
                        setUsername("");
                        setPassword("");
                        setToken("");
                      }}
                    >
                      <option value="none">无认证</option>
                      <option value="basic">Basic 用户名 / 密码</option>
                      <option value="bearer">Bearer Token</option>
                      <option value="header">自定义认证请求头</option>
                    </Select>
                  </Field>
                )}
                {((kind === "kafka" && sasl) ||
                  (kind !== "kafka" && mode === "basic")) && (
                  <>
                    <Field label="认证用户名">
                      <Input
                        disabled={!replace}
                        value={username}
                        autoComplete="off"
                        maxLength={512}
                        onChange={(e) => setUsername(e.target.value)}
                      />
                    </Field>
                    <Field label="认证密码">
                      <Input
                        disabled={!replace}
                        value={password}
                        type="password"
                        autoComplete="new-password"
                        maxLength={4096}
                        onChange={(e) => setPassword(e.target.value)}
                      />
                    </Field>
                  </>
                )}
                {kind !== "kafka" && mode === "header" && (
                  <Field label="认证请求头名称">
                    <Input
                      value={header}
                      disabled={!replace}
                      onChange={(e) => setHeader(e.target.value)}
                    />
                  </Field>
                )}
                {kind !== "kafka" && ["bearer", "header"].includes(mode) && (
                  <Field label="认证令牌">
                    <Input
                      value={token}
                      disabled={!replace}
                      type="password"
                      autoComplete="new-password"
                      maxLength={4096}
                      onChange={(e) => setToken(e.target.value)}
                    />
                  </Field>
                )}
              </div>
            </section>
            <section
              className="destination-editor__section"
              aria-labelledby="destination-budget-heading"
            >
              <h2 id="destination-budget-heading">投递参数</h2>
              <div className="destination-editor__grid">
                <Field label="单次投递超时（秒）">
                  <Input
                    type="number"
                    min={1}
                    max={120}
                    value={timeout}
                    onChange={(e) => setTimeout(Number(e.target.value))}
                  />
                </Field>
                <Field label="自动尝试上限">
                  <Input
                    type="number"
                    min={1}
                    max={20}
                    value={attempts}
                    onChange={(e) => setAttempts(Number(e.target.value))}
                  />
                </Field>
                <Field label="重试总期限（秒）">
                  <Input
                    type="number"
                    min={30}
                    max={604800}
                    value={deadline}
                    onChange={(e) => setDeadline(Number(e.target.value))}
                  />
                </Field>
                <Field label="结果体积上限（字节）">
                  <Input
                    type="number"
                    min={1024}
                    max={16777216}
                    value={maxBytes}
                    onChange={(e) => setMaxBytes(Number(e.target.value))}
                  />
                </Field>
              </div>
            </section>
          </fieldset>
          {error && (
            <p role="alert">
              <DiagnosticText value={error} />
            </p>
          )}
          <div className="destination-editor__actions">
            <Link
              className="ui-button ui-button--secondary ui-button--small destination-editor__back"
              to={back}
            >
              返回投递目标列表
            </Link>
            {pending ? (
              <Button
                variant="primary"
                disabled={busy}
                onClick={() => void check()}
              >
                核对保存结果
              </Button>
            ) : (
              <Button variant="primary" type="submit" disabled={busy}>
                {busy ? "保存中…" : "保存投递目标"}
              </Button>
            )}
          </div>
        </form>
      </Panel>
    </div>
  );
}
