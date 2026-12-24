/** 部署前可检查的业务条件。图形只说明概念，能力范围见对应正文。 */
import { company } from "./Brand";
import type { ReactElement } from "react";

const capabilities = [
  {
    id: "security",
    label: "安全",
    title: "哪些步骤需要你点头？",
    body: "管理员和普通账号分开授权，登录默认启用多因素验证。工作流发布需人工审核。助手在关键步骤发起确认后，会等你回复任务卡再继续。",
    note: "数据源按绑定账号的实际权限执行。接入前，请为每个任务限定可用的账号和工具。",
  },
  {
    id: "privacy",
    label: "隐私",
    title: "客户资料会发到哪里？",
    body: "平台和应用库可部署在自有服务器。知识库按租户隔离。即使知识服务离线，删库时也能先撤销平台访问，恢复连接后再清理远端资料。",
    note: "使用外部模型或工具时，请求内容可能发给服务商。请先脱敏并取得授权，内网使用还要限制网络出口。",
  },
  {
    id: "reliability",
    label: "可靠",
    title: "报表数字有出入，怎么查？",
    body: "把计算口径写进工作流，按运行记录核对当次版本和投递回执。日常界面默认隐藏追踪号（trace_id）、原始错误码和技术细节，排查时再开启调试。",
    note: "启用文件日志后，系统异步写入并轮转脱敏记录。有权限的管理员可在管理台检索、下载。",
  },
  {
    id: "updates",
    label: "持续更新",
    title: "升级前后，谁来检查？",
    body: "单机 Docker Compose 部署配置更新源和宿主执行器后，管理员可检查镜像并确认一键更新。系统验证 Ed25519 签名清单，按 SHA-256 摘要锁定镜像，宿主机拒绝降级。",
    note: "更新会重启服务。重启或健康检查失败时自动尝试回滚镜像，恢复失败需人工处理。数据库不会随镜像回退，请提前备份。多副本滚动更新需另行配置，可参考 Kubernetes 示例。",
  },
];
function Diagram({ index }: { index: number }): ReactElement {
  const symbols = [
    <path d="M0-36L24-27V-9Q24 9 0 20Q-24 9-24-9V-27Z M-10-9L-3-2L11-17" />,
    <g>
      <ellipse cy="-26" rx="24" ry="9" />
      <path d="M-24-26V4A24 9 0 0 0 24 4V-26M-24-11A24 9 0 0 0 24-11" />
    </g>,
    <g>
      <path d="M-25 14V-4L-14-11V14Z M-6 14V-18L5-25V14Z M13 14V-29L24-36V14Z" />
    </g>,
    <g>
      <path d="M-23-14A24 24 0 0 1 19-27L26-18M26-31V-18H12M24-6A24 24 0 0 1 -19 7L-26-2M-26 10V-2H-12" />
      <path d="M-8-11L0-19L8-11M0-19V0" />
    </g>,
  ];
  return (
    <svg
      className="diagram"
      viewBox="0 0 132 110"
      aria-hidden="true"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      fill="none"
    >
      <g transform="translate(66 53)">
        {[25, 16, 7].map((y, i) => (
          <g key={y} transform={`translate(0 ${y})`}>
            <path
              d="M-52 0L0 24L52 0L0-24Z"
              fill="var(--tint)"
              strokeOpacity={0.35 + i * 0.2}
            />
            <path
              d="M-52 0V4L0 28L52 4V0L0 24Z"
              fill="currentColor"
              fillOpacity={0.15 + i * 0.12}
              stroke="none"
            />
          </g>
        ))}
        <g strokeWidth="3" fill="var(--paper)">
          {symbols[index]}
        </g>
        <path
          d="M-40-37V-21M-48-29H-32M42-23V-11M36-17H48M30-39V-34"
          strokeWidth="2"
        />
      </g>
    </svg>
  );
}

export function Capabilities(): ReactElement {
  return (
    <>
      <section className="wrap capability-section" id="capabilities">
        <h2>安全 · 隐私 · 可靠 · 持续更新</h2>
        <p>
          {company}
          帮助中小企业把账号权限、资料范围和人工确认落实到每项工作。
        </p>
        <div className="capabilities">
          {capabilities.map(({ id, title, label, body, note }, index) => (
            <article id={id} key={id}>
              <div className="cap-top">
                <span>{label}</span>
                <Diagram index={index} />
              </div>
              <h3>{title}</h3>
              <p>{body}</p>
              <p>{note}</p>
            </article>
          ))}
        </div>
      </section>
    </>
  );
}
