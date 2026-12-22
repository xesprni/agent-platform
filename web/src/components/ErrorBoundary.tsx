/** 隔离第三方编辑器与懒加载异常，保留导航及可恢复的错误提示。 */
import { Component, type ReactNode } from "react";
import { Feedback } from "./feedback";
interface Props {
  children: ReactNode;
}
interface State {
  failed: boolean;
}
export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false };
  static getDerivedStateFromError(): State {
    return { failed: true };
  }
  render(): ReactNode {
    if (this.state.failed)
      return (
        <Feedback
          error="页面加载失败，请重新加载。尚未保存的本地编辑可能需要重新输入；已保存内容仍由服务端管理。"
          retry={() => window.location.reload()}
        />
      );
    return this.props.children;
  }
}
