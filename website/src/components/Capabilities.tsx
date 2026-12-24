/** 部署前可检查的业务条件。图形只说明概念，能力范围见对应正文。 */
import {
  Database,
  Blocks,
  Waypoints,
  Terminal,
  ArrowUpRight,
} from "lucide-react";
import { company } from "./Brand";
import type { ReactElement } from "react";

const capabilities = [
  {
    id: "security",
    label: "安全",
    title: "谁能操作，谁来批准？",
    body: "管理员与普通账号分权，登录默认启用多因素验证（MFA）。按最小权限配置数据账号，用容器沙箱隔离获准的 CLI。规则发布要经过人工审核，关键动作有审计记录。",
    note: "现有账户按两类身份授权，细粒度自定义角色（RBAC）仍需评估。",
  },
  {
    id: "privacy",
    label: "隐私",
    title: "业务数据会发到哪里？",
    body: "平台和应用库可部署在自有服务器。连接凭据加密托管，CLI 临时目录使用内存文件系统。要让数据留在内网，模型、工具和通知渠道也要部署在内网并限制网络出口。",
    note: "使用第三方模型时，请求中的业务内容会发送给服务商，需事先脱敏和授权。",
  },
  {
    id: "reliability",
    label: "可靠",
    title: "同一份报表，怎么算得准？",
    body: "把销售口径写成确定性规则，固定工作流版本。助手负责解释异常，负责人复核结论。遇到投递中断，先查回执，结果不明时人工核对，避免重复发送。",
    note: "生产高可用需要多副本、数据库容灾和恢复演练，按企业环境配置。",
  },
  {
    id: "updates",
    label: "持续更新",
    title: "换了版本，老流程怎么办？",
    body: "一键检查已批准的 CLI 版本，确认更新时重新验版、验证模型。已发布的助手继续使用原修订。启用自动迁移后，受支持的应用库升级无需手工执行 SQL。",
    note: "单机 Docker Compose 部署可配置宿主执行器。平台校验清单签名，安装前需核对镜像摘要。恢复旧镜像无法撤销数据库变更。",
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
const ecosystem = [
  {
    icon: Database,
    title: "自有应用库",
    items: "MySQL 8 · SQL Server 2022",
    status: "按部署二选一，授权后自动初始化",
  },
  {
    icon: Terminal,
    title: "模型与 CLI",
    items: "Codex · Claude Code · Gemini CLI · OpenCode",
    status: "需部署获准镜像。支持独立 API Key，获准的 Codex 另可用本人设备码",
  },
  {
    icon: Blocks,
    title: "国产 CLI",
    items: "Qwen Code · Kimi · CodeBuddy",
    status: "适配规划，暂未开放",
  },
  {
    icon: Waypoints,
    title: "工作流与协作",
    items: "HTTP · Kafka · MCP · A2A",
    status: "按需配置伙伴与授权，跨系统 A2A 接入须单独验证",
  },
];

export function Capabilities(): ReactElement {
  return (
    <>
      <section className="wrap capability-section" id="capabilities">
        <h2>让自动化有清楚的边界</h2>
        <p>
          {company}
          面向中小企业，帮助团队把权限、数据范围和审批步骤写进日常流程。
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
      <section className="ecosystem">
        <div className="wrap">
          <div>
            <h2>接入已有的业务系统</h2>
            <p>
              保留现有数据库和业务流程，按任务选择模型。切换模型时重新验证并发布配置，已有会话按需升级。
            </p>
            <a href="#demos">
              查看业务场景 <ArrowUpRight />
            </a>
          </div>
          <dl>
            {ecosystem.map(({ title, items, status, icon: Icon }) => (
              <div key={title}>
                <dt>
                  <Icon />
                  {title}
                </dt>
                <dd>
                  <strong>{items}</strong>
                  <p>{status}</p>
                </dd>
              </div>
            ))}
          </dl>
        </div>
      </section>
    </>
  );
}
