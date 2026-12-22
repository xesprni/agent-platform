/** 检查静态入口的构建版本，提示用户在保存修改后刷新当前页面。 */
import { useEffect } from "react";
import { useToast } from "../components/Toast";
import { readConsoleBuild } from "./buildIdentity";

class UpdateCheckSettings {
  static readonly intervalMs = 5 * 60_000;
  static readonly timeoutMs = 10_000;
  static readonly toastKey = "frontend-update";
}

/** 仅可见的生产页面检查更新。同一时间只发一个请求，卸载时取消。 */
export function FrontendUpdateNotice() {
  const { notify, dismiss } = useToast();
  useEffect(() => {
    const current = readConsoleBuild(document);
    if (!current) return;

    let lastSeen = current;
    let pending: AbortController | undefined;
    async function check() {
      if (document.hidden || pending) return;
      const controller = new AbortController();
      pending = controller;
      const timeout = window.setTimeout(
        () => controller.abort(),
        UpdateCheckSettings.timeoutMs,
      );
      try {
        const response = await fetch(`${import.meta.env.BASE_URL}index.html`, {
          cache: "no-store",
          mode: "same-origin",
          redirect: "error",
          signal: controller.signal,
        });
        if (
          !response.ok ||
          !response.headers.get("content-type")?.startsWith("text/html")
        )
          return;
        const html = await response.text();
        if (controller.signal.aborted) return;
        const latest = readConsoleBuild(
          new DOMParser().parseFromString(html, "text/html"),
        );
        if (!latest || latest === lastSeen) return;
        lastSeen = latest;
        if (latest === current) {
          dismiss(UpdateCheckSettings.toastKey);
          return;
        }
        notify({
          key: UpdateCheckSettings.toastKey,
          variant: "info",
          message: "前端已更新，请保存当前修改后刷新页面。",
          durationMs: null,
          action: {
            label: "刷新页面",
            onClick: () => window.location.reload(),
          },
        });
      } catch {
        // 离线、请求超时和发布中的临时错误均留待下一次检查。
      } finally {
        window.clearTimeout(timeout);
        pending = undefined;
      }
    }

    void check();
    const interval = window.setInterval(check, UpdateCheckSettings.intervalMs);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", check);
      pending?.abort();
    };
  }, [dismiss, notify]);
  return null;
}
