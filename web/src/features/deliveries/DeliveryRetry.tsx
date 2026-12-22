/** 补投复用固定结果和事件ID；回执成功后仅重读权威状态。 */
import { RotateCcw } from "lucide-react";
import { useRef, useState } from "react";
import { api } from "../../api/client";
import type { components } from "../../api/generated/openapi";
import {
  ActionMenu,
  Button,
  ConfirmationDialog,
  Field,
  Input,
} from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import {
  deliverySchema,
  type Delivery,
  DeliveryPresentation,
} from "./contracts";
export function DeliveryRetry({
  delivery,
  reload,
  canExecute,
  menu = false,
  label = "补投结果",
}: {
  delivery: Delivery;
  reload: () => Promise<void>;
  canExecute: boolean;
  menu?: boolean;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [reason, setReason] = useState("人工补投策略结果");
  const attempt = useRef({ key: "", completed: false });
  const disabled =
    !canExecute || DeliveryPresentation.immutable.has(delivery.status);
  const openConfirmation = () => {
    attempt.current = { key: crypto.randomUUID(), completed: false };
    setAttempted(false);
    setReason("人工补投策略结果");
    setOpen(true);
  };
  return (
    <>
      {menu ? (
        <ActionMenu
          label={`投递操作 ${delivery.output_id}`}
          contextLabel={delivery.output_id}
          items={[
            {
              id: "retry",
              label,
              icon: <RotateCcw size={14} />,
              disabled,
              description: disabled
                ? !canExecute
                  ? "当前身份无执行权限。"
                  : "等待中、投递中、已送达或过期的结果不能补投。"
                : "使用固定结果补投，不重新执行策略。",
              onSelect: openConfirmation,
            },
          ]}
        />
      ) : (
        <Button
          className="delivery-record-action"
          disabled={disabled}
          onClick={openConfirmation}
        >
          {label}
        </Button>
      )}
      <ConfirmationDialog
        open={open}
        title="补投已有结果"
        description="使用原结果、原目标修订和原事件 ID，不重新执行策略。结果未知表示上次可能已经写入，服务端按幂等协议恢复。"
        confirmLabel={attempt.current.completed ? "重新读取状态" : "确认补投"}
        contextKey={`${delivery.id}:${canExecute}:${delivery.status}`}
        onClose={() => setOpen(false)}
        onConfirm={async () => {
          if (!canExecute) throw new Error("当前身份无执行权限。");
          if (!reason.trim()) throw new Error("请填写补投原因。");
          if (!attempt.current.completed) {
            setAttempted(true);
            const result = await api.request(
              `/deliveries/${encodeURIComponent(delivery.id)}/retry`,
              deliverySchema,
              {
                method: "POST",
                body: {
                  idempotency_key: attempt.current.key,
                  reason,
                } satisfies components["schemas"]["RetryDeliveryCommand"],
              },
            );
            if (result.id !== delivery.id)
              throw new Error("投递回执与当前对象不一致。");
            attempt.current.completed = true;
          }
          await reloadConfirmedState(reload);
        }}
      >
        <Field label="补投原因">
          <Input
            value={reason}
            disabled={attempted}
            maxLength={500}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
      </ConfirmationDialog>
    </>
  );
}
