/** 路由、阶段和真实媒体共用清单。空项表示该主题和端型尚无可展示的录屏。 */
import catalog from "./catalog.json";
import type { Theme } from "../../components/useTheme";
export type Device = "desktop" | "mobile";
export interface Recording {
  src: string;
  poster: string;
  width: number;
  height: number;
  /** 各业务步骤实际起点，单位为秒，第一项为零。 */
  starts: readonly number[];
  animation?: string;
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
  recordings: Partial<Record<Device, Partial<Record<Theme, Recording>>>>;
}
export const scenes: readonly Scene[] = catalog.scenes;
export const version = catalog.version;
export const mobileQuery = "(max-width: 760px)";

/** 清单只保存文件名，所有文件均相对首页加载，不从第三方获取。 */
export function selectClip(
  scene: Scene,
  device: Device,
  theme: Theme,
): Recording | undefined {
  const entry = scene.recordings[device]?.[theme];
  if (!entry) return undefined;
  const asset = (name: string): string => "./demos/" + encodeURIComponent(name);
  return {
    ...entry,
    src: asset(entry.src),
    poster: asset(entry.poster),
    animation: entry.animation ? asset(entry.animation) : undefined,
  };
}
