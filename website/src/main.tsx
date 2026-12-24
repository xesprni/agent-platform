/** 官网单页，按业务场景串联实录、接入条件和本机咨询清单。 */
import { createRoot } from "react-dom/client";
import type { ReactElement } from "react";
import "./styles/site.css";
import { Brand, company, Header } from "./components/Brand";
import { useTheme } from "./components/useTheme";
import { Demos } from "./features/demos/Demos";
import { Capabilities } from "./components/Capabilities";
import { Consultation } from "./features/consultation/Consultation";
import { ArrowUp, ArrowRight } from "lucide-react";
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
          <p className="promise">安全 · 隐私 · 可靠 · 持续更新</p>
          <h1>
            让助手分工，<span>让你把关</span>
          </h1>
          <p>
            <span>从核对门店销售额到写好经营周报，</span>

            <span>把关键决定留给负责人。</span>
          </p>
          <a href="#demos" className="button default">
            探索特色功能 <ArrowRight />
          </a>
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
