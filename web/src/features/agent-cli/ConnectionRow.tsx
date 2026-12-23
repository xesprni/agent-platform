/** 每条记录独立验证和确认。更新流只展示服务端阶段，最终回执单独保留。 */
import { useState } from "react";
import {
  Button,
  ConfirmationDialog,
  Feedback,
  Status,
} from "../../components/ui";
import { cliApi, type Connection, type Health, type Receipt } from "./api";
import { CliStatus } from "./CliStatus";
import { useCliAction } from "./useCliAction";

interface ConnectionProps {
  item: Connection;
  initialHealth?: Health;
  onChange: (receipt?: Receipt) => void;
}

type Confirmation = "upgrade" | "toggle";
export function ConnectionRow({
  item,
  initialHealth,
  onChange,
}: ConnectionProps) {
  const request = useCliAction();
  const [health, setHealth] = useState<Health | undefined>(initialHealth);
  const [hint, setHint] = useState("");
  const [target, setTarget] = useState<string>();
  const [confirm, setConfirm] = useState<Confirmation>();
  const [logs, setLogs] = useState<string[]>([]);
  const isUpgrade = confirm === "upgrade";
  const toggleLabel = item.enabled ? "停用" : "启用";
  const blocked = request.pending || request.uncertain;
  function check() {
    setTarget(undefined);
    setHint("正在检查批准版本…");
    void request.run(async (signal) => {
      const result = await cliApi.check(item, signal);
      if (signal.aborted) return;
      setHint(result.guidance);
      if (result.update_available && result.target_version)
        setTarget(result.target_version);
    });
  }
  function verify() {
    setHealth(undefined);
    setHint("正在验证版本和模型回复…");
    void request.run(async (signal) => {
      const result = await cliApi.verify(item, signal);
      if (signal.aborted) return;
      setHealth(result);
      setHint(result.guidance);
    });
  }
  async function commit() {
    setLogs([]);
    const completed = await request.run(async (signal) => {
      if (isUpgrade && target) {
        const receipt = await cliApi.upgrade({
          item,
          target,
          signal,
          onProgress: (message) => {
            if (!signal.aborted) setLogs((current) => [...current, message]);
          },
        });
        if (!signal.aborted) onChange(receipt);
      } else if (confirm === "toggle") {
        await cliApi.toggle(item, signal);
        if (!signal.aborted) onChange();
      }
    }, true);
    if (!completed) throw new Error("请核对下方提示和当前连接修订。");
  }
  return (
    <article className="cli-row">
      <div>
        <strong>{item.name}</strong>
        <small>
          {item.cli} · {item.model_id} · v{item.version} · r{item.revision}
        </small>
      </div>
      <div aria-live="polite">
        {request.pending ? (
          <Status value="RUNNING" />
        ) : (
          <CliStatus
            state={item.enabled ? (health?.state ?? "unknown") : "disabled"}
          />
        )}
        {request.error ? (
          <Feedback error={request.error} placement="inline" />
        ) : (
          <small>
            {hint ||
              (item.enabled
                ? "验证连接会发送一条可能计费的测试消息。"
                : "启用后方可调用。")}
          </small>
        )}
      </div>
      <div className="cli-controls">
        {item.enabled && (
          <>
            <Button disabled={blocked} onClick={verify}>
              验证连接
            </Button>
            <Button disabled={blocked} onClick={check}>
              检查更新
            </Button>
            {target && (
              <Button
                variant="primary"
                disabled={blocked}
                onClick={() => setConfirm("upgrade")}
              >
                更新至 {target}
              </Button>
            )}
          </>
        )}
        <Button
          variant="quiet"
          disabled={blocked}
          onClick={() => setConfirm("toggle")}
        >
          {toggleLabel}
        </Button>
      </div>
      <ConfirmationDialog
        open={Boolean(confirm)}
        contextKey={`${item.id}:${item.revision}:${confirm}:${target}`}
        title={`${isUpgrade ? "更新" : toggleLabel} ${item.name} · r${item.revision}`}
        description={
          isUpgrade
            ? `将连接从 ${item.version} 升至 ${target}。会发送一次可能计费的验证消息。已发布的 Agent 仍使用原版本。`
            : `此操作将${toggleLabel}使用该连接的所有 Agent 的后续 CLI 调用。`
        }
        confirmDisabled={request.uncertain}
        confirmLabel={isUpgrade ? "确认更新" : `确认${toggleLabel}`}
        onClose={() => setConfirm(undefined)}
        onConfirm={commit}
      >
        <div role="status">
          {logs.map((message, index) => (
            <p key={index}>{message}</p>
          ))}
        </div>
        <Feedback placement="inline" error={request.error} />
      </ConfirmationDialog>
    </article>
  );
}
