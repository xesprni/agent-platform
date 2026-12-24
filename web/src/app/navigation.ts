/** 导航只定义路由、显示名称与分组，不承载权限或请求逻辑。 */
import {
  Activity,
  BookOpen,
  Bot,
  Terminal,
  MessageSquare,
  CalendarClock,
  Cable,
  Database,
  Globe,
  FileCode,
  GitBranch,
  Sparkles,
  Send,
  Radio,
  Users,
  AppWindow,
  Shield,
  ScrollText,
  ServerCog,
  Palette,
  UserRound,
  type LucideIcon,
} from "lucide-react";

interface NavigationItem {
  path: string;
  title: string;
  icon: LucideIcon;
  permission?: string;
}
interface NavigationGroup {
  title: string;
  items: NavigationItem[];
}

/** 按编排、自动触发和执行追踪排序；桌面与手机共用同一顺序。 */
export const navigation: NavigationGroup[] = [
  {
    title: "工作空间",
    items: [
      { path: "/agents", title: "Agent 对话", icon: MessageSquare },
      { path: "/agents/manage", title: "Agent 管理", icon: Bot },
      { path: "/agent-cli", title: "Agent CLI 接入", icon: Terminal, permission: "connections.manage" },
    ],
  },
  {
    title: "工作流管理",
    items: [
      { path: "/policies", title: "工作流列表", icon: GitBranch },
      { path: "/runs", title: "运行与追踪", icon: Activity },
    ],
  },
  {
    title: "任务与触发器管理",
    items: [
      { path: "/schedules", title: "定时任务", icon: CalendarClock },
      { path: "/kafka-triggers", title: "Kafka 消费触发器", icon: Radio },
      { path: "/http-triggers", title: "HTTP API 触发器", icon: Globe },
      { path: "/websocket-triggers", title: "WebSocket 触发器", icon: Cable },
    ],
  },
  {
    title: "结果投递与通知",
    items: [
      {
        path: "/delivery-channels/kafka",
        title: "Kafka Producer",
        icon: Radio,
      },
      { path: "/delivery-channels/http", title: "Http API Callback", icon: Globe },
      {
        path: "/delivery-channels/websocket",
        title: "WebSocket Push",
        icon: Cable,
      },
      { path: "/deliveries", title: "投递记录", icon: Send },
    ],
  },
  {
    title: "连接与资源",
    items: [
      { path: "/connections", title: "数据库连接管理", icon: Database },
      { path: "/http-apis", title: "Http API 管理", icon: Globe },
      { path: "/mcp-connections", title: "MCP 连接管理", icon: Cable },
      { path: "/knowledge", title: "知识库管理", icon: BookOpen },
      { path: "/skills", title: "技能管理", icon: FileCode },
      { path: "/model-connections", title: "大模型管理", icon: Sparkles },
    ],
  },
  {
    title: "系统管理",
    items: [
      {
        path: "/system/components",
        title: "组件状态",
        icon: ServerCog,
        permission: "security.read",
      },
      {
        path: "/system/accounts",
        title: "账号管理",
        icon: Users,
        permission: "accounts.read",
      },
      {
        path: "/system/applications",
        title: "应用接入",
        icon: AppWindow,
        permission: "applications.read",
      },
      {
        path: "/system/security/audits",
        title: "安全审计",
        icon: ScrollText,
        permission: "security.audit.read",
      },
      {
        path: "/system/security",
        title: "安全策略",
        icon: Shield,
        permission: "security.read",
      },
    ],
  },
  {
    title: "个人设置",
    items: [
      { path: "/settings/theme", title: "主题管理", icon: Palette },
      { path: "/settings/security", title: "个人安全", icon: UserRound },
    ],
  },
];

/** 历史报告归属运行证据，Kafka 消息日志和详情归属触发器。 */
export function navigationMatches(path: string, pathname: string): boolean {
  const moreSpecific = navigation
    .flatMap((group) => group.items)
    .some(
      (item) =>
        item.path.startsWith(`${path}/`) &&
        (pathname === item.path || pathname.startsWith(`${item.path}/`)),
    );
  return (
    !moreSpecific &&
    (pathname === path ||
      pathname.startsWith(`${path}/`) ||
      (path === "/knowledge" &&
        (pathname === "/knowledge-bases" || pathname.startsWith("/knowledge-bases/"))) ||
      (path === "/kafka-triggers" &&
        (pathname === "/messages" || pathname.startsWith("/messages/"))) ||
      (path === "/runs" &&
        (pathname === "/history" || pathname.startsWith("/history/"))))
  );
}

/** 使用段边界匹配，详情路由仍显示所属模块名称。 */
export function navigationTitle(pathname: string): string {
  if (pathname === "/about") return "关于平台";
  return (
    navigation
      .flatMap((group) => group.items)
      .find((item) => navigationMatches(item.path, pathname))?.title ??
    "工作空间"
  );
}
