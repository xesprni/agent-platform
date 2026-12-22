/** 状态动作先展示对象与影响，确认才调用业务写入；错误由确认框保留。 */
import { useState } from "react";
import { Button } from "./Button";
import { Toggle } from "./Toggle";
import { ConfirmationDialog } from "./overlay/ConfirmationDialog";

interface ConfirmedStateButtonProps {
  name: string;
  enabled: boolean;
  contextKey: string;
  disabled: boolean;
  pending: boolean;
  actionButton?: boolean;
  description: string;
  onConfirm: () => Promise<void>;
}
export function ConfirmedStateButton(props: ConfirmedStateButtonProps) {
  const [open, setOpen] = useState(false);
  const label = props.enabled ? "停止" : "启用";
  return (
    <>
      {props.actionButton === false ? (
        <Toggle
          label={`${props.name}启用状态`}
          hideLabel
          checked={props.enabled}
          disabled={props.disabled}
          pending={props.pending}
          onCheckedChange={() => setOpen(true)}
        />
      ) : (
        <Button
          data-action-tone={props.enabled ? "warning" : "success"}
          aria-label={`${label} ${props.name}`}
          disabled={props.disabled || props.pending}
          loading={props.pending}
          onClick={() => setOpen(true)}
        >
          {label}
        </Button>
      )}
      <ConfirmationDialog
        open={open}
        contextKey={props.contextKey}
        title={`确认${label}`}
        description={
          <>
            <strong>{props.name}</strong>
            <p>{props.description}</p>
          </>
        }
        confirmLabel={`确认${label}`}
        confirmDisabled={props.disabled}
        onClose={() => setOpen(false)}
        onConfirm={props.onConfirm}
      />
    </>
  );
}
