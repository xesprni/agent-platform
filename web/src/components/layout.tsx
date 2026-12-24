import { useDebugMode, publicText } from "./DebugMode";
/** 连续工作区的页头、分区和事实摘要；不包含请求和权限推断。 */
import { useId, type ReactNode } from "react";
import { Card } from "./ui/card";
export interface PageHeaderProps {
  title: string;
  description?: string;
  actions?: ReactNode;
}
export function PageHeader({ title, description, actions }: PageHeaderProps) {
  const { enabled } = useDebugMode();
  return (
    <header className="page-header">
      <div>
        <h1>{enabled ? title : publicText(title)}</h1>
        {description && (
          <p>{enabled ? description : publicText(description)}</p>
        )}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </header>
  );
}
export interface PanelProps {
  title?: string;
  children: ReactNode;
  className?: string;
  actions?: ReactNode;
}
export function Panel({
  title,
  children,
  className = "",
  actions,
}: PanelProps) {
  const id = useId();
  return (
    <Card
      className={`panel ${className}`}
      role={title ? "region" : undefined}
      aria-labelledby={title ? id : undefined}
    >
      {(title || actions) && (
        <div className="section-heading">
          {title && <h2 id={id}>{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </Card>
  );
}
export const Section = Panel;
export interface MetadataItem {
  label: string;
  value: ReactNode;
}
export function MetadataList({ items }: { items: MetadataItem[] }) {
  const { enabled } = useDebugMode();
  return (
    <dl className="metadata-list">
      {items
        .filter(
          ({ label }) =>
            enabled ||
            !/(错误码|内容摘要|报告摘要|追踪号|Trace ID|UUID|凭据代次)/i.test(
              label,
            ),
        )
        .map(({ label, value }) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>
              {!enabled && typeof value === "string"
                ? publicText(value)
                : (value ?? "未提供")}
            </dd>
          </div>
        ))}
    </dl>
  );
}
export function Toolbar({
  children,
  label = "操作",
}: {
  children: ReactNode;
  label?: string;
}) {
  return (
    <div className="toolbar" role="group" aria-label={label}>
      {children}
    </div>
  );
}
