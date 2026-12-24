/** 只用于离线录制。每次截图前同步提交一帧，避免依赖机器渲染速度。 */
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { scenes } from "../src/features/demos/scenes";
import { Frame } from "../src/features/demos/Frame";
const root = createRoot(document.body);
declare global {
  interface Window {
    record: (id: string, time: number) => void;
    stories: { id: string; duration: number; starts: readonly number[] }[];
  }
}
window.stories = scenes.map(({ id, duration, starts }) => ({
  id,
  duration,
  starts,
}));
window.record = (id, time) => {
  const scene = scenes.find((item) => item.id === id);
  if (!scene) throw new Error("场景不存在");
  flushSync(() => root.render(<Frame scene={scene} time={time} />));
};
