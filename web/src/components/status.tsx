/** 将服务端状态映射为中文语义；未知取值原样保留，绝不默认视作成功。 */
import {
  CheckCircle2,
  Circle,
  CircleAlert,
  Clock3,
  LoaderCircle,
  XCircle,
} from "lucide-react";
import { Tooltip } from "./Tooltip";
export type StatusTone = "neutral" | "success" | "warning" | "danger" | "info";
interface StatusDefinition {
  label: string;
  tone: StatusTone;
}
const statuses: Record<string, StatusDefinition> = {
  DRAFT: { label: "草稿", tone: "neutral" },
  IN_REVIEW: { label: "审核中", tone: "warning" },
  APPROVED: { label: "已批准", tone: "success" },
  REJECTED: { label: "已拒绝", tone: "danger" },
  PUBLISHED: { label: "已发布", tone: "success" },
  QUEUED: { label: "排队中", tone: "neutral" },
  PENDING: { label: "等待中", tone: "neutral" },
  RUNNING: { label: "运行中", tone: "info" },
  SUCCEEDED: { label: "成功", tone: "success" },
  FAILED: { label: "失败", tone: "danger" },
  CANCELLED: { label: "已取消", tone: "neutral" },
  TIMED_OUT: { label: "已超时", tone: "danger" },
  WAITING_APPROVAL: { label: "待人工确认", tone: "warning" },
  ACTIVE: { label: "启用", tone: "success" },
  PAUSED: { label: "已暂停", tone: "warning" },
  DISABLED: { label: "已停用", tone: "neutral" },
  ENABLED: { label: "启用", tone: "success" },
  BLOCKED: { label: "已阻止", tone: "danger" },
  PURGING: { label: "清理中", tone: "info" },
  PURGED: { label: "已清理", tone: "neutral" },
  PASS: { label: "通过", tone: "success" },
  PASSED: { label: "通过", tone: "success" },
  REVIEW: { label: "需复核", tone: "warning" },
  ERROR: { label: "错误", tone: "danger" },
  OK: { label: "正常", tone: "success" },
};
const icons = {
  neutral: Circle,
  success: CheckCircle2,
  warning: CircleAlert,
  danger: XCircle,
  info: LoaderCircle,
};
export interface StatusProps {
  value: string | number | null | undefined;
  /** 领域可以细化中文标签，不修改其它使用方的默认语义。 */
  label?: string;
  tone?: StatusTone;
}
export function Status({ value, label, tone: explicitTone }: StatusProps) {
  const definition =
    typeof value === "string" && Object.hasOwn(statuses, value)
      ? statuses[value]
      : undefined;
  const tone = explicitTone ?? definition?.tone ?? "neutral";
  const Icon = value === "QUEUED" ? Clock3 : icons[tone];
  const spinning =
    Icon === LoaderCircle && (value === "RUNNING" || value === "PURGING");
  const badge = (
    <span
      className={`status status--${tone}`}
      tabIndex={definition || label ? 0 : undefined}
    >
      <Icon
        size={13}
        className={spinning ? "ui-spinner" : undefined}
        aria-hidden="true"
      />
      {label ?? definition?.label ?? value ?? "未发布"}
    </span>
  );
  return typeof value === "string" && (definition || label) ? (
    <Tooltip content={value}>{badge}</Tooltip>
  ) : (
    badge
  );
}
export const StatusBadge = Status;
