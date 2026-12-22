/** 回执专用展示：平台记录与源端完成分别表达，不从记录完成推断执行成功。 */
import type { ReactNode } from "react";
import { z } from "zod";
import {
  CheckCircle2,
  CircleAlert,
  Clock3,
  FileCheck2,
  XCircle,
} from "lucide-react";
import { MetadataList } from "../../components/ui";
import {
  databaseCompletionLabels,
  databaseReceiptLabels,
  type DatabaseReceipt,
} from "./databaseReceiptContracts";

class ReceiptDisplay {
  static readonly records = {
    PENDING: { icon: Clock3, tone: "neutral" },
    COMPLETED: { icon: FileCheck2, tone: "recorded" },
    REJECTED: { icon: XCircle, tone: "danger" },
    OUTCOME_UNKNOWN: { icon: CircleAlert, tone: "warning" },
  };
  static readonly completions = {
    completed: { icon: CheckCircle2, tone: "success" },
    accepted: { icon: Clock3, tone: "warning" },
    unknown: { icon: CircleAlert, tone: "neutral" },
  };
  static readonly timeFormat = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
    timeZoneName: "short",
  });
  // 无时区的历史文本不可按浏览器时区猜测；无效或未知值保留原文。
  static readonly zonedTimestamp = z.string().datetime({ offset: true });
}

/** 平台COMPLETED只说明已记录结果，使用独立于源端完成状态的图标与文案。 */
export function ReceiptRecordStatus({
  value,
}: {
  value: DatabaseReceipt["status"];
}) {
  const { icon: Icon, tone } = ReceiptDisplay.records[value];
  return (
    <span className={`database-receipt-state database-receipt-state--${tone}`}>
      <Icon size={14} aria-hidden="true" />
      {databaseReceiptLabels[value]}
    </span>
  );
}

/** 源端受理、完成与未知保持区别，颜色之外始终显示完整状态文字。 */
export function ReceiptCompletionStatus({
  value,
}: {
  value: DatabaseReceipt["completion_state"];
}) {
  const { icon: Icon, tone } = ReceiptDisplay.completions[value];
  return (
    <span className={`database-receipt-state database-receipt-state--${tone}`}>
      <Icon size={14} aria-hidden="true" />
      {databaseCompletionLabels[value]}
    </span>
  );
}

export interface ReceiptField {
  label: string;
  value: ReactNode;
}

/** 复用共享语义摘要，只在回执容器内约束为一至两列。 */
export function ReceiptFields({ items }: { items: ReceiptField[] }) {
  return (
    <div className="database-receipt-fields">
      <MetadataList items={items} />
    </div>
  );
}

/** 沿用管理台日期格式并显示浏览器时区；原始时间始终保留在完整回执中。 */
export function ReceiptTime({ value }: { value: string }) {
  const timestamp = Date.parse(value);
  if (
    !ReceiptDisplay.zonedTimestamp.safeParse(value).success ||
    !Number.isFinite(timestamp)
  )
    return value;
  return (
    <time dateTime={value}>{ReceiptDisplay.timeFormat.format(timestamp)}</time>
  );
}
