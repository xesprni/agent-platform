import { Button, Feedback } from "../../components/ui";
/** 资源选择先形成本地副本，应用才合并到同一 Profile 草稿；取消不改变绑定。 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Drawer } from "../../components/overlay/Drawer";
import type { AgentConfig } from "./types";
interface AgentSelectionDrawerProps {
  title: string;
  summary: string;
  config: AgentConfig;
  disabled?: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  validate?: (config: AgentConfig) => string | undefined;
  onChange: (config: AgentConfig) => void;
  children: (
    config: AgentConfig,
    onChange: (config: AgentConfig) => void,
  ) => ReactNode;
}
export function AgentSelectionDrawer({
  title,
  summary,
  config,
  disabled = false,
  onChange,
  children,
  onDirtyChange,
  validate,
}: AgentSelectionDrawerProps) {
  const [open, setOpen] = useState(false);
  const [validationError, setValidationError] = useState("");
  const [draft, setDraft] = useState(config);
  const configJson = useMemo(
    () => (open ? JSON.stringify(config) : ""),
    [open, config],
  );
  const dirty = useMemo(
    () => open && JSON.stringify(draft) !== configJson,
    [open, draft, configJson],
  );
  const callback = useRef(onDirtyChange);
  callback.current = onDirtyChange;
  useEffect(() => {
    callback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      callback.current?.(false);
    },
    [],
  );
  return (
    <section className="agent-config-section">
      <h3>{title}</h3>
      <p>{summary}</p>
      <Button
        type="button"
        disabled={disabled}
        onClick={() => {
          setValidationError("");
          setDraft(config);
          setOpen(true);
        }}
      >
        调整{title}
      </Button>
      <Drawer
        open={open && !disabled}
        title={title}
        size="large"
        description="仅调整当前本地草稿，应用后仍需保存 Agent 配置。"
        contextKey={open ? `${title}:${configJson}:${disabled}` : undefined}
        onClose={() => setOpen(false)}
        dirty={dirty}
        footer={
          <Button
            type="button"
            variant="primary"
            disabled={disabled}
            onClick={() => {
              if (disabled) return;
              const error = validate?.(draft);
              setValidationError(error ?? "");
              if (error) return;
              onChange(draft);
              setOpen(false);
            }}
          >
            应用选择
          </Button>
        }
      >
        {open && (
          <fieldset disabled={disabled} className="agent-config-fieldset">
            {children(draft, setDraft)}
            <Feedback error={validationError} />
          </fieldset>
        )}
      </Drawer>
    </section>
  );
}
