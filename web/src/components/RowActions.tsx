/** 目录行的稳定操作区；调用方提供主操作与低频菜单，组件不处理业务权限。 */
import type { ReactNode } from "react";
import { ActionMenu } from "./ActionMenu";
import { useRowActionOverflow } from "./useRowActionOverflow";
import "./choice-controls.css";

export interface RowActionsProps {
  children: ReactNode;
  label?: string;
  className?: string;
}

export function RowActions({
  children,
  label = "行操作",
  className = "",
}: RowActionsProps) {
  const { root, items } = useRowActionOverflow();
  return (
    <div
      ref={root}
      className={`row-actions ${className}`}
      role="group"
      aria-label={label}
    >
      {children}
      {items.length > 0 && (
        <div className="row-actions__more">
          <ActionMenu label="更多" triggerVariant="label" items={items} />
        </div>
      )}
    </div>
  );
}
