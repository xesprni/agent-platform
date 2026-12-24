/** 已支持的认证按镜像区分，规划中的平台更新全程另行标识。 */
import {
  Database,
  Boxes,
  LockKeyhole,
  Server,
  KeyRound,
  Laptop,
  FileCheck2,
  ShieldCheck,
  CircleAlert,
  Undo2,
  CheckCircle2,
  MousePointer2,
} from "lucide-react";
import type { ReactElement } from "react";
import { ease, progress, phase, type FrameProps } from "./scenes";
const details = [
  { name: "企业内网", title: "选用 MySQL，自动初始化应用库", icon: Database },
  {
    name: "CLI 快速接入",
    title: "获准的 Codex 可选两种认证方式",
    icon: KeyRound,
  },
  { name: "版本管理", title: "检测已批准的 CLI 镜像", icon: FileCheck2 },
  { name: "平台升级演练", title: "检查签名后试运行新版", icon: ShieldCheck },
  { name: "平台升级演练", title: "新版健康检查失败，自动回滚", icon: Undo2 },
];
const states = [
  "应用库已就绪",
  "本人设备码验证通过",
  "验证通过后，需确认更新",
  "签名通过，试运行新版",
  "已恢复旧版，复检通过",
];
export function Update(props: FrameProps): ReactElement {
  const { time, scene } = props;
  const index = phase(props);
  const { name, title, icon: Icon } = details[index];
  const planned = index >= 3;
  const portion = progress(
    time,
    scene.starts[index],
    (scene.starts[index + 1] ?? scene.duration) - scene.starts[index] - 1,
  );
  const ready = portion === 1;
  const checking = index === 2 && time < scene.starts[2] + 1.5;
  const rollback = index === 4;
  return (
    <div className="detail maintenance">
      <div className="doc-title">
        <h3>{name}</h3>
        <small className={planned ? "planned" : ""}>
          {planned ? "规划功能 · 模拟故障" : "按部署配置启用"}
        </small>
      </div>
      <div className="network">
        {[
          { icon: Server, name: "自有服务器" },
          { icon: Boxes, name: "容器沙箱" },
          { icon: LockKeyhole, name: "受控出口" },
        ].map(({ icon: Node, name }, position) => (
          <div key={name}>
            <Node />
            <strong>{name}</strong>
            {position < 2 && (
              <span>
                <i
                  style={{
                    left: ease(((time + position * 0.45) % 2) / 2) * 90 + "%",
                  }}
                />
              </span>
            )}
          </div>
        ))}
      </div>
      <div className="diagnostics">
        <strong>
          <Icon />
          {title}
        </strong>
        <div className="choices">
          {index === 0 && (
            <>
              <span className="choice">
                MySQL <CheckCircle2 />
              </span>
              <span>SQL Server</span>
            </>
          )}
          {index === 1 && (
            <>
              <span>
                <KeyRound />
                API Key
              </span>
              <span className={time >= scene.starts[1] + 0.8 ? "choice" : ""}>
                <Laptop />
                本人设备码
              </span>
            </>
          )}
          {index === 2 && (
            <>
              <span>Codex · 本地镜像</span>
              <span className="choice">
                {checking ? "一键检查" : "发现新版"}
                {checking && (
                  <MousePointer2
                    className="cursor"
                    fill="#332d2b"
                    style={{
                      transform: `translateX(${-200 + 200 * ease(progress(time, scene.starts[2], 1.4))}%)`,
                    }}
                  />
                )}
              </span>
            </>
          )}
          {index === 3 && (
            <>
              <span className="choice">更新包签名校验</span>
              <span>{ready ? "新版启动" : "等待启用"}</span>
            </>
          )}
          {rollback && (
            <>
              <span>
                <CircleAlert />
                新版异常
              </span>
              <span className={ready ? "choice" : ""}>
                <Undo2 />
                恢复旧版
              </span>
            </>
          )}
        </div>
        <div className="track">
          <i style={{ width: portion * 100 + "%" }} />
        </div>
        <div className="diagnosis">
          <span>{ready ? states[index] : "处理中"}</span>
          <b>{Math.floor(portion * 100)}%</b>
        </div>
      </div>
      <small className="boundary">
        {index < 2
          ? "凭据加密保存 · 调用外部模型会向服务商发送请求"
          : planned
            ? "规划演示 · 实际升级须备份并核验恢复方案"
            : "国产 CLI 适配规划 · Qwen Code、Kimi、CodeBuddy"}
      </small>
    </div>
  );
}
