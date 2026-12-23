/** 探测、授权和实际模型可用性是不同的状态。 */
import { Status, type StatusTone } from "../../components/ui";
import type { Health } from "./api";

const states: Record<Health["state"], { label: string; tone: StatusTone }> = {
  installed: { label: "已安装", tone: "neutral" },
  unknown: { label: "未知", tone: "neutral" },
  missing: { label: "未安装", tone: "warning" },
  unauthenticated: { label: "未登录", tone: "warning" },
  error: { label: "异常", tone: "danger" },
  available: { label: "可用", tone: "success" },
  disabled: { label: "已停用", tone: "neutral" },
};
export function CliStatus({ state }: { state: Health["state"] }) {
  return <Status value={state} {...states[state]} />;
}
