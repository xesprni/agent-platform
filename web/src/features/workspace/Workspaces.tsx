/** 从日常任务进入已有目录。保留各专业模块的原始 URL 和权限。 */
import {
  ArrowRight,
  BookOpen,
  Bot,
  CalendarClock,
  MessagesSquare,
  Sparkles,
  Terminal,
  Library,
  UserRound,
  Palette,
  Users,
  Info,
  Download,
  ScrollText,
  type LucideIcon,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { useDebugMode } from "../../components/DebugMode";
import {
  Feedback,
  PageHeader,
  Panel,
  Toggle,
  Loading,
  EmptyState,
  WorkspaceFrame,
} from "../../components/ui";
import { overview } from "./api";
import "./workspace.css";

interface Destination {
  to: string;
  name: string;
  description: string;
  icon: LucideIcon;
  permission?: string;
}
const shortcuts: Destination[] = [
  {
    to: "/agents",
    name: "开始对话",
    description: "起草文案、整理资料或分析问题",
    icon: MessagesSquare,
  },
  {
    to: "/connect",
    name: "接入 AI 工具",
    description: "添加助手、模型或命令行工具",
    icon: Bot,
  },
  {
    to: "/knowledge",
    name: "知识与技能",
    description: "让助手熟悉团队资料和办事流程",
    icon: BookOpen,
  },
  {
    to: "/schedules",
    name: "自动化任务",
    description: "定时生成报告或处理重复工作",
    icon: CalendarClock,
  },
];

function Destinations({ items }: { items: Destination[] }) {
  const { can } = useAuth();
  return (
    <div className="workspace-links">
      {items
        .filter((item) => !item.permission || can(item.permission))
        .map(({ to, name, description, icon: Icon }) => (
          <Link key={to} to={to}>
            <Icon aria-hidden="true" size={21} />
            <strong>{name}</strong>
            <span>{description}</span>
            <ArrowRight aria-hidden="true" size={16} />
          </Link>
        ))}
    </div>
  );
}
function Count({
  name,
  query,
}: {
  name: string;
  query: {
    data?: { total: number };
    error: string;
    loading: boolean;
    reload: () => void;
  };
}) {
  return (
    <div>
      <dt>{name}</dt>
      <dd>
        {query.loading
          ? "…"
          : query.error
            ? "暂不可用"
            : (query.data?.total ?? "—")}
      </dd>
      <Feedback error={query.error} retry={query.reload} />
    </div>
  );
}
function CliCount() {
  const cli = useRequest(overview.cli);
  return <Count name="CLI 接入" query={cli} />;
}

export function Dashboard() {
  const { user, can } = useAuth();
  return (
    <WorkspaceFrame header={<PageHeader title="工作台" />}>
      <div className="business-home">
        <section className="business-welcome">
          <div>
            <h2>你好，{user?.username}</h2>
            <p>今天想让助手帮你做点什么？</p>
          </div>
          <svg viewBox="0 0 230 96" aria-hidden="true">
            <path
              d="M0 92 50 48l39 28 66-66 75 66v20H0Z"
              fill="currentColor"
              opacity=".12"
            />
            <path
              d="M40 96 93 40l46 41 40-33 51 40v8Z"
              fill="currentColor"
              opacity=".23"
            />
            <circle cx="90" cy="21" r="12" fill="currentColor" opacity=".75" />
          </svg>
        </section>
        <Destinations items={shortcuts} />
        {can("read") ? (
          <Overview />
        ) : (
          <p>暂无查看工作概况的权限，请联系管理员。</p>
        )}
      </div>
    </WorkspaceFrame>
  );
}
function Overview() {
  const { can } = useAuth();
  const agents = useRequest(overview.agents);
  const recent = useRequest(overview.recent);
  const tasks = useRequest(overview.tasks);
  return (
    <>
      <section aria-label="工作概况">
        <h2>工作概况</h2>
        <dl className="business-counts">
          <Count name="已接入 Agent" query={agents} />
          {can("connections.manage") && <CliCount />}
          <Count name="对话总数" query={recent} />
          <Count name="自动化任务" query={tasks} />
        </dl>
      </section>
      <div className="business-lists">
        <Panel title="最近对话" actions={<Link to="/agents">全部对话</Link>}>
          <Loading loading={recent.loading} error="" />
          {recent.data?.items.map((item) => (
            <Link
              className="business-row"
              key={item.id}
              to={`/agents/${encodeURIComponent(item.profile_id)}?view=conversation&thread=${encodeURIComponent(item.id)}`}
            >
              <MessagesSquare size={16} aria-hidden="true" />
              <strong>{item.title || "未命名对话"}</strong>
              <span>{item.profile_name}</span>
            </Link>
          ))}
          {recent.data?.total === 0 && (
            <EmptyState
              title="还没有对话"
              description="先接入一个助手，就能向它提问了。"
              action={<Link to="/connect">接入助手</Link>}
            />
          )}
        </Panel>
        <Panel
          title="自动化任务"
          actions={<Link to="/schedules">管理任务</Link>}
        >
          <Loading loading={tasks.loading} error="" />
          {tasks.data?.items.map((item) => (
            <Link
              className="business-row"
              key={item.id}
              to={`/schedules/${encodeURIComponent(item.id)}`}
            >
              <CalendarClock size={16} aria-hidden="true" />
              <strong>{item.name}</strong>
              <span>{item.enabled ? "已启用" : "已暂停"}</span>
            </Link>
          ))}
          {tasks.data?.total === 0 && (
            <EmptyState
              title="暂时没有任务"
              description="为重复工作安排执行时间。"
              action={
                can("edit") &&
                can("execute") && <Link to="/schedules/new">创建任务</Link>
              }
            />
          )}
        </Panel>
      </div>
    </>
  );
}
export function ConnectPage() {
  return (
    <WorkspaceFrame
      header={
        <PageHeader
          title="Agent 与 CLI 接入"
          description="先连接模型或命令行工具，再选择助手开始对话。"
        />
      }
    >
      <Destinations
        items={[
          {
            to: "/agents/manage",
            name: "Agent 管理",
            description: "创建、配置和发布团队助手",
            icon: Bot,
          },
          {
            to: "/model-connections",
            name: "大模型管理",
            description: "连接模型服务商并验证可用性",
            icon: Sparkles,
          },
          {
            to: "/agent-cli",
            name: "Agent CLI 接入",
            description: "授权命令行工具并检查版本",
            icon: Terminal,
            permission: "connections.manage",
          },
        ]}
      />
    </WorkspaceFrame>
  );
}
export function KnowledgePage() {
  return (
    <WorkspaceFrame
      header={
        <PageHeader
          title="知识与技能"
          description="整理团队经验，让助手按统一标准完成工作。"
        />
      }
    >
      <Destinations
        items={[
          {
            to: "/knowledge-bases",
            name: "知识库管理",
            description: "维护产品资料、常见问题与参考文档",
            icon: Library,
          },
          {
            to: "/skills",
            name: "技能管理",
            description: "把常用的处理步骤保存成可复用的技能",
            icon: Sparkles,
          },
        ]}
      />
    </WorkspaceFrame>
  );
}
export function SettingsPage() {
  const { enabled, setEnabled } = useDebugMode();
  return (
    <WorkspaceFrame header={<PageHeader title="系统设置" />}>
      <div className="business-home">
        <Panel title="支持与排查">
          <Toggle
            checked={enabled}
            onCheckedChange={setEnabled}
            label="调试模式"
            description="在此浏览器显示追踪号、错误码及原始记录。排查结束后请关闭。"
          />
        </Panel>
        <Destinations
          items={[
            {
              to: "/system/updates",
              name: "系统更新",
              description: "查看版本、检查更新和跟踪安装进度",
              icon: Download,
              permission: "security.manage",
            },
            ...(enabled
              ? [
                  {
                    to: "/system/logs",
                    name: "系统日志排查",
                    description: "查找并下载脱敏日志",
                    icon: ScrollText,
                    permission: "security.audit.read",
                  },
                ]
              : []),
            {
              to: "/system/accounts",
              name: "账号管理",
              description: "管理成员和管理员账号",
              icon: Users,
              permission: "accounts.read",
            },
            {
              to: "/settings/security",
              name: "个人安全",
              description: "修改密码和登录验证方式",
              icon: UserRound,
            },
            {
              to: "/settings/theme",
              name: "主题管理",
              description: "调整外观、字号和导航方式",
              icon: Palette,
            },
            {
              to: "/about",
              name: "关于平台",
              description: "查看产品版本和功能说明",
              icon: Info,
            },
          ]}
        />
      </div>
    </WorkspaceFrame>
  );
}
