/** 只展示产品能力与本次构建信息。真实运行状态单独鉴权，避免把支持范围误报成健康状态。 */
import { Boxes, GitBranch, Library, Terminal } from "lucide-react";
import { version } from "../../../package.json";
import { ProductBrand } from "../../app/branding";
import { readConsoleBuild } from "../../app/buildIdentity";
import { useDebugMode } from "../../components/DebugMode";
import { PageHeader, Panel, WorkspaceFrame } from "../../components/ui";
import "./about.css";

const capabilities = [
  {
    title: "智能对话",
    summary:
      "请助手整理资料、起草文案。遇到需要确认的操作，可以先查看详情再决定是否继续。",
    debugTitle: "Agent 编排与对话",
    icon: Boxes,
    detail:
      "配置模型、工具和执行预算。发布时固定依赖版本，对话中可以查看每次调用的证据，并从中断处继续。",
  },
  {
    title: "知识与技能",
    summary:
      "让助手按权限查阅团队资料，把常用的工作步骤保存为可重复使用的技能。",
    debugTitle: "技能与知识库",
    icon: Library,
    detail:
      "用版本化技能复用团队经验，将知识库和数据源按需绑定到 Agent，按当前身份校验访问权限。",
  },
  {
    title: "接入 AI 工具",
    summary: "查看团队可用的工具，按需接入并验证连接。部分工具仅支持查看版本。",
    debugTitle: "Agent CLI",
    icon: Terminal,
    detail:
      "Qwen Code、Kimi Code CLI、腾讯 CodeBuddy 和部分国际预设支持独立 API Key。获准的 Kimi 与 Codex 支持本人设备码登录。更新前验证镜像与模型。心流 iFlow 与 TRAE CLI 仅检测版本。",
  },
  {
    title: "自动化任务",
    summary: "按时间或业务事件启动任务，跟踪执行进度，查看结果是否送达。",
    debugTitle: "工作流与规则引擎",
    icon: GitBranch,
    detail:
      "在画布编排数据、分支与 ZEN 决策表。通过定时扫描、Kafka 或 API 触发运行，跟踪每条结果的投递回执。",
  },
];

export default function AboutPage() {
  const { enabled } = useDebugMode();
  const build = enabled ? readConsoleBuild(document) : undefined;
  return (
    <WorkspaceFrame
      header={
        <PageHeader
          title={`关于 ${ProductBrand.NAME}`}
          description={
            enabled
              ? "企业级智能体与工作流协作平台"
              : "与智能助手协作，管理团队知识和日常任务。"
          }
        />
      }
    >
      <div className="platform-overview">
        <section className="platform-capabilities" aria-label="平台能力">
          {capabilities.map(
            ({ icon: Icon, title, summary, debugTitle, detail }) => (
              <article key={title}>
                <h2>
                  <Icon size={18} aria-hidden="true" />
                  {enabled ? debugTitle : title}
                </h2>
                <p>{enabled ? detail : summary}</p>
              </article>
            ),
          )}
        </section>
        <Panel title="系统信息">
          <dl>
            <dt>应用版本</dt>
            <dd>{version}</dd>
            {enabled && (
              <>
                <dt>执行架构</dt>
                <dd>
                  React 管理台通过 FastAPI 访问应用服务。Celery Worker 从 Redis
                  队列领取任务，运行状态和审计写入应用库。
                </dd>
                <dt>应用数据库</dt>
                <dd>
                  MySQL 8 或 SQL Server 2022。默认启动时自动初始化表结构和 Agent
                  状态存储，已有库在迁移锁内升级。
                </dd>
                <dt>管理台构建</dt>
                <dd>{build ? <code>{build}</code> : "当前构建未提供指纹"}</dd>
              </>
            )}
          </dl>
        </Panel>
      </div>
    </WorkspaceFrame>
  );
}
