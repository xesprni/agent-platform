/** 在页面可见且上次检查结束后才开始计时，避免多次检查重叠或打断维护弹窗。 */
import { useEffect } from "react";

export class StatusRefresh {
  static readonly intervalSeconds = 30;
}

export function useStatusRefresh(
  enabled: boolean,
  reload: () => Promise<void>,
) {
  useEffect(() => {
    if (!enabled) return;
    let timer: number | undefined;
    let active = true;
    let pending = false;
    async function refresh() {
      pending = true;
      try {
        await reload();
      } catch {
        // useRequest 已保留上一次成功快照，并通过页面反馈本次读取失败。
      } finally {
        pending = false;
        schedule();
      }
    }
    function schedule() {
      window.clearTimeout(timer);
      if (active && !pending && !document.hidden)
        timer = window.setTimeout(
          refresh,
          StatusRefresh.intervalSeconds * 1000,
        );
    }
    schedule();
    document.addEventListener("visibilitychange", schedule);
    return () => {
      active = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", schedule);
    };
  }, [enabled, reload]);
}
