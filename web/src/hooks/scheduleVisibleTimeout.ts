/** 安排一次前台轮询。后台不消耗预算，恢复只补一次，卸载或请求变化时取消。 */
export function scheduleVisibleTimeout(
  callback: () => void,
  delayMs: number,
): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let active = true;
  function cancel() {
    active = false;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", visibilityChanged);
  }
  function run() {
    if (!active || document.hidden) return;
    cancel();
    callback();
  }
  function visibilityChanged() {
    if (document.hidden) clearTimeout(timer);
    else run();
  }
  document.addEventListener("visibilitychange", visibilityChanged);
  if (!document.hidden) timer = setTimeout(run, delayMs);
  return cancel;
}
