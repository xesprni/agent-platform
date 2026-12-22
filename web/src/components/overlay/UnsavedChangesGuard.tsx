/** 保护站内路由离开：只放行用户确认的目标，不保存草稿或拦截浏览器关闭。 */
import { useCallback, useEffect, useRef } from "react";
import {
  useBlocker,
  type Blocker,
  type BlockerFunction,
} from "react-router-dom";
import { ConfirmationDialog } from "./ConfirmationDialog";
import { MetadataList } from "../layout";

interface UnsavedChangesGuardProps {
  dirty: boolean;
  /** 含对象及修订；切换资源或权威重载后旧确认失效。 */
  resourceKey: string;
  resourceName: string;
  /** 临时命令输入可明确离开只清本地内容，不能暗示撤回已发送动作。 */
  leavePrompt?: { title: string; description: string; confirmLabel: string };
  /** 仅在 dirty 且路径/search 改变时调用；返回 false 放行确定保留编辑器的导航。 */
  shouldBlockNavigation?: BlockerFunction;
}

/** 必须挂在数据路由内；同路径锚点不卸载编辑器，因此不拦截。 */
export function UnsavedChangesGuard({
  dirty,
  resourceKey,
  resourceName,
  leavePrompt,
  shouldBlockNavigation,
}: UnsavedChangesGuardProps) {
  const shouldBlock = useCallback<BlockerFunction>(
    (navigation) =>
      dirty &&
      (navigation.currentLocation.pathname !==
        navigation.nextLocation.pathname ||
        navigation.currentLocation.search !== navigation.nextLocation.search) &&
      (shouldBlockNavigation?.(navigation) ?? true),
    [dirty, shouldBlockNavigation],
  );
  const blocker = useBlocker(shouldBlock);
  const liveBlocker = useRef<Blocker | null>(blocker);
  liveBlocker.current = blocker;
  const cancel = useCallback(() => {
    const current = liveBlocker.current;
    liveBlocker.current = null;
    if (current?.state === "blocked") current.reset();
  }, []);
  // 权威保存完成时清除旧阻塞，不将原本未确认的离开自动执行。
  useEffect(() => {
    if (!dirty) cancel();
  }, [dirty, cancel]);
  const destination = blocker.location;
  return (
    <ConfirmationDialog
      open={dirty && blocker.state === "blocked"}
      contextKey={`${resourceKey}:${destination?.key}:${destination?.pathname}:${destination?.search}`}
      title={leavePrompt?.title ?? "离开前放弃未保存的修改？"}
      description={
        leavePrompt?.description ??
        "此页的修改尚未保存。继续编辑可保留当前内容；离开将放弃这些修改。"
      }
      cancelLabel="继续编辑"
      confirmLabel={leavePrompt?.confirmLabel ?? "放弃修改并离开"}
      tone="danger"
      onClose={cancel}
      onConfirm={async () => {
        const current = liveBlocker.current;
        if (current?.state !== "blocked" || current !== blocker)
          throw new Error("导航目标已变化，请重新选择要前往的页面。");
        // proceed后弹层的成功回调不能再reset已经放行的导航。
        liveBlocker.current = null;
        current.proceed();
      }}
    >
      <MetadataList
        items={[
          { label: "正在编辑", value: resourceName },
          { label: "前往页面", value: destination?.pathname ?? "" },
        ]}
      />
    </ConfirmationDialog>
  );
}
