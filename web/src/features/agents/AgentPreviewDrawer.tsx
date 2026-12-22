import { Button } from "../../components/ui";
/** 配置预览为按需辅助层；关闭不会卸载编辑器或草稿调试会话。 */
import { useEffect, useRef, useState } from "react";
import { Drawer } from "../../components/overlay/Drawer";
import { PromptPreview } from "./PromptPreview";
import { AgentRuntimePreview } from "./AgentRuntimePreview";
import type { AgentConfig } from "./types";
interface AgentPreviewDrawerProps {
  kind: "prompt" | "runtime";
  profileId: string;
  revision: number;
  config: AgentConfig;
  disabled?: boolean;
  onDirtyChange?: (dirty: boolean) => void;
}
export function AgentPreviewDrawer({
  kind,
  profileId,
  revision,
  config,
  disabled = false,
  onDirtyChange,
}: AgentPreviewDrawerProps) {
  const [open, setOpen] = useState(false);
  const [dirty, setDirty] = useState(false);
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
  const title = kind === "prompt" ? "提示词预览" : "运行配置预览";
  return (
    <>
      <Button
        className="agent-preview-trigger"
        variant="quiet"
        type="button"
        disabled={disabled}
        onClick={() => setOpen(true)}
      >
        {title}
      </Button>
      <Drawer
        open={open}
        title={title}
        size="large"
        contextKey={`${profileId}:${revision}:${kind}`}
        description="预览不调用模型，也不保存或发布配置。"
        onClose={() => {
          setOpen(false);
          setDirty(false);
        }}
        dirty={dirty}
      >
        {open &&
          (kind === "prompt" ? (
            <PromptPreview
              profileId={profileId}
              revision={revision}
              config={config}
              onDirtyChange={setDirty}
            />
          ) : (
            <AgentRuntimePreview
              profileId={profileId}
              revision={revision}
              config={config}
              disabled={disabled}
            />
          ))}
      </Drawer>
    </>
  );
}
