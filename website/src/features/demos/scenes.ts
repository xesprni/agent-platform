/** 实录与说明共用一份完整清单，构建和验收逐项核对来源、尺寸与配对关系。 */
import catalog from "./catalog.json";
import type { Theme } from "../../components/useTheme";

export type Device = "desktop" | "mobile";
export interface Recording {
  poster: string;
  animation: string;
  width: number;
  height: number;
}
interface Step {
  label: string;
  detail: string;
  page: string;
  path: string;
}
export interface Scene {
  id: string;
  title: string;
  short: string;
  headline: string;
  description: string;
  boundary: string;
  steps: readonly Step[];
  recordings: Record<Device, Record<Theme, Recording>>;
}
export const scenes: readonly Scene[] = catalog.scenes;
export const mobileQuery = "(max-width: 760px)";

/** 文件名只取已审核的清单值，保持本地文件和子路径下的相对定位。 */
export function sourceOf(recording: Recording, motion: boolean): string {
  return (
    "./demos/" +
    encodeURIComponent(motion ? recording.animation : recording.poster)
  );
}
