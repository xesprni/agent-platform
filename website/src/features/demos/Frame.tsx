/** 演示画面只按外部时钟渲染，不连接业务系统。窄屏共用数据并重新排版。 */
import {
  ChevronRight,
  LockKeyhole,
  Check,
  Database,
  ScanSearch,
  FileChartColumn,
  UserRoundCheck,
  Send,
  Server,
  Fingerprint,
  RefreshCw,
  ShieldCheck,
  Activity,
} from "lucide-react";
import type { ReactElement } from "react";
import { completion, phase, progress, type FrameProps } from "./scenes";
import { Report } from "./Report";
import { Team } from "./Team";
import { Update } from "./Update";
import "./frame.css";

const operations = {
  report: [
    { icon: Database, note: "每周一 09:00 · 内网订单库" },
    { icon: ScanSearch, note: "财务助手 · 核对销售额" },
    { icon: FileChartColumn, note: "经营周报 · 最近 7 天" },
    { icon: UserRoundCheck, note: "财务负责人 · 发送审批" },
    { icon: Send, note: "管理层 · 工作群" },
  ],
  update: [
    { icon: Server, note: "应用库自动初始化" },
    { icon: Fingerprint, note: "获准镜像 · 最小权限" },
    { icon: RefreshCw, note: "按清单比对版本" },
    { icon: ShieldCheck, note: "规划 · 平台更新包" },
    { icon: Activity, note: "规划 · 新版异常演练" },
  ],
};
function Timeline({ scene, time }: FrameProps): ReactElement | null {
  if (scene.id === "team") return null;
  const current = phase({ scene, time });
  const count = time >= completion(scene) ? scene.steps.length : current;
  return (
    <aside className="timeline">
      <div className="line-title">
        <strong>{scene.id === "report" ? "工作流进度" : "部署与维护"}</strong>
        <span>
          {count} / {scene.steps.length}
        </span>
      </div>
      <div className="nodes">
        {operations[scene.id].map(({ icon: Icon, note }, index) => {
          const done = index < count;
          const active = index === count;
          const start = scene.starts[index];
          const end = scene.starts[index + 1] ?? completion(scene);
          return (
            <div
              key={note}
              className={`node ${active ? "current" : ""} ${done ? "done" : ""}`}
            >
              <div className="rail">
                <i
                  style={{
                    height: progress(time, start, end - start) * 100 + "%",
                  }}
                />
              </div>
              <div className="node-icon">
                <Icon />
                {done && <Check className="tick" />}
              </div>
              <div className="node-text">
                <strong>{scene.steps[index]}</strong>
                <small>{note}</small>
              </div>
            </div>
          );
        })}
      </div>
      <strong className="mobile-status">
        {scene.steps[current]}
        {count === scene.steps.length ? " · 完成" : ""}
      </strong>
    </aside>
  );
}
export function Frame(props: FrameProps): ReactElement {
  const { scene } = props;
  return (
    <div className="frame-container">
      <div className={`frame ${scene.id}`}>
        <div className="bar">
          <img width="26" height="26" src="./mark.svg" alt="" />
          <b>健豪工作台</b>
          <ChevronRight />
          <span>{scene.short}</span>
          <small className="example">
            {scene.id === "report" ? "示例数据" : "方案演示"}
          </small>
          <span className="secure">
            <LockKeyhole />
            {scene.id === "update" ? "受控出口" : "企业内网"}
          </span>
        </div>
        <div className="workspace">
          <Timeline {...props} />
          {scene.id === "report" && <Report {...props} />}
          {scene.id === "team" && <Team {...props} />}
          {scene.id === "update" && <Update {...props} />}
        </div>
      </div>
    </div>
  );
}
