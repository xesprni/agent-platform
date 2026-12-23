/** 每条记录独立验证和确认。更新流只展示服务端阶段，最终回执单独保留。 */
import { useState } from "react";
import {
  Button,
  ConfirmationDialog,
  Feedback,
  Status,
  useToast,
} from "../../components/ui";
import { cliApi, type Connection, type Health, type Receipt } from "./api";
import { CliStatus } from "./CliStatus";
import { useCliAction } from "./useCliAction";

interface ConnectionProps {
  item: Connection;
  initialHealth?: Health;
  locked: boolean;
  onChange: (receipt?: Receipt) => Promise<void>;
}

type Confirmation = "upgrade" | "toggle";
export function ConnectionRow({
  item,
  initialHealth,
  locked,
  onChange,
}: ConnectionProps) {
  const request = useCliAction();
  const toast = useToast();
  const [health, setHealth] = useState<Health | undefined>(initialHealth);
  const [hint, setHint] = useState(initialHealth?.guidance ?? "");
  const [target, setTarget] = useState<string>();
  const [confirm, setConfirm] = useState<Confirmation>();
  const [logs, setLogs] = useState<string[]>([]);
  const isUpgrade = confirm === "upgrade";
  const toggleLabel = item.enabled ? "停用" : "启用";
  const blocked = locked || request.pending || request.uncertain;
  function open(action: Confirmation) {
    request.clearError();
    setLogs([]);
    setConfirm(action);
  }
  function check() {
    setTarget(undefined);
    setHint("正在检查批准版本…");
    void request.run(async (signal) => {
      const result = await cliApi.check(item, signal);
      if (signal.aborted) return;
      setHint(result.guidance);
      if (result.state !== "installed" || health?.state !== "available") {
        setHealth({ state: result.state, guidance: result.guidance });
      }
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
    await request.run(async (signal) => {
      if (isUpgrade && target) {
        const receipt = await cliApi.upgrade({
          item,
          target,
          signal,
          onProgress: (message) => {
            if (!signal.aborted) setLogs((current) => [...current, message]);
          },
        });
        if (!signal.aborted) await onChange(receipt);
      } else if (confirm === "toggle") {
        const saved = await cliApi.toggle(item, signal);
        if (!signal.aborted) {
          toast.notify(`${saved.name} 已${saved.enabled ? "启用" : "停用"}`);
          await onChange();
        }
      }
    }, "confirm");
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
        {request.error && !confirm ? (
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
                onClick={() => open("upgrade")}
              >
                更新至 {target}
              </Button>
            )}
          </>
        )}
        <Button
          variant="quiet"
          disabled={blocked}
          onClick={() => open("toggle")}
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
        confirmDisabled={locked || request.uncertain}
        cancelLabel={request.uncertain ? "关闭" : "取消"}
        tone={confirm === "toggle" && item.enabled ? "danger" : "primary"}
        confirmLabel={isUpgrade ? "确认更新" : `确认${toggleLabel}`}
        onClose={() => setConfirm(undefined)}
        onConfirm={commit}
      >
        {isUpgrade && logs.length > 0 && (
          <div role="status">
            {logs.map((message, index) => (
              <p key={index}>{message}</p>
            ))}
          </div>
        )}
      </ConfirmationDialog>
    </article>
  );
}
