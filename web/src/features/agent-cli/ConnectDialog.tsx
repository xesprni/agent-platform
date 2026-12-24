/** 引导创建独立租户连接与私有 Agent 草稿，凭据只在当前弹窗内存中短暂保留。 */
import { cliConstraints } from "../../api/generated/cliConstraints";
import { useId, useState } from "react";
import {
  Button,
  Feedback,
  Field,
  FormDialog,
  Input,
  Select,
} from "../../components/ui";
import {
  cliApi,
  type Preset,
  type Connection,
  type AuthMode,
  type Receipt,
} from "./api";
import { DeviceSteps } from "./DeviceSteps";
import { useDeviceLogin } from "./useDeviceLogin";
import { useCliAction } from "./useCliAction";

const modelId = new RegExp(cliConstraints.modelPattern);

interface ConnectProps {
  cli: Preset["cli"];
  preset: Preset;
  item?: Connection;
  onClose: () => void;
  onSaved: (receipt: Receipt) => void;
}
export function ConnectDialog({
  cli,
  preset,
  item,
  onClose,
  onSaved,
}: ConnectProps) {
  const formId = useId();
  const version = item?.version ?? preset.version;
  const available =
    (item?.device_available ?? preset.device_available) &&
    cli === preset.cli &&
    (!item ||
      (item.cli === cli &&
        (!preset.device_model || item.model_id === preset.device_model))) &&
    cliConstraints.verificationUrlsByCli[cli] &&
    preset.verification_url === cliConstraints.verificationUrlsByCli[cli] &&
    preset.auth_modes.includes("device_code");
  const [mode, setMode] = useState<AuthMode>(
    available && item?.auth_mode === "device_code" ? "device_code" : "api_key",
  );
  const device = Boolean(available) && mode === "device_code";
  const login = useDeviceLogin(onSaved, cli);
  const [name, setName] = useState(item?.name ?? preset.name);
  const [model, setModel] = useState(item?.model_id ?? preset.model_id ?? "");
  const [key, setKey] = useState("");
  const request = useCliAction();
  const locked =
    request.pending || login.busy || request.uncertain || login.uncertain;
  const nameError = name.trim() ? "" : "请输入名称";
  const modelError =
    device && preset.device_model && model !== preset.device_model
      ? `官方登录仅支持 ${preset.device_model}`
      : modelId.test(model)
        ? ""
        : "请填写不含路径或参数的模型 ID";
  const keyError =
    key && !/^[!-~]+$/.test(key) ? "密钥仅允许不含空格的可打印 ASCII 字符" : "";
  const disabled = Boolean(
    nameError ||
      modelError ||
      (!device && (keyError || !key)) ||
      login.busy ||
      login.uncertain ||
      cli !== preset.cli ||
      (item && item.cli !== cli) ||
      !preset.connectable ||
      !version ||
      request.uncertain,
  );
  function submitLabel() {
    if (!device) return request.pending ? "正在验证连接…" : "验证并保存";
    if (login.busy) return "等待验证…";
    return login.error ? "重新登录" : "发起登录";
  }
  function cancelLabel() {
    if (login.busy) return "取消登录";
    return request.uncertain || login.uncertain ? "关闭" : "取消";
  }
  function connect() {
    if (!version || disabled || request.pending) return;
    if (device) {
      void login.start(
        item
          ? { connection_id: item.id, expected_revision: item.revision }
          : {
              create: {
                cli: preset.cli,
                version,
                name: name.trim(),
                model_id: model,
              },
            },
      );
      return;
    }
    void request.run(async (signal) => {
      const result = item
        ? await cliApi.rotate(item, key, signal)
        : await cliApi.connect(
            {
              name: name.trim(),
              cli: preset.cli,
              version,
              model_id: model,
              api_key: key,
            },
            signal,
          );
      if (!signal.aborted) onSaved(result);
    }, "write");
  }
  return (
    <FormDialog
      contextKey={JSON.stringify([cli, version, item?.id, item?.revision])}
      open
      title={
        item
          ? `认证 ${item.name} · r${item.revision}`
          : `接入 ${preset.name} · ${version}`
      }
      description={
        item
          ? "验证可能计费。保存后原凭据立即失效，引用此连接的 Agent 需重新保存、发布并升级会话。"
          : "先发送一条固定消息验证模型，可能产生费用。通过后加密保存租户连接，并创建仅自己可见的 Agent 草稿。"
      }
      onClose={() => login.close(onClose)}
      pending={request.pending || login.view?.phase === "ready"}
      cancelLabel={cancelLabel()}
      dirty={Boolean(key) && !request.uncertain}
      footer={
        <Button
          variant="primary"
          loading={request.pending}
          disabled={disabled}
          form={formId}
          type="submit"
        >
          {submitLabel()}
        </Button>
      }
    >
      <form
        id={formId}
        className="form-stack"
        onSubmit={(event) => {
          event.preventDefault();
          connect();
        }}
      >
        {available && !login.busy && (
          <Field label="认证方式" hint={preset.login_hint}>
            <Select
              value={mode}
              disabled={locked}
              onChange={({ target }) => {
                setKey("");
                request.clearError();
                login.clearError();
                setMode(
                  target.value === "device_code" ? "device_code" : "api_key",
                );
              }}
            >
              <option value="api_key">API Key</option>
              <option value="device_code">官方账号 · 设备码</option>
            </Select>
          </Field>
        )}
        {!available && (
          <p className="muted">
            {preset.auth_modes.includes("device_code")
              ? "当前镜像或模型未获准官方登录，请使用 API Key。"
              : preset.login_hint}
          </p>
        )}
        {login.busy && (
          <p className="muted">
            {name} · {model}
          </p>
        )}
        {!item && !login.busy && (
          <>
            <Field label="连接与 Agent 名称" error={nameError}>
              <Input
                maxLength={cliConstraints.nameLength}
                value={name}
                disabled={locked}
                onChange={(event) => setName(event.target.value)}
              />
            </Field>
            <Field
              label="模型 ID"
              error={modelError}
              hint={
                preset.model_hint ??
                "预设可修改，请确认所用凭据有模型访问权限。"
              }
            >
              <Input
                maxLength={cliConstraints.modelLength}
                value={model}
                disabled={locked}
                onChange={(event) => setModel(event.target.value)}
              />
            </Field>
          </>
        )}
        {device ? (
          <DeviceSteps view={login.view} cli={cli} />
        ) : (
          <Field
            label="API Key"
            error={keyError}
            hint={`仅允许不含空格的可打印 ASCII 字符。仅注入隔离进程的 ${preset.credential}，不读取个人登录配置。`}
          >
            <Input
              type="password"
              autoComplete="new-password"
              maxLength={cliConstraints.keyLength}
              value={key}
              disabled={locked}
              onChange={(event) => setKey(event.target.value)}
            />
          </Field>
        )}
        <Feedback
          error={device ? login.error : request.error}
          placement="inline"
        />
      </form>
    </FormDialog>
  );
}
