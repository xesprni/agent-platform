/** 路由层仅装配功能模块，不承载业务请求。 */
import {
  createBrowserRouter,
  createRoutesFromElements,
  RouterProvider,
  Outlet,
  NavLink,
  Navigate,
  replace,
  Route,
} from "react-router-dom";
import { Suspense, type ReactNode } from "react";
import { Skeleton } from "../components/feedback";
import {
  AboutPage,
  Dashboard,
  ConnectPage,
  SettingsPage,
  UpdatesPage,
  LogsPage,
  CliPage,
  WorkflowTriggersPage,
  WorkflowTriggerCreatePage,
  WorkflowTriggerDetailPage,
  PolicyList,
  PolicyDetail,
  KnowledgeDirectory,
  KnowledgeWorkspace,
  PolicyCreatePage,
  ConnectionsPage,
  ConnectionCreatePage,
  ConnectionDetailPage,
  ConnectionEditPage,
  DorisGrantsPage,
  RunsPage,
  RunDetail,
  RunCreatePage,
  MessagesPage,
  MessageDetail,
  TriggersPage,
  TriggerCreatePage,
  TriggerDetailPage,
  TriggerEditPage,
  DeliveriesPage,
  DeliveryChannelsPage,
  DestinationEditorPage,
  DeliveryDetail,
  ChatListPage,
  ChatConversationPage,
  AgentsPage,
  BotsPage,
  AgentEditPage,
  SchedulesPage,
  ScheduleCreatePage,
  ScheduleDetailPage,
  ScheduleEditPage,
  ResourcesPage,
  ResourceCreatePage,
  ResourceDetailPage,
  ResourceEditPage,
  HistoryReportPage,
  CredentialSetupPage,
  PersonalSecurityPage,
  ThemePage,
  SecurityPolicyPage,
  SecurityAuditPage,
  ComponentStatusPage,
  AccountsPage,
  AccountCreatePage,
  AccountDetailPage,
  ApplicationsPage,
  ApplicationCreatePage,
  ApplicationDetailPage,
} from "./pages";
import { DebugModeProvider } from "../components/DebugMode";
import { Layout } from "./Layout";
import { AuthProvider, useAuth } from "../features/auth/AuthProvider";
import { ConsoleEntry } from "../features/auth/ConsoleEntry";
import { RequiredMfaEnrollment } from "../features/auth/RequiredMfaEnrollment";
import "../features/management/management.css";
import { ToastProvider } from "../components/Toast";
import { FrontendUpdateNotice } from "./FrontendUpdateNotice";
import { AccountThemeProvider, ThemeProvider } from "../theme/ThemeProvider";

function workspaceUnlocked(auth: ReturnType<typeof useAuth>): boolean {
  return Boolean(
    auth.user &&
      (auth.user.mfa_enabled || auth.user.mfa_required === false) &&
      !auth.recoveryCodes?.length,
  );
}

function ThemedRoutes() {
  const auth = useAuth();
  const outlet = (
    <Suspense fallback={<Skeleton label="正在加载页面…" />}>
      <Outlet />
    </Suspense>
  );
  if (!auth.user || !workspaceUnlocked(auth))
    return <ThemeProvider>{outlet}</ThemeProvider>;
  const accountKey = JSON.stringify([auth.user.tenant_id, auth.user.id]);
  return (
    <AccountThemeProvider key={accountKey} accountKey={accountKey}>
      {outlet}
    </AccountThemeProvider>
  );
}

function ConsoleFeedback({ children }: { children: ReactNode }) {
  return (
    <ToastProvider>
      <FrontendUpdateNotice />
      {children}
    </ToastProvider>
  );
}

function AuthenticatedRoutes() {
  const auth = useAuth();
  // 身份切换时卸载旧子路由，避免沿用上一身份的本地表单、浮层或消息草稿。
  return (
    <ConsoleFeedback
      key={auth.user ? `${auth.user.tenant_id}:${auth.user.id}` : "guest"}
    >
      {auth.loading ? (
        <p className="empty">正在验证会话…</p>
      ) : auth.user ? (
        workspaceUnlocked(auth) ? (
          <Outlet />
        ) : (
          <RequiredMfaEnrollment />
        )
      ) : (
        <ConsoleEntry />
      )}
    </ConsoleFeedback>
  );
}

/** 路由结构可在集成测试中复用，登录态由根Provider持续维护。 */
export function applicationRoutes() {
  return createRoutesFromElements(
    <Route
      element={
        <DebugModeProvider>
          <AuthProvider>
            <ThemedRoutes />
          </AuthProvider>
        </DebugModeProvider>
      }
    >
      <Route
        path="/activate"
        element={
          <ConsoleFeedback>
            <CredentialSetupPage mode="activate" />
          </ConsoleFeedback>
        }
      />
      <Route
        path="/reset-password"
        element={
          <ConsoleFeedback>
            <CredentialSetupPage mode="reset-password" />
          </ConsoleFeedback>
        }
      />
      <Route
        path="/recover-mfa"
        element={
          <ConsoleFeedback>
            <CredentialSetupPage mode="recover-mfa" />
          </ConsoleFeedback>
        }
      />
      <Route element={<AuthenticatedRoutes />}>
        <Route path="/setup" element={<Navigate to="/" replace />} />
        <Route element={<Layout />}>
          <Route path="/" element={<Dashboard />} />
          <Route path="/connect" element={<ConnectPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/system/logs" element={<LogsPage />} />
          <Route path="/system/updates" element={<UpdatesPage />} />
          <Route path="/settings/security" element={<PersonalSecurityPage />} />
          <Route path="/settings/theme" element={<ThemePage />} />
          <Route path="/system/components" element={<ComponentStatusPage />} />
          <Route path="/system/accounts" element={<AccountsPage />} />
          <Route path="/system/accounts/new" element={<AccountCreatePage />} />
          <Route path="/system/accounts/:id" element={<AccountDetailPage />} />
          <Route path="/system/applications" element={<ApplicationsPage />} />
          <Route
            path="/system/applications/new"
            element={<ApplicationCreatePage />}
          />
          <Route
            path="/system/applications/:id"
            element={<ApplicationDetailPage />}
          />
          <Route path="/system/security" element={<SecurityPolicyPage />} />
          <Route
            path="/system/security/audits"
            element={<SecurityAuditPage />}
          />
          <Route path="/knowledge" element={<KnowledgeWorkspace />} />
          <Route path="/knowledge-bases" element={<KnowledgeDirectory />} />
          <Route path="/knowledge-bases/:id" element={<KnowledgeDirectory />} />
          <Route path="/policies" element={<PolicyList />} />
          <Route path="/policies/new" element={<PolicyCreatePage />} />
          <Route path="/policies/:id" element={<PolicyDetail />} />
          <Route path="/runs" element={<RunsPage />} />
          <Route path="/runs/new" element={<RunCreatePage />} />
          <Route path="/runs/:id" element={<RunDetail />} />
          <Route
            path="/messages"
            loader={({ request }) =>
              new URL(request.url).searchParams.get("trigger_id")?.trim()
                ? null
                : replace("/kafka-triggers")
            }
            element={<MessagesPage />}
          />
          <Route path="/messages/:id" element={<MessageDetail />} />
          <Route
            path="/http-triggers"
            element={<WorkflowTriggersPage kind="HTTP" />}
          />
          <Route
            path="/http-triggers/new"
            element={<WorkflowTriggerCreatePage kind="HTTP" />}
          />
          <Route
            path="/http-triggers/:id"
            element={<WorkflowTriggerDetailPage kind="HTTP" />}
          />
          <Route
            path="/websocket-triggers"
            element={<WorkflowTriggersPage kind="WEBSOCKET" />}
          />
          <Route
            path="/websocket-triggers/new"
            element={<WorkflowTriggerCreatePage kind="WEBSOCKET" />}
          />
          <Route
            path="/websocket-triggers/:id"
            element={<WorkflowTriggerDetailPage kind="WEBSOCKET" />}
          />
          <Route path="/kafka-triggers" element={<TriggersPage />} />
          <Route path="/kafka-triggers/new" element={<TriggerCreatePage />} />
          <Route path="/kafka-triggers/:id" element={<TriggerDetailPage />} />
          <Route
            path="/kafka-triggers/:id/edit"
            element={<TriggerEditPage />}
          />
          <Route
            path="/delivery-channels/:kind/new"
            element={<DestinationEditorPage />}
          />
          <Route
            path="/delivery-channels/:kind/:id/edit"
            element={<DestinationEditorPage />}
          />
          <Route
            path="/delivery-channels/:kind"
            element={<DeliveryChannelsPage />}
          />
          <Route path="/deliveries" element={<DeliveriesPage />} />
          <Route path="/deliveries/:id" element={<DeliveryDetail />} />
          <Route path="/history/reports/:id" element={<HistoryReportPage />} />
          <Route
            path="/http-apis"
            element={<ConnectionsPage category="http" />}
          />
          <Route path="/http-apis/new" element={<ConnectionCreatePage />} />
          <Route path="/http-apis/:id" element={<ConnectionDetailPage />} />
          <Route path="/http-apis/:id/edit" element={<ConnectionEditPage />} />
          <Route path="/connections" element={<ConnectionsPage />} />
          <Route path="/connections/new" element={<ConnectionCreatePage />} />
          <Route path="/connections/:id" element={<ConnectionDetailPage />} />
          <Route
            path="/connections/:id/edit"
            element={<ConnectionEditPage />}
          />
          <Route
            path="/connections/:id/doris-grants"
            element={<DorisGrantsPage />}
          />
          <Route path="/about" element={<AboutPage />} />
          <Route path="/agent-cli" element={<CliPage />} />
          <Route path="/agents" element={<ChatListPage />} />
          <Route path="/bots" element={<BotsPage />} />
          <Route path="/agents/manage" element={<AgentsPage />} />
          <Route path="/agents/:id" element={<ChatConversationPage />} />
          <Route path="/agents/:id/edit" element={<AgentEditPage />} />
          <Route path="/schedules" element={<SchedulesPage />} />
          <Route path="/schedules/new" element={<ScheduleCreatePage />} />
          <Route path="/schedules/:id" element={<ScheduleDetailPage />} />
          <Route path="/schedules/:id/edit" element={<ScheduleEditPage />} />
          {(["model-connections", "mcp-connections", "skills"] as const).map(
            (kind) => (
              <Route key={kind} path={`/${kind}`}>
                <Route
                  index
                  element={<ResourcesPage key={kind} kind={kind} />}
                />
                <Route
                  path="new"
                  element={
                    <ResourceCreatePage key={`${kind}:new`} kind={kind} />
                  }
                />
                <Route
                  path=":id"
                  element={
                    <ResourceDetailPage key={`${kind}:detail`} kind={kind} />
                  }
                />
                <Route
                  path=":id/edit"
                  element={
                    <ResourceEditPage key={`${kind}:edit`} kind={kind} />
                  }
                />
              </Route>
            ),
          )}
          <Route
            path="*"
            element={
              <div className="empty">
                <h1>页面不存在</h1>
                <NavLink to="/">返回工作台</NavLink>
              </div>
            }
          />
        </Route>
      </Route>
    </Route>,
  );
}
const router = createBrowserRouter(applicationRoutes());

export function App() {
  return <RouterProvider router={router} />;
}
