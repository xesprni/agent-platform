import { DiagnosticText } from "./DebugMode";
/** 页面请求错误使用Toast；字段和JSON校验可显式保留输入附近的反馈。 */
import type { ReactNode } from "react";
import { AlertCircle, CheckCircle2, Inbox } from "lucide-react";
import { ToastFeedback } from "./ToastFeedback";
export interface FeedbackProps {
  error?: string;
  notice?: string;
  placement?: "toast" | "inline";
  retry?: () => void | Promise<void>;
  retryDisabled?: boolean;
}
export function Feedback({
  error,
  notice,
  placement = "toast",
  retry,
  retryDisabled,
}: FeedbackProps) {
  return (
    <>
      {placement === "toast" && (
        <ToastFeedback
          error={error}
          retry={retry}
          retryDisabled={retryDisabled}
        />
      )}
      {error && placement === "inline" && (
        <div role="alert" className="alert error">
          <AlertCircle size={18} aria-hidden="true" />
          <span>
            <DiagnosticText value={error} />
          </span>
        </div>
      )}
      {notice && (
        <div role="status" className="alert success">
          <CheckCircle2 size={18} aria-hidden="true" />
          <span>
            <DiagnosticText value={notice} />
          </span>
        </div>
      )}
    </>
  );
}
export interface EmptyStateProps {
  title?: string;
  description?: string;
  action?: ReactNode;
}
export function EmptyState({
  title = "暂无记录",
  description = "可先添加一条记录，或调整筛选条件。",
  action,
}: EmptyStateProps) {
  return (
    <div className="empty">
      <Inbox size={24} aria-hidden="true" />
      <strong>{title}</strong>
      {description && <p>{description}</p>}
      {action}
    </div>
  );
}
export function Skeleton({ label = "正在加载…" }: { label?: string }) {
  return (
    <div className="skeleton" role="status">
      <span>{label}</span>
      <div aria-hidden="true" className="skeleton-line" />
      <div aria-hidden="true" className="skeleton-line" />
    </div>
  );
}
export interface LoadingProps {
  loading: boolean;
  error?: string;
  empty?: boolean;
  retry?: () => void;
}
export function Loading({ loading, error, empty, retry }: LoadingProps) {
  return (
    <>
      {loading && <Skeleton />}
      <ToastFeedback error={error} retry={retry} retryDisabled={loading} />
      {!loading && !error && empty && <EmptyState />}
    </>
  );
}
