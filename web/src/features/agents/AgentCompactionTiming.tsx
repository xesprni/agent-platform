/** 仅当前可见的整理周期每秒更新耗时；终态或保留视图隐藏时释放计时器。 */
import { useEffect, useState } from "react";
import { useOverlayActivity } from "../../components/overlay/ModalSurface";
import type { CallChainProjection } from "./callChain";

class CompactionClock {
  static readonly millisecondsPerSecond = 1000;
  static readonly secondsPerMinute = 60;
}

export function AgentCompactionTiming({
  current,
}: {
  current: NonNullable<CallChainProjection["current"]>;
}) {
  const visible = useOverlayActivity();
  const [now, setNow] = useState(Date.now);
  const running = current.state === "running";
  useEffect(() => {
    if (!running || !visible) return;
    const timer = window.setInterval(
      () => setNow(Date.now()),
      CompactionClock.millisecondsPerSecond,
    );
    return () => window.clearInterval(timer);
  }, [running, visible]);
  const context = current.context;
  if (!context) return null;
  let elapsed = context.elapsedSeconds;
  if (running) {
    const anchor = context.observedAt ?? context.startedAt;
    if (anchor) {
      const since =
        (now - Date.parse(anchor)) / CompactionClock.millisecondsPerSecond;
      if (since >= 0) elapsed = (elapsed ?? 0) + since;
    }
  }
  if (elapsed === undefined) return <span>耗时未记录</span>;
  const seconds = Math.floor(elapsed);
  const minutes = Math.floor(seconds / CompactionClock.secondsPerMinute);
  return (
    <span aria-live="off">
      耗时 {minutes ? `${minutes} 分 ` : ""}
      {seconds % CompactionClock.secondsPerMinute} 秒
    </span>
  );
}
