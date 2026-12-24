/** 导航只定义路由、显示名称与分组，不承载权限或请求逻辑。 */
import {
  Activity,
  BookOpen,
  Bot,
  Settings,
  LayoutDashboard,
  MessageSquare,
  CalendarClock,
  Cable,
  Database,
  Globe,
  GitBranch,
  Send,
  Radio,
  Users,
  AppWindow,
  Shield,
  ScrollText,
  ServerCog,
  type LucideIcon,
} from "lucide-react";

export interface NavigationItem {
  path: string;
  title: string;
  icon: LucideIcon;
  permission?: string;
}
export interface NavigationGroup {
  title: string;
  items: NavigationItem[];
}

/** 助手团队与智能对话共用日常工作区入口。 */
export const botNavigation: NavigationItem[] = [
  { path: "/bots", title: "助手团队", icon: Users },
];
export const primary: NavigationGroup = {
  title: "工作空间",
  items: [
    { path: "/", title: "工作台", icon: LayoutDashboard },
    { path: "/agents", title: "智能对话", icon: MessageSquare },
    { path: "/connect", title: "Agent 与 CLI 接入", icon: Bot },
    ...botNavigation,
    { path: "/knowledge", title: "知识与技能", icon: BookOpen },
    { path: "/schedules", title: "自动化任务", icon: CalendarClock },
    { path: "/settings", title: "系统设置", icon: Settings },
  ],
};
export const advanced: NavigationGroup[] = [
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
      {
        path: "/delivery-channels/http",
        title: "Http API Callback",
        icon: Globe,
      },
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
];
export const navigation = [primary, ...advanced];
const sections: Record<string, string[]> = {
  "/connect": ["/agents/manage", "/agent-cli", "/model-connections"],
  "/knowledge": ["/knowledge-bases", "/skills"],
  "/settings": ["/system/updates", "/about"],
};

/** 历史报告归属运行证据，Kafka 消息日志和详情归属触发器。 */
export function navigationMatches(path: string, pathname: string): boolean {
  if (path === "/") return pathname === "/";
  if (
    path === "/agents" &&
    (pathname.startsWith("/agents/manage") || pathname.endsWith("/edit"))
  )
    return false;
  if (path === "/connect" && /^\/agents\/[^/]+\/edit$/.test(pathname))
    return true;
  if (
    sections[path]?.some(
      (section) => pathname === section || pathname.startsWith(section + "/"),
    )
  )
    return true;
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
      (path === "/kafka-triggers" &&
        (pathname === "/messages" || pathname.startsWith("/messages/"))) ||
      (path === "/runs" &&
        (pathname === "/history" || pathname.startsWith("/history/"))))
  );
}

/** 使用段边界匹配，详情路由仍显示所属模块名称。 */
export function navigationTitle(pathname: string): string {
  if (pathname === "/system/logs") return "系统日志排查";
  if (pathname === "/about") return "关于平台";
  return (
    navigation
      .flatMap((group) => group.items)
      .find((item) => navigationMatches(item.path, pathname))?.title ??
    "工作空间"
  );
}
