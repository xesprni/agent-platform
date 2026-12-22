/** 管理桌面悬浮侧边栏的滑入/收起防抖、路由自动收起与 Escape 关闭。 */
import { useCallback, useEffect, useRef, useState } from "react";

class FloatingSidebarTiming {
  /** 指针移出侧边栏后的缓冲时长（毫秒），避免边缘微移导致闪退。 */
  static readonly closeDelayMs = 160;
}

export interface FloatingSidebarState {
  open: boolean;
  openNow: () => void;
  scheduleClose: () => void;
  closeNow: () => void;
}

/** 仅在桌面悬浮隐藏模式启用；切回固定/收起或路由变更时立即复位。 */
export function useFloatingSidebar(
  enabled: boolean,
  locationKey: string,
): FloatingSidebarState {
  const [open, setOpen] = useState(false);
  const timer = useRef<number | undefined>();

  const cancelTimer = useCallback(() => {
    if (timer.current !== undefined) {
      window.clearTimeout(timer.current);
      timer.current = undefined;
    }
  }, []);

  const closeNow = useCallback(() => {
    cancelTimer();
    setOpen(false);
  }, [cancelTimer]);

  const openNow = useCallback(() => {
    if (!enabled) return;
    cancelTimer();
    setOpen(true);
  }, [enabled, cancelTimer]);

  const scheduleClose = useCallback(() => {
    cancelTimer();
    timer.current = window.setTimeout(() => {
      timer.current = undefined;
      setOpen(false);
    }, FloatingSidebarTiming.closeDelayMs);
  }, [cancelTimer]);

  useEffect(() => {
    if (!enabled) closeNow();
  }, [enabled, closeNow]);

  useEffect(() => {
    closeNow();
  }, [locationKey, closeNow]);

  useEffect(() => cancelTimer, [cancelTimer]);

  useEffect(() => {
    if (!enabled || !open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeNow();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled, open, closeNow]);

  return {
    open: enabled && open,
    openNow,
    scheduleClose,
    closeNow,
  };
}
