/** 共享应用壳层。桌面支持经典与浮动两种导航模式，窄屏使用站内抽屉。 */
import { Suspense, useEffect, useId, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import {
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Boxes,
  ChevronDown,
  Bug,
  ScrollText,
  UserRound,
} from "lucide-react";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { Drawer } from "../components/overlay/Drawer";
import { Button, IconButton } from "../components/Button";
import { Feedback, Skeleton } from "../components/feedback";
import { useAuth } from "../features/auth/AuthProvider";
import { ProductBrand } from "./branding";
import { useDebugMode } from "../components/DebugMode";
import { primary, advanced, navigationMatches } from "./navigation";
import { useFloatingSidebar } from "./useFloatingSidebar";
import { ThemeMenu } from "../theme/ThemeMenu";
import { useTheme } from "../theme/ThemeProvider";
import type { ThemePreferences } from "../theme/preferences";

interface NavigationProps {
  onNavigate?: () => void;
}
function WorkspaceNavigation({ onNavigate }: NavigationProps) {
  const { pathname } = useLocation();
  const auth = useAuth();
  const { enabled } = useDebugMode();
  const advancedId = useId();
  const viewingLogs = navigationMatches("/system/logs", pathname);
  const visibleNavigation = advanced
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) => !item.permission || auth.can(item.permission),
      ),
    }))
    .filter((group) => group.items.length);
  const insideAdvanced = visibleNavigation.some((group) =>
    group.items.some((item) => navigationMatches(item.path, pathname)),
  );
  const [expanded, setExpanded] = useState(insideAdvanced);
  useEffect(() => {
    if (insideAdvanced) setExpanded(true);
  }, [insideAdvanced]);
  return (
    <nav className="workspace-navigation" aria-label="主导航">
      <div className="navigation-group navigation-primary">
        {primary.items
          .filter((item) => !item.permission || auth.can(item.permission))
          .map((item) => (
            <Link
              key={item.path}
              to={item.path}
              onClick={onNavigate}
              className={
                navigationMatches(item.path, pathname) ? "active" : undefined
              }
              aria-current={
                navigationMatches(item.path, pathname) ? "page" : undefined
              }
            >
              <item.icon size={17} aria-hidden="true" />
              <span>{item.title}</span>
            </Link>
          ))}
        {enabled && auth.can("security.audit.read") && (
          <Link
            to="/system/logs"
            onClick={onNavigate}
            className={viewingLogs ? "active" : undefined}
            aria-current={viewingLogs ? "page" : undefined}
          >
            <ScrollText size={16} aria-hidden="true" />
            <span>系统日志排查</span>
          </Link>
        )}
      </div>
      <Button
        variant="quiet"
        className="advanced-toggle"
        aria-expanded={expanded}
        aria-controls={advancedId}
        onClick={() => setExpanded(!expanded)}
      >
        高级能力
        <ChevronDown size={16} aria-hidden="true" />
      </Button>
      <div id={advancedId} className="navigation-advanced" hidden={!expanded}>
        {expanded &&
          visibleNavigation.map((group) => (
            <div className="navigation-group" key={group.title}>
              <p className="navigation-group-title">{group.title}</p>
              {group.items.map((item) => (
                <Link
                  key={item.path}
                  to={item.path}
                  onClick={onNavigate}
                  className={
                    navigationMatches(item.path, pathname)
                      ? "active"
                      : undefined
                  }
                  aria-current={
                    navigationMatches(item.path, pathname) ? "page" : undefined
                  }
                >
                  <item.icon size={16} aria-hidden="true" />
                  <span>{item.title}</span>
                </Link>
              ))}
            </div>
          ))}
      </div>
    </nav>
  );
}

export function Layout() {
  const auth = useAuth();
  const location = useLocation();
  const theme = useTheme();
  const debug = useDebugMode();
  const layout = theme.preferences.layout;
  const sidebarHidden = layout === "wide";
  const sidebarFloating = layout === "floating";
  const floating = useFloatingSidebar(sidebarFloating, location.key);
  const saveLayout = (next: ThemePreferences["layout"]) => {
    if (theme.status !== "ready") return;
    if (next === "floating") floating.closeNow();
    void theme.savePreferences({
      ...theme.preferences,
      layout: next,
    });
  };
  const toggleSidebar = () => saveLayout(sidebarHidden ? "standard" : "wide");
  const [openAtPath, setOpenAtPath] = useState<string | null>(null);
  const closeNavigation = () => setOpenAtPath(null);
  // 浏览器前进/后退也使旧抽屉失效，返回原路由时不能重新弹出。
  useEffect(() => setOpenAtPath(null), [location.key]);
  const sidebarInert = sidebarHidden || (sidebarFloating && !floating.open);
  const shellClassName = [
    "app-shell",
    sidebarHidden ? "app-shell--sidebar-hidden" : "",
    sidebarFloating ? "app-shell--sidebar-floating" : "",
  ]
    .filter(Boolean)
    .join(" ");
  const sidebarClassName = [
    "sidebar",
    sidebarFloating ? "sidebar--floating" : "",
    floating.open ? "sidebar--floating-open" : "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <div className={shellClassName}>
      <a className="skip-link" href="#main-content">
        跳到主要内容
      </a>
      <header className="topbar">
        <div className="topbar-start">
          {!sidebarFloating && (
            <span className="desktop-navigation-trigger">
              <IconButton
                label={sidebarHidden ? "展开侧边栏" : "隐藏侧边栏"}
                variant="quiet"
                aria-controls="workspace-sidebar"
                aria-expanded={!sidebarHidden}
                aria-disabled={theme.status !== "ready"}
                onClick={toggleSidebar}
              >
                {sidebarHidden ? (
                  <PanelLeftOpen size={18} aria-hidden="true" />
                ) : (
                  <PanelLeftClose size={18} aria-hidden="true" />
                )}
              </IconButton>
            </span>
          )}
          <span className="mobile-navigation-trigger">
            <IconButton
              label="打开导航"
              variant="quiet"
              onClick={() => setOpenAtPath(location.pathname)}
            >
              <Menu size={20} aria-hidden="true" />
            </IconButton>
          </span>
          <NavLink
            to="/"
            className="brand"
            aria-label={`${ProductBrand.NAME} 工作台`}
          >
            <Boxes size={28} aria-hidden="true" />
            <span>{ProductBrand.NAME}</span>
          </NavLink>
        </div>
        <div className="topbar-account">
          <Button
            variant="quiet"
            className="debug-toggle"
            aria-label={debug.enabled ? "调试模式已开启" : "调试模式"}
            aria-pressed={debug.enabled}
            onClick={() => debug.setEnabled(!debug.enabled)}
          >
            <Bug size={16} aria-hidden="true" />
            <span>{debug.enabled ? "调试模式已开启" : "调试模式"}</span>
          </Button>
          <ThemeMenu />
          <Link
            className="ui-button ui-button--quiet"
            to="/settings/security"
            aria-label="个人安全"
          >
            <UserRound size={16} aria-hidden="true" />
            <span className="topbar-security-label">个人安全</span>
          </Link>
          <span className="account-name">{auth.user?.username}</span>
          <IconButton variant="quiet" onClick={auth.logout} label="退出登录">
            <LogOut size={16} aria-hidden="true" />
          </IconButton>
        </div>
      </header>
      {sidebarFloating && !floating.open && (
        <div
          className="sidebar-hover-zone"
          data-sidebar-hover-zone="true"
          aria-hidden="true"
          onMouseEnter={floating.openNow}
        />
      )}
      <aside
        id="workspace-sidebar"
        className={sidebarClassName}
        aria-label="工作空间导航"
        hidden={sidebarHidden}
        aria-hidden={sidebarFloating && !floating.open ? true : undefined}
        onMouseEnter={sidebarFloating ? floating.openNow : undefined}
        onMouseLeave={sidebarFloating ? floating.scheduleClose : undefined}
        ref={(element) => {
          element?.toggleAttribute("inert", sidebarInert);
        }}
      >
        {sidebarFloating && (
          <div className="sidebar-floating-header">
            <span>浮动导航</span>
            <IconButton
              label="固定到左侧"
              variant="quiet"
              aria-disabled={theme.status !== "ready"}
              onClick={() => saveLayout("standard")}
            >
              <Pin size={14} aria-hidden="true" />
            </IconButton>
          </div>
        )}
        <WorkspaceNavigation
          onNavigate={sidebarFloating ? floating.closeNow : undefined}
        />
      </aside>
      <Drawer
        open={openAtPath === location.pathname}
        title={`${ProductBrand.NAME} 工作空间`}
        placement="left"
        onClose={closeNavigation}
      >
        <WorkspaceNavigation onNavigate={closeNavigation} />
      </Drawer>
      <div className="workspace-bounds">
        <div className="workspace">
          <Feedback error={auth.error} />
          {location.pathname !== "/settings/theme" && (
            <Feedback error={theme.error} retry={theme.reload} />
          )}
          <main
            id="main-content"
            className="main-content"
            data-workspace-boundary="true"
            tabIndex={-1}
          >
            <ErrorBoundary>
              <Suspense fallback={<Skeleton label="正在加载页面…" />}>
                <Outlet />
              </Suspense>
            </ErrorBoundary>
          </main>
        </div>
      </div>
    </div>
  );
}
