/** 连续工作区的页头、分区和事实摘要；不包含请求和权限推断。 */
import { useId, type ReactNode } from "react";
import { Card } from "./ui/card";
export interface PageHeaderProps {
  title: string;
  description?: string;
  actions?: ReactNode;
}
export function PageHeader({ title, description, actions }: PageHeaderProps) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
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
  return (
    <dl className="metadata-list">
      {items.map(({ label, value }) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value ?? "未提供"}</dd>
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
