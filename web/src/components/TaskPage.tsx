/** 二级任务页的统一导航与布局；请求、权限、dirty 和提交状态由功能模块拥有。 */
import type { ReactNode } from "react";
import { ArrowLeft } from "lucide-react";
import { Link } from "react-router-dom";
import { PageHeader } from "./layout";
import { WorkspaceFrame, type WorkspaceFrameProps } from "./WorkspaceFrame";
import { safeReturnTo } from "../hooks/useListLocation";
import "./task-page.css";

export interface TaskPageProps {
  title: string;
  backTo: string;
  children: ReactNode;
  description?: string;
  backLabel?: string;
  actions?: ReactNode;
  footer?: ReactNode;
  layout?: "document" | "workspace";
  navigation?: ReactNode;
  toolbar?: ReactNode;
  scroll?: WorkspaceFrameProps["scroll"];
}

/** backTo 应由 useReturnTo 或明确站内路径提供，返回仍经过应用的统一离页保护。 */
export function TaskPage({
  title,
  backTo,
  children,
  description,
  backLabel = "返回列表",
  actions,
  footer,
  layout = "document",
  navigation,
  toolbar,
  scroll,
}: TaskPageProps) {
  const header = (
    <>
      <nav className="task-page__navigation" aria-label="任务导航">
        <Link
          className="ui-button ui-header-action task-page__back"
          to={safeReturnTo(backTo, "/")}
        >
          <ArrowLeft size={16} aria-hidden="true" />
          {backLabel}
        </Link>
      </nav>
      <PageHeader title={title} description={description} actions={actions} />
    </>
  );
  if (layout === "workspace") {
    return (
      <WorkspaceFrame
        className="task-page"
        header={header}
        navigation={navigation}
        toolbar={toolbar}
        footer={footer}
        scroll={scroll}
      >
        {children}
      </WorkspaceFrame>
    );
  }
  return (
    <div className="task-page">
      {header}
      {navigation}
      {toolbar}
      <div className="task-page__content">{children}</div>
      {footer && (
        <footer className="task-page__footer" aria-label="任务操作">
          {footer}
        </footer>
      )}
    </div>
  );
}
