/** 业务页面按访问加载；认证门外不请求编辑器、证据和管理页面代码。 */
import { lazy } from "react";
export const AboutPage = lazy(() => import("../features/about/AboutPage"));
export const CliPage = lazy(() => import("../features/agent-cli/CliPage"));
export const ComponentStatusPage = lazy(() =>
  import("../features/system-components/ComponentStatusPage").then(
    (module) => ({
      default: module.ComponentStatusPage,
    }),
  ),
);
export const KnowledgeDirectory = lazy(
  () => import("../features/knowledge/KnowledgeDirectory"),
);
export const PolicyList = lazy(() =>
  import("../features/policies/PolicyList").then((module) => ({
    default: module.PolicyList,
  })),
);
export const PolicyDetail = lazy(() =>
  import("../features/policies/PolicyDetail").then((module) => ({
    default: module.PolicyDetail,
  })),
);
export const PolicyCreatePage = lazy(() =>
  import("../features/policies/PolicyCreatePage").then((module) => ({
    default: module.PolicyCreatePage,
  })),
);
export const ConnectionsPage = lazy(() =>
  import("../features/connections/ConnectionsPage").then((module) => ({
    default: module.ConnectionsPage,
  })),
);
export const ConnectionCreatePage = lazy(() =>
  import("../features/connections/ConnectionPages").then((module) => ({
    default: module.ConnectionCreatePage,
  })),
);
export const ConnectionDetailPage = lazy(() =>
  import("../features/connections/ConnectionPages").then((module) => ({
    default: module.ConnectionDetailPage,
  })),
);
export const ConnectionEditPage = lazy(() =>
  import("../features/connections/ConnectionPages").then((module) => ({
    default: module.ConnectionEditPage,
  })),
);
export const DorisGrantsPage = lazy(() =>
  import("../features/connections/ConnectionPages").then((module) => ({
    default: module.DorisGrantsPage,
  })),
);
export const RunsPage = lazy(() =>
  import("../features/runs/RunsPage").then((module) => ({
    default: module.RunsPage,
  })),
);
export const RunDetail = lazy(() =>
  import("../features/runs/RunDetail").then((module) => ({
    default: module.RunDetail,
  })),
);
export const RunCreatePage = lazy(() =>
  import("../features/runs/RunCreatePage").then((module) => ({
    default: module.RunCreatePage,
  })),
);
export const MessagesPage = lazy(() =>
  import("../features/messages").then((module) => ({
    default: module.MessagesPage,
  })),
);
export const MessageDetail = lazy(() =>
  import("../features/messages").then((module) => ({
    default: module.MessageDetail,
  })),
);
export const TriggersPage = lazy(() =>
  import("../features/kafka-triggers").then((module) => ({
    default: module.TriggersPage,
  })),
);
export const TriggerCreatePage = lazy(() =>
  import("../features/kafka-triggers").then((module) => ({
    default: module.TriggerCreatePage,
  })),
);
export const TriggerDetailPage = lazy(() =>
  import("../features/kafka-triggers").then((module) => ({
    default: module.TriggerDetailPage,
  })),
);
export const TriggerEditPage = lazy(() =>
  import("../features/kafka-triggers").then((module) => ({
    default: module.TriggerEditPage,
  })),
);
export const DeliveriesPage = lazy(() =>
  import("../features/deliveries").then((module) => ({
    default: module.DeliveriesPage,
  })),
);
export const DeliveryDetail = lazy(() =>
  import("../features/deliveries").then((module) => ({
    default: module.DeliveryDetail,
  })),
);
export const SchedulesPage = lazy(() =>
  import("../features/schedules/SchedulesPage").then((module) => ({
    default: module.SchedulesPage,
  })),
);
export const ScheduleCreatePage = lazy(() =>
  import("../features/schedules/SchedulePages").then((module) => ({
    default: module.ScheduleCreatePage,
  })),
);
export const ScheduleDetailPage = lazy(() =>
  import("../features/schedules/SchedulePages").then((module) => ({
    default: module.ScheduleDetailPage,
  })),
);
export const ScheduleEditPage = lazy(() =>
  import("../features/schedules/SchedulePages").then((module) => ({
    default: module.ScheduleEditPage,
  })),
);
export const ResourcesPage = lazy(() =>
  import("../features/resources/ResourcesPage").then((module) => ({
    default: module.ResourcesPage,
  })),
);
export const ResourceCreatePage = lazy(() =>
  import("../features/resources/ResourcePages").then((module) => ({
    default: module.ResourceCreatePage,
  })),
);
export const ResourceDetailPage = lazy(() =>
  import("../features/resources/ResourcePages").then((module) => ({
    default: module.ResourceDetailPage,
  })),
);
export const ResourceEditPage = lazy(() =>
  import("../features/resources/ResourcePages").then((module) => ({
    default: module.ResourceEditPage,
  })),
);
export const HistoryReportPage = lazy(() =>
  import("../features/history/HistoryReportPage").then((module) => ({
    default: module.HistoryReportPage,
  })),
);
export const CredentialSetupPage = lazy(() =>
  import("../features/auth/CredentialSetupPage").then((module) => ({
    default: module.CredentialSetupPage,
  })),
);
export const PersonalSecurityPage = lazy(() =>
  import("../features/security/PersonalSecurityPage").then((module) => ({
    default: module.PersonalSecurityPage,
  })),
);
export const ThemePage = lazy(() =>
  import("../features/appearance/ThemePage").then((module) => ({
    default: module.ThemePage,
  })),
);
export const SecurityPolicyPage = lazy(() =>
  import("../features/security/SecurityPolicyPage").then((module) => ({
    default: module.SecurityPolicyPage,
  })),
);
export const SecurityAuditPage = lazy(() =>
  import("../features/security/SecurityAuditPage").then((module) => ({
    default: module.SecurityAuditPage,
  })),
);
export const AccountsPage = lazy(() =>
  import("../features/accounts/AccountsPage").then((module) => ({
    default: module.AccountsPage,
  })),
);
export const AccountCreatePage = lazy(() =>
  import("../features/accounts/AccountCreatePage").then((module) => ({
    default: module.AccountCreatePage,
  })),
);
export const AccountDetailPage = lazy(() =>
  import("../features/accounts/AccountDetailPage").then((module) => ({
    default: module.AccountDetailPage,
  })),
);
export const ApplicationsPage = lazy(() =>
  import("../features/applications/ApplicationsPage").then((module) => ({
    default: module.ApplicationsPage,
  })),
);
export const ApplicationCreatePage = lazy(() =>
  import("../features/applications/ApplicationsPage").then((module) => ({
    default: module.ApplicationCreatePage,
  })),
);
export const ApplicationDetailPage = lazy(() =>
  import("../features/applications/ApplicationDetailPage").then((module) => ({
    default: module.ApplicationDetailPage,
  })),
);

export const ChatListPage = lazy(() =>
  import("../features/agents/ChatListPage").then((module) => ({
    default: module.ChatListPage,
  })),
);

export const ChatConversationPage = lazy(() =>
  import("../features/agents/ChatConversationPage").then((module) => ({
    default: module.ChatConversationPage,
  })),
);

export const AgentsPage = lazy(() =>
  import("../features/agents/AgentsPage").then((module) => ({
    default: module.AgentsPage,
  })),
);

export const AgentEditPage = lazy(() =>
  import("../features/agents/AgentEditPage").then((module) => ({
    default: module.AgentEditPage,
  })),
);

export const WorkflowTriggersPage = lazy(() =>
  import("../features/workflow-triggers/TriggerPages").then((module) => ({
    default: module.WorkflowTriggersPage,
  })),
);
export const WorkflowTriggerCreatePage = lazy(() =>
  import("../features/workflow-triggers/TriggerPages").then((module) => ({
    default: module.WorkflowTriggerCreatePage,
  })),
);
export const WorkflowTriggerDetailPage = lazy(() =>
  import("../features/workflow-triggers/TriggerPages").then((module) => ({
    default: module.WorkflowTriggerDetailPage,
  })),
);

export const DeliveryChannelsPage = lazy(() =>
  import("../features/deliveries/DeliveryChannelsPage").then((module) => ({
    default: module.DeliveryChannelsPage,
  })),
);

export const DestinationEditorPage = lazy(() =>
  import("../features/deliveries/DestinationEditorPage").then((module) => ({
    default: module.DestinationEditorPage,
  })),
);
export const Dashboard = lazy(() =>
  import("../features/workspace/Workspaces").then((module) => ({
    default: module.Dashboard,
  })),
);
export const ConnectPage = lazy(() =>
  import("../features/workspace/Workspaces").then((module) => ({
    default: module.ConnectPage,
  })),
);
export const KnowledgePage = lazy(() =>
  import("../features/workspace/Workspaces").then((module) => ({
    default: module.KnowledgePage,
  })),
);
export const SettingsPage = lazy(() =>
  import("../features/workspace/Workspaces").then((module) => ({
    default: module.SettingsPage,
  })),
);
export const LogsPage = lazy(() => import("../features/maintenance/LogsPage"));
export const UpdatesPage = lazy(
  () => import("../features/maintenance/UpdatesPage"),
);
export const BotsPage = lazy(() => import("../features/bots/BotsPage"));
