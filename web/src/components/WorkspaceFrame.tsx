/** 可选的有限高度工作区；页面拥有导航状态与挂载策略，容器仅分配空间。 */
import type { ReactNode } from "react";
import "./workspace-frame.css";

export interface WorkspaceFrameProps {
  children: ReactNode;
  header?: ReactNode;
  navigation?: ReactNode;
  toolbar?: ReactNode;
  footer?: ReactNode;
  className?: string;
  label?: string;
  /** delegated 仅用于内容已经自行管理消息、画布等内部滚动的页面。 */
  scroll?: "content" | "delegated";
}

/** 手机和矮视口恢复文档流；不得用此容器的隐藏/卸载代替业务离页保护。 */
export function WorkspaceFrame({
  children,
  header,
  navigation,
  toolbar,
  footer,
  className = "",
  label,
  scroll = "content",
}: WorkspaceFrameProps) {
  return (
    <section
      className={`workspace-frame ${className}`}
      aria-label={label}
      data-workspace-boundary="true"
    >
      {header && <div className="workspace-frame__header">{header}</div>}
      {navigation && (
        <div className="workspace-frame__navigation">{navigation}</div>
      )}
      {toolbar && <div className="workspace-frame__toolbar">{toolbar}</div>}
      <div
        className={`workspace-frame__content workspace-frame__content--${scroll}`}
      >
        {children}
      </div>
      {footer && (
        <footer className="workspace-frame__footer" aria-label="任务操作">
          {footer}
        </footer>
      )}
    </section>
  );
}

export interface SectionedTaskProps extends WorkspaceFrameProps {
  navigation: ReactNode;
}

/** 为已有受控章节导航提供同一布局，不复制 Tabs 状态或卸载访问过的草稿。 */
export function SectionedTask(props: SectionedTaskProps) {
  return <WorkspaceFrame {...props} />;
}
