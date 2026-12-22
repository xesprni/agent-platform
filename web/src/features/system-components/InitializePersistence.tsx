/** 管理员显式初始化 SDK 表。成功回执或结果未知后，同次操作只能重新检查。 */
import { useEffect, useState } from "react";
import { errorMessage } from "../../api/client";
import { Button, ConfirmationDialog, useToast } from "../../components/ui";
import { useOperationScope } from "../management/useOperationScope";
import { initializeAgentPersistence } from "./api";

interface InitializePersistenceProps {
  disabled: boolean;
  contextKey: string;
  reload: () => Promise<void>;
  onDialogChange: (open: boolean) => void;
}

export function InitializePersistence({
  disabled,
  contextKey,
  reload,
  onDialogChange,
}: InitializePersistenceProps) {
  const [open, setOpen] = useState(false);
  const [verifyOnly, setVerifyOnly] = useState(false);
  const scope = useOperationScope();
  const { notify } = useToast();

  useEffect(() => {
    if (!open) return;
    onDialogChange(true);
    // 核验成功可能直接移除本行操作，此时仍需恢复页面的自动刷新。
    return () => onDialogChange(false);
  }, [open, onDialogChange]);

  async function confirm() {
    const context = scope.capture();
    if (!verifyOnly) {
      try {
        const component = await initializeAgentPersistence();
        scope.assertCurrent(context);
        if (component.state !== "ready") throw new Error(component.detail);
      } catch (error) {
        scope.assertCurrent(context);
        setVerifyOnly(true);
        throw new Error(`${errorMessage(error)} 请重新检查当前组件状态。`);
      }
      scope.assertCurrent(context);
      setVerifyOnly(true);
      notify({ message: "Agent 对话存储已就绪。", variant: "success" });
    }
    try {
      await reload();
    } catch (error) {
      throw new Error(`组件状态刷新失败，请重新检查。${errorMessage(error)}`);
    }
    if (scope.isMounted(context)) setVerifyOnly(false);
  }

  return (
    <>
      <Button
        variant="primary"
        disabled={disabled && !verifyOnly}
        onClick={() => setOpen(true)}
      >
        {verifyOnly ? "核验初始化状态" : "初始化对话存储"}
      </Button>
      <ConfirmationDialog
        open={open}
        contextKey={contextKey}
        title={verifyOnly ? "核验对话存储状态" : "初始化 Agent 对话存储"}
        description={
          verifyOnly
            ? "重新读取组件状态，核对数据库中已生效的结构。"
            : "将在当前环境的应用数据库中执行 LangGraph 的 Checkpointer 和 Store 迁移，补齐对话存储。"
        }
        confirmLabel={verifyOnly ? "重新检查状态" : "确认初始化"}
        confirmDisabled={disabled && !verifyOnly}
        onConfirm={confirm}
        onClose={() => setOpen(false)}
      />
    </>
  );
}
