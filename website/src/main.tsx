/** 官网单页入口。所有演示使用合成数据，咨询无需联网。 */
import { createRoot } from "react-dom/client";
import type { ReactElement } from "react";
import "./styles/site.css";
import { Brand, company, Header, Flow } from "./components/Brand";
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
  return (
    <div id="home">
      <Header />
      <main>
        <div className="hero">
          <Flow />
          <div className="intro">
            <h1>
              让 AI 分工协作<i>，</i>
              <span>
                关键一步<em>你来定</em>
              </span>
            </h1>
            <p>
              为中小企业打造的多 Agent 协作平台。
              <br className="phone" />
              自动对账、识别异常、生成周报，确认后再发送。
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
          <Demos />
        </div>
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
