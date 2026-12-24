/** 官网单页，默认仅展示流程说明。真实录像按已核验清单挂载。 */
import { createRoot } from "react-dom/client";
import type { ReactElement } from "react";
import "./styles/site.css";
import { Brand, company, Header } from "./components/Brand";
import { PlatformArt } from "./components/PlatformArt";
import { useTheme } from "./components/useTheme";
import { Demos } from "./features/demos/Demos";
import { Capabilities } from "./components/Capabilities";
import { Consultation } from "./features/consultation/Consultation";
import {
  ShieldCheck,
  LockKeyhole,
  Workflow,
  RefreshCw,
  ArrowUp,
} from "lucide-react";
function Site(): ReactElement {
  const { theme, ...preference } = useTheme();
  return (
    <div id="home">
      <a className="sr-only skip" href="#main-content">
        跳至正文
      </a>
      <Header {...preference} />
      <main id="main-content" tabIndex={-1}>
        <div className="hero wrap">
          <div className="intro">
            <div className="eyebrow">中小企业智能协作平台</div>
            <h1>
              把重复工作交给 AI<span>把关键决策留给人</span>
            </h1>
            <p>
              让多个助手分工处理对账、查资料和写周报。
              <br />
              由负责人核对依据，再决定是否发送。
            </p>
            <div className="assurances">
              <a href="#security">
                <ShieldCheck />
                人工把关
              </a>
              <a href="#privacy">
                <LockKeyhole />
                私有部署
              </a>
              <a href="#reliability">
                <Workflow />
                规则执行
              </a>
              <a href="#updates">
                <RefreshCw />
                持续更新
              </a>
            </div>
          </div>
          <PlatformArt />
        </div>
        <Demos theme={theme} />
        <Capabilities />
        <Consultation />
      </main>
      <footer>
        <div className="wrap">
          <Brand />
          <small>© 2026 {company}</small>
          <a href="#contact">联系咨询</a>
          <a href="#home">
            回到顶部
            <ArrowUp />
          </a>
        </div>
      </footer>
    </div>
  );
}
const target = document.getElementById("root");
if (!target) throw new Error("页面缺少挂载节点");
createRoot(target).render(<Site />);
