/** 锚定触发器的小浮层仅在退场期间额外保留 DOM，快速重开可从当前画面反向过渡。 */
import { useLayoutEffect, useState, type RefObject } from "react";
import { afterExitTransition } from "./afterExitTransition";

/** 返回是否仍需绘制；调用方以 open 管理焦点和监听器，所属任务停用时直接撤下 Portal。 */
export function usePopupPresence(
  open: boolean,
  popup: RefObject<HTMLElement>,
): boolean {
  const [retained, setRetained] = useState(false);
  useLayoutEffect(() => {
    popup.current?.toggleAttribute("inert", !open);
    if (open) {
      setRetained(true);
      return;
    }
    return afterExitTransition(popup.current, () => setRetained(false));
  }, [open, popup]);
  return open || retained;
}
