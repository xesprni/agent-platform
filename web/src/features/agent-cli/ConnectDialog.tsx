/** 引导创建独立租户连接与私有 Agent 草稿，凭据只在当前弹窗内存中短暂保留。 */
import { cliConstraints } from "../../api/generated/cliConstraints";
import { useId, useState } from "react";
import {
  Button,
  Feedback,
  Field,
  FormDialog,
  Input,
} from "../../components/ui";
import { cliApi, type Preset, type Receipt } from "./api";
import { useCliAction } from "./useCliAction";

const modelId = new RegExp(cliConstraints.modelPattern);

interface ConnectProps {
  preset: Preset;
  onClose: () => void;
  onSaved: (receipt: Receipt) => void;
}
export function ConnectDialog({ preset, onClose, onSaved }: ConnectProps) {
  const formId = useId();
  const [name, setName] = useState(preset.name);
  const [model, setModel] = useState(preset.model_id ?? "");
  const [key, setKey] = useState("");
  const request = useCliAction();
  const nameError = name.trim() ? "" : "请输入名称";
  const modelError = modelId.test(model) ? "" : "请填写不含路径或参数的模型 ID";
  const keyError =
    key && !/^[!-~]+$/.test(key) ? "密钥仅允许不含空格的可打印 ASCII 字符" : "";
  const disabled = Boolean(
    nameError ||
      modelError ||
      keyError ||
      !key ||
      !preset.connectable ||
      !preset.version ||
      request.uncertain,
  );
  function connect() {
    const version = preset.version;
    if (!version || disabled) return;
    void request.run(async (signal) => {
      const result = await cliApi.connect(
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
      open
      title={`接入 ${preset.name} · ${preset.version}`}
      description="先发送一条固定消息验证模型，可能产生费用。通过后加密保存租户连接，并创建仅自己可见的 Agent 草稿。"
      onClose={onClose}
      pending={request.pending}
      cancelLabel={request.uncertain ? "关闭" : "取消"}
      dirty={Boolean(key) && !request.uncertain}
      footer={
        <Button
          variant="primary"
          loading={request.pending}
          disabled={disabled}
          form={formId}
          type="submit"
        >
          {request.pending ? "正在验证连接…" : "验证并保存"}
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
        <Field label="连接与 Agent 名称" error={nameError}>
          <Input
            maxLength={cliConstraints.nameLength}
            value={name}
            disabled={request.pending}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <Field
          label="模型 ID"
          error={modelError}
          hint={preset.model_hint ?? "预设可修改，请确认该密钥有模型访问权限。"}
        >
          <Input
            maxLength={cliConstraints.modelLength}
            value={model}
            disabled={request.pending}
            onChange={(event) => setModel(event.target.value)}
          />
        </Field>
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
            disabled={request.pending}
            onChange={(event) => setKey(event.target.value)}
          />
        </Field>
        <Feedback error={request.error} placement="inline" />
      </form>
    </FormDialog>
  );
}
